"""One display process per panel (`omni.app.sink_lock`): the newest receiver takes the panel's lock, stopping the
receiver that held it. Every process here is a fake: nothing real is signalled."""

from __future__ import annotations

import ast
import os
import signal
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Callable

import pytest

from omni.app import receiver, sink_lock
from omni.app.sink_lock import (
    GRACE,
    POLL,
    STOP_SIGNALS,
    LockFile,
    PanelUnavailable,
    ProcessInfo,
    Stopped,
    SystemHost,
    Takeover,
    open_lock,
    stop,
    take_panel,
)

ME = 4000
SINK = ("python3", "omni/board_frame_sink.py")


@dataclass
class FakeProcess:
    """A process the fake host knows: its command line, its start, and the lock it holds until it exits."""

    argv: tuple[str, ...]
    started: int
    lock: LockFile | None = None
    honors: frozenset[signal.Signals] = frozenset({signal.SIGTERM, signal.SIGKILL})  # the signals that end it


@dataclass
class FakeHost:
    """Processes, signals and a clock, all pretend: a sleep moves the clock and runs what was due by then."""

    processes: dict[int, FakeProcess]
    now: float = 0.0
    kills: list[tuple[float, int, signal.Signals]] = field(default_factory=list)
    due: list[tuple[float, Callable[[], None]]] = field(default_factory=list)

    def process(self, pid: int) -> ProcessInfo | None:
        known = self.processes.get(pid)
        return ProcessInfo(known.argv, known.started) if known is not None else None

    def kill(self, pid: int, sig: signal.Signals) -> None:
        self.kills.append((self.now, pid, sig))
        known = self.processes.get(pid)
        if known is not None and sig in known.honors:
            self.exit(pid)

    def exit(self, pid: int) -> None:
        """The process ends, letting go of its lock."""
        gone = self.processes.pop(pid)
        if gone.lock is not None:
            gone.lock.close()

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for at, action in [entry for entry in self.due if entry[0] <= self.now]:
            self.due.remove((at, action))
            action()

    def at(self, when: float, action: Callable[[], None]) -> None:
        self.due.append((when, action))


def _path(tmp_path: Path) -> str:
    return str(tmp_path / "omni-board-sink.lock")


def _held(tmp_path: Path, pid: int | None) -> LockFile:
    """The lock, held by another open of the file, as another receiver holds it; with ``pid`` written, if any."""
    other = LockFile(_path(tmp_path))
    assert other.acquire(pid or 0)
    if pid is None:
        Path(_path(tmp_path)).write_text("")
    return other


def _host(*others: tuple[int, FakeProcess]) -> FakeHost:
    return FakeHost({ME: FakeProcess(SINK, started=500), **dict(others)})


# The lock file.


def test_the_lock_is_one_holder_s_at_a_time_and_its_file_names_the_holder(tmp_path: Path) -> None:
    first, second = LockFile(_path(tmp_path)), LockFile(_path(tmp_path))
    assert first.holder() is None  # a new file names no one
    assert first.acquire(17) and first.holder() == 17
    assert not second.acquire(18) and second.holder() == 17  # opening it again leaves the holder's pid
    first.close()
    assert second.acquire(18) and Path(_path(tmp_path)).read_text() == "18\n"
    Path(_path(tmp_path)).write_text("garbage")
    assert second.holder() is None


def test_the_lock_file_is_one_path_and_a_board_that_can_t_open_it_says_why_and_locks_nothing_else(
    tmp_path: Path,
) -> None:
    assert sink_lock.LOCK_PATH == "/run/lock/omni-board-sink.lock"
    missing = str(tmp_path / "no-such-dir" / "omni-board-sink.lock")
    with pytest.raises(PanelUnavailable, match="can't open the panel's lock file .*no-such-dir.* won't start"):
        open_lock(missing)
    assert list(tmp_path.iterdir()) == []  # it locked no other file instead
    assert open_lock(_path(tmp_path)).path == _path(tmp_path)


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens a read-only file for writing anyway")
def test_two_callers_with_different_access_never_both_hold_the_panel_s_lock(tmp_path: Path) -> None:
    privileged = open_lock(_path(tmp_path))
    assert privileged.acquire(111)
    os.chmod(_path(tmp_path), 0o444)  # as root's 0644 file looks to the board's own user
    with pytest.raises(PanelUnavailable, match="Permission denied"):
        open_lock(_path(tmp_path))
    assert privileged.holder() == 111 and list(tmp_path.iterdir()) == [Path(_path(tmp_path))]


def test_the_lock_file_is_never_opened_through_a_link(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.write_text("keep me")
    Path(_path(tmp_path)).symlink_to(target)
    with pytest.raises(PanelUnavailable):
        open_lock(_path(tmp_path))
    assert target.read_text() == "keep me"


# Taking the panel.


def test_a_free_lock_is_taken_at_once_and_nothing_is_signalled(tmp_path: Path) -> None:
    host = _host()
    lock = LockFile(_path(tmp_path))
    assert take_panel(lock, host, ME) == Takeover()
    assert host.kills == [] and host.now == 0.0 and lock.holder() == ME
    assert Takeover().line() is None


def test_a_stale_receiver_is_stopped_with_sigterm_and_its_lock_taken(tmp_path: Path) -> None:
    host = _host((100, FakeProcess(SINK, started=300, lock=_held(tmp_path, 100))))
    lock = LockFile(_path(tmp_path))
    takeover = take_panel(lock, host, ME)
    assert takeover == Takeover(100, signal.SIGTERM)
    assert host.kills == [(0.0, 100, signal.SIGTERM)] and lock.holder() == ME
    assert takeover.line() == "board_frame_sink: replaced pid 100\n"


def test_a_receiver_that_ignores_sigterm_gets_sigkill_after_the_grace(tmp_path: Path) -> None:
    stubborn = FakeProcess(SINK, started=300, lock=_held(tmp_path, 100), honors=frozenset({signal.SIGKILL}))
    host = _host((100, stubborn))
    lock = LockFile(_path(tmp_path))
    takeover = take_panel(lock, host, ME)
    assert takeover == Takeover(100, signal.SIGKILL)
    (_, _, first), (killed_at, _, second) = host.kills
    assert (first, second) == (signal.SIGTERM, signal.SIGKILL)
    assert GRACE <= killed_at < GRACE + 2 * POLL
    assert lock.holder() == ME
    assert takeover.line() == "board_frame_sink: replaced pid 100 with SIGKILL, as it ignored SIGTERM\n"


def test_a_holder_that_outlasts_sigkill_keeps_the_panel_and_this_receiver_gives_up(tmp_path: Path) -> None:
    stuck = FakeProcess(SINK, started=300, lock=_held(tmp_path, 100), honors=frozenset())
    host = _host((100, stuck))
    with pytest.raises(PanelUnavailable, match="pid 100 still holds the panel's lock after SIGKILL"):
        take_panel(LockFile(_path(tmp_path)), host, ME)
    assert [sig for _, _, sig in host.kills] == [signal.SIGTERM, signal.SIGKILL]
    assert host.now >= 2 * GRACE


def test_a_pid_that_isn_t_a_receiver_is_never_signalled(tmp_path: Path) -> None:
    host = _host((100, FakeProcess(("bash", "-c", "sudo python3 omni/board_frame_sink.py"), started=300)))
    _held(tmp_path, 100)
    with pytest.raises(PanelUnavailable, match="held by pid 100, which isn't a board_frame_sink.py"):
        take_panel(LockFile(_path(tmp_path)), host, ME)
    assert host.kills == [] and GRACE <= host.now < GRACE + 2 * POLL


def test_a_holder_that_writes_no_pid_is_waited_for_then_given_up_on(tmp_path: Path) -> None:
    host = _host()
    _held(tmp_path, None)
    with pytest.raises(PanelUnavailable, match="held by a process that wrote no pid"):
        take_panel(LockFile(_path(tmp_path)), host, ME)
    assert host.kills == []


def test_a_receiver_just_starting_is_stopped_once_its_pid_is_written(tmp_path: Path) -> None:
    starting = _held(tmp_path, None)  # it holds the lock, and hasn't written its pid yet
    host = _host((100, FakeProcess(SINK, started=300, lock=starting)))

    def write_pid() -> None:
        Path(_path(tmp_path)).write_text("100\n")

    host.at(0.5, write_pid)
    assert take_panel(LockFile(_path(tmp_path)), host, ME) == Takeover(100, signal.SIGTERM)
    assert [(pid, sig) for _, pid, sig in host.kills] == [(100, signal.SIGTERM)] and host.kills[0][0] >= 0.5


def test_a_holder_that_ends_on_its_own_leaves_nothing_replaced(tmp_path: Path) -> None:
    leaving = _held(tmp_path, 999)  # a pid the host doesn't know: it has gone, and its lock goes next
    host = _host()
    host.at(0.2, leaving.close)
    assert take_panel(LockFile(_path(tmp_path)), host, ME) == Takeover()
    assert host.kills == []


def test_a_newer_receiver_keeps_the_panel_and_this_one_gives_way(tmp_path: Path) -> None:
    host = _host((100, FakeProcess(SINK, started=900, lock=_held(tmp_path, 100))))
    with pytest.raises(PanelUnavailable, match="a newer receiver, pid 100, has the panel"):
        take_panel(LockFile(_path(tmp_path)), host, ME)
    assert host.kills == []


def test_a_receiver_that_takes_the_lock_while_this_one_waits_is_stopped_in_turn(tmp_path: Path) -> None:
    older = FakeProcess(SINK, started=300, lock=_held(tmp_path, 100), honors=frozenset())
    host = _host((100, older), (200, FakeProcess(SINK, started=400)))

    def hand_over() -> None:  # the first holder goes, and another older receiver gets there first
        host.exit(100)
        host.processes[200].lock = _held(tmp_path, 200)

    host.at(1.0, hand_over)
    assert take_panel(LockFile(_path(tmp_path)), host, ME) == Takeover(200, signal.SIGTERM)
    assert [(pid, sig) for _, pid, sig in host.kills] == [(100, signal.SIGTERM), (200, signal.SIGTERM)]


# What the host says.


def test_the_host_reads_a_process_s_command_line_and_start_from_proc(tmp_path: Path) -> None:
    entry = tmp_path / "123"
    entry.mkdir()
    (entry / "cmdline").write_bytes(b"python3\0omni/board_frame_sink.py\0--brightness\x0050\0")
    fields = ["S"] + [str(n) for n in range(4, 22)] + ["98765", "0"]  # field 22, the start, is 98765
    (entry / "stat").write_bytes(b"123 (odd) name) " + " ".join(fields).encode())
    host = SystemHost(proc=str(tmp_path))
    assert host.process(123) == ProcessInfo(("python3", "omni/board_frame_sink.py", "--brightness", "50"), 98765)
    assert host.process(124) is None  # gone


def test_the_host_signals_through_its_kill_and_lets_a_process_that_has_gone_be() -> None:
    sent: list[tuple[int, int]] = []

    def kill(pid: int, sig: int) -> None:
        if pid == 2:
            raise ProcessLookupError(pid)
        sent.append((pid, sig))

    host = SystemHost(kill=kill)
    host.kill(1, signal.SIGTERM)
    host.kill(2, signal.SIGKILL)
    assert sent == [(1, signal.SIGTERM)]
    before = host.monotonic()
    host.sleep(0)
    assert host.monotonic() >= before


@pytest.mark.parametrize(
    ("argv", "is_sink"),
    [
        (SINK, True),
        (("/usr/bin/python3.9", "/home/admin/omni/board_frame_sink.py", "--brightness", "50"), True),
        (("python3", "-u", "./board_frame_sink.py"), True),
        (("sudo", "python3", "omni/board_frame_sink.py"), False),  # sudo's own process: the sink is its child
        (("bash", "-c", "sudo python3 omni/board_frame_sink.py"), False),
        (("nano", "board_frame_sink.py"), False),
        (("python3", "board_frame_sink.py.bak-20261116"), False),
        (("python3",), False),
        ((), False),  # a kernel thread, or a process on its way out
    ],
)
def test_a_receiver_is_a_python_running_the_sink(argv: tuple[str, ...], is_sink: bool) -> None:
    assert ProcessInfo(argv, 1).is_sink is is_sink


# Stopping.


def test_sigterm_and_sighup_stop_the_receiver_wherever_it_waits() -> None:
    assert STOP_SIGNALS == (signal.SIGTERM, signal.SIGHUP)
    with pytest.raises(Stopped) as stopped:
        stop(signal.SIGTERM, None)
    assert stopped.value.by is signal.SIGTERM and str(stopped.value) == "SIGTERM"


# The board's Python.


@pytest.mark.parametrize("module", [receiver, sink_lock])
def test_a_module_the_board_loads_by_path_is_python_3_9_and_needs_only_the_standard_library(module: ModuleType) -> None:
    tree = ast.parse(Path(str(module.__file__)).read_text(), feature_version=(3, 9))
    imported = {
        alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    }
    imported |= {
        node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
    }
    assert imported and imported <= set(sys.stdlib_module_names) | {"__future__"}
    newer = {"slots", "kw_only"}  # dataclass options Python 3.9 doesn't have
    assert not [node.arg for node in ast.walk(tree) if isinstance(node, ast.keyword) and node.arg in newer]
