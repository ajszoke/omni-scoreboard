"""Primetime (`BOARD_POLICY.md` §3.2): under `omni-board-policy/4`, an NFL game kicking off on any day but Sunday, or on
a Sunday at 6:00 PM Eastern or later, counts as a second favorite; `/3` stays as it was. The window by its Eastern day,
across daylight saving time and at its edge, choosing
`/4` and its versions line, the rank, ``F`` and the floor's split, mutes, the trace and a primetime game's own play;
then an hour of a primetime night through the board, under `/3` and `/4`."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from omni.app.__main__ import _parse_args, _versions
from omni.app.trace import DecisionTracer
from omni.app.versions import PolicyName, SourceRevision
from omni.cards.base import CardId, CardKind, CardPriority, DedupeKey, DisplayTiming, LayoutSupport, ScoreboardCard
from omni.cards.basketball import GAME_LAYOUT
from omni.cards.football import LiveFootballCardPayload
from omni.core.enum import DisplayPriority, League
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.time import DurationSeconds
from omni.domain.breaks import BreakKind
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState
from omni.domain.primetime import is_primetime
from omni.policy.allocation import targets, weigh
from omni.policy.leverage import Leverage, ModelStatus
from omni.policy.pool import PRIMETIME_POLICIES, PRIMETIME_RANK, PoolEntry, primetime_rank
from omni.policy.promotion import PromotionRefusal
from omni.policy.settings import BOARD_POLICIES, PolicySettings
from omni.preferences.favorites import Favorites
from omni.replay.policy_lines import policy_line
from omni.tower.decisions import BaseTurnNote, PromotionNote, WaitNote
from tests.basketball_fixtures import live as nba_live
from tests.basketball_fixtures import nba_game, side
from tests.board_policy import PROFILES, T0, Run, big_play, evidence, facts, major
from tests.football_fixtures import nfl_game

EASTERN = ZoneInfo("America/New_York")
V3 = PolicySettings(policy=PolicyName.BOARD_V3)
V4 = PolicySettings(policy=PolicyName.BOARD_V4)
CHA = Favorites({League.NFL: ["CAR"], League.NBA: ["CHA"]})  # the user's favorites


def _eastern(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=EASTERN)


def _nfl(kickoff: datetime, away: str = "PHI", home: str = "WAS", raw: str = "401") -> TeamGame:
    return dataclasses.replace(nfl_game(away, home, raw), scheduled_start=kickoff)


def _nba(away: str, home: str, tip: datetime) -> TeamGame:
    return dataclasses.replace(nba_game(away, home), scheduled_start=tip)


MNF = _nfl(_eastern(2026, 12, 7, 20, 15))  # a Monday night


# --- the window ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kickoff", "primetime"),
    [
        (_eastern(2026, 9, 10, 20, 20), True),  # Thursday night, the opener
        (_eastern(2026, 9, 20, 20, 20), True),  # Sunday night
        (_eastern(2026, 9, 14, 19, 15), True),  # a Monday doubleheader's first
        (_eastern(2026, 9, 14, 22, 15), True),  # and its second
        (_eastern(2026, 11, 1, 20, 20), True),  # Sunday night, the day the clocks fall back
        (_eastern(2026, 11, 26, 20, 20), True),  # Thanksgiving night
        (_eastern(2026, 12, 7, 20, 15), True),  # Monday night, in standard time
        (_eastern(2026, 12, 19, 20, 0), True),  # a late-season Saturday night
        (_eastern(2026, 12, 25, 20, 15), True),  # Christmas night
        (_eastern(2026, 12, 10, 20, 15), True),  # Thursday night
        (_eastern(2026, 12, 14, 20, 15), True),  # Monday night
        (_eastern(2026, 12, 14, 19, 15), True),  # and a Monday doubleheader's first, at 7:15
        (_eastern(2026, 12, 19, 13, 0), True),  # a late-season Saturday's early game: off Sunday, whatever the hour
        (_eastern(2026, 12, 19, 16, 30), True),  # and its late afternoon
        (_eastern(2026, 11, 26, 12, 30), True),  # Thanksgiving's first game, at half past noon
        (_eastern(2026, 12, 25, 16, 30), True),  # a Christmas afternoon game, on a Friday
        (_eastern(2026, 11, 27, 15, 0), True),  # Black Friday
        (_eastern(2026, 9, 20, 13, 0), False),  # Sunday's early window
        (_eastern(2026, 9, 20, 16, 25), False),  # and its late one
        (_eastern(2026, 10, 11, 9, 30), False),  # London, on a Sunday morning
    ],
)
def test_an_nfl_game_is_primetime_off_sunday_whatever_the_hour_and_on_sunday_from_6_pm_eastern(
    kickoff: datetime, primetime: bool
) -> None:
    assert is_primetime(_nfl(kickoff.astimezone(timezone.utc))) is primetime


@pytest.mark.parametrize(
    ("utc", "eastern", "primetime"),
    [
        (datetime(2026, 9, 20, 22, 30, tzinfo=timezone.utc), "Sun 18:30 EDT", True),
        (datetime(2026, 12, 6, 22, 30, tzinfo=timezone.utc), "Sun 17:30 EST", False),  # the same instant, in winter
        (datetime(2026, 9, 20, 22, 0, tzinfo=timezone.utc), "Sun 18:00 EDT", True),  # Sunday's edge is in it
        (datetime(2026, 9, 20, 21, 59, tzinfo=timezone.utc), "Sun 17:59 EDT", False),
        (datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc), "Sun 18:00 EST", True),
        (datetime(2026, 12, 6, 22, 59, tzinfo=timezone.utc), "Sun 17:59 EST", False),
        (datetime(2026, 11, 1, 22, 59, tzinfo=timezone.utc), "Sun 17:59 EST", False),  # the day the clocks fall back
        (datetime(2026, 11, 1, 23, 0, tzinfo=timezone.utc), "Sun 18:00 EST", True),
        (datetime(2026, 12, 7, 22, 30, tzinfo=timezone.utc), "Mon 17:30 EST", True),  # off Sunday, whatever the hour
        # The day is Eastern's too: just before midnight on a Saturday is Saturday's, though Sunday's in UTC; just after
        # it is Sunday's morning.
        (datetime(2026, 12, 6, 4, 55, tzinfo=timezone.utc), "Sat 23:55 EST", True),
        (datetime(2026, 12, 6, 5, 5, tzinfo=timezone.utc), "Sun 00:05 EST", False),
    ],
)
def test_the_window_is_read_in_eastern_time_its_day_too_across_daylight_saving_and_its_edge_is_in_it(
    utc: datetime, eastern: str, primetime: bool
) -> None:
    assert utc.astimezone(EASTERN).strftime("%a %H:%M %Z") == eastern
    assert is_primetime(_nfl(utc)) is primetime


def test_only_an_nfl_game_with_a_placed_start_can_be_primetime() -> None:
    assert not is_primetime(_nba("CHA", "NYK", _eastern(2026, 12, 7, 20, 0)))  # the NBA has no window
    assert not is_primetime(dataclasses.replace(MNF, start_tbd=True))  # a placeholder start
    assert not is_primetime(_nfl(datetime(2026, 12, 7, 20, 15)))  # no time zone: it can't be placed


# --- the policy ----------------------------------------------------------------------------------------------------


def test_policy_4_is_chosen_by_its_flag_and_named_in_the_versions_line_beside_3_which_stays() -> None:
    assert PolicyName.BOARD_V4.value == "omni-board-policy/4" and PolicyName.BOARD_V3 in BOARD_POLICIES
    launch = ["--profile", "quad_128x64", "--leagues", "nfl,nba", "--favorite", "nba:CHA"]
    three = _versions(_parse_args([*launch, "--board-policy", "3"]), SourceRevision("7518dd6"))
    four = _versions(_parse_args([*launch, "--board-policy", "4"]), SourceRevision("7518dd6"))
    assert four.policy is PolicyName.BOARD_V4 and three.policy is PolicyName.BOARD_V3
    assert four.line().startswith("versions: policy omni-board-policy/4 | config omni-config/1 ")
    assert four.config.canonical() == three.config.canonical().replace("policy/3;", "policy/4;")
    assert four.config.digest != three.config.digest


def test_only_policy_4_ranks_a_primetime_game_and_never_a_muted_one() -> None:
    assert PRIMETIME_POLICIES == {PolicyName.BOARD_V4} and PRIMETIME_RANK == 2
    assert primetime_rank(PolicyName.BOARD_V4, MNF) == 2
    assert primetime_rank(PolicyName.BOARD_V3, MNF) is None and primetime_rank(PolicyName.BOARD_V1, MNF) is None
    assert primetime_rank(PolicyName.BOARD_V4, _nfl(_eastern(2026, 12, 6, 13, 0))) is None  # a Sunday afternoon
    assert primetime_rank(PolicyName.BOARD_V4, MNF, muted=True) is None  # a mute always wins


# --- the rank, F and the floor -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("favorites", "primetime", "rank", "from_primetime"),
    [
        (Favorites(), PRIMETIME_RANK, 2, True),
        (Favorites({League.NFL: ["PHI"]}), PRIMETIME_RANK, 1, False),  # a first favorite plays in primetime
        (Favorites({League.NFL: ["CAR", "WAS"]}), PRIMETIME_RANK, 2, False),  # a tie: the team's rank counts
        (Favorites({League.NFL: ["CAR", "DAL", "PHI"]}), PRIMETIME_RANK, 2, True),  # primetime's is better
        (Favorites({League.NFL: ["CAR", "DAL", "PHI"]}), None, 3, False),  # under /3, or not in the window
        (Favorites(), None, None, False),
    ],
)
def test_a_game_s_rank_is_the_better_of_its_teams_and_its_primetime_slot_counted_once(
    favorites: Favorites, primetime: int | None, rank: int | None, from_primetime: bool
) -> None:
    entry = PoolEntry.of(
        MNF, leverage=Leverage(g=0.4, status=ModelStatus.PROXY), favorites=favorites, primetime=primetime
    )
    assert (entry.favorite_rank, entry.primetime) == (rank, from_primetime)


def test_a_rank_from_primetime_is_a_favorite_s_rank_and_f_is_its_boost_while_the_game_acts() -> None:
    with pytest.raises(ValueError, match="a rank from primetime is a favorite's rank"):
        PoolEntry(contest=MNF.id, leverage=Leverage(g=0.4, status=ModelStatus.PROXY), primetime=True)
    entry = PoolEntry(
        contest=MNF.id, leverage=Leverage(g=0.4, status=ModelStatus.PROXY), favorite_rank=2, primetime=True
    )
    acting = weigh(entry)
    resting = weigh(dataclasses.replace(entry, in_break=True))
    assert (acting.f, acting.primetime, acting.acting_favorite) == (2.5, True, True)
    assert (resting.f, resting.primetime, resting.acting_favorite) == (1.0, False, False)


def _entry(league: League, raw: str, rank: int | None = None, *, primetime: bool = False) -> PoolEntry:
    contest = LeagueScopedId(league, SourceRef("x"), raw)
    return PoolEntry(
        contest=contest, leverage=Leverage(g=0.4, status=ModelStatus.PROXY), favorite_rank=rank, primetime=primetime
    )


def _shares(pool: list[PoolEntry]) -> dict[str, float]:
    return {game.contest.raw: round(game.share, 4) for game in targets(pool).games}


def test_the_reference_numbers_a_primetime_game_and_a_favorite_share_the_floor_about_evenly() -> None:
    """`BOARD_POLICY.md` §9's primetime rows, every game at G = .4: MNF as `/4` ranks it, and as `/3` does."""
    nba = [_entry(League.NBA, f"nba{index}") for index in range(6)]
    v4 = _shares([_entry(League.NBA, "CHA", 1), _entry(League.NFL, "MNF", 2, primetime=True), *nba])
    v3 = _shares([_entry(League.NBA, "CHA", 1), _entry(League.NFL, "MNF"), *nba])
    assert (v4["CHA"], v4["MNF"], v4["nba0"]) == (0.3339, 0.3861, 0.0467)  # 72% between them; the rest gain
    assert (v3["CHA"], v3["MNF"], v3["nba0"]) == (0.7200, 0.0835, 0.0327)
    alone = _shares([_entry(League.NBA, "CHA", 1), _entry(League.NFL, "MNF", 2, primetime=True)])
    assert (alone["CHA"], alone["MNF"]) == (0.5153, 0.4847)
    mlb = [_entry(League.MLB, f"mlb{index}") for index in range(9)]
    september = _shares([_entry(League.MLB, "ATL", 1), _entry(League.NFL, "SNF", 2, primetime=True), *mlb])
    assert (september["ATL"], september["SNF"], september["mlb0"]) == (0.2992, 0.4208, 0.0311)


# --- on the board ----------------------------------------------------------------------------------------------------


def _card(game: TeamGame) -> ScoreboardCard[Any]:
    """A live card for ``game``, up from the harness's start."""
    key = f"{game.id}:live"
    payload: Any
    if game.league is League.NFL:
        payload = LiveFootballCardPayload(
            state=FootballGameState(period=2, clock_seconds=600, away_score=7, home_score=3)
        )
        layout = LayoutSupport(profiles=frozenset(PROFILES))
    else:
        payload = nba_live(side(70, 4, False, (25, 25, 20)), side(68, 4, False, (20, 28, 20)), 3, 3000, home_win=None)
        layout = GAME_LAYOUT
    return ScoreboardCard(
        id=CardId(key),
        kind=CardKind.LIVE_GAME,
        contest=game,
        timing=DisplayTiming(available_at=T0, min_display=DurationSeconds(8), max_display=DurationSeconds(30)),
        priority=CardPriority(band=DisplayPriority.NORMAL, score=0.0),
        layout_support=layout,
        dedupe_key=DedupeKey(key),
        payload=payload,
    )


# The harness's clock reads T0 as 7:00 PM EDT on a Sunday: Charlotte tipped then, the Eagles kick off at 8:15 PM.
HORNETS = _nba("CHA", "NYK", T0)
EAGLES = _nfl(T0 + timedelta(minutes=75))


def _lines(notes: list[Any]) -> list[str]:
    lines: list[str] = []
    DecisionTracer(lines.append, timezone=timezone.utc).decided(notes)
    return lines


def test_a_primetime_game_s_turn_says_its_f_is_primetime_s_in_the_trace_and_why() -> None:
    run = Run(settings=V4, favorites=CHA)
    run.stage(_card(HORNETS), _card(EAGLES))
    run.describe(facts(HORNETS, 0.4), facts(EAGLES, 0.4))
    run.publish()
    run.run(0, 24)
    turns = {note.contest: note for note in run.of(BaseTurnNote)}
    eagles, hornets = turns[EAGLES.id], turns[HORNETS.id]
    assert (eagles.weight.f, eagles.weight.primetime, eagles.why) == (2.5, True, "Eagles at Commanders: primetime")
    assert (hornets.weight.f, hornets.weight.primetime, hornets.why) == (4.0, False, "Hornets: favorite")
    assert "| G 0.400 proxy F 2.50 primetime T 1.000 Q 0.500 |" in policy_line(eagles)
    assert "| G 0.400 proxy F 4.00 T 1.000 Q 0.500 |" in policy_line(hornets)
    [written] = [line for line in _lines([eagles]) if line.startswith("base ")]
    assert "| G 0.400 proxy F 2.50 primetime T 1.000 Q 0.500 |" in written
    assert written.endswith("| why: Eagles at Commanders: primetime")


def test_a_primetime_game_s_own_play_waiting_on_a_bar_airs_first_in_its_own_turn_as_a_favorite_s_does() -> None:
    """Under `/4` the Eagles' play, below the action bar while the Hornets act, leads the Eagles' next turn; under `/3`
    it waits on the bar and its window runs out unseen."""
    play = big_play(EAGLES, "td", window=120)
    shown: dict[bool, list[tuple[float, float | None]]] = {}
    for on in (False, True):
        run = Run(settings=V4 if on else V3, favorites=CHA)
        run.stage(_card(HORNETS), _card(EAGLES), play)
        run.describe(facts(HORNETS, 0.5), facts(EAGLES, 0.5))
        run.offers.append(major(play, 0.9, model=False))  # a proxy value: it can never cut into action
        run.publish()
        run.run(0, 150)
        shown[on] = run.shown(play.dedupe_key.raw)
        assert run.of(PromotionNote) == []
        if on:
            first = min(note.at.monotonic.seconds for note in run.of(BaseTurnNote) if note.contest == EAGLES.id)
            assert shown[on] == [(first, first + 6)]  # the head of the Eagles' first turn, for its minimum
        else:
            reasons = {note.reason for note in run.of(WaitNote)}
            assert {PromotionRefusal.BELOW_BAR, PromotionRefusal.RETIRED} <= reasons  # it waited, then ran out
    assert shown[False] == []


def test_a_primetime_game_in_a_confirmed_break_rests_as_a_favorite_does() -> None:
    timeout = evidence(EAGLES, BreakKind.NFL_TEAM_TIMEOUT, received=-45, onset=0)
    run = Run(settings=V4, favorites=CHA)
    run.stage(_card(HORNETS), _card(EAGLES))
    run.describe(facts(HORNETS, 0.4), facts(EAGLES, 0.4, breaks=(timeout,)))
    run.publish()
    run.step(0)
    [turn] = run.of(BaseTurnNote)
    assert turn.contest == HORNETS.id and turn.targets is not None
    assert [(aside.contest, aside.reason.value) for aside in turn.targets.set_aside] == [
        (EAGLES.id, "favorite in break")
    ]


# --- an hour of a primetime night ------------------------------------------------------------------------------------

START, END = 5400.0, 9000.0  # 8:30 to 9:30 PM: the Hornets' second half against the Eagles' first
OTHERS = (  # the rest of the NBA's night, with each game's leverage in the uneven hour
    (_nba("BOS", "MIA", T0), 0.10),
    (_nba("DET", "ORL", T0), 0.25),
    (_nba("CHI", "MIL", T0 + timedelta(minutes=30)), 0.40),
    (_nba("DAL", "HOU", T0 + timedelta(minutes=30)), 0.55),
    (_nba("PHX", "DEN", T0 + timedelta(hours=1)), 0.70),
    (_nba("LAL", "GSW", T0 + timedelta(hours=1)), 0.20),
)
NIGHT = (HORNETS, EAGLES, *(game for game, _ in OTHERS))


def _even(game: TeamGame, t: float) -> float:
    return 0.4


def _uneven(game: TeamGame, t: float) -> float:
    """The Hornets close and late, rising from .45 to .85; the Eagles early, from .30 to .45; the others steady."""
    done = (t - START) / (END - START)
    if game is HORNETS:
        return 0.45 + 0.40 * done
    if game is EAGLES:
        return 0.30 + 0.15 * done
    return dict(OTHERS)[game]


def _night(settings: PolicySettings, leverage: Any) -> dict[str, float]:
    """Each game's share of the hour's confirmed airtime (every card on is a live game's), its leverage published each
    minute."""
    run = Run(settings=settings, favorites=CHA)
    run.stage(*(_card(game) for game in NIGHT))

    def describe(t: float) -> Any:
        return lambda: run.describe(*(facts(game, leverage(game, t)) for game in NIGHT))

    describe(START)()
    run.publish()
    for minute in range(int(START) + 60, int(END), 60):
        run.publish_at(minute, describe(minute))
    run.run(START, END)
    airtime = run.airtime(END)
    total = sum(airtime.values())
    return {game.away.abbreviation: round(airtime.get(f"{game.id}:live", 0.0) / total, 3) for game in NIGHT}


@pytest.mark.parametrize(
    ("leverage", "v3", "v4"),
    [
        (  # every game at G = .4
            _even,
            {
                "CHA": 0.720,
                "PHI": 0.083,
                "BOS": 0.033,
                "DET": 0.033,
                "CHI": 0.033,
                "DAL": 0.033,
                "PHX": 0.030,
                "LAL": 0.033,
            },
            {
                "CHA": 0.333,
                "PHI": 0.387,
                "BOS": 0.047,
                "DET": 0.047,
                "CHI": 0.047,
                "DAL": 0.047,
                "PHX": 0.047,
                "LAL": 0.047,
            },
        ),
        (  # the Hornets close and late, the Eagles early
            _uneven,
            {
                "CHA": 0.793,
                "PHI": 0.063,
                "BOS": 0.017,
                "DET": 0.020,
                "CHI": 0.023,
                "DAL": 0.030,
                "PHX": 0.033,
                "LAL": 0.020,
            },
            {
                "CHA": 0.407,
                "PHI": 0.387,
                "BOS": 0.027,
                "DET": 0.030,
                "CHI": 0.037,
                "DAL": 0.040,
                "PHX": 0.043,
                "LAL": 0.030,
            },
        ),
    ],
)
def test_an_hour_of_a_primetime_night_under_policy_3_and_policy_4(
    leverage: Any, v3: dict[str, float], v4: dict[str, float]
) -> None:
    """Under `/3` the Hornets hold the floor alone and the Eagles get what's left; under `/4` the two share it about
    evenly, and the rest of the night keeps at least what it had."""
    without, with_ = _night(V3, leverage), _night(V4, leverage)
    assert (without, with_) == (v3, v4)
    assert abs(with_["CHA"] - with_["PHI"]) <= 0.10
    assert all(with_[team] >= without[team] for team in without if team not in ("CHA", "PHI"))
