"""NFL's pregame records: matching a board's game to the schedule's, the week they count through, and how the board
reads the schedule (through its plan, at most once a day, cached).

The real-data cases read the excerpt of nflverse's schedule (CC BY 4.0, Lee Sharpe / nflverse) in
`tests/fixtures/providers/nflverse/`; the cutoff's edge cases build a schedule by hand.
"""

from __future__ import annotations

import dataclasses
import gzip
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from omni.app.nfl_records import (
    KICKOFF_TOLERANCE,
    REFRESH_EVERY,
    SCHEDULE_RELEASE_KEY,
    SCHEDULE_RELEASE_POLICY,
    SETTLED_AFTER,
    PlannedNflRecords,
    ScheduleBook,
    season_of,
)
from omni.app.poll_plan import PollPlan, PollSource
from omni.app.poller import Poller
from omni.core.clock import FakeClock
from omni.core.enum import GameStatus, League, SeasonStage
from omni.core.ids import LeagueScopedId
from omni.domain.contest import TeamGame
from omni.domain.football_records import FootballRecord, RegularSeasonRecords
from omni.models.states import Venue, VenueFact
from omni.providers.base import ProviderError
from omni.providers.nfl_teams import NflTeamRegistry
from omni.providers.nflmeta import NFLMETA_SOURCE
from omni.providers.nflverse_schedules import (
    NFLVERSE_SOURCE,
    NflGameType,
    ScheduleCache,
    ScheduleGame,
    ScheduleScore,
    ScheduleSnapshot,
    parse_release,
)

EXCERPT = Path(__file__).parent / "fixtures" / "providers" / "nflverse" / "schedules-2026-excerpt.csv"
FETCHED = datetime(2026, 12, 1, 5, 23, tzinfo=timezone.utc)
SUNDAY = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)  # 11 AM Eastern on week 13's Sunday
CAR_MIN = datetime(2026, 12, 6, 21, 25, tzinfo=timezone.utc)  # 4:25 PM Eastern
SF_NYG = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)  # 1:00 PM Eastern
_TEAMS = NflTeamRegistry.default(source=NFLMETA_SOURCE)
R = FootballRecord


def _snapshot() -> ScheduleSnapshot:
    data = gzip.compress(EXCERPT.read_bytes(), mtime=0)
    return parse_release(data, None, fetched=FETCHED)


def _book() -> ScheduleBook:
    return ScheduleBook(_snapshot())


def nfl_game(
    away: str, home: str, kickoff: datetime, *, stage: SeasonStage = SeasonStage.REGULAR, raw: str = "401"
) -> TeamGame:
    return TeamGame(
        id=LeagueScopedId(League.NFL, NFLMETA_SOURCE, raw),
        league=League.NFL,
        status=GameStatus.PREGAME,
        scheduled_start=kickoff,
        away=_TEAMS.resolve(away),
        home=_TEAMS.resolve(home),
        stage=stage,
    )


# --- the season ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kickoff, season",
    [
        (datetime(2026, 9, 10, 0, 20, tzinfo=timezone.utc), 2026),  # September: the season it began in
        (datetime(2026, 12, 31, 18, 0, tzinfo=timezone.utc), 2026),
        (datetime(2027, 1, 1, 3, 0, tzinfo=timezone.utc), 2026),  # still New Year's Eve in the East
        (datetime(2027, 1, 10, 21, 30, tzinfo=timezone.utc), 2026),  # a wild-card game
        (datetime(2027, 2, 7, 23, 30, tzinfo=timezone.utc), 2026),  # the Super Bowl, in February
        (datetime(2027, 3, 1, 17, 0, tzinfo=timezone.utc), 2027),
        (datetime(2027, 8, 12, 23, 0, tzinfo=timezone.utc), 2027),  # the preseason starts the next one
    ],
)
def test_a_kickoff_s_season_is_the_year_it_began_through_february(kickoff: datetime, season: int) -> None:
    assert season_of(kickoff) == season


# --- which game ------------------------------------------------------------------------------------------------------


def test_a_game_is_matched_by_season_type_and_both_franchises_with_its_kickoff_corroborating() -> None:
    book = _book()
    game = nfl_game("CAR", "MIN", CAR_MIN)
    identity = book.identify(game)
    assert identity is not None and identity.contest == game.id
    assert identity.scheduled.game_id == "2026_13_CAR_MIN" and identity.scheduled.week == 13
    assert book.identify(nfl_game("CAR", "MIN", CAR_MIN, stage=SeasonStage.UNKNOWN)) is not None  # NFLMeta can't say
    assert book.identify(nfl_game("CAR", "MIN", CAR_MIN + KICKOFF_TOLERANCE)) is not None  # a flexed kickoff
    assert book.identify(nfl_game("CAR", "MIN", CAR_MIN + KICKOFF_TOLERANCE + timedelta(minutes=1))) is None
    assert book.identify(nfl_game("MIN", "CAR", CAR_MIN)) is None  # home and away are part of who's playing
    assert book.identify(nfl_game("CAR", "MIN", CAR_MIN, stage=SeasonStage.POSTSEASON)) is None  # not a playoff game
    assert book.identify(nfl_game("CAR", "MIN", CAR_MIN, stage=SeasonStage.PRESEASON)) is None
    assert book.identify(nfl_game("CAR", "MIN", CAR_MIN - timedelta(days=365))) is None  # another season's


def test_two_candidates_are_no_match() -> None:
    """A regular-season meeting and a playoff rematch two days apart, with NFLMeta unable to say which: omitted."""
    kickoff = datetime(2027, 1, 3, 18, 0, tzinfo=timezone.utc)
    regular = _scheduled("2026_18_CAR_TB", 18, "CAR", "TB", kickoff)
    playoff = dataclasses.replace(
        _scheduled("2026_19_CAR_TB", 19, "CAR", "TB", kickoff + timedelta(days=2)), game_type=NflGameType.WILD_CARD
    )
    book = ScheduleBook(_made(regular, playoff))
    game = nfl_game("CAR", "TB", kickoff + timedelta(days=1), stage=SeasonStage.UNKNOWN)
    assert book.identify(game) is None
    assert book.identify(dataclasses.replace(game, stage=SeasonStage.REGULAR)) is not None


# --- the records ---------------------------------------------------------------------------------------------------


def test_week_13_s_records_count_every_final_through_week_12_a_tie_for_both_clubs() -> None:
    book = _book()
    revision = book.snapshot.revision
    assert book.records(nfl_game("CAR", "MIN", CAR_MIN), SUNDAY) == RegularSeasonRecords(
        away=R(wins=6, losses=5),
        home=R(wins=8, losses=3),
        season=2026,
        through_week=12,
        snapshot=revision,
        game_week=13,
    )
    tied = book.records(nfl_game("SF", "NYG", SF_NYG), SUNDAY)
    assert tied is not None and (tied.away, tied.home) == (R(wins=10, losses=1), R(wins=7, losses=3, ties=1))
    assert (str(tied.away), str(tied.home)) == ("10-1", "7-3-1")


def test_a_bye_is_no_game_and_the_week_before_a_game_is_its_cutoff() -> None:
    """Carolina's bye is week 5; its week-6 game counts the four before it."""
    book = _book()
    week6 = datetime(2026, 10, 18, 17, 0, tzinfo=timezone.utc)
    [game] = [each for each in book.snapshot.games if each.week == 6 and "CAR" in (each.away, each.home)]
    records = book.records(nfl_game(game.away, game.home, game.kickoff), week6 - timedelta(hours=2))
    assert records is not None and records.through_week == 5
    carolina = records.away if game.away == "CAR" else records.home
    assert carolina is not None and carolina.wins + carolina.losses + carolina.ties == 4


def test_while_the_last_week_s_monday_game_is_unsettled_the_cutoff_holds_at_the_week_before() -> None:
    """Carolina played at Tampa Bay on week 12's Monday night. Counted before that final can count, the records
    run through week 11, both clubs alike."""
    book = _book()
    monday = datetime(2026, 12, 1, 1, 15, tzinfo=timezone.utc)
    early = book.records(nfl_game("CAR", "MIN", CAR_MIN), monday + SETTLED_AFTER - timedelta(seconds=1))
    assert early is not None and early.through_week == 11
    assert (early.away, early.home) == (R(wins=5, losses=5), R(wins=7, losses=3))
    later = book.records(nfl_game("CAR", "MIN", CAR_MIN), monday + SETTLED_AFTER)
    assert later is not None and later.through_week == 12


def test_a_replay_against_a_newer_file_counts_no_final_the_board_couldn_t_have_seen() -> None:
    """The file holds week 12's finals, but a week-12 game's records counted that Sunday morning stop at week 11,
    and a game counted before any week has settled has none."""
    book = _book()
    [nyg] = [each for each in book.snapshot.games if each.week == 12 and "NYG" in (each.away, each.home)]
    records = book.records(nfl_game(nyg.away, nyg.home, nyg.kickoff), nyg.kickoff - timedelta(hours=1))
    assert records is not None and records.through_week == 11
    opener = datetime(2026, 9, 13, 17, 0, tzinfo=timezone.utc)
    assert book.records(nfl_game("CHI", "CAR", opener), opener - timedelta(hours=1)) is None  # week 1: no week before


def _scheduled(
    game_id: str, week: int, away: str, home: str, kickoff: datetime, score: tuple[int, int] | None = None
) -> ScheduleGame:
    season = season_of(kickoff)
    scored = ScheduleScore(*score) if score is not None else None
    return ScheduleGame(
        game_id=game_id,
        season=season,
        game_type=NflGameType.REGULAR,
        week=week,
        kickoff=kickoff,
        away=away,
        home=home,
        score=scored,
    )


def _made(*games: ScheduleGame) -> ScheduleSnapshot:
    return ScheduleSnapshot(games=games, revision="made-by-hand", published=None, fetched=FETCHED)


_WEEK = timedelta(days=7)
_W1 = datetime(2026, 9, 13, 17, 0, tzinfo=timezone.utc)


def test_a_postponed_game_left_in_an_earlier_week_makes_only_its_clubs_records_unknown() -> None:
    """Week 2's DEN-KC game has no final, and the file hasn't moved it. Week 3 settles, so the cutoff is week 3:
    Denver's record can't be verified, and Kansas City's opponent's can."""
    games = _made(
        _scheduled("w1a", 1, "DEN", "LV", _W1, (24, 17)),
        _scheduled("w1b", 1, "KC", "LAC", _W1, (20, 23)),
        _scheduled("w2a", 2, "DEN", "KC", _W1 + _WEEK),  # postponed
        _scheduled("w2b", 2, "LAC", "LV", _W1 + _WEEK, (10, 10)),
        _scheduled("w3a", 3, "LV", "DEN", _W1 + 2 * _WEEK, (13, 30)),
        _scheduled("w3b", 3, "LAC", "KC", _W1 + 2 * _WEEK, (27, 28)),
        _scheduled("w4a", 4, "DEN", "LAC", _W1 + 3 * _WEEK),
        _scheduled("w4b", 4, "KC", "LV", _W1 + 3 * _WEEK),
        _scheduled("w5a", 5, "KC", "DEN", _W1 + 4 * _WEEK),
    )
    book = ScheduleBook(games)
    records = book.records(nfl_game("DEN", "LAC", _W1 + 3 * _WEEK), _W1 + 3 * _WEEK - timedelta(hours=2))
    assert records == RegularSeasonRecords(
        away=None,
        home=R(wins=1, losses=1, ties=1),
        season=2026,
        through_week=3,
        snapshot="made-by-hand",
        game_week=4,
    )
    assert book.records(nfl_game("KC", "DEN", _W1 + 4 * _WEEK), _W1 + 4 * _WEEK) is None  # neither is known
    held = book.records(nfl_game("KC", "LV", _W1 + 3 * _WEEK), _W1 + 3 * _WEEK - timedelta(hours=2))
    assert held is not None and (held.away, held.home) == (None, R(wins=0, losses=2, ties=1))


def test_with_its_only_week_before_unsettled_a_game_has_no_records() -> None:
    games = _made(
        _scheduled("w1a", 1, "DEN", "LV", _W1, (24, 17)),
        _scheduled("w1b", 1, "KC", "LAC", _W1),  # not played yet
        _scheduled("w2a", 2, "DEN", "KC", _W1 + _WEEK),
    )
    assert ScheduleBook(games).records(nfl_game("DEN", "KC", _W1 + _WEEK), _W1 + _WEEK) is None


def test_a_playoff_game_shows_each_club_s_whole_regular_season_and_a_preseason_game_none() -> None:
    games = _made(
        _scheduled("w17", 17, "CAR", "TB", datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc), (21, 14)),
        _scheduled("w18", 18, "TB", "CAR", datetime(2027, 1, 3, 18, 0, tzinfo=timezone.utc), (17, 17)),
        dataclasses.replace(
            _scheduled("wc", 19, "TB", "CAR", datetime(2027, 1, 9, 21, 30, tzinfo=timezone.utc)),
            game_type=NflGameType.WILD_CARD,
        ),
    )
    wild_card = nfl_game("TB", "CAR", datetime(2027, 1, 9, 21, 30, tzinfo=timezone.utc), stage=SeasonStage.POSTSEASON)
    records = ScheduleBook(games).records(wild_card, datetime(2027, 1, 9, 20, 0, tzinfo=timezone.utc))
    assert records == RegularSeasonRecords(
        away=R(wins=0, losses=1, ties=1),
        home=R(wins=1, losses=0, ties=1),
        season=2026,
        through_week=18,
        snapshot="made-by-hand",
    )
    exhibition = nfl_game("TB", "CAR", datetime(2027, 1, 9, 21, 30, tzinfo=timezone.utc), stage=SeasonStage.PRESEASON)
    assert ScheduleBook(games).records(exhibition, datetime(2027, 1, 9, 20, 0, tzinfo=timezone.utc)) is None


def test_records_are_never_negative_and_name_a_week_and_a_snapshot() -> None:
    assert str(R(wins=10, losses=6, ties=1)) == "10-6-1" and str(R(wins=9, losses=8)) == "9-8"
    assert str(R(wins=0, losses=0)) == "0-0"  # factual when counted; the card never makes one up
    with pytest.raises(ValueError, match="negative"):
        R(wins=1, losses=-1)
    with pytest.raises(ValueError, match="week"):
        RegularSeasonRecords(away=None, home=None, season=2026, through_week=0, snapshot="r")
    with pytest.raises(ValueError, match="snapshot"):
        RegularSeasonRecords(away=None, home=None, season=2026, through_week=1, snapshot="")
    with pytest.raises(ValueError, match="before the game's own"):
        RegularSeasonRecords(away=None, home=None, season=2026, through_week=12, snapshot="r", game_week=12)


# --- after the game: the final's records -----------------------------------------------------------------------------

_WEEK_13 = RegularSeasonRecords(
    away=R(wins=6, losses=5), home=R(wins=8, losses=3), season=2026, through_week=12, snapshot="r", game_week=13
)


@pytest.mark.parametrize(
    ("score", "after"),
    [
        ((27, 24), (R(wins=7, losses=5), R(wins=8, losses=4))),
        ((17, 31), (R(wins=6, losses=6), R(wins=9, losses=3))),
        ((20, 20), (R(wins=6, losses=5, ties=1), R(wins=8, losses=3, ties=1))),
    ],
    ids=["away-wins", "home-wins", "tie"],
)
def test_a_regular_season_final_counts_its_result_into_each_club_s_record(
    score: tuple[int, int], after: tuple[FootballRecord, FootballRecord]
) -> None:
    records = _WEEK_13.after(*score)
    assert (records.away, records.home) == after


def test_a_club_whose_record_is_unknown_stays_unknown_after_the_game() -> None:
    records = dataclasses.replace(_WEEK_13, away=None).after(27, 24)
    assert (records.away, records.home) == (None, R(wins=8, losses=4))


def test_records_short_of_the_week_before_the_game_s_show_neither_club_after_it() -> None:
    # Week 12 unsettled held the count at week 11: a club's week-12 game may be missing, so the result can't go in.
    records = dataclasses.replace(_WEEK_13, through_week=11).after(27, 24)
    assert (records.away, records.home) == (None, None)


def test_a_postseason_final_leaves_the_regular_season_s_records_as_they_were() -> None:
    playoff = dataclasses.replace(_WEEK_13, through_week=18, game_week=None)
    records = playoff.after(27, 24)
    assert (records.away, records.home) == (R(wins=6, losses=5), R(wins=8, losses=3))


# --- on the board ----------------------------------------------------------------------------------------------------


class _Release:
    """nflverse's release as a test serves it: each read counted, failing while ``down``."""

    def __init__(self) -> None:
        self.reads: list[datetime] = []
        self.down = False

    def __call__(self, fetched: datetime) -> ScheduleSnapshot:
        self.reads.append(fetched)
        if self.down:
            raise ProviderError("nflverse's schedule couldn't be fetched: TimeoutError: timed out")
        return dataclasses.replace(_snapshot(), fetched=fetched)


def _board(tmp_path: Path, start: datetime = SUNDAY) -> tuple[FakeClock, PollPlan, _Release, ScheduleCache]:
    clock = FakeClock(start)
    plan = PollPlan({PollSource.SCHEDULE_RELEASE: SCHEDULE_RELEASE_POLICY})
    return clock, plan, _Release(), ScheduleCache(tmp_path / "nflverse-schedules.json", log=pytest.fail)


def test_the_board_reads_the_schedule_when_it_first_needs_a_record_then_at_most_once_a_day(tmp_path: Path) -> None:
    clock, plan, release, cache = _board(tmp_path)
    records = PlannedNflRecords(plan, clock, release, cache=cache)
    poller = Poller(plan, clock)
    game = nfl_game("CAR", "MIN", CAR_MIN)
    assert records.snapshot is None and records.records(game, clock.now()) is None  # nothing read yet
    assert poller.run_due() == 1 and release.reads == [SUNDAY]
    counted = records.records(game, clock.now())
    assert counted is not None and counted.through_week == 12
    assert records.snapshot is not None and cache.load() == records.snapshot  # kept for a restart
    assert len(plan) == 0  # read: nothing more is asked
    clock.advance(REFRESH_EVERY - timedelta(seconds=1))
    records.records(game, clock.now())
    assert poller.run_due() == 0
    clock.advance(timedelta(seconds=1))
    records.records(game, clock.now())
    assert poller.run_due() == 1 and len(release.reads) == 2


def test_a_failed_read_keeps_the_snapshot_in_hand_and_is_asked_again_on_the_release_s_cadence(tmp_path: Path) -> None:
    clock, plan, release, cache = _board(tmp_path)
    records = PlannedNflRecords(plan, clock, release, cache=cache)
    poller = Poller(plan, clock)
    game = nfl_game("CAR", "MIN", CAR_MIN)
    records.records(game, clock.now())
    poller.run_due()
    clock.advance(REFRESH_EVERY)
    release.down = True
    records.records(game, clock.now())
    poller.run_due()
    assert plan.failure(SCHEDULE_RELEASE_KEY) is not None
    assert records.records(game, clock.now()) is not None  # the day-old snapshot stands
    for _ in range(3):  # its quick retries
        clock.advance(timedelta(seconds=20))
        records.records(game, clock.now())
        poller.run_due()
    reads = len(release.reads)
    clock.advance(SCHEDULE_RELEASE_POLICY.every - timedelta(minutes=2))
    records.records(game, clock.now())
    assert poller.run_due() == 0 and len(release.reads) == reads
    release.down = False
    clock.advance(timedelta(minutes=2))
    records.records(game, clock.now())
    assert poller.run_due() == 1 and records.snapshot is not None and records.snapshot.fetched == clock.now()


def test_a_restart_starts_from_the_cache_and_reads_nothing_until_it_s_a_day_old(tmp_path: Path) -> None:
    clock, plan, release, cache = _board(tmp_path)
    cache.save(dataclasses.replace(_snapshot(), fetched=SUNDAY - timedelta(hours=3)))
    records = PlannedNflRecords(plan, clock, release, cache=cache)
    assert records.records(nfl_game("CAR", "MIN", CAR_MIN), clock.now()) is not None
    assert Poller(plan, clock).run_due() == 0 and release.reads == []
    uncached = PlannedNflRecords(plan, clock, release)  # without a cache, a board reads afresh
    assert uncached.snapshot is None
    uncached.records(nfl_game("CAR", "MIN", CAR_MIN), clock.now())
    assert Poller(plan, clock).run_due() == 1 and uncached.snapshot is not None


# --- venues ---------------------------------------------------------------------------------------------------------


def test_a_matched_game_s_venue_names_the_schedule_s_game_and_snapshot() -> None:
    book = _book()
    venue = book.venue(nfl_game("CAR", "TB", datetime(2026, 12, 1, 1, 15, tzinfo=timezone.utc)))
    assert venue == VenueFact(
        venue=Venue.HOME_SITE, source=NFLVERSE_SOURCE, revision=book.snapshot.revision, scheduled="2026_12_CAR_TB"
    )
    melbourne = book.venue(nfl_game("SF", "LAR", datetime(2026, 9, 11, 0, 35, tzinfo=timezone.utc)))
    assert melbourne is not None and melbourne.venue is Venue.NEUTRAL_SITE and melbourne.scheduled == "2026_01_SF_LA"


def test_a_game_with_no_single_match_or_no_location_has_no_venue() -> None:
    assert _book().venue(nfl_game("CAR", "TB", SUNDAY + timedelta(days=30))) is None  # past the kickoff's tolerance
    kickoff = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)
    unsaid = ScheduleGame(
        game_id="2026_13_SF_NYG",
        season=2026,
        game_type=NflGameType.REGULAR,
        week=13,
        kickoff=kickoff,
        away="SF",
        home="NYG",
    )
    book = ScheduleBook(ScheduleSnapshot(games=(unsaid,), revision="r", published=None, fetched=FETCHED))
    assert book.venue(nfl_game("SF", "NYG", kickoff)) is None


def test_a_venue_is_read_from_the_snapshot_in_hand_and_never_asks_for_a_read(tmp_path: Path) -> None:
    clock, plan, release, cache = _board(tmp_path)
    records = PlannedNflRecords(plan, clock, release, cache=cache)
    game = nfl_game("CAR", "MIN", CAR_MIN)
    assert records.venue(game) is None and len(plan) == 0  # no snapshot, and none asked for
    records.records(game, clock.now())
    Poller(plan, clock).run_due()
    venue = records.venue(game)
    assert venue is not None and venue.venue is Venue.HOME_SITE and venue.scheduled == "2026_13_CAR_MIN"
    clock.advance(REFRESH_EVERY * 2)
    assert records.venue(game) == venue and len(plan) == 0  # a day-old snapshot still answers, and asks nothing


def test_a_venue_names_its_game_and_snapshot() -> None:
    for scheduled, revision in (("", "r"), ("g", "")):
        with pytest.raises(ValueError, match="names the schedule's game"):
            VenueFact(venue=Venue.HOME_SITE, source=NFLVERSE_SOURCE, revision=revision, scheduled=scheduled)


def test_a_plan_without_the_release_s_policy_can_t_carry_the_records() -> None:
    with pytest.raises(ValueError, match="schedule release"):
        PlannedNflRecords(PollPlan({}), FakeClock(SUNDAY), _Release())
