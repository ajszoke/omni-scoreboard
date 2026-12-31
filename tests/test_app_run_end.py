"""The run's end line: written once as the run ends, however it ends, with how it ended and counts alone."""

from __future__ import annotations

import dataclasses
import threading
from collections.abc import Callable
from datetime import timedelta, timezone

import pytest

from omni.app import runner
from omni.app.background import Waking
from omni.app.loop import Painted
from omni.app.runner import _RunEnding
from omni.app.trace import DecisionTracer, RunEnd
from omni.cards.base import CardId
from omni.core.clock import FakeClock, MonotonicTime
from omni.tower.board import BoardFrame, FrameKind
from omni.tower.lane import ChangeKind
from tests.test_app_loop import T
from tests.test_app_trace import _first_paint, _frame_change

_SOON = 5.0  # seconds a test waits for a thread before calling it stuck


def test_the_end_line_counts_frames_drawn_and_confirmed_and_cards_up() -> None:
    lines: list[str] = []
    tracer = DecisionTracer(lines.append, timezone=timezone.utc)
    tracer.painted(dataclasses.replace(_first_paint(), confirmed=(1,)))  # a card's first frame: a card up
    held = _frame_change(ChangeKind.UP, BoardFrame(FrameKind.HELD, "2 games in the TV delay"))
    tracer.painted(Painted(at=T, shown=None, frame=FrameKind.HELD, changes=(held,), confirmed=(2, 3)))  # no card
    tracer.painted(Painted(at=T, shown=None, render_error="RenderDispatchError: no renderer"))  # nothing drawn
    tracer.painted(Painted(at=T, shown=CardId("mlb:live")))  # a card's later frame: drawn, no card up
    lines.clear()
    tracer.ended(RunEnd.STOPPED, T + timedelta(minutes=10))
    (ended,) = lines
    assert ended.startswith("ended 2026-06-17 23:10") and ended.endswith(
        ": stopped | frames drawn 3, confirmed 3 | cards up 1"
    )


def test_a_run_stopped_or_exited_or_returned_ended_as_stopped_and_one_an_error_ended_as_failed() -> None:
    assert RunEnd.of(KeyboardInterrupt()) is RunEnd.STOPPED  # the owner's stop
    assert RunEnd.of(SystemExit(0)) is RunEnd.STOPPED
    assert RunEnd.of(None) is RunEnd.STOPPED
    assert RunEnd.of(RuntimeError("the books don't balance")) is RunEnd.FAILED


def _refresher(clock: FakeClock, action: Callable[[], None] = lambda: None) -> Waking:
    def refresh() -> MonotonicTime | None:
        action()
        return None

    return Waking("refresh", clock, refresh, at_least_every=timedelta(seconds=5), on_error=lambda exc: None)


def test_an_interrupted_run_ends_its_trace_after_the_refresh_under_way_and_the_interrupt_goes_on_up() -> None:
    lines: list[str] = []
    tracer = DecisionTracer(lines.append, timezone=timezone.utc)
    clock = FakeClock(T)
    started, finish = threading.Event(), threading.Event()

    def refreshing() -> None:
        started.set()
        assert finish.wait(_SOON)
        lines.append("the refresh's line")

    refresher = _refresher(clock, refreshing)
    with pytest.raises(KeyboardInterrupt):
        with _RunEnding(tracer, clock, refresher):
            refresher.start()
            assert started.wait(_SOON)
            threading.Timer(0.05, finish.set).start()  # still under way as the run ends
            raise KeyboardInterrupt
    assert not refresher.running
    assert lines[0] == "the refresh's line"
    assert lines[1].startswith("ended 2026-06-17 23:00") and lines[1].endswith(
        ": stopped | frames drawn 0, confirmed 0 | cards up 0"
    )
    assert len(lines) == 2


def test_a_run_an_error_ended_says_so_and_the_error_goes_on_up() -> None:
    lines: list[str] = []
    tracer = DecisionTracer(lines.append, timezone=timezone.utc)
    clock = FakeClock(T)
    with pytest.raises(RuntimeError, match="the feed broke"):
        with _RunEnding(tracer, clock, _refresher(clock)):  # its refresher never started: the warm-up failed
            raise RuntimeError("the feed broke")
    (ended,) = lines
    assert ended.endswith(": failed | frames drawn 0, confirmed 0 | cards up 0")


def test_a_run_that_returns_ends_as_stopped() -> None:
    lines: list[str] = []
    clock = FakeClock(T)
    with _RunEnding(DecisionTracer(lines.append, timezone=timezone.utc), clock, _refresher(clock)):
        pass
    (ended,) = lines
    assert ended.endswith(": stopped | frames drawn 0, confirmed 0 | cards up 0")


def test_a_stuck_refresh_holds_the_end_line_back_only_so_long(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "_END_WAIT", 0.01)
    lines: list[str] = []
    clock = FakeClock(T)
    started, finish = threading.Event(), threading.Event()

    def stuck() -> None:
        started.set()
        assert finish.wait(_SOON)

    refresher = _refresher(clock, stuck)
    with pytest.raises(KeyboardInterrupt):
        with _RunEnding(DecisionTracer(lines.append, timezone=timezone.utc), clock, refresher):
            refresher.start()
            assert started.wait(_SOON)
            raise KeyboardInterrupt
    assert len(lines) == 1 and lines[0].startswith("ended ")  # written while the refresh is still stuck
    finish.set()
    refresher.stop(_SOON)
    assert not refresher.running
