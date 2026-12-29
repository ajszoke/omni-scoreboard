"""A log line written whole: its text and newline in one write, one line at a time from every thread."""

from __future__ import annotations

import errno
import sys
import threading
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from omni.core.log_line import log_line, log_time, try_log


class _Stream:
    """A stand-in for stdout that keeps each call made on it, in order."""

    def __init__(self) -> None:
        self.calls: list[str] = []  # each write's text, and "<flush>" for each flush

    def write(self, text: str) -> int:
        self.calls.append(text)
        return len(text)

    def flush(self) -> None:
        self.calls.append("<flush>")


class _HeldStream(_Stream):
    """A stream whose first write waits, mid-line, until the test lets it go."""

    def __init__(self) -> None:
        super().__init__()
        self.writing = threading.Event()
        self.release = threading.Event()

    def write(self, text: str) -> int:
        if not self.writing.is_set():
            self.writing.set()
            assert self.release.wait(timeout=5)
        return super().write(text)


class _CharStream:
    """A stream that takes each write a character at a time, yielding to other threads between characters, as a
    slow pipe might: lines written in pieces, or without a lock, would run together here."""

    def __init__(self) -> None:
        self.chars: list[str] = []

    def write(self, text: str) -> int:
        for char in text:
            self.chars.append(char)
            time.sleep(0)  # let another thread run mid-write
        return len(text)

    def flush(self) -> None:
        pass


def test_a_line_goes_out_in_one_write_with_its_newline_then_is_flushed(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = _Stream()
    monkeypatch.setattr(sys, "stdout", stream)  # stdout is looked up as each line is written
    log_line("shadow omni-board-policy/5 over omni-board-policy/4: beside the board, for the trace alone")
    log_line("")
    log_line("display: starting ssh")
    assert stream.calls == [
        "shadow omni-board-policy/5 over omni-board-policy/4: beside the board, for the trace alone\n",
        "<flush>",
        "\n",
        "<flush>",
        "display: starting ssh\n",
        "<flush>",
    ]


def test_a_line_reaches_whatever_stdout_is_when_it_is_written(capsys: pytest.CaptureFixture[str]) -> None:
    log_line("feed answering again")
    assert capsys.readouterr().out == "feed answering again\n"


def test_a_second_thread_s_line_waits_until_the_first_s_is_out_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = _HeldStream()
    monkeypatch.setattr(sys, "stdout", stream)
    first = threading.Thread(target=log_line, args=("shadow: beside the board",))
    first.start()
    assert stream.writing.wait(timeout=5)  # the first line is mid-write
    second = threading.Thread(target=log_line, args=("display: starting ssh",))
    second.start()
    second.join(timeout=0.05)
    assert second.is_alive() and stream.calls == []  # the second line waits on the first, and nothing is out yet
    stream.release.set()
    first.join(timeout=5)
    second.join(timeout=5)
    assert not first.is_alive() and not second.is_alive()
    assert stream.calls == ["shadow: beside the board\n", "<flush>", "display: starting ssh\n", "<flush>"]


def test_lines_from_many_threads_at_once_never_run_together(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = _CharStream()
    monkeypatch.setattr(sys, "stdout", stream)
    threads, each = 4, 50
    start = threading.Barrier(threads)

    def write(name: str) -> None:
        start.wait(timeout=5)  # every thread starts writing at once
        for n in range(each):
            log_line(f"{name}: line {n} of the trace")

    writers = [threading.Thread(target=write, args=(f"thread-{t}",)) for t in range(threads)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join(timeout=30)
    assert not any(writer.is_alive() for writer in writers)
    out = "".join(stream.chars)
    assert out.endswith("\n")
    lines = out.split("\n")[:-1]
    assert sorted(lines) == sorted(f"thread-{t}: line {n} of the trace" for t in range(threads) for n in range(each))
    for t in range(threads):  # and each thread's lines in the order it wrote them
        mine = [line for line in lines if line.startswith(f"thread-{t}: ")]
        assert mine == [f"thread-{t}: line {n} of the trace" for n in range(each)]


def test_a_time_is_named_with_its_date_and_offset_in_the_zone_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    at = datetime(2026, 12, 29, 3, 23, 45, 999_999, tzinfo=timezone.utc)
    assert log_time(at, ZoneInfo("America/Denver")) == "2026-12-28 20:23:45-07:00"  # the zone's own date
    assert log_time(at, timezone.utc) == "2026-12-29 03:23:45+00:00"
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    time.tzset()
    try:
        assert log_time(at) == "2026-12-29 08:53:45+05:30"  # the host's zone when none is asked
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_line_that_can_t_be_written_is_dropped_and_the_caller_told() -> None:
    lines: list[str] = []
    assert try_log(lines.append, "written") and lines == ["written"]

    def full(line: str) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    assert try_log(full, "lost") is False
