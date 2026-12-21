"""NFL's pregame window on the board, in every mode: the card carries it (it may first show 90 minutes before kickoff and
expires at kickoff), so the queue and the board keep to it whichever policy decides and whether or not a game is live.

Each case runs the real NFL pipeline into the queue and the real board (`tests.board_policy.Run`): under policy 3 with
nothing live (neutral rotation, which skips the live-only pregame cadence), under policy 3 beside a live NBA game (the
shared ramp, at most one pregame per four base turns), and under policy 1 (the queue's own bands). A reschedule, a
delayed start and a first frame that lands too late to finish its turn are each checked, and the records' arrival
is shown to change no decision. On a host whose monotonic clock runs fast of its wall clock, the window still keeps to
the wall clock the kickoff is read on, so a primetime pregame beside a night of live NBA games stays on its ramp until
kickoff.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest

from omni.app.nfl_pipeline import LiveFootballPipeline
from omni.cards.base import CardKind, DisplayTiming, ScoreboardCard
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import GameStatus, League
from omni.core.ids import LeagueScopedId
from omni.core.time import DurationSeconds
from omni.domain.contest import TeamGame
from omni.domain.football_records import FootballRecord, RegularSeasonRecords
from omni.policy.ladder import CardTimingPolicy, pregame_every
from omni.policy.names import PolicyName
from omni.policy.settings import PolicySettings
from omni.preferences.favorites import Favorites
from omni.providers.nfl_teams import NflTeamRegistry
from omni.providers.nflmeta import NFLMETA_SOURCE
from omni.queue.delay_policy import DelayPolicy
from omni.tower.board import BoardSession, CommitOutcome
from omni.tower.decisions import CardNote, CardRole
from omni.tower.lane import ChangeKind, EndReason
from tests.basketball_fixtures import game_card, live, nba_game, side
from tests.board_policy import T0, Run, at, facts
from tests.test_app_nfl_pipeline import FakeNflFeeds

KICK = 6000.0  # kickoff, in seconds after T0
OPENS = KICK - 5400.0  # 90 minutes before it
TURN = 8.0
_TEAMS = NflTeamRegistry.default(source=NFLMETA_SOURCE)
_PAIRS = (("CAR", "MIN"), ("PIT", "CIN"), ("DAL", "NE"), ("KC", "LV"))
NOBODY = Favorites()


def nfl_slate(count: int, *, kick: float = KICK, status: GameStatus = GameStatus.PREGAME) -> list[TeamGame]:
    return [
        TeamGame(
            id=LeagueScopedId(League.NFL, NFLMETA_SOURCE, f"50{n}"),
            league=League.NFL,
            status=status,
            scheduled_start=T0 + timedelta(seconds=kick),
            away=_TEAMS.resolve(away),
            home=_TEAMS.resolve(home),
        )
        for n, (away, home) in enumerate(_PAIRS[:count])
    ]


class _Records:
    """A records source that knows every game's records."""

    def records(self, game: TeamGame, as_of: Any) -> RegularSeasonRecords:
        return RegularSeasonRecords(
            away=FootballRecord(wins=6, losses=5),
            home=FootballRecord(wins=8, losses=3, ties=1),
            season=2026,
            through_week=12,
            snapshot="s1",
        )


def _pipeline(run: Run, *, records: bool = False) -> LiveFootballPipeline:
    return LiveFootballPipeline(
        feeds=FakeNflFeeds(),
        delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(45)),
        queue=run.queue,
        records=_Records() if records else None,
    )


def _refreshing(run: Run, pipeline: LiveFootballPipeline, slate: Iterable[TeamGame], times: Iterable[float]) -> None:
    """The pipeline's passes over ``slate`` at ``times``, each published as a refresh does."""
    games = tuple(slate)

    def refresh(when: float) -> Callable[[], object]:
        return lambda: pipeline.refresh(games, at=at(when))

    for when in times:
        run.publish_at(when, refresh(when))


def _pregame_ups(run: Run) -> list[tuple[float, str, float | None]]:
    return [(up.at, up.key, up.down) for up in run.ups if up.key.startswith("nfl:") and up.key.endswith(":pregame")]


def _assert_inside_windows(run: Run, kick: float = KICK) -> None:
    """Every NFL pregame turn started in its window, had its whole turn before kickoff, and was down by then."""
    ups = _pregame_ups(run)
    assert ups
    for start, key, down in ups:
        assert kick - 5400 <= start <= kick - TURN, (start, key)
        assert down is not None and down <= kick, (start, key, down)


def _nba_live() -> tuple[ScoreboardCard[Any], TeamGame]:
    payload = live(side(52, 3, True, (26, 26)), side(48, 2, False, (24, 24)), 3, 4000, home_win=None)
    card = game_card(payload, away="POR", home="MIN")
    timing = DisplayTiming(available_at=T0, min_display=DurationSeconds(8), max_display=DurationSeconds(30))
    game = nba_game("POR", "MIN")
    return dataclasses.replace(card, timing=timing), game


# --- with nothing live ---------------------------------------------------------------------------------------------


def test_with_nothing_live_the_pregames_rotate_at_neutral_weight_only_inside_their_window() -> None:
    """Two games kick off together and start late: the slate still calls them pregame ten minutes past kickoff. The
    board shows the clock until the window opens, rotates the two cards through it, and shows none from the last
    moment a whole turn fits."""
    run = Run(favorites=NOBODY)
    pipeline = _pipeline(run)
    slate = nfl_slate(2)
    _refreshing(run, pipeline, slate, [float(t) for t in range(0, int(KICK) + 601, 300)])
    run.run(0, KICK + 600)
    _assert_inside_windows(run)
    roles = {note.role for note in run.of(CardNote) if note.card.raw.endswith(":pregame")}
    assert roles == {CardRole.NEUTRAL}
    starts = [start for start, _, _ in _pregame_ups(run)]
    assert starts[0] == OPENS  # the window's first moment
    assert KICK - 2 * TURN < starts[-1] <= KICK - TURN  # a turn fits right up to its latest start
    assert run.keys(since=KICK) == [] and len(run.queue) == 0


def test_a_turn_whose_first_frame_lands_after_its_latest_start_counts_for_nothing() -> None:
    """Cued 9 s before kickoff, the card's frame reaches the panel 2 s later: too late for a whole turn before
    kickoff, so it's an accidental display, booked as nothing, and comes down at once."""
    run = Run(favorites=NOBODY)
    pipeline = _pipeline(run)
    pipeline.refresh(nfl_slate(1), at=at(KICK - 30))
    run.publish()
    cue = run.board.cue(at(KICK - 9))
    assert run.board.committed(cue, at(KICK - 7)) is CommitOutcome.VOID
    [change] = [change for change in run.board.changes() if change.kind is ChangeKind.DOWN]
    assert change.reason is EndReason.LANDED_LATE and change.aired == timedelta(0)


# --- beside a live game --------------------------------------------------------------------------------------------


def test_a_stacked_kickoff_slate_beside_a_live_nba_game_keeps_the_ramp_the_cap_and_every_window() -> None:
    """Four NFL games kick off at once while an NBA game plays. Each pregame is due on the shared ramp, at most one
    plays per four base turns, and none outlives its window."""
    run = Run(favorites=NOBODY)
    pipeline = _pipeline(run)
    card, game = _nba_live()
    run.stage(card)
    run.describe(facts(game, 0.4))
    _refreshing(run, pipeline, nfl_slate(4), [float(t) for t in range(0, int(KICK) + 301, 300)])
    run.run(0, KICK + 300)
    _assert_inside_windows(run)
    pregames = [note for note in run.of(CardNote) if note.card.raw.endswith(":pregame")]
    assert {note.role for note in pregames} == {CardRole.PREGAME}
    assert {note.card.raw for note in pregames} == {f"nfl:nflmeta:50{n}:pregame" for n in range(4)}  # each aired
    # The lone live game's base turns renew every slot without a note of their own, so they're counted by time: at
    # least four whole base turns between one pregame and the next.
    starts = [note.at.monotonic.seconds for note in pregames]
    rested = CardTimingPolicy().pregame_base_turns * run.settings.slot.total_seconds()
    assert all(later - earlier >= rested + TURN for earlier, later in zip(starts, starts[1:]))
    for key in {note.card.raw for note in pregames}:
        shown = [note.at.monotonic.seconds for note in pregames if note.card.raw == key]
        for earlier, later in zip(shown, shown[1:]):
            every = pregame_every(timedelta(seconds=KICK - later))
            assert every is not None and later - earlier >= every.total_seconds()


def test_the_records_arriving_change_no_decision_the_policy_makes() -> None:
    """The same slate with and without records: the same turns, roles, reasons and timings. The records ride on the
    card alone, never on the policy's view."""

    def decided(records: bool) -> tuple[list[Any], list[Any]]:
        run = Run(favorites=Favorites({League.NFL: ["CAR"]}))
        pipeline = _pipeline(run, records=records)
        card, game = _nba_live()
        run.stage(card)
        run.describe(facts(game, 0.4))
        _refreshing(run, pipeline, nfl_slate(4), [float(t) for t in range(0, int(KICK) + 301, 300)])
        run.run(0, KICK + 300)
        return run.notes, [(up.at, up.key, up.reason, up.down) for up in run.ups]

    with_records, without = decided(True), decided(False)
    assert with_records == without
    assert any(isinstance(note, CardNote) and note.role is CardRole.PREGAME for note in with_records[0])


# --- the window moving, and policy 1 -------------------------------------------------------------------------------


def test_a_reschedule_moves_the_window_the_board_keeps() -> None:
    """Flexed three hours later once its window had opened, the card leaves the board until its new window opens."""
    run = Run(favorites=NOBODY)
    pipeline = _pipeline(run)
    moved = KICK + 10800
    slate, flexed = nfl_slate(1), nfl_slate(1, kick=moved)
    _refreshing(run, pipeline, slate, [0.0, OPENS + 600])
    _refreshing(run, pipeline, flexed, [OPENS + 1200 + 300 * n for n in range(0, 60)])
    run.run(0, moved + 60)
    ups = _pregame_ups(run)
    assert any(start < OPENS + 1200 for start, _, _ in ups)  # it aired in the first window
    assert not [start for start, _, _ in ups if OPENS + 1200 < start < moved - 5400]  # then not until the new one
    assert all(moved - 5400 <= start <= moved - TURN for start, _, _ in ups if start > OPENS + 1200)
    assert any(start >= moved - 5400 for start, _, _ in ups)


@pytest.mark.parametrize("pregames", [1, 3])
def test_under_policy_1_the_queue_keeps_the_same_window(pregames: int) -> None:
    run = Run(favorites=NOBODY)
    run.board = BoardSession(run.queue, run.profile)  # no settings: the queue's own bands decide
    pipeline = _pipeline(run)
    _refreshing(run, pipeline, nfl_slate(pregames), [float(t) for t in range(0, int(KICK) + 601, 300)])
    run.run(0, KICK + 600)
    _assert_inside_windows(run)
    assert run.of(CardNote) == []  # no director: the queue decided
    assert run.keys(since=KICK) == []


def test_under_policy_1_a_first_frame_that_lands_too_late_counts_for_nothing_too() -> None:
    run = Run(favorites=NOBODY)
    run.board = BoardSession(run.queue, run.profile)
    _pipeline(run).refresh(nfl_slate(1), at=at(KICK - 30))
    run.publish()
    cue = run.board.cue(at(KICK - 9))
    assert cue.reason is not None and cue.segment.frames[0].kind is CardKind.PREGAME
    assert run.board.committed(cue, at(KICK - 7)) is CommitOutcome.VOID
    [change] = [change for change in run.board.changes() if change.kind is ChangeKind.DOWN]
    assert change.reason is EndReason.LANDED_LATE


# --- on a host whose clocks drift apart ----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Host:
    """A host's clock, read at a second of its monotonic clock, which runs ``rate`` times as fast as true time. Its wall
    clock runs with the monotonic clock, and a time-sync daemon sets it back to true time every ``synced`` true
    seconds. At a rate of 1 the two clocks agree. True time and both clocks start together, at T0."""

    rate: float
    synced: float = 32.0

    def read(self, monotonic: float) -> ClockReading:
        true = monotonic / self.rate
        set_at = true // self.synced * self.synced  # in true seconds: the daemon's last correction
        wall = set_at + (monotonic - set_at * self.rate)
        return ClockReading(T0 + timedelta(seconds=wall), MonotonicTime(monotonic))

    def at(self, true: float) -> float:
        """The monotonic second at ``true`` seconds past T0."""
        return true * self.rate


AGREEING = _Host(rate=1.0)
FAST = _Host(rate=1.0508)  # a kernel tick of 10508 microseconds where 10000 is nominal: 5.08% fast
PRIME = 9000.0  # 9:30 PM Eastern on a Sunday, 2.5 hours past T0: a primetime kickoff
_NBA_NIGHT = (("BOS", "MIA"), ("DET", "ORL"), ("CHI", "MIL"), ("DAL", "HOU"), ("PHX", "DEN"), ("LAL", "GSW"))


def _nba_night() -> list[tuple[ScoreboardCard[Any], TeamGame]]:
    """Six NBA games in play, none a favorite's."""
    payload = live(side(52, 3, True, (26, 26)), side(48, 2, False, (24, 24)), 3, 4000, home_win=None)
    timing = DisplayTiming(available_at=T0, min_display=DurationSeconds(8), max_display=DurationSeconds(30))
    night: list[tuple[ScoreboardCard[Any], TeamGame]] = []
    for away, home in _NBA_NIGHT:
        game = nba_game(away, home)
        night.append((dataclasses.replace(game_card(payload, game=game), timing=timing), game))
    return night


def _primetime_night(host: _Host) -> Run:
    """A primetime game's pregame, staged by the run's first pass as the slate lists the game 2.5 hours before
    kickoff, then the board under policy 4 from 12 minutes before kickoff to kickoff beside six NBA games in play and no
    favorite: the pipeline passing every 5 s and the queue pruning after each pass, as the app's refresh does."""
    run = Run(settings=PolicySettings(policy=PolicyName.BOARD_V4), favorites=NOBODY, read=host.read)
    pipeline = _pipeline(run)
    slate = nfl_slate(1, kick=PRIME)
    pipeline.refresh(slate, at=host.read(0.0))
    start, kickoff = host.at(PRIME - 720), host.at(PRIME)
    for card, game in _nba_night():
        run.stage(card, when=start)
        run.describe(facts(game, 0.4))

    def passed(when: float) -> Callable[[], object]:
        return lambda: (pipeline.refresh(slate, at=host.read(when)), run.queue.prune(host.read(when)))

    when = start
    while when < kickoff:
        run.publish_at(when, passed(when))
        when += 5.0
    run.run(start, kickoff)
    return run


@pytest.mark.parametrize("host", [AGREEING, FAST], ids=["clocks agree", "monotonic clock fast"])
def test_a_primetime_pregame_beside_a_night_of_nba_stays_on_its_ramp_until_kickoff(host: _Host) -> None:
    """At most one pregame per four base turns, each due by the ramp's interval as the wall clock counts down to
    kickoff: on either host the card keeps its turns into the ramp's last two minutes, each down by kickoff. A window
    kept from the first pass's pin would close about seven minutes early on the fast host, the queue letting the aired
    card go without a word."""
    run = _primetime_night(host)
    kick = T0 + timedelta(seconds=PRIME)
    ups = [up for up in run.ups if up.key.endswith(":pregame")]
    starts = [host.read(up.at) for up in ups]
    assert {note.role for note in run.of(CardNote) if note.card.raw.endswith(":pregame")} == {CardRole.PREGAME}
    assert kick - starts[-1].utc < timedelta(minutes=2)  # still on the ramp in its last two minutes
    assert all(up.down is not None and host.read(up.down).utc <= kick for up in ups)  # each turn down by kickoff
    # Never further apart than the ramp's interval or the four base turns and a pregame allow, and one more base turn
    # for the decision that starts it to come.
    rested = CardTimingPolicy().pregame_base_turns * run.settings.slot.total_seconds() + TURN
    slot = run.settings.slot.total_seconds()
    for earlier, later in zip(starts, starts[1:]):
        every = pregame_every(kick - earlier.utc)
        assert every is not None
        assert later.monotonic.since(earlier.monotonic).total_seconds() <= max(every.total_seconds(), rested) + slot


def test_each_pass_pins_the_window_anew_so_it_keeps_to_the_wall_clock_the_kickoff_is_read_on() -> None:
    """Staged when the slate first lists its game, the card keeps its kickoff; each later pass pins its window anew as
    that pass reads the clock, the card itself unchanged and not staged again."""
    run = Run(favorites=NOBODY)
    pipeline = _pipeline(run)
    slate = nfl_slate(1)
    key = f"{slate[0].id}:pregame"
    pipeline.refresh(slate, at=at(0))
    card = run.queue.card(key)
    assert card is not None and run.queue.publish().windows[key].expires == MonotonicTime(KICK)
    ahead = ClockReading(at(3000).utc - timedelta(seconds=150), MonotonicTime(3000.0))  # monotonic 150 s ahead
    assert pipeline.refresh(slate, at=ahead).pregames == ()
    window = run.queue.publish().windows[key]
    assert (window.available, window.expires) == (MonotonicTime(OPENS + 150), MonotonicTime(KICK + 150))
    assert run.queue.card(key) is card
