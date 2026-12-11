"""A log line written whole, so lines logged from several threads at once never run together.

`print` writes a line's text and then its newline as two writes. Two threads logging at once can land between
them: one thread's line goes out between another's text and its newline, and the log shows the two run together
on one line with an empty line after. The app logs from several threads (the frame loop, the refresh worker, the
display process's watcher, the expiry sweep), so its log lines go out through `log_line`: the text and its
newline in one write to stdout, flushed, under one lock that every caller shares.
"""

from __future__ import annotations

import sys
import threading

__all__ = ["log_line"]

_LOCK = threading.Lock()  # one line at a time, from every thread, through every component's log


def log_line(line: str) -> None:
    """Write ``line`` and its newline to stdout in a single write and flush it, one line at a time. Stdout is
    looked up on each call, so a stream swapped in later (a test's capture) gets the line."""
    out = sys.stdout
    with _LOCK:
        out.write(line + "\n")
        out.flush()
