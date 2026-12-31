"""The shared app's own log, kept only in folders stamped to expire.

The shared app (``python -m omni.app``) logs every refresh and every change on the board to stdout. Its lines name
NFLMeta's games and plays by NFLMeta's ids, with the time of day, so read in order they retell a game; the owner's
rule (2026-12-13) holds that a trail like that is a copy of NFLMeta's data, kept no longer than NFLMeta's 7-day
diagnosis window. A log appended to one file for good would keep it forever.

So with ``--log-dir`` the app writes its own log (`AppLog`): it makes a folder for the run under the root,
``<UTC timestamp>/``, stamps it to expire with NFLMeta's recordings (`omni.providers.rights.stamp_recording`) before
the first byte is written, when NFL is among the leagues, and points the process's stdout and stderr at
``app.log`` in it. Pointing the file descriptors, not just Python's streams, takes in everything the process and
its children write: every log line, a traceback, the display process's own complaints over SSH. Every day
(`ROTATE_EVERY`) it moves to a new folder, so no folder outlives its stamp while the app still writes to it; a move
that fails, or a line about it that can't be written, never stops the moves that follow. The root must be
``build/logs/shared/`` or a folder in it, the root the expiry sweep (`omni.app.expiry`) covers, which mines each
folder's counts before it deletes it (`omni.telemetry.shared_log_mine`); the launch refuses any other before this
opens anything. A run without NFL has nothing of NFLMeta's in its log, so its folders aren't stamped, and the sweep
dates them by their names.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

from omni.core.clock import Clock
from omni.core.log_line import try_log
from omni.providers.rights import DataSource, RetentionStamp, stamp_recording

__all__ = ["APP_LOG_FILE", "ROTATE_EVERY", "AppLog", "log_folder"]

APP_LOG_FILE = "app.log"
ROTATE_EVERY = timedelta(days=1)  # well inside the stamp's week, so the sweep never deletes the folder being written
_OUTPUT = (1, 2)  # stdout and stderr


def log_folder(root: Path, at: datetime) -> Path:
    """The folder for a log opened at ``at``: named for the UTC instant, so the folders sort as they were opened."""
    return root / f"{at.astimezone(timezone.utc):%Y-%m-%dT%H%M%SZ}"


def _flush_streams() -> None:
    sys.stdout.flush()
    sys.stderr.flush()


class AppLog:
    """The process's output, pointed at ``app.log`` in a folder of its own under ``root``, a new folder every
    ``every``. Each folder is stamped to expire with NFLMeta's recordings when ``stamped``.

    `open` moves the output now; `start` moves it again every ``every`` on a thread of its own until `stop`. Each
    move says where the log now is through ``say``, which writes to the new log. A move that fails keeps the log
    where it was, and says so by the failure's type; a line that can't be written (a full disk) is dropped, so the
    thread lives on to move the log again.
    """

    def __init__(
        self,
        root: Path,
        clock: Clock,
        *,
        stamped: bool,
        say: Callable[[str], None],
        every: timedelta = ROTATE_EVERY,
        fds: Sequence[int] = _OUTPUT,
        flush: Callable[[], None] = _flush_streams,
    ) -> None:
        if every <= timedelta(0):
            raise ValueError("a log's rotation must be positive")
        self._root = root
        self._clock = clock
        self._stamped = stamped
        self._say = say
        self._every = every
        self._fds = tuple(fds)
        self._flush = flush
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, name="app-log", daemon=True)
        self.path: Path | None = None  # the log being written
        self.stamp: RetentionStamp | None = None  # its folder's stamp; None when unstamped

    def open(self) -> Path:
        """Point the output at ``app.log`` in a new folder, stamped before its first byte: the log's path."""
        now = self._clock.now()
        folder = log_folder(self._root, now)
        stamp = stamp_recording(folder, DataSource.NFLMETA, now) if self._stamped else None
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / APP_LOG_FILE
        self._flush()  # what's buffered belongs to the log it was written for
        written = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            for fd in self._fds:
                os.dup2(written, fd)
        finally:
            os.close(written)
        self.path, self.stamp = path, stamp
        due = "not stamped" if stamp is None else f"deleted by {stamp.delete_by:%Y-%m-%d}"
        try_log(self._say, f"omni.app: this log is {path}, {due}")  # the move is made, whether or not this is written
        return path

    def start(self) -> None:
        """Move to a new folder every ``every`` until stopped."""
        self._thread.start()

    def stop(self) -> None:
        """Stop moving, waiting out a move under way."""
        self._stopped.set()
        if self._thread.is_alive():
            self._thread.join()

    def _run(self) -> None:
        while not self._stopped.wait(self._every.total_seconds()):
            try:
                self.open()
            except Exception as exc:  # the log stays where it is; the board carries on, and the next move tries again
                try_log(
                    self._say, f"omni.app: couldn't move the log to a new folder ({type(exc).__name__}); kept it here"
                )
