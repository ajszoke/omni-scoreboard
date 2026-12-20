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
  delta is `RunPolicy.hold` old on the released clock, and while the game is late and close
  (`RunPolicy.late_and_close`), by design: that stretch is meant for the close-game alert, which isn't built yet.
- **What it shows is recomputed from every sample in play** while it's on: each side's points since the baseline,
  and the game clock from the baseline to the newest sample (``LAST``, so it runs on between scores until the hold
  takes the run off). The card hands in the score it shows, and the run is read against it, so it never leads the
  numerals beside it: it isn't on until the points the card shows make it a run.
- **An answer gets a turn.** When the other side scores (alone, or both sides between two samples), the run stays on
  for `RunPolicy.answer_turn` from when the card first shows the answer, as the interval it is (``MIN 7-2``), still
  recomputed: a second answer reads ``MIN 7-4``. It's off sooner once the other side has caught up, and at once on
  any other end.
- **A fresh decision** comes after `RunPolicy.restart_after` scoring changes (a rise in either side's score; both in
  one sample are two) since the run went on: what's shown is then the tracker's own run as it stands, if that's on,
  from a count of none, and otherwise nothing. So a run whose own score is that change goes on, counting afresh,
  and an answer that is that change gets no turn.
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

from dataclasses import dataclass, replace
from datetime import timedelta
from enum import Enum

from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway, StrEnumMixin
from omni.domain.basketball import (
    REGULATION_PERIODS,
    BasketballGameState,
    BasketballPhase,
    BasketballSide,
    BySide,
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
    the released clock. Answered, it shows for ``answer_turn`` from the answer's first showing. After
    ``restart_after`` scoring changes since it went on, what's shown is decided afresh. A close, late game hides it:
    the last ``late_clock`` of the fourth quarter or an overtime, with the sides ``late_margin`` points apart or
    closer.
    """

    min_points: int = 6
    min_deltas: int = 2
    window: timedelta = timedelta(seconds=120)
    gap: timedelta = timedelta(seconds=45)
    hold: timedelta = timedelta(seconds=24)
    answer_turn: timedelta = timedelta(seconds=12)  # one turn of the card's bottom panel
    restart_after: int = 3
    late_clock: GameClock = GameClock.of(2, 0)
    late_margin: int = 3

    def __post_init__(self) -> None:
        if self.min_points < 1 or self.min_deltas < 1 or self.restart_after < 1:
            raise ValueError("a run takes at least a point from at least one delta, and a change to decide afresh")
        if min(self.window, self.gap, self.hold, self.answer_turn) <= timedelta(0) or self.late_margin < 0:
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


@dataclass(frozen=True, slots=True)
class _Shown:
    """The run the card shows, from the sample that put it on: its side; its baseline's clock (tenths) and each side's
    score there; its newest delta's sample and the newest sample in play; the scoring changes since it went on; and,
    once the other side has scored, the answer's sample and when the card first showed it."""

    side: HomeAway
    baseline: int
    ours: int
    theirs: int
    newest: RunSample
    latest: RunSample
    changes: int = 0
    answer: RunSample | None = None
    answer_shown: MonotonicTime | None = None

    @classmethod
    def of(cls, run: _Run) -> _Shown:
        """A run going on, at its newest delta: the other side's score has stood since its baseline."""
        state = run.newest.state
        ours, theirs = (state.away, state.home) if run.side is HomeAway.AWAY else (state.home, state.away)
        return cls(run.side, run.baseline, ours.score - run.points, theirs.score, run.newest, run.newest)

    def seen(self, sample: RunSample, away: bool, home: bool) -> _Shown:
        """Brought up to the next sample in play, at which the away side's score rose or not, and the home side's."""
        ours, theirs = (away, home) if self.side is HomeAway.AWAY else (home, away)
        return replace(
            self,
            newest=sample if ours else self.newest,
            latest=sample,
            changes=self.changes + ours + theirs,
            answer=sample if theirs and self.answer is None else self.answer,
        )

    def points(self, away: int, home: int) -> tuple[int, int]:
        """What the side on it has scored since the baseline, and what it has allowed, at these scores."""
        ours, theirs = (away, home) if self.side is HomeAway.AWAY else (home, away)
        return max(0, ours - self.ours), max(0, theirs - self.theirs)

    def ends(self, policy: RunPolicy) -> MonotonicTime | None:
        """When it goes off by itself: its newest delta's hold running out, or, answered, the answer's turn; None while
        an answer waits to be shown."""
        if self.answer is None:
            return self.newest.released + policy.hold
        if self.answer_shown is None:
            return None
        return self.answer_shown + policy.answer_turn

    def on(self, at: MonotonicTime, policy: RunPolicy) -> bool:
        ends = self.ends(policy)
        return ends is None or at < ends


class ScoringRunTracker:
    """One game's observed scoring run, sample by sample, and the run its card shows."""

    def __init__(self, policy: RunPolicy = RunPolicy()) -> None:
        self._policy = policy
        self._newest: MonotonicTime | None = None  # the arrival of the newest sample taken in
        self._last: RunSample | None = None  # the newest coherent sample in play
        self._run: _Run | None = None
        self._shown: _Shown | None = None

    def observe(self, sample: RunSample) -> RunReset | None:
        """The next released sample; why the run under way ended, if it did. One that arrived no later than a sample
        already taken (the same answer again, or one out of order) is set aside."""
        if self._newest is not None and sample.arrived <= self._newest:
            return None
        self._newest = sample.arrived
        previous = self._last
        shown = self._shown if self._shown is not None and self._shown.on(sample.released, self._policy) else None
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
            ended = self._end(broken, sample)
            if broken is RunReset.BOTH_SCORED:  # an answer, with the run's own points beside it
                self._shown = self._follow(shown, previous, sample)
            return ended
        self._last = sample
        ended = self._extend(previous, sample)
        self._shown = self._follow(shown, previous, sample)
        return ended

    def _extend(self, previous: RunSample, sample: RunSample) -> RunReset | None:
        """The run under way after a sample in play that broke nothing; why it ended, if it did."""
        state = sample.state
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

    def _follow(self, shown: _Shown | None, previous: RunSample, sample: RunSample) -> _Shown | None:
        """The run the card shows after a sample in play: the one on, brought up to it, until it's caught up, past the
        window, or due a fresh decision; then the tracker's own run if this sample puts it on."""
        before, after = previous.state, sample.state
        away, home = after.away.score > before.away.score, after.home.score > before.home.score
        if shown is not None:
            shown = shown.seen(sample, away, home)
            scored, allowed = shown.points(after.away.score, after.home.score)
            if (
                shown.changes >= self._policy.restart_after
                or scored <= allowed
                or ((away or home) and not self._within(shown.baseline, after))
            ):
                shown = None
        run = self._run
        if (
            run is not None
            and run.newest is sample
            and run.points >= self._policy.min_points
            and run.deltas >= self._policy.min_deltas
            and (shown is None or shown.answer is not None)
        ):
            return _Shown.of(run)  # on, or on afresh: a new run's turn outranks an answered one's
        return shown

    def outage(self) -> RunReset | None:
        """The host slept or stalled: the run under way, if any, ends, and the next sample is a fresh baseline."""
        return self._end(RunReset.OUTAGE, None)

    def run(self, now: MonotonicTime, scores: BySide[int] | None = None) -> ScoringRun | None:
        """The run on as of ``now`` on the released clock, read against ``scores``, the score the card shows (the
        newest sample's when not given); None while none is. The first call that shows an answer starts its turn."""
        shown = self._shown
        if shown is None or self._policy.late_and_close(shown.latest.state) or not shown.on(now, self._policy):
            return None
        state = shown.latest.state
        scored, allowed = shown.points(*((scores.away, scores.home) if scores is not None else _scores(state)))
        if scored < self._policy.min_points or scored <= allowed:
            return None
        if shown.answer is not None and shown.answer_shown is None and allowed:
            self._shown = replace(shown, answer_shown=now)
        span = (shown.baseline - _tenths(state)) // _TENTHS
        return ScoringRun(team=shown.side, scored=scored, allowed=allowed, span_seconds=span)

    def next_change(self, now: MonotonicTime) -> MonotonicTime | None:
        """When the run on goes off by itself, as of ``now``: its newest delta's hold running out, or its answer's
        turn; None while an answer waits to be shown, as the card's score moving on is the change that shows it."""
        shown = self._shown
        if shown is None or self._policy.late_and_close(shown.latest.state):
            return None
        ends = shown.ends(self._policy)
        return ends if ends is not None and ends > now else None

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
        self._run, self._last, self._shown = None, baseline, None
        return reason if ended else None

    def _within(self, baseline: int, state: BasketballGameState) -> bool:
        """Whether a sample's clock is within the window of game clock from a baseline's."""
        return baseline - _tenths(state) <= round(self._policy.window.total_seconds() * _TENTHS)


def _coherent(state: BasketballGameState) -> bool:
    """Whether a state in play can anchor or extend a run: it has a clock, and each side's points by period, one for
    every period so far, add up to its score."""
    return state.clock is not None and all(_adds_up(side, state.period) for side in (state.away, state.home))


def _adds_up(side: BasketballSide, period: int) -> bool:
    return len(side.periods) == period and sum(side.periods) == side.score


def _scores(state: BasketballGameState) -> tuple[int, int]:
    return state.away.score, state.home.score


def _tenths(state: BasketballGameState) -> int:
    """A coherent state's clock, in tenths."""
    clock = state.clock
    assert clock is not None  # a coherent state has its clock
    return clock.tenths
