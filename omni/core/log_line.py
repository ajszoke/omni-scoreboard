"""A log line written whole, so lines logged from several threads at once never run together.

`print` writes a line's text and then its newline as two writes. Two threads logging at once can land between
them: one thread's line goes out between another's text and its newline, and the log shows the two run together
on one line with an empty line after. The app logs from several threads (the frame loop, the refresh worker, the
display process's watcher, the expiry sweep), so its log lines go out through `log_line`: the text and its
newline in one write to stdout, flushed, under one lock that every caller shares.

A line that names its time names it with `log_time`: the date, the time of day and the offset from UTC, so a line
read days later, or beside a log written in another zone, still says when it was written. A thread whose work
matters more than its lines (the expiry sweep, the log's own rotation, the trace) writes through `try_log`, which
drops a line that can't be written (a full disk) rather than raise from inside an error handler and end the thread.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from datetime import datetime, tzinfo

__all__ = ["log_line", "log_time", "try_log"]

_LOCK = threading.Lock()  # one line at a time, from every thread, through every component's log


def log_line(line: str) -> None:
    """Write ``line`` and its newline to stdout in a single write and flush it, one line at a time. Stdout is
    looked up on each call, so a stream swapped in later (a test's capture) gets the line."""
    out = sys.stdout
    with _LOCK:
        out.write(line + "\n")
        out.flush()


def log_time(instant: datetime, zone: tzinfo | None = None) -> str:
    """``instant`` as a log line names it: the date, the time of day to the second and the offset from UTC, in
    ``zone`` (the host's own when None), e.g. ``2026-12-29 01:23:45-07:00``."""
    return instant.astimezone(zone).isoformat(sep=" ", timespec="seconds")


def try_log(log: Callable[[str], None], line: str) -> bool:
    """Write ``line`` through ``log``: whether it was written. A write that fails (a full disk, a closed stream) is
    dropped, never raised, so the line can't end the thread that writes it."""
    try:
        log(line)
    except Exception:  # whatever the writer raises, the caller's own work goes on
        return False
    return True
