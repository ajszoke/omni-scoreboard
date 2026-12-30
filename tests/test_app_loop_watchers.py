"""A panel watcher that raises is stopped for the rest of the run, and the board paints on without it.

A watcher (`PanelWatcher`) keeps a record of what the panel showed, and nothing it does may take the panel down. One
that raises, told of a frame (as the display took it, or as the receiver confirmed it) or of an interruption, or that
fails again in its own failure's handling (a log that can't be written as it turns itself off), is told nothing more
for the run. The paint says so once, by the watcher's class and the type of what it raised, and the trace writes one
line with nothing more in it; the board's own frames and decisions are the same as with no watcher at all.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from omni.app.display import RecordingDisplaySink
from omni.app.loop import AppLoop, Painted, PanelWatcher, WatcherStopped
from omni.app.nba_recording import NbaPanelRecorder
from omni.app.runner import build_loop
from omni.app.trace import DecisionTracer
from omni.core.clock import ClockReading, FakeClock
from omni.core.log_line import log_time
from omni.core.time import DurationSeconds
from omni.providers.balldontlie_recording import NightFolders
from omni.tower.board import BoardPayload
from omni.tower.interruption import Interruption, InterruptionReason
from tests.test_app_loop_board import QUAD, T, _at, _Slate
from tests.test_app_loop_receipts import ATL, _paint, _Receiver, _ups, _Watcher

_FULL = "[Errno 28] No space left on device: 'build/recordings/2026-12-15/shown.jsonl'"  # words no trace line may carry


class _Raising(_Watcher):
    """A watcher that keeps what it's told, and raises told of a frame (or of an interruption) after ``after`` of
    them."""

    def __init__(self, *, after: int = 0, on: str = "frame") -> None:
        super().__init__()
        self.after, self.on, self.told = after, on, 0

    def shown(self, payload: BoardPayload, at: ClockReading, *, stale: bool) -> None:
        super().shown(payload, at, stale=stale)
        self.told += 1
        if self.on == "frame" and self.told > self.after:
            raise OSError(_FULL)

    def interrupted(self, interruption: Interruption) -> None:
        super().interrupted(interruption)
        if self.on == "interruption":
            raise OSError(_FULL)


class _LogsItsFailure(_Watcher):
    """A watcher that guards itself as the NBA recorder does, and logs its failure from inside its guard, to a log that
    can't be written."""

    def __init__(self) -> None:
        super().__init__()
        self.tried = 0

    def shown(self, payload: BoardPayload, at: ClockReading, *, stale: bool) -> None:
        self.tried += 1
        try:
            raise ValueError("a record that can't be written")
        except ValueError as exc:
            self._log(f"record off for the run ({exc})")

    def _log(self, line: str) -> None:
        raise OSError(_FULL)


def _board(*watchers: PanelWatcher) -> tuple[AppLoop, RecordingDisplaySink]:
    """Two live MLB games on a display that shows each frame as it commits it, told to ``watchers``."""
    slate, sink = _Slate("atl-nym", "bos-nyy"), RecordingDisplaySink(QUAD)
    loop = build_loop(slate, slate.feed, sink, broadcast_lag=DurationSeconds(0), watchers=watchers)
    loop.refresh(_at(0))
    return loop, sink


def _frames(loop: AppLoop, seconds: range) -> list[Painted]:
    return [loop.paint(_at(each / 10)) for each in seconds]


def _trace(*painted: Painted) -> list[str]:
    lines: list[str] = []
    tracer = DecisionTracer(lines.append)
    for each in painted:
        tracer.painted(each)
    return lines


def _clock(seconds: float) -> str:
    return log_time(_at(seconds).utc)


def _unwatched(painted: Painted) -> Painted:
    return dataclasses.replace(painted, watchers_stopped=())


def test_a_watcher_that_raises_is_stopped_once_and_the_board_paints_on_as_it_would_without_it() -> None:
    raising, kept = _Raising(after=2), _Watcher()
    loop, sink = _board(raising, kept)
    alone, alone_sink = _board()
    painted = _frames(loop, range(0, 300))  # half a minute of frames: the cards turn
    plain = _frames(alone, range(0, 300))
    assert [each.watchers_stopped for each in painted if each.watchers_stopped] == [
        (WatcherStopped(watcher="_Raising", error="OSError"),)
    ]
    assert painted[2].watchers_stopped and raising.told == 3  # told of three frames, raising on the third, then no more
    assert len(kept.frames) == sink.committed == alone_sink.committed == 300  # the other is told on of every frame
    assert [_unwatched(each) for each in painted] == plain  # the board's frames and decisions, as with no watcher
    assert sum(len(each.changes) for each in painted) > 2  # the cards turned meanwhile
    lines = _trace(*painted)
    assert [line for line in lines if line.startswith("watcher ")] == [
        f"watcher stopped {_clock(0.2)}: _Raising raised OSError | it hears no more of the panel this run; the board"
        " carries on"
    ]
    assert not any("No space" in line or "shown.jsonl" in line for line in lines)  # the failure's words stay out


def test_a_watcher_whose_own_failure_handling_raises_is_stopped_and_the_board_paints_on() -> None:
    failing, kept = _LogsItsFailure(), _Watcher()
    loop, sink = _board(failing, kept)
    first, *later = _frames(loop, range(0, 20))
    assert first.watchers_stopped == (WatcherStopped(watcher="_LogsItsFailure", error="OSError"),)
    assert first.shown is not None and first.presented is not None  # the card went up all the same
    assert failing.tried == 1 and len(kept.frames) == sink.committed == 20
    assert not any(each.watchers_stopped or each.render_error for each in later)


def test_the_nba_recorder_whose_log_fails_as_it_turns_itself_off_is_stopped_and_the_board_paints_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(line: str) -> None:
        raise OSError(_FULL)

    def broken(self: NbaPanelRecorder, payload: BoardPayload, at: ClockReading, stale: bool) -> None:
        raise RuntimeError("a record of the panel it can't make")

    monkeypatch.setattr(NbaPanelRecorder, "_shown", broken)
    folders = NightFolders(tmp_path, FakeClock(T), log=full)
    loop, sink = _board(NbaPanelRecorder(folders))
    first, *later = _frames(loop, range(0, 20))
    assert first.watchers_stopped == (WatcherStopped(watcher="NbaPanelRecorder", error="OSError"),)
    assert not folders.recording  # it turned itself off before its log failed
    assert sink.committed == 20 and not any(each.watchers_stopped or each.render_error for each in later)
    assert not any(tmp_path.iterdir())


def test_a_watcher_that_raises_on_an_interruption_is_stopped_and_the_board_takes_the_interruption_in() -> None:
    raising, kept = _Raising(on="interruption"), _Watcher()
    loop, sink = _board(raising, kept)
    before = _frames(loop, range(0, 10))
    lost = Interruption(serial=1, reason=InterruptionReason.OUTPUT_LOSS, before=_at(0.9), after=_at(1))
    loop._raise(lost)
    taken = loop.paint(_at(1))
    assert taken.interrupted == (lost,) and taken.watchers_stopped == (
        WatcherStopped(watcher="_Raising", error="OSError"),
    )
    assert kept.interruptions == [InterruptionReason.OUTPUT_LOSS]  # the other heard of it too
    later = _frames(loop, range(11, 20))
    assert sink.committed == 20 and len(raising.frames) == 10 and len(kept.frames) == 20  # no frame since, for it
    assert not any(each.watchers_stopped for each in (*before, *later))


def test_a_watcher_that_raises_on_a_frame_the_receiver_confirmed_is_stopped_and_the_frame_is_credited() -> None:
    receiver = _Receiver()
    raising = _Raising()
    slate = _Slate("atl-nym")
    loop = build_loop(slate, slate.feed, receiver.sink, broadcast_lag=DurationSeconds(0), watchers=(raising,))
    loop.refresh(_at(0))
    sent = _paint(loop, receiver, 0)
    assert sent.watchers_stopped == () and raising.frames == []  # handed over is not shown: nothing to tell it yet
    receiver.show(receiver.sent[-1].id, at=0.05)
    up = _paint(loop, receiver, 0.1)
    assert up.watchers_stopped == (WatcherStopped(watcher="_Raising", error="OSError"),)
    assert up.confirmed and _ups(up) == [ATL]  # its word heard, the card is up and booked all the same
    later = []
    for seconds in (0.2, 0.3, 0.4, 0.5):
        later.append(_paint(loop, receiver, seconds))
        receiver.show(receiver.sent[-1].id, at=seconds + 0.05)
    assert any(each.confirmed for each in later) and not any(each.watchers_stopped for each in later)
    assert len(raising.frames) == 1  # told of the first frame confirmed alone
