"""NBA.com's team schedule pages: invented pages in the pages' shape, read through a fake HTTP layer.

No page here is NBA's: every game, id, time, station and label is made up, in the shape a team's page embeds.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from omni.app.quota import AccountLimits, Meter, ProviderAccount, QuotaLedger, account_limits
from omni.core.clock import FakeClock
from omni.core.enum import League
from omni.core.ids import LeagueScopedId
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
)
from omni.providers.nba_team_pages import (
    MAX_READS_A_DAY,
    NBA_COM_SOURCE,
    TEAM_SLUGS,
    USER_AGENT,
    DayListings,
    PageAnswer,
    ReadOutcome,
    TeamPageCache,
    TeamPageRead,
    TeamPageReader,
    page_url,
    parse_team_page,
)
from omni.providers.nba_teams import NBA_TEAMS

DAY = date(2027, 1, 12)
BOS, LAL, PHX, MIL = (Club(League.NBA, each) for each in ("BOS", "LAL", "PHX", "MIL"))


def entry(name: str, scope: str = "natl", media: str = "tv", region: str = "") -> dict[str, Any]:
    return {
        "broadcasterAbbreviation": name,
        "broadcasterDisplay": name,
        "broadcasterMedia": media,
        "broadcasterScope": scope,
        "broadcasterId": 1,
        "broadcasterTeamId": -1,
        "localizationRegion": region,
        "tapeDelayComments": "",
    }


def team(tricode: str) -> dict[str, Any]:
    return {"teamId": 1, "teamTricode": tricode, "teamSlug": "x", "teamName": "x", "teamCity": "x", "score": 0}


def game(
    game_id: str = "0029900001",
    *,
    away: str = "LAL",
    home: str = "BOS",
    eastern: str = "2027-01-12T19:30:00Z",
    utc: str = "2027-01-13T00:30:00Z",
    national: list[dict[str, Any]] | None = None,
    home_tv: list[dict[str, Any]] | None = None,
    away_tv: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "gameId": game_id,
        "gameStatus": 1,
        "gameStatusText": "7:30 pm ET",
        "gameDateEst": eastern,
        "gameDateUTC": utc,
        "gameTimeUTC": utc,
        "awayTeam": team(away),
        "homeTeam": team(home),
        "broadcasters": {
            "nationalBroadcasters": national or [],
            "homeTvBroadcasters": home_tv or [],
            "homeRadioBroadcasters": [entry("WZZR", "home", "radio")],
            "awayTvBroadcasters": away_tv or [],
            "awayRadioBroadcasters": [],
        },
    }


def page(*games: dict[str, Any]) -> bytes:
    data = {"props": {"pageProps": {"scheduleData": {"schedule": list(games), "courtsideBoxSchedule": []}}}}
    return (
        '<!DOCTYPE html><html><head><title>schedule</title></head><body><div id="__next"></div>'
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></body></html>'
    ).encode()


def listing_of(body: bytes, day: date = DAY) -> GameListing:
    (found,), skipped = parse_team_page(body, day)
    assert skipped == 0
    return found


def national(identity: Network | UnknownOutlet, region: BroadcastRegion | None = None) -> Outlet:
    if region is None:
        return Outlet(identity=identity, scope=OutletScope.NATIONAL)
    return Outlet(identity=identity, scope=OutletScope.REGIONAL, region=region)


# --- one page -----------------------------------------------------------------------------------------------------


def test_a_game_on_the_day_is_its_clubs_start_and_outlets() -> None:
    body = page(
        game(
            national=[entry("ESPN")],
            home_tv=[entry("KZZA/RSN-X", "home"), entry("DTC-BOS", "home", "ott")],
            away_tv=[entry("KZZB.2", "away")],
        ),
        game("0029900002", eastern="2027-01-14T19:30:00Z", utc="2027-01-15T00:30:00Z"),  # another day's
    )
    found = listing_of(body)
    assert found == GameListing(
        game=LeagueScopedId(League.NBA, NBA_COM_SOURCE, "0029900001"),
        away=LAL,
        home=BOS,
        start=datetime(2027, 1, 13, 0, 30, tzinfo=timezone.utc),
        outlets=(
            national(Network.ESPN),
            Outlet(identity=Station(CallSign("KZZA")), scope=OutletScope.HOME),
            Outlet(identity=UnknownOutlet("RSN-X"), scope=OutletScope.HOME),
            Outlet(identity=UnknownOutlet("DTC-BOS"), scope=OutletScope.HOME),  # a team's app
            Outlet(identity=Station(CallSign("KZZB"), 2), scope=OutletScope.AWAY),
        ),
    )


def test_the_day_is_the_eastern_one_whatever_the_utc_date() -> None:
    late = page(game(eastern="2027-01-12T22:30:00Z", utc="2027-01-13T03:30:00Z"))
    assert listing_of(late, DAY).start == datetime(2027, 1, 13, 3, 30, tzinfo=timezone.utc)
    assert parse_team_page(late, date(2027, 1, 13)) == ((), 0)


def test_each_national_broadcaster_is_its_network_and_amazon_is_prime_video() -> None:
    names = ["ABC", "Amazon", "ESPN", "ESPN2", "NBA TV", "NBC", "NBCSN", "Peacock", "Telemundo", "NEWNET"]
    found = listing_of(page(game(national=[entry(name) for name in names])))
    assert [outlet.identity for outlet in found.outlets] == [
        Network.ABC,
        Network.PRIME_VIDEO,
        Network.ESPN,
        Network.ESPN2,
        Network.NBA_TV,
        Network.NBC,
        Network.NBCSN,
        Network.PEACOCK,
        Network.TELEMUNDO,
        UnknownOutlet("NEWNET"),
    ]


def test_a_national_entry_s_region_makes_it_regional() -> None:
    regions = ["National", "", "West", "East", "Central"]
    found = listing_of(page(game(national=[entry("NBC", region=region) for region in regions])))
    assert found.outlets == (
        national(Network.NBC),  # National and empty are both nationwide, so one outlet
        national(Network.NBC, BroadcastRegion.WEST),
        national(Network.NBC, BroadcastRegion.EAST),
        Outlet(identity=Network.NBC, scope=OutletScope.REGIONAL),  # a region not known here
    )


def test_a_local_entry_s_tokens_are_stations_by_call_sign_or_unknown() -> None:
    tokens = "KZZA-TV/WZZ.4/KZZC-LD/KZZAB/K1ZZ/ /RSN+"
    found = listing_of(page(game(home_tv=[entry(tokens, "home")])))
    assert [outlet.identity for outlet in found.outlets] == [
        Station(CallSign("KZZA")),
        Station(CallSign("WZZ"), 4),
        Station(CallSign("KZZC")),
        UnknownOutlet("KZZAB"),
        UnknownOutlet("K1ZZ"),
        UnknownOutlet("RSN+"),
    ]


def test_radio_isn_t_an_outlet() -> None:
    found = listing_of(
        page(game(national=[entry("RADIONET", media="radio")], away_tv=[entry("WZZS", "away", "radio")]))
    )
    assert found.outlets == ()


def test_a_game_that_can_t_be_read_is_skipped_and_counted() -> None:
    broken = game("0029900003")
    del broken["broadcasters"]["awayTvBroadcasters"]
    body = page(
        game(),
        game("0029900002", home="ZZZ"),  # a club the board doesn't know
        game("abc"),  # not an id
        broken,
        game("0029900004", eastern="not a date"),
        game("0029900005", away="BOS"),  # a club against itself
        "not a game",  # type: ignore[arg-type]
    )
    found, skipped = parse_team_page(body, DAY)
    assert [each.game.raw for each in found] == ["0029900001"] and skipped == 6


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"<html><body>Access denied</body></html>", "no embedded schedule data"),
        (b'<script id="__NEXT_DATA__" type="application/json">{not json</script>', "isn't a schedule"),
        (b'<script id="__NEXT_DATA__" type="application/json">{"props": {}}</script>', "isn't a schedule"),
        (
            b'<script id="__NEXT_DATA__">{"props": {"pageProps": {"scheduleData": {"schedule": {}}}}}</script>',
            "isn't a list of games",
        ),
    ],
)
def test_a_page_that_isn_t_a_schedule_in_this_shape_is_an_error(body: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_team_page(body, DAY)


def test_every_club_has_its_page() -> None:
    assert set(TEAM_SLUGS) == set(NBA_TEAMS)
    assert page_url(BOS) == "https://www.nba.com/celtics/schedule"
    with pytest.raises(ValueError, match="no NBA.com schedule page for nfl:MIN"):
        page_url(Club(League.NFL, "MIN"))
    assert "omni-scoreboard" in USER_AGENT and "@" not in USER_AGENT and "http" not in USER_AGENT


# --- the day's reads ----------------------------------------------------------------------------------------------


class FakePages:
    """Answers each page by its URL, and records every read."""

    def __init__(self, answers: dict[str, PageAnswer | Exception]) -> None:
        self.answers = answers
        self.urls: list[str] = []

    def get(self, url: str) -> PageAnswer:
        self.urls.append(url)
        answer = self.answers.get(url, PageAnswer(404))
        if isinstance(answer, Exception):
            raise answer
        return answer


def answered(*games: dict[str, Any]) -> PageAnswer:
    return PageAnswer(200, page(*games))


BOS_PAGE, PHX_PAGE, MIL_PAGE = page_url(BOS), page_url(PHX), page_url(MIL)


def test_each_home_club_s_page_is_read_once_a_day() -> None:
    pages = FakePages(
        {
            BOS_PAGE: answered(game(national=[entry("ESPN")])),
            PHX_PAGE: answered(game("0029900002", away="MIL", home="PHX")),
        }
    )
    reader = TeamPageReader(pages.get, log=lambda line: None)
    day = reader.read(DAY, [BOS, PHX, BOS])
    assert pages.urls == [BOS_PAGE, PHX_PAGE]
    assert day.reads == (TeamPageRead(BOS, ReadOutcome.READ), TeamPageRead(PHX, ReadOutcome.READ))
    assert day.stopped is None and day.find(LAL, BOS) == day.listings[0] and day.find(BOS, LAL) is None
    assert reader.read(DAY, [BOS, PHX]) is day and pages.urls == [BOS_PAGE, PHX_PAGE]  # nothing more today
    reader.read(DAY, [MIL])  # a club added later in the day is read then
    assert pages.urls[-1] == MIL_PAGE
    reader.read(date(2027, 1, 13), [BOS])  # the next day starts anew
    assert pages.urls[-1] == BOS_PAGE and len(pages.urls) == 4


def test_a_game_on_two_read_pages_is_kept_once() -> None:
    shared = game()
    pages = FakePages({BOS_PAGE: answered(shared), page_url(LAL): answered(shared)})
    day = TeamPageReader(pages.get).read(DAY, [BOS, LAL])
    assert len(day.listings) == 1


def test_a_day_reads_at_most_its_most_games_worth_of_pages() -> None:
    clubs = [Club(League.NBA, abbreviation) for abbreviation in sorted(TEAM_SLUGS)]
    pages = FakePages({page_url(club): answered() for club in clubs})
    reader = TeamPageReader(pages.get)
    assert len(reader.read(DAY, clubs).reads) == MAX_READS_A_DAY == 15
    assert reader.read(DAY, clubs).due(clubs) == () and len(pages.urls) == MAX_READS_A_DAY
    assert DayListings(day=DAY).due([Club(League.NFL, "MIN"), BOS]) == (BOS,)  # only an NBA club has a page


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (PageAnswer(403), ReadOutcome.REFUSED),
        (PageAnswer(503), ReadOutcome.REFUSED),
        (PageAnswer(200, b"<html><body>Please wait</body></html>"), ReadOutcome.CHANGED),
        (OSError("unreachable"), ReadOutcome.FAILED),
    ],
)
def test_the_first_read_that_fails_ends_the_day_s_reads(answer: PageAnswer | Exception, outcome: ReadOutcome) -> None:
    pages = FakePages({BOS_PAGE: answer, PHX_PAGE: answered()})
    lines: list[str] = []
    reader = TeamPageReader(pages.get, log=lines.append)
    day = reader.read(DAY, [BOS, PHX])
    assert pages.urls == [BOS_PAGE] and day.stopped is outcome and day.listings == ()
    assert lines == [f"nba.com: BOS's schedule page was {outcome}; no more reads today"]
    assert reader.read(DAY, [PHX]).due([PHX]) == () and pages.urls == [BOS_PAGE]  # no retry, no other page
    reader.read(date(2027, 1, 13), [PHX])
    assert pages.urls == [BOS_PAGE, PHX_PAGE]  # the next day may read again


def test_each_read_is_counted_on_nba_com_s_account_and_one_held_back_ends_the_day() -> None:
    clock = FakeClock(datetime(2027, 1, 12, 15, 0, tzinfo=timezone.utc))
    limits = account_limits()
    limits[ProviderAccount.NBA_COM] = AccountLimits(per_minute=1)
    ledger = QuotaLedger(limits)
    pages = FakePages({BOS_PAGE: answered(game()), PHX_PAGE: answered()})
    reader = TeamPageReader(Meter(ledger, ProviderAccount.NBA_COM, clock).counted(pages.get))
    day = reader.read(DAY, [BOS, PHX])
    assert ledger.usage(ProviderAccount.NBA_COM, clock.read()).requests == 1
    assert pages.urls == [BOS_PAGE]  # the second was never made
    assert day.reads == (TeamPageRead(BOS, ReadOutcome.READ), TeamPageRead(PHX, ReadOutcome.FAILED))
    assert account_limits()[ProviderAccount.NBA_COM] == AccountLimits()  # counted, never held back by default


def test_a_nationwide_nbc_game_on_a_split_night_is_the_other_region_s() -> None:
    early = game("0029900001", national=[entry("NBC", region="National"), entry("Peacock")])
    late = game(
        "0029900002",
        away="MIL",
        home="PHX",
        eastern="2027-01-12T23:00:00Z",
        utc="2027-01-13T04:00:00Z",
        national=[entry("NBC", region="West"), entry("Peacock")],
    )
    pages = FakePages({BOS_PAGE: answered(early), PHX_PAGE: answered(late)})
    day = TeamPageReader(pages.get).read(DAY, [BOS, PHX])
    assert [listing.outlets for listing in day.listings] == [
        (national(Network.NBC, BroadcastRegion.EAST), national(Network.PEACOCK)),
        (national(Network.NBC, BroadcastRegion.WEST), national(Network.PEACOCK)),
    ]


def test_a_night_whose_nbc_games_are_all_nationwide_or_split_both_ways_is_left_as_listed() -> None:
    both = [
        game("0029900001", national=[entry("NBC", region="National")]),
        game("0029900002", away="MIL", home="PHX", national=[entry("NBC", region="National")]),
    ]
    pages = FakePages({BOS_PAGE: answered(both[0]), PHX_PAGE: answered(both[1])})
    day = TeamPageReader(pages.get).read(DAY, [BOS, PHX])
    assert all(listing.outlets == (national(Network.NBC),) for listing in day.listings)
    split = [
        game("0029900001", national=[entry("NBC", region="East"), entry("NBC", region="National")]),
        game("0029900002", away="MIL", home="PHX", national=[entry("NBC", region="West")]),
    ]
    pages = FakePages({BOS_PAGE: answered(split[0]), PHX_PAGE: answered(split[1])})
    day = TeamPageReader(pages.get).read(DAY, [BOS, PHX])
    assert national(Network.NBC) in day.listings[0].outlets  # East and West both said: nothing to infer
    unsaid = game("0029900003", national=[entry("NBC", region="Central"), entry("NBC", region="National")])
    day = TeamPageReader(FakePages({BOS_PAGE: answered(unsaid)}).get).read(DAY, [BOS])
    assert national(Network.NBC) in day.listings[0].outlets


# --- the day's cache ----------------------------------------------------------------------------------------------


def test_the_day_is_kept_so_a_restart_reads_no_page_again(tmp_path: Path) -> None:
    cache = TeamPageCache(tmp_path / "nba_com" / "listings.json")
    body = answered(
        game(
            national=[entry("NBC", region="West")],
            home_tv=[entry("KZZA.2/RSN-X", "home")],
            away_tv=[entry("KZZB", "away")],
        )
    )
    pages = FakePages({BOS_PAGE: body, PHX_PAGE: PageAnswer(403)})
    day = TeamPageReader(pages.get, cache=cache, log=lambda line: None).read(DAY, [BOS, PHX])
    assert cache.path.exists() and cache.load() == day
    assert "<" not in cache.path.read_text(encoding="utf-8")  # the typed listings, never the page
    again = FakePages({BOS_PAGE: body, PHX_PAGE: body})
    restarted = TeamPageReader(again.get, cache=cache)
    assert restarted.read(DAY, [BOS, PHX]) == day and again.urls == []  # the stop is kept too
    assert restarted.read(date(2027, 1, 13), [BOS]).day == date(2027, 1, 13) and again.urls == [BOS_PAGE]
    assert cache.load() is not None and cache.load().day == date(2027, 1, 13)  # type: ignore[union-attr]


def test_no_cache_is_no_day_and_an_unreadable_one_is_said_once(tmp_path: Path) -> None:
    lines: list[str] = []
    cache = TeamPageCache(tmp_path / "listings.json", log=lines.append)
    assert cache.load() is None and lines == []
    for text in ("{not json", '{"version": 0}', "[]", '{"version": 1, "day": "2027-01-12"}'):
        cache.path.write_text(text, encoding="utf-8")
        assert cache.load() is None
    outlet = [["0029900001", "LAL", "BOS", "2027-01-13T00:30:00+00:00", [["satellite", "x", None, "home", None]]]]
    cache.path.write_text(json.dumps({"version": 1, "day": "2027-01-12", "reads": [], "listings": outlet}))
    assert cache.load() is None
    assert len(lines) == 5 and all("is unreadable" in line for line in lines)


def test_a_cache_that_can_t_be_written_is_said_and_leaves_nothing_behind(tmp_path: Path) -> None:
    lines: list[str] = []
    (tmp_path / "a-file").write_text("", encoding="utf-8")
    assert TeamPageCache(tmp_path / "a-file" / "listings.json", log=lines.append).save(DayListings(day=DAY)) is False
    assert "couldn't keep the day's listings" in lines[-1]
    taken = tmp_path / "taken"
    (taken / "listings.json").mkdir(parents=True)  # a folder where the file goes: the move fails
    assert TeamPageCache(taken / "listings.json", log=lines.append).save(DayListings(day=DAY)) is False
    assert len(lines) == 2 and list(taken.iterdir()) == [taken / "listings.json"]  # no temporary file left
