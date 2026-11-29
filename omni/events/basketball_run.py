"""Basketball's observed scoring run: one game's released slate samples, in order, to the run its card may show.

The feed has no play-by-play, so a run is a claim about the score between samples, never about plays: across
consecutive samples, one side's score went up and the other's stood. `ScoringRunTracker` keeps one game's run from
sample to sample. It keeps no clock of its own: every instant it's handed is a sample's arrival or release, or the
moment a card asks about.

- **A sample** is a slate read that has cleared the delay: its state, when it arrived, when it cleared the delay, and
  how long it counts as current (two of its read's cadence), when that's known.
- **The baseline** is a coherent sample of a period in play: live, with a clock, and each side's points by period
  (one for every period so far) adding up to its score. While neither side scores it moves up with every sample; from
  a side's first score it stays put.
- **A run** is one side's points since the baseline while the other's score stands, compared sample to sample at a
  clock that never rises. Each sample that shows its score up is one observed scoring delta, and only a delta within
  `RunPolicy.window` of game clock from the baseline counts.
- **It's on** once it has `RunPolicy.min_points` from at least `RunPolicy.min_deltas` deltas. It's off once its newest
  delta is `RunPolicy.hold` old on the released clock, at once when it ends, and while the game is late and close
  (`RunPolicy.late_and_close`), by design: that stretch is meant for the close-game alert, which isn't built yet.
- **It ends** (`RunReset`) on either score falling, the other side scoring, both sides scoring between two samples (in
  an order the feed can't tell), a new period or a break, a sample that isn't coherent, a clock that rose, a change
  seen across more than `RunPolicy.gap` between samples, samples further apart than the earlier counts as current
  (the source out, or stale input), a delta past the window, and the host's own outage. The other side's score, or a
  delta past the window, starts the scorer's own run from the sample before it; any other end waits for a fresh
  baseline.

What a run shows is a sampled score interval. It can't name a scorer, a possession or a shot, nor when the run began
or ended between samples. In a fourth overtime the feed has no column for the period's points, so no sample is
coherent and no run is shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import Enum

from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway, StrEnumMixin
from omni.domain.basketball import (
    REGULATION_PERIODS,
    BasketballGameState,
    BasketballPhase,
    BasketballSide,
    GameClock,
    ScoringRun,
)

__all__ = ["RunPolicy", "RunReset", "RunSample", "ScoringRunTracker"]

_TENTHS = 10  # the game clock counts tenths of a second


class RunReset(StrEnumMixin, str, Enum):
    """Why a run ended."""

    SCORE_FELL = "score_fell"  # either side's score went down: a correction
    ANSWERED = "answered"  # the other side scored
    BOTH_SCORED = "both_scored"  # both sides scored between two samples, in an order the feed can't tell
    PERIOD_CHANGE = "period_change"  # a new period, or a break (the final among them)
    INCOHERENT = "incoherent"  # a sample with no clock, or points by period that don't add up to the score
    CLOCK_ROSE = "clock_rose"  # the clock read higher than the sample before: a revision
    GAP = "gap"  # a change seen across more than the policy's gap between two samples
    STALE = "stale"  # two samples further apart than the earlier counts as current: the source out, or stale input
    WINDOW = "window"  # a delta further from the baseline than the policy's window of game clock
    OUTAGE = "outage"  # the host's own gap: what was read before it is history


@dataclass(frozen=True, slots=True, kw_only=True)
class RunPolicy:
    """What a run takes and how long it shows.

    It's on with ``min_points`` from ``min_deltas`` observed deltas, each within ``window`` of game clock from the
    baseline and seen across no more than ``gap`` of wall time; it shows until its newest delta is ``hold`` old on
    the released clock. A close, late game hides it: the last ``late_clock`` of the fourth quarter or an overtime,
    with the sides ``late_margin`` points apart or closer.
    """

    min_points: int = 6
    min_deltas: int = 2
    window: timedelta = timedelta(seconds=120)
    gap: timedelta = timedelta(seconds=45)
    hold: timedelta = timedelta(seconds=24)
    late_clock: GameClock = GameClock.of(2, 0)
    late_margin: int = 3

    def __post_init__(self) -> None:
        if self.min_points < 1 or self.min_deltas < 1:
            raise ValueError("a run takes at least a point from at least one delta")
        if min(self.window, self.gap, self.hold) <= timedelta(0) or self.late_margin < 0:
            raise ValueError("a run's spans are positive, and its late margin isn't negative")

    def late_and_close(self, state: BasketballGameState) -> bool:
        """Whether a game in play is late and close, where a run is hidden by design: the stretch is meant for the
        close-game alert, which isn't built yet."""
        clock = state.clock
        return (
            state.phase is BasketballPhase.LIVE
            and state.period >= REGULATION_PERIODS
            and clock is not None
            and clock.tenths <= self.late_clock.tenths
            and abs(state.away.score - state.home.score) <= self.late_margin
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class RunSample:
    """One slate read that has cleared the delay: its state, when it arrived and cleared, and how long it counts as
    current from its arrival (None when unknown)."""

    state: BasketballGameState
    arrived: MonotonicTime
    released: MonotonicTime
    fresh_for: timedelta | None = None

    def __post_init__(self) -> None:
        if self.released < self.arrived:
            raise ValueError("a sample clears the delay no earlier than it arrived")


@dataclass(frozen=True, slots=True)
class _Run:
    """A run under way: its side, its baseline's clock (tenths), its points and deltas, and its newest delta's
    sample."""

    side: HomeAway
    baseline: int
    points: int
    deltas: int
    newest: RunSample


class ScoringRunTracker:
    """One game's observed scoring run, sample by sample."""

    def __init__(self, policy: RunPolicy = RunPolicy()) -> None:
        self._policy = policy
        self._newest: MonotonicTime | None = None  # the arrival of the newest sample taken in
        self._last: RunSample | None = None  # the newest coherent sample in play
        self._run: _Run | None = None

    def observe(self, sample: RunSample) -> RunReset | None:
        """The next released sample; why the run under way ended, if it did. One that arrived no later than a sample
        already taken (the same answer again, or one out of order) is set aside."""
        if self._newest is not None and sample.arrived <= self._newest:
            return None
        self._newest = sample.arrived
        previous = self._last
        state = sample.state
        if state.phase is not BasketballPhase.LIVE:
            return self._end(RunReset.PERIOD_CHANGE, None)
        if not _coherent(state):
            return self._end(RunReset.INCOHERENT, None)
        if previous is None:
            self._last = sample
            return None
        broken = self._broken(previous, sample)
        if broken is not None:
            return self._end(broken, sample)
        self._last = sample
        away = state.away.score - previous.state.away.score
        home = state.home.score - previous.state.home.score
        if not away and not home:
            return None
        side, points = (HomeAway.AWAY, away) if away else (HomeAway.HOME, home)
        run = self._run
        ended: RunReset | None = None
        if run is not None and run.side is side:
            if self._within(run.baseline, state):
                self._run = _Run(side, run.baseline, run.points + points, run.deltas + 1, sample)
                return None
            ended = RunReset.WINDOW
        elif run is not None:
            ended = RunReset.ANSWERED
        baseline = _tenths(previous.state)
        self._run = _Run(side, baseline, points, 1, sample) if self._within(baseline, state) else None
        return ended

    def outage(self) -> RunReset | None:
        """The host slept or stalled: the run under way, if any, ends, and the next sample is a fresh baseline."""
        return self._end(RunReset.OUTAGE, None)

    def run(self, now: MonotonicTime) -> ScoringRun | None:
        """The run on as of ``now`` on the released clock; None while none is."""
        run = self._showing()
        if run is None or now >= self._hides(run):
            return None
        span = (run.baseline - _tenths(run.newest.state)) // _TENTHS
        return ScoringRun(team=run.side, scored=run.points, allowed=0, span_seconds=span)

    def next_change(self, now: MonotonicTime) -> MonotonicTime | None:
        """When the run on goes off by itself, as of ``now``: its newest delta's hold running out."""
        run = self._showing()
        if run is None:
            return None
        hides = self._hides(run)
        return hides if hides > now else None

    def _broken(self, previous: RunSample, sample: RunSample) -> RunReset | None:
        """What ends a run between two coherent samples in play, if anything does."""
        before, after = previous.state, sample.state
        if after.period != before.period:
            return RunReset.PERIOD_CHANGE
        apart = sample.arrived.since(previous.arrived)
        if previous.fresh_for is not None and apart > previous.fresh_for:
            return RunReset.STALE
        if _tenths(after) > _tenths(before):
            return RunReset.CLOCK_ROSE
        if after.away.score < before.away.score or after.home.score < before.home.score:
            return RunReset.SCORE_FELL
        moved = (_tenths(after), after.away.score, after.home.score) != (
            _tenths(before),
            before.away.score,
            before.home.score,
        )
        if moved and apart > self._policy.gap:
            return RunReset.GAP
        if after.away.score > before.away.score and after.home.score > before.home.score:
            return RunReset.BOTH_SCORED
        return None

    def _end(self, reason: RunReset, baseline: RunSample | None) -> RunReset | None:
        """End the run under way, if any, and start again from ``baseline`` (None to wait for one)."""
        ended = self._run is not None
        self._run, self._last = None, baseline
        return reason if ended else None

    def _within(self, baseline: int, state: BasketballGameState) -> bool:
        """Whether a sample's clock is within the window of game clock from a baseline's."""
        return baseline - _tenths(state) <= round(self._policy.window.total_seconds() * _TENTHS)

    def _showing(self) -> _Run | None:
        """The run under way if it qualifies and the game isn't late and close, whatever its age."""
        run, last = self._run, self._last
        if run is None or run.points < self._policy.min_points or run.deltas < self._policy.min_deltas:
            return None
        assert last is not None  # a run under way has its newest sample
        return None if self._policy.late_and_close(last.state) else run

    def _hides(self, run: _Run) -> MonotonicTime:
        return run.newest.released + self._policy.hold


def _coherent(state: BasketballGameState) -> bool:
    """Whether a state in play can anchor or extend a run: it has a clock, and each side's points by period, one for
    every period so far, add up to its score."""
    return state.clock is not None and all(_adds_up(side, state.period) for side in (state.away, state.home))


def _adds_up(side: BasketballSide, period: int) -> bool:
    return len(side.periods) == period and sum(side.periods) == side.score


def _tenths(state: BasketballGameState) -> int:
    """A coherent state's clock, in tenths."""
    clock = state.clock
    assert clock is not None  # a coherent state has its clock
    return clock.tenths
