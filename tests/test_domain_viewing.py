"""A viewer's sources against a game's listing: which entries carry it, and the summed hold that follows.

Every station, channel and club here is invented for the test; none is a real viewer's.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import MappingProxyType

import pytest

from omni.core.enum import League
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.time import DurationSeconds, OffsetSeconds
from omni.domain import viewing
from omni.domain.broadcast import (
    BroadcastRegion,
    CallSign,
    Club,
    GameListing,
    Network,
    Outlet,
    OutletScope,
    Station,
    UnknownOutlet,
    VirtualChannel,
)
from omni.domain.viewing import (
    ANTENNA_OFFSETS,
    AntennaStation,
    AppFeeds,
    CableLineup,
    Carriage,
    GameHold,
    HoldBasis,
    HoldPart,
    HoldTerm,
    Market,
    StreamingApp,
    ViewerApp,
    ViewerSources,
    ViewingSource,
    Website,
    carriage,
    game_hold,
    hold_of,
    league_term,
    source_delay,
    source_term,
)

NBA = ANTENNA_OFFSETS[League.NBA]
NFL = ANTENNA_OFFSETS[League.NFL]
HOME = Club(League.NBA, "BOS")
AWAY = Club(League.NBA, "LAL")
ELSEWHERE = Club(League.NBA, "PHX")


def _s(seconds: int) -> DurationSeconds:
    return DurationSeconds(seconds)


def nba_market(*clubs: Club) -> Market:
    """A viewer who has described where they are for NBA alone: in these clubs' markets, and no other's."""
    return Market(clubs=frozenset(clubs), said=frozenset({League.NBA}))


def station(call_sign: str, channel: str, network: Network | None = None, delay: int | None = None) -> AntennaStation:
    return AntennaStation(
        call_sign=CallSign(call_sign),
        channel=VirtualChannel.parse(channel),
        network=network,
        delay=_s(delay) if delay is not None else None,
    )


def app(name: StreamingApp, delay: int | None = None) -> ViewerApp:
    return ViewerApp(app=name, delay=_s(delay) if delay is not None else None)


# A viewer's channel map: two networks' affiliates (one with a copy of its main channel on another), and an
# independent station carrying the home club's free-TV package.
NBC_MAIN = station("KZZA", "4.1", Network.NBC)
NBC_COPY = station("KZZA", "4.4", Network.NBC)
CBS_MAIN = station("KZZC", "7.1", Network.CBS)
INDEPENDENT = station("KZZB", "20.1")
PEACOCK = app(StreamingApp.PEACOCK)
ESPN_APP = app(StreamingApp.ESPN)
WEBSITE = Website()


def national(identity: Network | UnknownOutlet) -> Outlet:
    return Outlet(identity=identity, scope=OutletScope.NATIONAL)


def local(scope: OutletScope, identity: Network | Station | UnknownOutlet) -> Outlet:
    return Outlet(identity=identity, scope=scope)


def listing(*outlets: Outlet) -> GameListing:
    return GameListing(
        game=LeagueScopedId(League.NBA, SourceRef("test"), "g1"),
        away=AWAY,
        home=HOME,
        start=datetime(2027, 1, 12, 1, 0, tzinfo=timezone.utc),
        outlets=outlets,
    )


def held(viewer: ViewerSources, game: GameListing | None, offset: OffsetSeconds = NBA) -> GameHold:
    return game_hold(carriage(viewer, game), league_term(offset))


# --- the terms and their sum ------------------------------------------------------------------------------------


def test_the_league_offsets_are_signed_from_a_live_antenna_picture_and_mlb_s_is_unmeasured() -> None:
    assert dict(ANTENNA_OFFSETS) == {League.NBA: OffsetSeconds(2), League.NFL: OffsetSeconds(-5)}


def test_each_source_class_has_its_default_delay_behind_live() -> None:
    assert {source: source.default_delay.value for source in ViewingSource} == {
        ViewingSource.ANTENNA: 0,
        ViewingSource.CABLE: 0,  # as the antenna, for now
        ViewingSource.STREAMING_APP: 20,
        ViewingSource.WEBSITE: 60,
    }


def test_an_entry_s_delay_is_the_viewer_s_own_when_set_else_its_class_default() -> None:
    assert source_delay(NBC_MAIN) == _s(0) and source_delay(station("KZZA", "4.1", delay=3)) == _s(3)
    assert source_delay(PEACOCK) == _s(20) and source_delay(app(StreamingApp.PEACOCK, 25)) == _s(25)
    assert source_delay(CableLineup(networks=frozenset())) == _s(0) and source_delay(WEBSITE) == _s(60)
    assert source_term(WEBSITE) == HoldTerm(HoldPart.SOURCE_DELAY, OffsetSeconds(60))


def test_a_hold_sums_its_signed_terms_and_clamps_at_zero_last() -> None:
    assert hold_of(()) == _s(0)
    assert hold_of((league_term(NBA), source_term(PEACOCK))) == _s(22)
    assert hold_of((league_term(NFL), source_term(PEACOCK))) == _s(15)
    assert hold_of((league_term(NFL), source_term(NBC_MAIN))) == _s(0)  # -5 + 0, clamped
    # The clamp comes last: a later term counts against the negative sum, never against a zero.
    assert hold_of((league_term(NFL), source_term(NBC_MAIN), HoldTerm(HoldPart.SOURCE_DELAY, OffsetSeconds(4)))) == _s(
        0
    )


# --- each source --------------------------------------------------------------------------------------------------


def test_an_affiliate_on_the_antenna_carries_its_network_s_national_telecast() -> None:
    hold = held(ViewerSources(antenna=(NBC_MAIN,)), listing(national(Network.NBC)))
    assert (hold.basis, hold.via, hold.seconds) == (HoldBasis.CARRIED, NBC_MAIN, _s(2))
    assert hold.terms == (league_term(NBA), HoldTerm(HoldPart.SOURCE_DELAY, OffsetSeconds(0)))


def test_an_app_carries_what_it_streams() -> None:
    hold = held(ViewerSources(apps=(PEACOCK,)), listing(national(Network.NBC), national(Network.PEACOCK)))
    assert (hold.basis, hold.via, hold.seconds) == (HoldBasis.CARRIED, PEACOCK, _s(22))


def test_a_cable_lineup_carries_its_networks() -> None:
    cable = CableLineup(networks=frozenset({Network.ESPN, Network.NBC}))
    viewer = ViewerSources(cable=cable)
    assert held(viewer, listing(national(Network.ESPN))).via == cable
    assert held(viewer, listing(national(Network.NBC))).seconds == _s(2)  # its local NBC station, at cable's 0 s
    assert held(viewer, listing(national(Network.NBA_TV))).basis is HoldBasis.NOT_CARRIED


def test_the_website_carries_any_game_so_a_game_on_none_of_the_others_takes_it() -> None:
    viewer = ViewerSources(antenna=(NBC_MAIN,), apps=(PEACOCK,), website=WEBSITE)
    hold = held(viewer, listing(national(Network.NBA_TV)))
    assert (hold.basis, hold.via, hold.seconds) == (HoldBasis.CARRIED, WEBSITE, _s(62))
    assert held(viewer, listing(national(Network.NBA_TV)), NFL).seconds == _s(55)


def test_a_game_on_none_of_a_viewer_s_sources_takes_the_league_offset_alone_clamped() -> None:
    viewer = ViewerSources(antenna=(NBC_MAIN,), apps=(PEACOCK,))
    hold = held(viewer, listing(national(Network.NBA_TV)))
    assert (hold.basis, hold.via, hold.terms, hold.seconds) == (HoldBasis.NOT_CARRIED, None, (league_term(NBA),), _s(2))
    nfl = held(viewer, listing(national(Network.NBA_TV)), NFL)
    assert (nfl.total, nfl.seconds) == (OffsetSeconds(-5), _s(0))
    assert held(ViewerSources(), listing(national(Network.NBC))).seconds == _s(2)  # a viewer who declared nothing


# --- the fastest carrier, by its summed hold ------------------------------------------------------------------------


def test_the_fastest_entry_that_carries_the_game_sets_the_hold() -> None:
    viewer = ViewerSources(antenna=(NBC_MAIN,), apps=(PEACOCK,), website=WEBSITE)
    found = carriage(viewer, listing(national(Network.NBC), national(Network.PEACOCK)))
    assert found == Carriage(sure=(NBC_MAIN, PEACOCK, WEBSITE), perhaps=())
    assert game_hold(found, league_term(NBA)).via == NBC_MAIN
    assert game_hold(found, league_term(NFL)).seconds == _s(0)  # -5 by antenna


def test_a_station_override_slower_than_an_app_carrying_the_same_game_loses_to_the_app() -> None:
    slow = station("KZZA", "4.1", Network.NBC, delay=30)
    viewer = ViewerSources(antenna=(slow,), apps=(PEACOCK,))
    hold = held(viewer, listing(national(Network.NBC), national(Network.PEACOCK)))
    assert (hold.via, hold.seconds) == (PEACOCK, _s(22))


def test_two_channels_of_one_network_with_their_own_overrides_take_the_faster() -> None:
    main, copy = station("KZZA", "4.1", Network.NBC, delay=5), station("KZZA", "4.4", Network.NBC, delay=1)
    hold = held(ViewerSources(antenna=(main, copy)), listing(national(Network.NBC)))
    assert (hold.via, hold.seconds) == (copy, _s(3))
    assert held(ViewerSources(antenna=(main, copy)), listing(national(Network.NBC)), NFL).seconds == _s(0)


def test_an_explicit_app_delay_adds_to_each_league_s_offset() -> None:
    viewer = ViewerSources(apps=(app(StreamingApp.PEACOCK, 25),))
    game = listing(national(Network.PEACOCK))
    assert held(viewer, game).seconds == _s(27)
    assert held(viewer, game, NFL).seconds == _s(20)


def test_an_explicit_station_override_adds_to_each_league_s_offset() -> None:
    viewer = ViewerSources(antenna=(station("KZZA", "4.1", Network.NBC, delay=3),))
    game = listing(national(Network.NBC))
    assert held(viewer, game).seconds == _s(5)
    nfl = held(viewer, game, NFL)
    assert (nfl.total, nfl.seconds) == (OffsetSeconds(-2), _s(0))


def test_an_explicit_app_slower_than_a_default_station_loses_to_the_station() -> None:
    viewer = ViewerSources(antenna=(NBC_MAIN,), apps=(app(StreamingApp.PEACOCK, 30),))
    hold = held(viewer, listing(national(Network.NBC), national(Network.PEACOCK)))
    assert (hold.via, hold.seconds) == (NBC_MAIN, _s(2))


def test_a_default_app_composes_with_the_offset() -> None:
    viewer = ViewerSources(apps=(PEACOCK,))
    game = listing(national(Network.PEACOCK))
    assert (held(viewer, game).seconds, held(viewer, game, NFL).seconds) == (_s(22), _s(15))


def test_a_changed_default_reaches_an_unset_entry_but_never_one_the_viewer_set(monkeypatch: pytest.MonkeyPatch) -> None:
    unset, set_to_twenty = PEACOCK, app(StreamingApp.PEACOCK, 20)
    game = listing(national(Network.PEACOCK))
    assert held(ViewerSources(apps=(unset,)), game).seconds == held(ViewerSources(apps=(set_to_twenty,)), game).seconds
    defaults = {**viewing._DEFAULT_DELAYS, ViewingSource.STREAMING_APP: _s(25)}
    monkeypatch.setattr(viewing, "_DEFAULT_DELAYS", MappingProxyType(defaults))
    assert held(ViewerSources(apps=(unset,)), game).seconds == _s(27)
    assert held(ViewerSources(apps=(set_to_twenty,)), game).seconds == _s(22)


def test_a_tie_goes_to_the_entry_declared_first() -> None:
    viewer = ViewerSources(antenna=(NBC_COPY, NBC_MAIN))
    assert held(viewer, listing(national(Network.NBC))).via == NBC_COPY


# --- national, home and away telecasts ----------------------------------------------------------------------------


def test_a_club_s_free_tv_game_on_an_independent_station_is_carried_by_that_channel() -> None:
    game = listing(local(OutletScope.HOME, Station(CallSign("KZZB"))))
    viewer = ViewerSources(antenna=(NBC_MAIN, INDEPENDENT))
    found = carriage(viewer, game)
    assert found == Carriage(sure=(INDEPENDENT,), perhaps=())


def test_an_away_club_s_telecast_reaches_only_its_own_market() -> None:
    game = listing(local(OutletScope.AWAY, UnknownOutlet("RSN-X")), local(OutletScope.AWAY, Station(CallSign("WZZD"))))
    elsewhere = ViewerSources(antenna=(INDEPENDENT,), apps=(PEACOCK,), market=nba_market(ELSEWHERE))
    assert carriage(elsewhere, game) == Carriage(sure=(), perhaps=())
    assert held(elsewhere, game).basis is HoldBasis.NOT_CARRIED
    in_market = ViewerSources(apps=(PEACOCK,), market=nba_market(AWAY))
    assert carriage(in_market, game) == Carriage(sure=(), perhaps=(PEACOCK,))  # it may stream the club's own
    unsaid = ViewerSources(apps=(PEACOCK,))
    assert carriage(unsaid, game).perhaps == (PEACOCK,)  # a viewer who never said may be in that market
    nowhere = ViewerSources(apps=(PEACOCK,), market=nba_market())
    assert carriage(nowhere, game).perhaps == ()  # a viewer in no club's market


def test_a_league_the_viewer_hasn_t_described_is_unknown_even_when_another_is() -> None:
    nfl_market = Market(clubs=frozenset({Club(League.NFL, "AAA")}), said=frozenset({League.NFL}))
    game = listing(local(OutletScope.HOME, Network.CBS))  # an NBA game
    assert carriage(ViewerSources(antenna=(CBS_MAIN,), market=nfl_market), game).perhaps == (CBS_MAIN,)
    assert nfl_market.holds(HOME) is None and nfl_market.holds(Club(League.NFL, "AAA")) is True
    assert nfl_market.holds(Club(League.NFL, "BBB")) is False and Market().holds(HOME) is None


def test_a_market_s_clubs_are_of_leagues_the_viewer_describes() -> None:
    with pytest.raises(ValueError, match="of a league the viewer describes: nba:BOS"):
        Market(clubs=frozenset({HOME}), said=frozenset({League.NFL}))


def test_a_national_game_simulcast_locally_takes_the_local_channel_and_the_app_may_be_blacked_out() -> None:
    game = listing(national(Network.ESPN), local(OutletScope.HOME, Station(CallSign("KZZB"))))
    in_market = ViewerSources(antenna=(INDEPENDENT,), apps=(ESPN_APP,), market=nba_market(HOME))
    assert carriage(in_market, game) == Carriage(sure=(INDEPENDENT,), perhaps=(ESPN_APP,))
    assert held(in_market, game).seconds == _s(2)
    elsewhere = ViewerSources(antenna=(NBC_MAIN,), apps=(ESPN_APP,), market=nba_market(ELSEWHERE))
    assert carriage(elsewhere, game) == Carriage(sure=(ESPN_APP,), perhaps=())  # out of market: no blackout
    assert held(elsewhere, game).seconds == _s(22)


def test_a_national_cable_telecast_with_a_club_s_own_on_too_may_be_blacked_out_in_its_market() -> None:
    game = listing(national(Network.ESPN), local(OutletScope.HOME, UnknownOutlet("RSN-Y")))
    cable = CableLineup(networks=frozenset({Network.ESPN}))
    in_market = ViewerSources(cable=cable, market=nba_market(HOME))
    assert carriage(in_market, game) == Carriage(sure=(), perhaps=(cable,))
    elsewhere = ViewerSources(cable=cable, market=nba_market(ELSEWHERE))
    assert carriage(elsewhere, game) == Carriage(sure=(cable,), perhaps=())


def test_a_broadcast_network_s_local_telecast_is_on_the_viewer_s_affiliate_only_in_its_market() -> None:
    game = listing(local(OutletScope.HOME, Network.CBS))
    assert carriage(ViewerSources(antenna=(CBS_MAIN,), market=nba_market(HOME)), game).sure == (CBS_MAIN,)
    assert carriage(ViewerSources(antenna=(CBS_MAIN,)), game).perhaps == (CBS_MAIN,)
    assert carriage(ViewerSources(antenna=(CBS_MAIN,), market=nba_market(ELSEWHERE)), game) == Carriage((), ())


# --- NBC's split, and regional telecasts --------------------------------------------------------------------------


def _split(region: BroadcastRegion | None) -> GameListing:
    return listing(Outlet(identity=Network.NBC, scope=OutletScope.REGIONAL, region=region), national(Network.PEACOCK))


def test_a_split_telecast_is_on_the_viewer_s_station_when_its_region_is_theirs() -> None:
    west = ViewerSources(antenna=(NBC_MAIN,), apps=(PEACOCK,), region=BroadcastRegion.WEST)
    assert carriage(west, _split(BroadcastRegion.WEST)) == Carriage(sure=(NBC_MAIN, PEACOCK), perhaps=())
    assert held(west, _split(BroadcastRegion.WEST)).seconds == _s(2)


def test_the_other_region_s_game_may_still_be_on_the_station_so_peacock_sets_the_hold() -> None:
    east = ViewerSources(antenna=(NBC_MAIN,), apps=(PEACOCK,), region=BroadcastRegion.EAST)
    assert carriage(east, _split(BroadcastRegion.WEST)) == Carriage(sure=(PEACOCK,), perhaps=(NBC_MAIN,))
    assert held(east, _split(BroadcastRegion.WEST)).seconds == _s(22)
    alone = ViewerSources(antenna=(NBC_MAIN,), region=BroadcastRegion.EAST)  # no Peacock: the station perhaps
    hold = held(alone, _split(BroadcastRegion.WEST))
    assert (hold.basis, hold.via, hold.seconds) == (HoldBasis.PERHAPS, NBC_MAIN, _s(2))


def test_a_split_whose_region_or_the_viewer_s_is_unsaid_is_a_maybe_on_the_station() -> None:
    assert carriage(ViewerSources(antenna=(NBC_MAIN,)), _split(BroadcastRegion.WEST)).perhaps == (NBC_MAIN,)
    said = ViewerSources(antenna=(NBC_MAIN,), region=BroadcastRegion.WEST)
    assert carriage(said, _split(None)).perhaps == (NBC_MAIN,)
    assert carriage(ViewerSources(apps=(PEACOCK,)), _split(None)).sure == (PEACOCK,)  # Peacock streams both halves


def test_a_local_feed_app_shows_what_the_viewer_s_station_shows() -> None:
    paramount = app(StreamingApp.PARAMOUNT_PLUS)
    viewer = ViewerSources(apps=(paramount,))
    nfl_game = GameListing(
        game=LeagueScopedId(League.NFL, SourceRef("test"), "n1"),
        away=Club(League.NFL, "AAA"),
        home=Club(League.NFL, "BBB"),
        start=datetime(2027, 1, 3, 18, 0, tzinfo=timezone.utc),
        outlets=(Outlet(identity=Network.CBS, scope=OutletScope.REGIONAL),),  # a regional Sunday-afternoon game
    )
    assert carriage(viewer, nfl_game) == Carriage(sure=(), perhaps=(paramount,))
    assert held(viewer, nfl_game, NFL).seconds == _s(15)
    assert carriage(viewer, listing(national(Network.CBS))).sure == (paramount,)
    assert carriage(viewer, listing(national(Network.FOX))) == Carriage((), ())


def test_a_cable_network_s_regional_or_local_telecast_is_a_maybe() -> None:
    cable = CableLineup(networks=frozenset({Network.NBA_TV}))
    viewer = ViewerSources(cable=cable, market=nba_market(HOME))
    assert carriage(viewer, listing(Outlet(identity=Network.NBA_TV, scope=OutletScope.REGIONAL))).perhaps == (cable,)
    assert carriage(viewer, listing(local(OutletScope.HOME, Network.NBA_TV))).perhaps == (cable,)
    espn_app = ViewerSources(apps=(ESPN_APP,), market=nba_market(HOME))
    assert carriage(espn_app, listing(local(OutletScope.HOME, Network.ESPN))).perhaps == (ESPN_APP,)


def test_an_app_streaming_a_broadcast_network_may_carry_one_club_s_telecast_of_it_only_in_its_market() -> None:
    game = listing(local(OutletScope.HOME, Network.ABC))
    assert carriage(ViewerSources(apps=(ESPN_APP,), market=nba_market(HOME)), game).perhaps == (ESPN_APP,)
    assert carriage(ViewerSources(apps=(ESPN_APP,), market=nba_market(ELSEWHERE)), game) == Carriage((), ())


# --- stations by call sign ------------------------------------------------------------------------------------------


def test_a_listing_naming_a_call_sign_is_the_station_s_main_channel_and_perhaps_a_copy() -> None:
    game = listing(local(OutletScope.HOME, Station(CallSign("KZZA"))))
    assert carriage(ViewerSources(antenna=(NBC_MAIN, NBC_COPY)), game) == Carriage(
        sure=(NBC_MAIN,), perhaps=(NBC_COPY,)
    )
    alone = held(ViewerSources(antenna=(station("KZZA", "4.4", delay=4),)), game)
    assert (alone.basis, alone.seconds) == (HoldBasis.PERHAPS, _s(6))


def test_a_listing_naming_a_program_stream_is_that_channel_alone() -> None:
    second = station("KZZA", "4.2")
    game = listing(local(OutletScope.HOME, Station(CallSign("KZZA"), 2)))
    assert carriage(ViewerSources(antenna=(NBC_MAIN, second)), game) == Carriage(sure=(second,), perhaps=())


def test_a_national_app_never_carries_a_station_and_cable_may_carry_one_of_its_market() -> None:
    cable = CableLineup(networks=frozenset())
    game = listing(local(OutletScope.HOME, Station(CallSign("KZZB"))))
    viewer = ViewerSources(apps=(PEACOCK,), cable=cable, market=nba_market(HOME))
    assert carriage(viewer, game) == Carriage(sure=(), perhaps=(cable,))
    elsewhere = ViewerSources(apps=(PEACOCK,), cable=cable, market=nba_market(ELSEWHERE))
    assert carriage(elsewhere, game) == Carriage((), ())


def test_a_local_feed_app_may_carry_a_station_unless_the_channel_map_gives_it_another_network() -> None:
    paramount = app(StreamingApp.PARAMOUNT_PLUS)  # streams the local CBS station
    on_cbs = listing(local(OutletScope.HOME, Station(CallSign("KZZC"))))
    assert carriage(ViewerSources(apps=(paramount,)), on_cbs).perhaps == (paramount,)  # whose station is unknown
    mapped = ViewerSources(antenna=(CBS_MAIN,), apps=(paramount,))
    assert carriage(mapped, on_cbs) == Carriage(sure=(CBS_MAIN,), perhaps=(paramount,))
    on_independent = listing(local(OutletScope.HOME, Station(CallSign("KZZB"))))
    viewer = ViewerSources(antenna=(INDEPENDENT, NBC_MAIN), apps=(paramount,))
    assert carriage(viewer, on_independent) == Carriage(sure=(INDEPENDENT,), perhaps=())
    on_nbc = listing(local(OutletScope.HOME, Station(CallSign("KZZA"))))
    assert carriage(viewer, on_nbc) == Carriage(sure=(NBC_MAIN,), perhaps=())


# --- unknown carriage --------------------------------------------------------------------------------------------


def test_without_a_listing_every_entry_may_carry_the_game_so_the_slowest_sets_the_hold() -> None:
    viewer = ViewerSources(antenna=(NBC_MAIN,), apps=(PEACOCK, app(StreamingApp.PRIME_VIDEO, 30)))
    hold = held(viewer, None)
    assert (hold.basis, hold.via, hold.seconds) == (HoldBasis.PERHAPS, viewer.apps[1], _s(32))
    empty = listing()  # a listing naming no outlet says nothing either
    assert carriage(viewer, empty) == carriage(viewer, None) == Carriage(sure=(), perhaps=viewer.entries)


def test_without_a_listing_the_website_is_one_more_entry_that_may_carry_it() -> None:
    viewer = ViewerSources(antenna=(NBC_MAIN,), apps=(PEACOCK,), website=WEBSITE)
    hold = held(viewer, None)
    assert (hold.basis, hold.via, hold.seconds) == (HoldBasis.PERHAPS, WEBSITE, _s(62))
    slow_app = ViewerSources(apps=(app(StreamingApp.PEACOCK, 90),), website=WEBSITE)
    assert held(slow_app, None).seconds == _s(92)  # the slowest declared, whichever it is


def test_an_outlet_omni_can_t_type_may_be_on_any_entry() -> None:
    cable = CableLineup(networks=frozenset())
    viewer = ViewerSources(antenna=(NBC_MAIN,), apps=(PEACOCK,), cable=cable)
    game = listing(national(UnknownOutlet("NEWNET")))
    assert carriage(viewer, game) == Carriage(sure=(), perhaps=(NBC_MAIN, PEACOCK, cable))
    assert held(viewer, game).via == PEACOCK


def test_a_known_carrier_wins_over_an_unknown_outlet() -> None:
    viewer = ViewerSources(antenna=(NBC_MAIN,), apps=(PEACOCK,))
    game = listing(national(Network.NBC), national(UnknownOutlet("NEWNET")))
    assert held(viewer, game).via == NBC_MAIN


def test_apps_without_nba_or_nfl_rights_carry_no_game() -> None:
    viewer = ViewerSources(apps=(app(StreamingApp.HBO_MAX), app(StreamingApp.NFL)))
    game = listing(*(national(network) for network in Network))
    assert carriage(viewer, game) == Carriage((), ())


# --- what a viewer may declare ------------------------------------------------------------------------------------


def test_each_app_streams_networks_nationwide_or_the_viewer_s_local_station_of_one() -> None:
    assert StreamingApp.PEACOCK.feeds.national == {Network.NBC, Network.NBCSN, Network.PEACOCK}
    assert StreamingApp.ESPN.feeds.national == {Network.ESPN, Network.ESPN2, Network.ABC, Network.NFL_NETWORK}
    assert StreamingApp.PARAMOUNT_PLUS.feeds == AppFeeds(local=frozenset({Network.CBS}))
    assert StreamingApp.FOX_ONE.feeds == AppFeeds(local=frozenset({Network.FOX}))
    assert StreamingApp.NFL.feeds == AppFeeds() == StreamingApp.HBO_MAX.feeds
    with pytest.raises(ValueError, match="only a broadcast network"):
        AppFeeds(local=frozenset({Network.ESPN}))
    with pytest.raises(ValueError, match="not both"):
        AppFeeds(national=frozenset({Network.CBS}), local=frozenset({Network.CBS}))


def test_an_antenna_channel_carries_a_broadcast_network_or_none() -> None:
    assert INDEPENDENT.network is None and NBC_MAIN.label == "antenna 4.1 KZZA"
    with pytest.raises(ValueError, match="isn't a broadcast network"):
        station("KZZA", "4.1", Network.ESPN)


def test_a_cable_lineup_carries_no_streaming_service() -> None:
    with pytest.raises(ValueError, match="no streaming service: peacock"):
        CableLineup(networks=frozenset({Network.ESPN, Network.PEACOCK}))


def test_each_channel_and_each_app_is_one_entry() -> None:
    with pytest.raises(ValueError, match="each antenna channel is one entry"):
        ViewerSources(antenna=(NBC_MAIN, station("KZZA", "4.1", delay=3)))
    with pytest.raises(ValueError, match="each app is one entry"):
        ViewerSources(apps=(PEACOCK, app(StreamingApp.PEACOCK, 30)))


def test_a_viewer_s_entries_come_in_the_order_declared_each_labeled() -> None:
    cable = CableLineup(networks=frozenset({Network.ESPN}))
    viewer = ViewerSources(antenna=(NBC_MAIN, INDEPENDENT), apps=(PEACOCK,), cable=cable, website=WEBSITE)
    assert viewer.entries == (NBC_MAIN, INDEPENDENT, PEACOCK, cable, WEBSITE)
    assert [entry.label for entry in viewer.entries] == [
        "antenna 4.1 KZZA",
        "antenna 20.1 KZZB",
        "app peacock",
        "cable",
        "website",
    ]
    assert [entry.source for entry in viewer.entries] == [
        ViewingSource.ANTENNA,
        ViewingSource.ANTENNA,
        ViewingSource.STREAMING_APP,
        ViewingSource.CABLE,
        ViewingSource.WEBSITE,
    ]
