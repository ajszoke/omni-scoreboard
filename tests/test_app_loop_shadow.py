"""A shadow beside the board never holds up or stops the board's frame, and decides from the input the board's cue did.

The board runs a live NFL game under policy 4 with policy 5 beside it, as the owner's does. A shadow is made to fail by
a subclass, and a refresh is made to land just after the board cues, as one on the other thread can.

Given a clock, as the running board's every paint is, each shadow steps on a worker thread of its own. A slow step is
a shadow held inside it (in its last decision, or as it takes the board's input) until the test lets it go, the clock
the paint handed over moved on meanwhile, so time passes only when the test says and nothing sleeps; a step's start is
marked, so a test can keep the worker in step with the board, or know every step before a held one is back. A clock
that moves on a second each time it's read is a host too slow to catch up.
"""

from __future__ import annotations

import dataclasses
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, cast

import pytest

from omni.app import loop as loop_module
from omni.app.contest_store import ContestStore
from omni.app.display import RecordingDisplaySink
from omni.app.loop import SHADOW_BACKLOG, SHADOW_BUDGET, AppLoop, Painted, ShadowFault, ShadowStopped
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
from omni.tower.interruption import Interruption, InterruptionPolicy, InterruptionReason
from omni.tower.lane import ChangeKind, LaneChange
from omni.tower.shadow import Overdue, ShadowLane, ShadowStep
from tests.test_app_loop_nfl import nfl_slate
from tests.test_app_nfl_pipeline import T, FakeNflFeeds, drive, nfl_game

QUAD = PanelProfile.QUAD_128X64
V4 = PolicySettings(policy=PolicyName.BOARD_V4)
GAME = nfl_game()
CARD = f"{GAME.id}:live"
_SOON = 5.0  # seconds a test waits for a shadow's worker before calling it stuck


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


class _Clock:
    """The clock a paint is handed: it reads the instant the test set, and moves only when the test moves it, so no
    time passes in a step but what the test says."""

    def __init__(self, seconds: float) -> None:
        self.reading = _at(seconds)

    def to(self, seconds: float) -> None:
        self.reading = _at(seconds)

    def now(self) -> datetime:
        return self.reading.utc

    def monotonic(self) -> MonotonicTime:
        return self.reading.monotonic

    def read(self) -> ClockReading:
        return self.reading


def _paint(loop: AppLoop, seconds: float, clock: _Clock | None = None) -> Painted:
    """A paint at ``seconds``, as the running board's paints are: handed a clock, its own unless given one, that reads
    that instant."""
    return loop.paint(_at(seconds), clock=clock if clock is not None else _Clock(seconds))


class _Held(ShadowLane):
    """Policy 5 over 4 beside the board, each of its steps marking its start (``began``), and its step numbered ``held``
    (from 0; none for -1) waiting at ``point`` until the test lets it go: as it begins (``start``), as it takes the
    board's input (``follow``), or in its first decision (``decision``: its first step has no deadline to catch up on,
    so its one decision is its last)."""

    def __init__(self, held: int = 0, point: str = "decision") -> None:
        super().__init__(QUAD, V4, favorites=Favorites(), rules=v5_rules(PolicyName.BOARD_V4))
        self.held, self.point = held, point
        self.began = threading.Semaphore(0)
        self.holding, self.release, self.left = threading.Event(), threading.Event(), threading.Event()
        self.steps = 0  # the steps begun
        session = self._session
        follow = session.follow

        def held_follow(board: BoardInput) -> None:
            self._hold("follow")
            follow(board)

        session.follow = held_follow  # type: ignore[method-assign]

    def step(self, board: BoardInput, at: ClockReading, *, overdue: Overdue | None = None) -> ShadowStep:
        self.steps += 1
        self.began.release()
        self._hold("start")
        return super().step(board, at, overdue=overdue)

    def _decide(self, at: ClockReading) -> None:
        self._hold("decision")
        super()._decide(at)

    def _hold(self, point: str) -> None:
        if point == self.point and self.steps == self.held + 1 and not self.holding.is_set():
            self.holding.set()
            assert self.release.wait(_SOON)  # a paint that waited on this step would wait here until it gave up
            self.left.set()


def _clock(seconds: float) -> str:
    return f"{_at(seconds).utc.astimezone(None):%H:%M:%S}"


def _overran(error: str, at: float, generation: int) -> ShadowStopped:
    return ShadowStopped(
        policy=PolicyName.BOARD_V5,
        base=PolicyName.BOARD_V4,
        at=_at(at).utc,
        fault=ShadowFault.OVERRAN,
        error=error,
        generation=generation,
    )


@pytest.mark.parametrize("point", ["decision", "follow"], ids=["last-decision", "follow"])
def test_a_slow_step_never_holds_up_a_paint_and_what_it_decided_late_is_discarded(point: str) -> None:
    """One step, with no deadline to catch up on, slow in its last decision or as it takes the board's input: the board
    paints on while it runs; once it's done, 900 ms on, past its 500 ms budget, what it decided is discarded and the
    shadow is stopped for the run, the steps waiting behind it never taken."""
    shadow = _Held(point=point)
    loop, sink = _board(lambda _: shadow)
    clock = _Clock(0)
    first = _paint(loop, 0, clock)
    worker = loop._workers[shadow]
    assert shadow.holding.wait(_SOON) and not shadow.left.is_set()  # the paint came back while its step runs on
    painted = [first, *(_paint(loop, seconds / 10) for seconds in (1, 2))]
    assert sink.committed == 3 and all(each.shown is not None and each.shown.raw == CARD for each in painted)
    assert not any(each.shadows or each.stopped for each in painted)
    clock.to(0.9)  # its step has run 900 ms
    shadow.release.set()
    worker._thread.join(_SOON)
    assert shadow.left.is_set() and not worker._thread.is_alive()  # its step done, it's stopped: its thread has ended
    late = _paint(loop, 1)
    assert late.shadows == ()  # what it decided came back late
    assert late.stopped == (_overran("its step ran 900 ms, past its 500 ms", 0, first.generation),)
    after = [_paint(loop, 1 + seconds / 10) for seconds in range(1, 11)]
    assert sink.committed == 14 and not any(each.shadows or each.stopped for each in after)
    assert shadow.steps == 1 and shadow not in loop._shadows
    assert [line for line in _trace(late) if line.startswith("shadow stopped ")] == [
        f"shadow stopped {_clock(0)} omni-board-policy/5 over omni-board-policy/4: it ran past its time (its step ran"
        f" 900 ms, past its 500 ms) on input {first.generation} | its comparison is unusable from here; the board"
        " carries on"
    ]


def test_a_shadow_whose_worker_falls_behind_is_stopped_from_its_step_under_way_which_decides_for_nothing() -> None:
    """Its first step held, the board paints on, and its next steps wait for the worker, five at most: the paint that
    finds five waiting stops it, from the step under way. That step, let go within its budget, decides for nothing, and
    none of the steps waiting is taken."""
    shadow = _Held(point="start")
    loop, sink = _board(lambda _: shadow)
    first = _paint(loop, 0)
    worker = loop._workers[shadow]
    assert shadow.holding.wait(_SOON)
    waiting = [_paint(loop, seconds / 10) for seconds in range(1, SHADOW_BACKLOG + 1)]
    assert not any(each.stopped or each.shadows for each in waiting)
    behind = _paint(loop, 0.6)
    assert behind.stopped == (_overran("5 of its steps waiting, its most", 0, first.generation),)
    assert ": it ran past its time (5 of its steps waiting, its most) on input" in _trace(behind)[-1]
    shadow.release.set()
    worker._thread.join(_SOON)
    assert shadow.left.is_set() and not worker._thread.is_alive()
    after = [_paint(loop, 0.6 + seconds / 10) for seconds in range(1, 6)]
    assert not any(each.stopped or each.shadows for each in after)  # what the step under way decided was discarded
    assert shadow.steps == 1 and sink.committed == 2 + SHADOW_BACKLOG + 5


def _board_says(painted: Painted) -> Painted:
    """A paint as the board made it, its shadows aside."""
    return dataclasses.replace(painted, shadows=(), stopped=())


def test_a_shadow_stopped_for_an_overrun_leaves_each_of_the_board_s_decisions_as_the_board_alone_makes_it() -> None:
    shadow = _Held(point="decision")
    beside, beside_sink = _board(lambda _: shadow)
    alone, alone_sink = _board()
    said: tuple[list[Painted], list[Painted]] = ([], [])
    for frame in range(240):  # two minutes of frames, a refresh every 5 s
        seconds = frame / 2
        for board, paints in zip((beside, alone), said):
            if frame and frame % 10 == 0:
                board.refresh(_at(seconds))
            paints.append(_paint(board, seconds))
        if frame == 0:
            assert shadow.holding.wait(_SOON)  # its first step runs on, held, past the frames after it
        if frame == 20:
            shadow.release.set()
    [stopped] = [each for painted in said[0] for each in painted.stopped]
    assert stopped == _overran("5 of its steps waiting, its most", 0, said[0][0].generation)
    assert [_board_says(each) for each in said[0]] == [_board_says(each) for each in said[1]]
    assert beside_sink.committed == alone_sink.committed == 240
    assert any(each.decisions for each in said[0]) and any(each.changes for each in said[0])


def test_on_its_worker_a_shadow_decides_just_what_it_decides_on_the_frame_thread() -> None:
    """The same minute of frames, with refreshes and a lost panel: a shadow stepping on the frame thread (a replay's)
    and one on its worker (the running board's) decide the very same, step for step, and the trace writes the same."""
    frames = 120
    worked = _Held(held=frames, point="start")  # held once the minute is done, so every step before it is back
    inline, _ = _board(_policy_5)
    loop, _ = _board(lambda _: worked)
    lost = Interruption(serial=1, reason=InterruptionReason.OUTPUT_LOSS, before=_at(24), after=_at(25))
    by_frame: list[Painted] = []
    on_worker: list[Painted] = []
    for frame in range(frames):
        seconds = frame / 2
        if frame and frame % 10 == 0:
            inline.refresh(_at(seconds))
            loop.refresh(_at(seconds))
        if frame == 50:  # the display lost its panel
            inline._raise(lost)
            loop._raise(lost)
        by_frame.append(inline.paint(_at(seconds)))
        on_worker.append(_paint(loop, seconds))
        assert worked.began.acquire(timeout=_SOON)  # its worker took this paint's step: at most one waits behind it
    on_worker.append(_paint(loop, frames / 2))
    assert worked.holding.wait(_SOON)  # its next step began: every step before it is back
    on_worker.append(_paint(loop, frames / 2 + 0.5))
    worked.release.set()
    by_thread = [step for painted in by_frame for step in painted.shadows]
    by_worker = [step for painted in on_worker for step in painted.shadows]
    assert len(by_thread) == frames and by_worker == by_thread
    assert any(step.decisions for step in by_thread) and any(step.changes for step in by_thread)
    assert not any(painted.stopped for painted in (*by_frame, *on_worker))
    written = [line for line in _trace(*by_frame) if line.startswith("shadow")]
    assert written and [line for line in _trace(*on_worker) if line.startswith("shadow")] == written


def test_on_its_worker_a_shadow_with_time_to_spare_catches_up_and_one_out_of_time_stops_partway() -> None:
    shadow = _Held(held=2, point="start")  # its third step held, so its first two are back
    timed, _ = _board(lambda _: shadow)
    first = _paint(timed, 0)
    caught_up = _paint(timed, 60)  # a minute of its own deadlines to catch up on, in no time at all
    third = _paint(timed, 60.1)
    assert shadow.holding.wait(_SOON)
    back = _paint(timed, 60.2)
    shadow.release.set()
    painted = (first, caught_up, third, back)
    assert not any(each.stopped for each in painted)
    assert [step.generation for each in painted for step in each.shadows] == [first.generation, caught_up.generation]

    slow = ShadowLane(QUAD, V4, favorites=Favorites(), rules=v5_rules(PolicyName.BOARD_V4))
    loop, sink = _board(lambda _: slow)
    start = loop.paint(_at(0), clock=FakeClock(T))  # nothing to catch up on yet, on a clock that stands still
    worker = loop._workers[slow]
    late = loop.paint(_at(60), clock=_SlowHost(60))  # the same minute to catch up on, and a second a read
    worker._thread.join(_SOON)
    assert not worker._thread.is_alive()
    after = loop.paint(_at(61), clock=_SlowHost(61))
    assert late.shown is not None and late.shown.raw == CARD and sink.committed == 3
    [stopped] = [each for painted in (late, after) for each in painted.stopped]
    assert stopped.fault is ShadowFault.OVERRAN and stopped.at == _at(60).utc
    assert stopped.error == "ShadowOverran: out of time after 0 of its own deadlines, still behind"
    assert len([step for each in (start, late, after) for step in each.shadows]) == 1  # its first step's alone


def test_a_worker_stopped_before_it_takes_a_step_steps_nothing_and_takes_none_after() -> None:
    shadow = _Held(held=-1)
    worker = loop_module._ShadowWorker(shadow, budget=SHADOW_BUDGET, backlog=1)  # not started: the test steps it
    board, _ = _board()
    published = board._board.input
    jobs = [loop_module._ShadowJob(published, _at(seconds), (), None) for seconds in (0, 0.1, 0.2)]
    worker.submit(jobs[0])
    worker.submit(jobs[1])  # one already waits, its most, and none is under way: stopped from the one waiting
    assert worker.decided() == [_overran("1 of its steps waiting, its most", 0, published.generation)]
    assert worker._work() is False and shadow.steps == 0  # nothing waiting is stepped
    worker.submit(jobs[2])
    assert worker.decided() == [] and worker._work() is False


def test_a_shadow_s_worker_has_room_for_a_step_to_wait() -> None:
    with pytest.raises(ValueError, match="room for a step to wait"):
        _board(_policy_5, shadow_backlog=0)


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
