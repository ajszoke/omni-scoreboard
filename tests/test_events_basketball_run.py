"""The observed scoring run, sample by sample: on with 6 points from two observed deltas while the other side's score
stands, within 120 s of game clock from its baseline, off 24 released seconds after its newest delta, hidden while the
game is late and close, and ended, with its reason, by everything that breaks the samples' story."""

from __future__ import annotations

from datetime import timedelta

import pytest

from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway
from omni.domain.basketball import BasketballGameState, BasketballPhase, BasketballSide, GameClock, ScoringRun
from omni.events.basketball_run import RunPolicy, RunReset, RunSample, ScoringRunTracker

A, H = HomeAway.AWAY, HomeAway.HOME
S = timedelta(seconds=1)
LAG = 30.0  # each sample clears the delay this long after it arrives
LIVE = BasketballPhase.LIVE


def _state(
    away: int, home: int, clock: int | None, *, period: int = 2, phase: BasketballPhase = LIVE
) -> BasketballGameState:
    """A state whose points by period add up: every point in the period under way."""

    def side(score: int) -> BasketballSide:
        return BasketballSide(score=score, periods=(0,) * (period - 1) + (score,))

    return BasketballGameState(
        phase=phase,
        period=period,
        away=side(away),
        home=side(home),
        clock=GameClock(clock) if clock is not None else None,
    )


class _Game:
    """One game's tracker, fed a sample every ``every`` seconds of wall time unless told otherwise."""

    def __init__(self, policy: RunPolicy = RunPolicy(), fresh_for: timedelta | None = 10 * S) -> None:
        self.tracker = ScoringRunTracker(policy)
        self.fresh_for = fresh_for
        self.arrived = 100.0

    def sample(self, state: BasketballGameState, *, after: float = 5.0) -> RunReset | None:
        self.arrived += after
        arrived = MonotonicTime(self.arrived)
        released = MonotonicTime(self.arrived + LAG)
        return self.tracker.observe(
            RunSample(state=state, arrived=arrived, released=released, fresh_for=self.fresh_for)
        )

    def score(self, away: int, home: int, clock: int, *, after: float = 5.0) -> RunReset | None:
        return self.sample(_state(away, home, clock), after=after)

    @property
    def now(self) -> MonotonicTime:
        """The newest sample's release: the moment the board shows it."""
        return MonotonicTime(self.arrived + LAG)

    def run(self, later: float = 0.0) -> ScoringRun | None:
        return self.tracker.run(MonotonicTime(self.now.seconds + later))


def _six_nothing(game: _Game, *, from_clock: int = 4000) -> None:
    """A baseline at 20-20, then the home side's 3 and 3 at a running clock: a 6-0 run, on."""
    game.score(20, 20, from_clock)
    game.score(20, 23, from_clock - 150)
    game.score(20, 26, from_clock - 300)


# --- on, and how big ---------------------------------------------------------------------------------------------


def test_six_points_from_two_observed_deltas_is_a_run_with_its_span_and_nothing_allowed() -> None:
    game = _Game()
    game.score(20, 20, 4000)
    game.score(20, 20, 3900)  # nothing scored: the baseline moves up
    assert game.score(20, 23, 3800) is None and game.run() is None  # one delta, 3 points
    game.score(20, 26, 3500)
    assert game.run() == ScoringRun(team=H, scored=6, allowed=0, span_seconds=40)
    game.score(20, 26, 3400)  # quiet: still on
    game.score(20, 28, 3300)
    assert game.run() == ScoringRun(team=H, scored=8, allowed=0, span_seconds=60)


@pytest.mark.parametrize(
    "scores, on",
    [
        (((20, 22), (20, 25)), False),  # 5 points from two deltas
        (((20, 26),), False),  # 6 points from one delta: two threes between samples
        (((20, 23), (20, 26)), True),
        (((23, 20), (26, 20)), True),  # the away side's
    ],
)
def test_a_run_takes_six_points_from_at_least_two_observed_deltas(
    scores: tuple[tuple[int, int], ...], on: bool
) -> None:
    game = _Game()
    game.score(20, 20, 4000)
    for i, (away, home) in enumerate(scores, start=1):
        game.score(away, home, 4000 - 100 * i)
    assert (game.run() is not None) is on


def test_a_policy_can_ask_for_more() -> None:
    game = _Game(RunPolicy(min_points=8, min_deltas=3))
    _six_nothing(game)
    assert game.run() is None
    game.score(20, 28, 3500)
    assert game.run() == ScoringRun(team=H, scored=8, allowed=0, span_seconds=50)


# --- the window ------------------------------------------------------------------------------------------------


def test_a_delta_at_120_s_of_game_clock_from_the_baseline_counts() -> None:
    game = _Game()
    game.score(20, 20, 4000)
    game.score(20, 23, 3500)
    assert game.score(20, 26, 2800) is None
    assert game.run() == ScoringRun(team=H, scored=6, allowed=0, span_seconds=120)


def test_a_delta_past_120_s_ends_the_run_and_starts_the_scorers_own_from_the_sample_before() -> None:
    game = _Game()
    game.score(20, 20, 4000)
    game.score(20, 23, 3500)
    game.score(20, 26, 3000)
    game.score(20, 26, 2850)  # quiet, 115 s from the baseline
    assert game.run() is not None
    assert game.score(20, 28, 2790) is RunReset.WINDOW  # 121 s from the baseline
    assert game.run() is None  # a fresh run of 2 from one delta, from 2:22.5's sample
    game.score(20, 32, 2700)
    assert game.run() == ScoringRun(team=H, scored=6, allowed=0, span_seconds=15)


def test_a_delta_seen_across_more_than_the_window_starts_nothing() -> None:
    game = _Game()
    game.score(20, 20, 4000)
    game.score(20, 23, 2700)  # 130 s of game clock between two samples: no run from it
    game.score(20, 26, 2650)
    assert game.run() is None
    game.score(20, 29, 2600)  # from the sample before the 26: 6 from two deltas
    assert game.run() == ScoringRun(team=H, scored=6, allowed=0, span_seconds=10)
    other = _Game()
    _six_nothing(other)
    assert other.score(20, 29, 2000) is RunReset.WINDOW and other.run() is None


def test_a_policy_can_widen_the_window() -> None:
    game = _Game(RunPolicy(window=timedelta(seconds=180)))
    game.score(20, 20, 4000)
    game.score(20, 23, 3500)
    game.score(20, 26, 2300)
    assert game.run() == ScoringRun(team=H, scored=6, allowed=0, span_seconds=170)


# --- the hold --------------------------------------------------------------------------------------------------


def test_a_run_shows_until_its_newest_delta_is_24_released_seconds_old() -> None:
    game = _Game()
    _six_nothing(game)
    newest = game.now
    assert game.run(23.9) is not None and game.run(24.0) is None
    assert game.tracker.next_change(newest) == MonotonicTime(newest.seconds + 24)
    assert game.tracker.next_change(MonotonicTime(newest.seconds + 24)) is None
    game.score(20, 26, 3600)  # a quiet sample doesn't hold it
    assert game.run(18.9) is not None and game.run(19.0) is None
    game.score(20, 28, 3500)  # a new delta brings it back, for its own 24 s
    assert game.run() == ScoringRun(team=H, scored=8, allowed=0, span_seconds=50)
    assert game.tracker.next_change(game.now) == MonotonicTime(game.now.seconds + 24)


def test_nothing_waits_on_a_run_that_isnt_on() -> None:
    game = _Game()
    assert game.tracker.next_change(MonotonicTime(0.0)) is None
    game.score(20, 20, 4000)
    game.score(20, 23, 3900)
    assert game.tracker.next_change(game.now) is None


# --- the late, close game --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "period, clock, home, hidden",
    [
        (4, 1200, 26, True),  # Q4 2:00, 26-26: the close-game alert has more use
        (4, 1190, 29, True),  # 26-29, three apart
        (4, 1190, 30, False),  # four apart
        (4, 1210, 26, False),  # 2:01 left
        (3, 600, 26, False),  # the third quarter
        (5, 900, 26, True),  # an overtime
    ],
)
def test_a_late_and_close_game_hides_its_run(period: int, clock: int, home: int, hidden: bool) -> None:
    game = _Game()
    game.sample(_state(26, 20, clock + 300, period=period))
    game.sample(_state(26, home - 3, clock + 150, period=period))
    game.sample(_state(26, home, clock, period=period))
    assert (game.run() is None) is hidden
    assert (game.tracker.next_change(game.now) is None) is hidden


def test_late_and_close_reads_only_a_game_in_play_with_a_clock() -> None:
    policy = RunPolicy()
    assert policy.late_and_close(_state(90, 90, 600, period=4))
    assert not policy.late_and_close(_state(90, 90, None, period=4))
    assert not policy.late_and_close(_state(90, 90, None, period=4, phase=BasketballPhase.END_OF_PERIOD))


# --- what ends a run ------------------------------------------------------------------------------------------


def test_the_other_side_scoring_ends_it_and_starts_its_own_from_the_sample_before() -> None:
    game = _Game()
    _six_nothing(game)
    assert game.score(22, 26, 3500) is RunReset.ANSWERED and game.run() is None
    game.score(25, 26, 3400)
    game.score(26, 26, 3300)  # a free throw, separately observed
    assert game.run() == ScoringRun(team=A, scored=6, allowed=0, span_seconds=40)


@pytest.mark.parametrize(
    "away, home, clock, reason",
    [
        (19, 26, 3600, RunReset.SCORE_FELL),  # a correction
        (20, 25, 3600, RunReset.SCORE_FELL),
        (22, 28, 3600, RunReset.BOTH_SCORED),  # in an order the feed can't tell
        (20, 26, 3800, RunReset.CLOCK_ROSE),  # a revision
    ],
)
def test_what_breaks_the_samples_story_ends_the_run(away: int, home: int, clock: int, reason: RunReset) -> None:
    game = _Game()
    _six_nothing(game)
    assert game.score(away, home, clock) is reason and game.run() is None
    game.score(away, home + 3, clock - 100)  # the sample that broke it is the new baseline: one delta since
    assert game.run() is None


def test_a_new_period_or_a_break_ends_it() -> None:
    game = _Game()
    _six_nothing(game)
    assert game.sample(_state(20, 26, 7200, period=3)) is RunReset.PERIOD_CHANGE and game.run() is None
    game = _Game()
    _six_nothing(game)
    ended = _state(20, 26, None, period=2, phase=BasketballPhase.HALFTIME)
    assert game.sample(ended) is RunReset.PERIOD_CHANGE and game.run() is None
    game.sample(_state(20, 29, 7100, period=3))  # a fresh baseline: nothing counts across the break
    game.sample(_state(20, 32, 7000, period=3))
    assert game.run() is None


@pytest.mark.parametrize(
    "state",
    [
        _state(20, 26, None),  # no clock
        BasketballGameState(  # points by period that don't add up to the score
            phase=LIVE,
            period=2,
            away=BasketballSide(score=20, periods=(10, 9)),
            home=BasketballSide(score=26, periods=(0, 26)),
            clock=GameClock(3600),
        ),
        BasketballGameState(  # no points for the period under way
            phase=LIVE,
            period=2,
            away=BasketballSide(score=20, periods=(20,)),
            home=BasketballSide(score=26, periods=(0, 26)),
            clock=GameClock(3600),
        ),
    ],
)
def test_a_sample_that_isnt_coherent_ends_it_and_the_next_coherent_one_is_a_fresh_baseline(
    state: BasketballGameState,
) -> None:
    game = _Game()
    _six_nothing(game)
    assert game.sample(state) is RunReset.INCOHERENT and game.run() is None
    game.score(20, 29, 3500)
    game.score(20, 32, 3400)
    assert game.run() is None  # only one delta since the fresh baseline


def test_a_change_seen_across_more_than_45_s_ends_it() -> None:
    game = _Game(fresh_for=None)  # no cadence known: the gap is the only bound
    _six_nothing(game)
    assert game.score(20, 26, 3700, after=60.0) is None  # nothing changed across the minute
    assert game.score(20, 28, 3600, after=45.0) is None
    assert game.run() == ScoringRun(team=H, scored=8, allowed=0, span_seconds=40)
    assert game.score(20, 28, 3500, after=45.5) is RunReset.GAP and game.run() is None  # the clock moved


def test_samples_further_apart_than_the_earlier_counts_as_current_end_it_as_stale() -> None:
    game = _Game(fresh_for=10 * S)
    _six_nothing(game)
    assert game.score(20, 26, 3700, after=10.0) is None
    assert game.score(20, 26, 3700, after=10.5) is RunReset.STALE and game.run() is None  # even unchanged


def test_the_hosts_outage_ends_it_and_the_next_sample_is_a_fresh_baseline() -> None:
    game = _Game()
    _six_nothing(game)
    assert game.tracker.outage() is RunReset.OUTAGE and game.run() is None
    assert game.tracker.outage() is None  # nothing under way to end
    game.score(20, 29, 3500, after=600.0)
    game.score(20, 32, 3400)
    assert game.run() is None


def test_an_end_with_no_run_under_way_says_nothing() -> None:
    game = _Game()
    game.score(20, 20, 4000)
    assert game.score(20, 20, 4100) is None  # a clock that rose, with nothing scored yet
    assert game.sample(_state(20, 20, None)) is None
    game.score(20, 20, 3950)  # a fresh baseline
    assert game.score(22, 20, 3900) is None


# --- what it's handed -----------------------------------------------------------------------------------------


def test_a_sample_no_newer_than_one_taken_is_set_aside() -> None:
    game = _Game()
    _six_nothing(game)
    assert game.score(19, 20, 4100, after=0.0) is None  # the same moment again, or out of order: nothing ends
    assert game.run() == ScoringRun(team=H, scored=6, allowed=0, span_seconds=30)
    game.tracker.outage()
    assert game.score(20, 29, 3000, after=-1.0) is None  # nor is one a fresh baseline after an outage
    game.score(20, 29, 3500)
    game.score(20, 32, 3400)
    assert game.run() is None  # the baseline is 3500's: one delta since


def test_a_sample_clears_the_delay_no_earlier_than_it_arrived() -> None:
    with pytest.raises(ValueError, match="no earlier"):
        RunSample(state=_state(20, 20, 4000), arrived=MonotonicTime(5.0), released=MonotonicTime(4.0))


@pytest.mark.parametrize(
    "changes",
    [
        {"min_points": 0},
        {"min_deltas": 0},
        {"window": timedelta(0)},
        {"gap": -S},
        {"hold": timedelta(0)},
        {"late_margin": -1},
    ],
)
def test_a_policy_with_nothing_to_take_or_no_time_to_take_it_in_is_refused(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        RunPolicy(**changes)  # type: ignore[arg-type]
