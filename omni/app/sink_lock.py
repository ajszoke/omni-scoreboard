"""One display process per panel: a starting receiver takes the panel's lock, stopping the receiver that held it.

Two receivers (`tools/board_frame_sink.py`) driving one panel at once garble it: each one's refresh thread drives
the same pins. That happens when the app's SSH link dies without the board noticing (the dev machine sleeps, and
sshd sends no keepalives), so the old receiver keeps running, and the app's restart starts another beside it.

So a receiver takes an exclusive lock (`fcntl.flock`) before it opens the matrix, and writes its pid into the
lock file. A receiver that finds the lock held reads that pid, checks that it is a receiver (a Python running
``board_frame_sink.py``, by ``/proc/<pid>/cmdline``), and stops it: SIGTERM, which a receiver answers by blanking
the panel and exiting, then SIGKILL if it still holds the lock `GRACE` later. The newest receiver wins, since the
app is the only launcher and a newer launch means the older one is stale. A receiver that started *after* this one
keeps the panel, and this one gives way: so even two receivers waiting on a third settle on the newest. A lock held
by anything that isn't a receiver is never signalled: the receiver gives up instead.

The lock is one file, `LOCK_PATH`, for every receiver. One that can't open it (it isn't running as root, say, and
the file is root's) gives up rather than lock a file of its own: two receivers holding locks on different files
would both drive the panel.

Like `omni.app.receiver`, the tool loads this file by its path under the board's system Python (3.9), not as part
of the ``omni`` package: so it uses the standard library only, and Python 3.9's language. That's why its
dataclasses aren't slotted. The process operations (`Host`) are injected, so the tests signal nothing real.
"""

from __future__ import annotations

import fcntl
import os
import signal
import time
from dataclasses import dataclass
from typing import Callable, Optional, Protocol, Tuple

__all__ = [
    "GRACE",
    "LOCK_PATH",
    "POLL",
    "SINK_SCRIPT",
    "STOP_SIGNALS",
    "Host",
    "LockFile",
    "PanelUnavailable",
    "ProcessInfo",
    "Stopped",
    "SystemHost",
    "Takeover",
    "open_lock",
    "stop",
    "take_panel",
]

LOCK_PATH = "/run/lock/omni-board-sink.lock"  # the panel's lock, the same file for every receiver
SINK_SCRIPT = "board_frame_sink.py"
GRACE = 3.0  # seconds a stopped receiver has to let go of the lock, after SIGTERM and again after SIGKILL
POLL = 0.05  # seconds between looks at the lock
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP)  # what a receiver answers by blanking the panel and exiting


class PanelUnavailable(RuntimeError):
    """The receiver can't have the panel: a newer receiver has it, or its holder can't or mustn't be stopped."""


class Stopped(Exception):
    """A signal asked the receiver to stop: it blanks the panel and exits."""

    def __init__(self, by: signal.Signals) -> None:
        super().__init__(by.name)
        self.by = by


def stop(signum: int, frame: object) -> None:
    """The handler for `STOP_SIGNALS`: it raises `Stopped` in the main thread, wherever it is waiting."""
    raise Stopped(signal.Signals(signum))


@dataclass(frozen=True)
class ProcessInfo:
    """What the host says of a running process: its command line, and when it started (in clock ticks since boot)."""

    argv: Tuple[str, ...]
    started: int

    @property
    def is_sink(self) -> bool:
        """Whether it is a receiver: a Python whose arguments name ``board_frame_sink.py``."""
        if not self.argv or not os.path.basename(self.argv[0]).startswith("python"):
            return False
        return any(os.path.basename(arg) == SINK_SCRIPT for arg in self.argv[1:])


class Host(Protocol):
    """The process operations the takeover needs."""

    def process(self, pid: int) -> Optional[ProcessInfo]: ...

    def kill(self, pid: int, sig: signal.Signals) -> None: ...

    def monotonic(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class SystemHost:
    """The board's processes, read from ``/proc`` and signalled with `os.kill`."""

    def __init__(self, proc: str = "/proc", kill: Callable[[int, int], None] = os.kill) -> None:
        self._proc = proc
        self._kill = kill

    def process(self, pid: int) -> Optional[ProcessInfo]:
        """The process ``pid``; None once it has gone."""
        try:
            with open(os.path.join(self._proc, str(pid), "cmdline"), "rb") as file:
                cmdline = file.read()
            with open(os.path.join(self._proc, str(pid), "stat"), "rb") as file:
                stat = file.read()
        except OSError:
            return None
        argv = tuple(arg.decode("utf-8", "replace") for arg in cmdline.split(b"\0") if arg)
        # The name in parentheses may hold spaces or parentheses itself; the fields after it don't. The start time
        # is field 22, the 20th after the name.
        started = int(stat.rsplit(b")", 1)[1].split()[19])
        return ProcessInfo(argv, started)

    def kill(self, pid: int, sig: signal.Signals) -> None:
        """Signal ``pid``; one that has just gone is let be."""
        try:
            self._kill(pid, sig)
        except ProcessLookupError:
            pass

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class LockFile:
    """The panel's lock file, open. Its lock is the panel; its contents are the pid of the receiver holding it."""

    def __init__(self, path: str) -> None:
        self.path = path
        # Opened without truncating, so the holder's pid survives until the lock is ours; never through a link.
        self._fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o644)

    def acquire(self, pid: int) -> bool:
        """Take the lock if it's free, without waiting, and write ``pid`` into the file; whether it was free."""
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        os.ftruncate(self._fd, 0)
        os.pwrite(self._fd, f"{pid}\n".encode("ascii"), 0)
        return True

    def holder(self) -> Optional[int]:
        """The pid written in the file; None while there's none (a holder just starting hasn't written it yet)."""
        text = os.pread(self._fd, 32, 0).decode("ascii", "replace").strip()
        return int(text) if text.isdigit() else None

    def close(self) -> None:
        """Close the file, which lets go of the lock."""
        os.close(self._fd)


def open_lock(path: str = LOCK_PATH) -> LockFile:
    """The panel's lock file at ``path``, open for writing. Raises `PanelUnavailable` if it can't be opened: the
    receiver locks no other file instead."""
    try:
        return LockFile(path)
    except OSError as exc:
        raise PanelUnavailable(
            f"can't open the panel's lock file {path} ({exc.strerror}): every sink locks that one file, so this one"
            " won't start without it (a sink runs as root)"
        ) from None


@dataclass(frozen=True)
class Takeover:
    """How the receiver came to hold the panel: from no one, or from the receiver it stopped, and with which
    signal."""

    replaced: Optional[int] = None  # the receiver it stopped
    by: Optional[signal.Signals] = None  # the last signal that receiver got: SIGKILL if it ignored SIGTERM

    def line(self) -> Optional[str]:
        """What the receiver logs about it; None when it stopped no one."""
        if self.replaced is None or self.by is None:
            return None
        how = "" if self.by is signal.SIGTERM else f" with {self.by.name}, as it ignored SIGTERM"
        return f"board_frame_sink: replaced pid {self.replaced}{how}\n"


def take_panel(lock: LockFile, host: Host, me: int, *, grace: float = GRACE, poll: float = POLL) -> Takeover:
    """Hold ``lock`` for the receiver ``me``, stopping the receiver that holds it: SIGTERM, then SIGKILL if it
    still holds it ``grace`` later. Raises `PanelUnavailable` if a newer receiver holds it, if its holder outlasts the
    SIGKILL by ``grace``, or if its holder isn't a receiver (or writes no pid) for ``grace``.

    It looks again every ``poll``, and a holder that changes while it waits (one more receiver got there first)
    is stopped in turn, unless it is newer than ``me``.
    """
    mine = host.process(me)
    target: Optional[int] = None  # the receiver sent SIGTERM
    sent: Optional[signal.Signals] = None  # the last signal sent to it
    deadline = host.monotonic() + grace
    while not lock.acquire(me):
        pid = lock.holder()
        holder = host.process(pid) if pid is not None else None
        if pid is not None and holder is not None and holder.is_sink and pid != target:
            if mine is not None and holder.started > mine.started:
                raise PanelUnavailable(f"a newer receiver, pid {pid}, has the panel")
            target, sent = pid, signal.SIGTERM
            host.kill(target, sent)
            deadline = host.monotonic() + grace
        elif host.monotonic() >= deadline:
            if pid is None or holder is None or not holder.is_sink:
                who = f"pid {pid}" if pid is not None else "a process that wrote no pid"
                raise PanelUnavailable(f"the panel's lock is held by {who}, which isn't a {SINK_SCRIPT}")
            if sent is signal.SIGKILL:
                raise PanelUnavailable(f"pid {pid} still holds the panel's lock after SIGKILL")
            sent = signal.SIGKILL
            host.kill(pid, sent)
            deadline = host.monotonic() + grace
        host.sleep(poll)
    return Takeover(target, sent)
