"""A shadow beside the board never holds up or stops the board's frame, and decides from the input the board's cue did.

The board runs a live NFL game under policy 4 with policy 5 beside it, as the owner's does. A shadow is made to fail by
a subclass, to run slow by a clock that moves on each time it's read, and a refresh is made to land just after the
board cues, as one on the other thread can.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, cast

import pytest

from omni.app import loop as loop_module
from omni.app.contest_store import ContestStore
from omni.app.display import RecordingDisplaySink
from omni.app.loop import AppLoop, Painted, ShadowFault, ShadowStopped
from omni.app.nfl_pipeline import LiveFootballPipeline
from omni.app.pipeline import LiveBaseballPipeline
from omni.app.trace import DecisionTracer
from omni.cards.factory import CardFactory
from omni.core.clock import ClockReading, FakeClock, MonotonicTime
from omni.core.enum import PanelProfile
from omni.core.time import DurationSeconds
from omni.domain.contest import TeamGame
from omni.events.baseball import LiveBaseballFeed
from omni.policy.names import PolicyName
from omni.policy.settings import PolicySettings
from omni.preferences.favorites import Favorites
from omni.queue.delay_policy import DelayPolicy
from omni.queue.priority import PriorityScorer
from omni.queue.scheduler import InterleavedCardQueue
from omni.renderers.registry import default_registry
from omni.tower.board import BoardCue, BoardFrame, BoardInput, BoardSession, FrameKind, _frame_segment
from omni.tower.director import v5_rules
from omni.tower.interruption import Interruption, InterruptionPolicy
from omni.tower.lane import ChangeKind, LaneChange
from omni.tower.shadow import Overdue, ShadowLane, ShadowStep
from tests.test_app_loop_nfl import nfl_slate
from tests.test_app_nfl_pipeline import T, FakeNflFeeds, drive, nfl_game

QUAD = PanelProfile.QUAD_128X64
V4 = PolicySettings(policy=PolicyName.BOARD_V4)
GAME = nfl_game()
CARD = f"{GAME.id}:live"


def _at(seconds: float, *, suspended: float = 0.0) -> ClockReading:
    """``seconds`` into the run; the suspend-inclusive clock ``suspended`` further on, as after a host's sleep."""
    return ClockReading(T + timedelta(seconds=seconds), MonotonicTime(seconds), MonotonicTime(seconds + suspended))


def _no_feed(game: TeamGame, now: datetime) -> LiveBaseballFeed:
    raise AssertionError("no baseball here")


class _Shadow(ShadowLane):
    """Policy 5 over 4 beside the board, failing as it's told to, and noting how far the board's frames had gone
    each time it was asked."""

    def __init__(self, sink: RecordingDisplaySink, *, step: bool = False, interruption: bool = False) -> None:
        super().__init__(QUAD, V4, favorites=Favorites(), rules=v5_rules(PolicyName.BOARD_V4))
        self.sink = sink
        self.fail_step, self.fail_interruption = step, interruption
        self.steps: list[int] = []  # the frames the display had been handed when each step began
        self.interruptions: list[int] = []  # likewise, for each interruption

    def step(self, board: BoardInput, at: ClockReading, *, overdue: Overdue | None = None) -> ShadowStep:
        self.steps.append(self.sink.committed)
        if self.fail_step:
            raise RuntimeError("the director's books don't balance")
        return super().step(board, at, overdue=overdue)

    def interrupted(self, interruption: Interruption, *, overdue: Overdue | None = None) -> None:
        self.interruptions.append(self.sink.committed)
        if self.fail_interruption:
            raise KeyError("lease")
        super().interrupted(interruption, overdue=overdue)


def _board(*make: Callable[[RecordingDisplaySink], ShadowLane], **options: Any) -> tuple[AppLoop, RecordingDisplaySink]:
    """A live NFL game on the board under policy 4, beside the shadows ``make`` builds, its first refresh done."""
    feeds, sink, queue = FakeNflFeeds(), RecordingDisplaySink(QUAD), InterleavedCardQueue()
    no_delay = DelayPolicy(broadcast_lag=DurationSeconds(0))
    loop = AppLoop(
        schedules=(nfl_slate(GAME),),
        store=ContestStore(),
        pipeline=LiveBaseballPipeline(
            scorer=PriorityScorer(), delay_policy=no_delay, factory=CardFactory(), queue=queue
        ),
        queue=queue,
        registry=default_registry(),
        sink=sink,
        fetch_feed=_no_feed,
        football=LiveFootballPipeline(feeds=feeds, delay_policy=no_delay, queue=queue),
        settings=V4,
        shadows=[each(sink) for each in make],
        **options,
    )
    feeds.answer(GAME, drive(), _at(0))
    loop.refresh(_at(0))
    return loop, sink


def _policy_5(sink: RecordingDisplaySink) -> ShadowLane:
    return ShadowLane(QUAD, V4, favorites=Favorites(), rules=v5_rules(PolicyName.BOARD_V4))


def _trace(*painted: Painted) -> list[str]:
    lines: list[str] = []
    tracer = DecisionTracer(lines.append)
    for each in painted:
        tracer.painted(each)
    return lines


def test_a_shadow_whose_step_fails_is_stopped_once_and_the_board_paints_on() -> None:
    shadows: list[_Shadow] = []

    def failing(sink: RecordingDisplaySink) -> ShadowLane:
        shadows.append(_Shadow(sink, step=True))
        return shadows[-1]

    loop, sink = _board(failing)
    [shadow] = shadows
    first = loop.paint(_at(0))
    assert first.shown is not None and first.shown.raw == CARD and first.render_error is None
    assert sink.committed == 1 and shadow.steps == [1]  # the board's frame was handed over before the shadow stepped
    assert first.shadows == () and first.stopped == (
        ShadowStopped(
            policy=PolicyName.BOARD_V5,
            base=PolicyName.BOARD_V4,
            at=_at(0).utc,
            fault=ShadowFault.STEP,
            error="RuntimeError: the director's books don't balance",
            generation=first.generation,
        ),
    )
    later = [loop.paint(_at(seconds / 10)) for seconds in range(1, 30)]
    assert sink.committed == 30 and all(painted.shown == first.shown for painted in later)  # three seconds on
    assert shadow.steps == [1] and all(not painted.stopped and not painted.shadows for painted in later)
    lines = _trace(first, *later)
    clock = f"{_at(0).utc.astimezone(None):%H:%M:%S}"
    assert [line for line in lines if line.startswith("shadow")] == [
        f"shadow stopped {clock} omni-board-policy/5 over omni-board-policy/4: its step failed (RuntimeError: the"
        f" director's books don't balance) on input {first.generation} | its comparison is unusable from here; the"
        " board carries on"
    ]
    assert any(line.startswith("base ") and "omni-board-policy/4:" in line for line in lines)  # the board's own


def test_a_shadow_that_fails_taking_in_an_interruption_is_stopped_once_and_the_board_paints_on() -> None:
    shadows: list[_Shadow] = []

    def failing(sink: RecordingDisplaySink) -> ShadowLane:
        shadows.append(_Shadow(sink, interruption=True))
        return shadows[-1]

    def healthy(sink: RecordingDisplaySink) -> ShadowLane:
        shadows.append(_Shadow(sink))
        return shadows[-1]

    loop, sink = _board(failing, healthy, interruptions=InterruptionPolicy())
    failed, kept = shadows
    loop.paint(_at(0))
    asleep = loop.paint(_at(1, suspended=60))  # the host slept a minute: the board takes it in, then the shadows do
    assert [interruption.serial for interruption in asleep.interrupted] == [1]
    assert asleep.frame is FrameKind.HELD and sink.committed == 2  # the board's frame went out all the same
    assert failed.interruptions == [2] and failed.steps == [1] and kept.interruptions == [2]
    [stopped] = asleep.stopped
    assert stopped.fault is ShadowFault.INTERRUPTION and stopped.error == "KeyError: 'lease'"
    assert [step.generation for step in asleep.shadows] == [asleep.generation]  # the other shadow steps on
    loop.refresh(_at(2, suspended=60))
    later = [loop.paint(_at(2 + seconds / 10, suspended=60)) for seconds in range(10)]
    assert sink.committed == 12 and all(painted.render_error is None and not painted.stopped for painted in later)
    assert failed.steps == [1] and len(kept.steps) == 12
    assert sum(line.startswith("shadow stopped ") for line in _trace(asleep, *later)) == 1


class _SlowHost:
    """A clock on a host so slow that a second passes each time its monotonic clock is read."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    def now(self) -> datetime:
        return self.read().utc

    def monotonic(self) -> MonotonicTime:
        self.seconds += 1.0
        return MonotonicTime(self.seconds)

    def read(self) -> ClockReading:
        return _at(self.seconds)


def test_a_shadow_whose_catch_up_runs_past_its_budget_is_stopped_and_the_board_paints_on() -> None:
    steady = FakeClock(T)
    timed, _ = _board(_policy_5)
    timed.paint(_at(0), clock=steady)
    steady.advance(timedelta(seconds=60))
    caught_up = timed.paint(_at(60), clock=steady)  # a minute of its own deadlines to catch up on, in no time at all
    assert caught_up.stopped == () and [step.generation for step in caught_up.shadows] == [caught_up.generation]

    loop, sink = _board(_policy_5)
    assert loop.paint(_at(0), clock=_SlowHost(0)).shadows  # nothing to catch up on yet, so never overdue
    late = loop.paint(_at(60), clock=_SlowHost(60))  # the same minute to catch up on, and a second a read
    assert late.shown is not None and late.shown.raw == CARD and sink.committed == 2
    [stopped] = late.stopped
    assert stopped.fault is ShadowFault.OVERRAN and late.shadows == ()
    assert stopped.error == "ShadowOverran: out of time after 0 of its own deadlines, still behind"
    assert ": it ran past its time (ShadowOverran: out of time " in _trace(late)[-1]
    after = loop.paint(_at(61), clock=_SlowHost(61))
    assert after.stopped == () and after.shadows == () and sink.committed == 3


class _RacedBoard(BoardSession):
    """The board session, with a refresh landing just after each cue, as one on the other thread can."""

    races: list[Callable[[], object]] = []

    def cue(self, at: ClockReading) -> BoardCue:
        cue = super().cue(at)
        for race in _RacedBoard.races:
            race()
        return cue


def test_a_refresh_landing_between_the_cue_and_the_shadows_leaves_both_on_the_cue_s_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(loop_module, "BoardSession", _RacedBoard)
    loop, _ = _board(_policy_5)
    published: list[object] = []
    monkeypatch.setattr(_RacedBoard, "races", [lambda: published.append(loop.refresh(_at(len(published))))])
    first = loop.paint(_at(0))
    second = loop.paint(_at(1))
    assert len(published) == 2  # a refresh published a newer input during each paint
    assert [step.generation for step in first.shadows] == [first.generation]
    assert [step.generation for step in second.shadows] == [second.generation] == [first.generation + 1]


def test_a_shadow_whose_lines_can_t_be_written_is_written_no_more_and_the_trace_says_so_once() -> None:
    at = _at(5)
    clock = f"{at.utc.astimezone(None):%H:%M:%S}"
    broken = ShadowStep(PolicyName.BOARD_V5, PolicyName.BOARD_V4, decisions=(cast(Any, object()),))
    idle = LaneChange(ChangeKind.UP, _frame_segment(BoardFrame(FrameKind.IDLE, "nothing eligible"), at, revision=0), at)
    control = ShadowStep(PolicyName.BOARD_V4, changes=(idle,))  # another beside it, a replay's control
    painted = Painted(at=at.utc, shown=None, shadows=(broken, control))
    lines = _trace(painted, painted)
    untraced = [line for line in lines if line.startswith("shadow untraced ")]
    assert untraced == [
        f"shadow untraced {clock} omni-board-policy/5 over omni-board-policy/4: AttributeError: 'object' object has no"
        " attribute 'at' | its lines stop here, so its comparison is unusable from here; the board carries on"
    ]
    assert sum("omni-board-policy/5" in line for line in lines) == 2  # its name, then that it's untraced: no more
    assert lines.count(f"shadow frame {clock} omni-board-policy/4: idle") == 2  # the other is written on
