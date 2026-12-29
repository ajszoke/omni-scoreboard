"""Outlets and listings: call signs, channels, scopes, regions, and the listing that names a game's outlets."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from omni.core.enum import League
from omni.core.ids import LeagueScopedId, SourceRef
from omni.domain.broadcast import (
    BroadcastRegion,
    CallSign,
    Club,
    GameListing,
    Network,
    Outlet,
    OutletMedium,
    OutletScope,
    Station,
    UnknownOutlet,
    VirtualChannel,
)

START = datetime(2027, 1, 12, 1, 0, tzinfo=timezone.utc)
GAME = LeagueScopedId(League.NBA, SourceRef("test"), "g1")


def test_each_network_has_its_medium_and_only_the_broadcast_ones_reach_an_antenna() -> None:
    broadcast = {network for network in Network if network.broadcast}
    assert broadcast == {Network.ABC, Network.CBS, Network.FOX, Network.NBC, Network.TELEMUNDO}
    assert Network.ESPN.medium is OutletMedium.CABLE and Network.NBA_TV.medium is OutletMedium.CABLE
    assert Network.PEACOCK.medium is OutletMedium.STREAMING and Network.PRIME_VIDEO.medium is OutletMedium.STREAMING
    assert all(isinstance(network.medium, OutletMedium) for network in Network)


@pytest.mark.parametrize("text", ["KZZA", "WZZ", "KZZB"])
def test_a_call_sign_is_k_or_w_and_two_or_three_more_letters(text: str) -> None:
    assert str(CallSign(text)) == text


@pytest.mark.parametrize("text", ["kzza", "AZZA", "KZ", "KZZAB", "KZZA-TV", "KZZA.2", ""])
def test_anything_else_is_not_a_call_sign(text: str) -> None:
    with pytest.raises(ValueError, match="not a call sign"):
        CallSign(text)


def test_a_channel_is_a_major_and_a_minor_as_a_tuner_shows_it() -> None:
    channel = VirtualChannel.parse(" 4.10 ")
    assert channel == VirtualChannel(4, 10) and str(channel) == "4.10"
    assert VirtualChannel(4, 1) < VirtualChannel(4, 4) < VirtualChannel(20, 1)


@pytest.mark.parametrize("text", ["4", "4.", ".1", "4.x", "four.one", "0.1", "100.1", "4.0", "4.1000"])
def test_anything_else_is_not_a_channel(text: str) -> None:
    with pytest.raises(ValueError, match="not a channel"):
        VirtualChannel.parse(text)


def test_a_station_may_name_its_program_stream() -> None:
    assert Station(CallSign("KZZA")).subchannel is None and Station(CallSign("KZZA"), 2).subchannel == 2
    with pytest.raises(ValueError, match="not a subchannel"):
        Station(CallSign("KZZA"), 0)


def test_an_outlet_s_medium_follows_from_who_it_is() -> None:
    assert Outlet(identity=Network.ESPN, scope=OutletScope.NATIONAL).medium is OutletMedium.CABLE
    assert Outlet(identity=Station(CallSign("KZZA")), scope=OutletScope.HOME).medium is OutletMedium.OVER_THE_AIR
    assert Outlet(identity=UnknownOutlet("RSN"), scope=OutletScope.AWAY).medium is None


def test_only_a_regional_telecast_says_which_region_s_stations_show_it() -> None:
    west = Outlet(identity=Network.NBC, scope=OutletScope.REGIONAL, region=BroadcastRegion.WEST)
    assert west.region is BroadcastRegion.WEST
    assert Outlet(identity=Network.NBC, scope=OutletScope.REGIONAL).region is None  # unsaid
    with pytest.raises(ValueError, match="only a regional telecast"):
        Outlet(identity=Network.NBC, scope=OutletScope.NATIONAL, region=BroadcastRegion.WEST)


def test_a_local_scope_reaches_one_club_s_market() -> None:
    assert {scope for scope in OutletScope if scope.local} == {OutletScope.HOME, OutletScope.AWAY}


def test_a_club_is_its_league_and_canonical_abbreviation() -> None:
    assert str(Club(League.NBA, "BOS")) == "nba:BOS"
    for bad in ("bos", "B", "BOSTO", "B0S"):
        with pytest.raises(ValueError, match="not a club"):
            Club(League.NBA, bad)


LISTING = GameListing(game=GAME, away=Club(League.NBA, "LAL"), home=Club(League.NBA, "BOS"), start=START, outlets=())


def test_a_listing_names_its_game_clubs_and_start_and_each_local_telecast_s_club() -> None:
    listing = LISTING
    assert listing.league is League.NBA
    assert listing.club(OutletScope.HOME) == Club(League.NBA, "BOS")
    assert listing.club(OutletScope.AWAY) == Club(League.NBA, "LAL")
    for scope in (OutletScope.NATIONAL, OutletScope.REGIONAL):
        with pytest.raises(ValueError, match="more than one club"):
            listing.club(scope)


def test_a_listing_is_dated_and_its_clubs_are_two_of_its_own_league() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        replace(LISTING, start=START.replace(tzinfo=None))
    with pytest.raises(ValueError, match="of its own league"):
        replace(LISTING, away=Club(League.NFL, "LAL"))
    with pytest.raises(ValueError, match="of its own league"):
        replace(LISTING, home=Club(League.NFL, "BOS"))
    with pytest.raises(ValueError, match="two clubs"):
        replace(LISTING, away=Club(League.NBA, "BOS"))
