"""The shared app's own log: its output pointed at ``app.log`` in a folder stamped before the first byte, a new folder
every day, and the launch flags that ask for it.

The tests point a spare file descriptor, never the test run's own stdout or stderr, and flush nothing of Python's,
and every log root is a temporary folder of the test's own.
"""

from __future__ import annotations

import errno
import functools
import json
import os
import threading
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from omni.app.__main__ import _log_args, _open_log, _parse_args
from omni.app.app_log import APP_LOG_FILE, ROTATE_EVERY, AppLog, _flush_streams, log_folder
from omni.app.expiry import EXPIRY_ROOTS, SHARED_LOGS, ExpirySweeper, contained, expire
from omni.core.clock import FakeClock
from omni.providers.rights import RETENTION_FILE, DataSource, read_stamp, stamp_recording

T = datetime(2026, 12, 13, 20, 0, 5, tzinfo=timezone.utc)


@pytest.fixture
def spare(tmp_path: Path) -> Iterator[int]:
    """A descriptor of the test's own, for the log to take over."""
    fd = os.open(tmp_path / "before", os.O_WRONLY | os.O_CREAT)
    yield fd
    os.close(fd)


def _log(root: Path, clock: FakeClock, fd: int, said: list[str], **options: object) -> AppLog:
    def say(line: str) -> None:
        said.append(line)
        os.write(fd, f"{line}\n".encode())

    return AppLog(root, clock, say=say, fds=(fd,), flush=lambda: None, **options)  # type: ignore[arg-type]


def test_a_folder_is_named_for_the_utc_instant_it_opened() -> None:
    later = T.astimezone(timezone(timedelta(hours=-7)))
    assert log_folder(Path("logs"), later) == Path("logs") / "2026-12-13T200005Z"
    assert ROTATE_EVERY == timedelta(days=1)


def test_the_log_is_stamped_before_its_first_byte_and_takes_the_output(
    tmp_path: Path, spare: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    said: list[str] = []
    stamps: list[bool] = []
    log = _log(tmp_path / "shared", FakeClock(T), spare, said, stamped=True)
    real_open = os.open

    def opening(path: Path, flags: int, mode: int = 0o777) -> int:  # the stamp is there before the log is
        if Path(path).name == APP_LOG_FILE:
            stamps.append((Path(path).parent / RETENTION_FILE).is_file())
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", opening)
    path = log.open()
    monkeypatch.undo()
    assert path == tmp_path / "shared" / "2026-12-13T200005Z" / APP_LOG_FILE
    assert stamps == [True]
    os.write(spare, b"refresh 20:00:05 in 0.4s: source fresh | next 20:00:15\n")
    assert path.read_text() == (
        f"omni.app: this log is {path}, deleted by 2026-12-20\n"
        "refresh 20:00:05 in 0.4s: source fresh | next 20:00:15\n"
    )
    assert (tmp_path / "before").read_text() == ""  # the old output has nothing more
    stamp = read_stamp(path.parent)
    assert stamp is not None and stamp == log.stamp and log.path == path
    assert json.loads((path.parent / RETENTION_FILE).read_text())["source"] == "nflmeta"
    assert path.stat().st_mode & 0o777 == 0o644


def test_a_log_without_nfl_isn_t_stamped(tmp_path: Path, spare: int) -> None:
    said: list[str] = []
    log = _log(tmp_path / "shared", FakeClock(T), spare, said, stamped=False)
    path = log.open()
    assert said == [f"omni.app: this log is {path}, not stamped"]
    assert log.stamp is None and not (path.parent / RETENTION_FILE).exists()


def test_stopping_waits_for_the_mover_and_a_log_never_started_stops_at_once(tmp_path: Path, spare: int) -> None:
    log = _log(tmp_path / "shared", FakeClock(T), spare, [], stamped=False)
    log.stop()  # never started: nothing to wait for
    running = _log(tmp_path / "shared", FakeClock(T), spare, [], stamped=False, every=timedelta(hours=1))
    running.start()
    assert running._thread.is_alive()
    running.stop()
    assert not running._thread.is_alive() and running.path is None  # stopped before its first move


def test_the_real_flush_flushes_python_s_streams_before_a_move(capsys: pytest.CaptureFixture[str]) -> None:
    print("buffered", end="")
    _flush_streams()
    assert capsys.readouterr().out == "buffered"


def test_a_rotation_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        AppLog(tmp_path, FakeClock(T), stamped=True, say=print, every=timedelta(0))


def test_the_log_moves_to_a_new_folder_on_its_cadence_until_stopped(tmp_path: Path, spare: int) -> None:
    said: list[str] = []
    clock = FakeClock(T)
    moved = threading.Event()
    log = _log(tmp_path / "shared", clock, spare, said, stamped=True, every=timedelta(milliseconds=5))
    first = log.open()
    clock.current = T + timedelta(days=1)

    def say(line: str) -> None:  # one move, then stop
        said.append(line)
        log._stopped.set()
        moved.set()

    log._say = say
    log.start()
    assert moved.wait(5)
    log.stop()
    second = tmp_path / "shared" / "2026-12-14T200005Z" / APP_LOG_FILE
    assert said[-1] == f"omni.app: this log is {second}, deleted by 2026-12-21"
    assert log.path == second and first.parent.is_dir()
    os.write(spare, b"after\n")
    assert second.read_text() == "after\n" and "after" not in first.read_text()


def test_a_move_that_fails_keeps_the_log_where_it_was(tmp_path: Path, spare: int) -> None:
    said: list[str] = []
    clock = FakeClock(T)
    log = _log(tmp_path / "shared", clock, spare, said, stamped=False, every=timedelta(milliseconds=5))
    first = log.open()
    blocked = tmp_path / "shared" / "2026-12-14T200005Z"
    blocked.write_text("a file where the folder would go")
    clock.current = T + timedelta(days=1)
    told = threading.Event()

    def say(line: str) -> None:
        said.append(line)
        log._stopped.set()
        told.set()

    log._say = say
    log.start()
    assert told.wait(5)
    log.stop()
    assert said[-1] == "omni.app: couldn't move the log to a new folder (FileExistsError); kept it here"
    assert log.path == first


def _full(line: str) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def test_a_full_disk_never_ends_the_mover_though_it_can_t_say_what_it_did(tmp_path: Path, spare: int) -> None:
    clock = FakeClock(T)
    said: list[str] = []
    failed_twice, moved = threading.Event(), threading.Event()
    failure = "omni.app: couldn't move the log to a new folder (FileExistsError); kept it here"

    def say(line: str) -> None:  # every line is lost to the full disk
        said.append(line)
        if said.count(failure) >= 2:
            failed_twice.set()
        if line.endswith(f"{APP_LOG_FILE}, not stamped") and len(said) > 1:
            moved.set()
        _full(line)

    log = AppLog(
        tmp_path / "shared",
        clock,
        stamped=False,
        say=say,
        fds=(spare,),
        flush=lambda: None,
        every=timedelta(milliseconds=5),
    )
    first = log.open()  # the move is made, though its line is lost
    assert log.path == first and said == [f"omni.app: this log is {first}, not stamped"]
    blocked = log_folder(tmp_path / "shared", T + timedelta(days=1))
    blocked.write_text("a file where the folder would go")
    clock.current = T + timedelta(days=1)
    log.start()
    assert failed_twice.wait(5)  # a move failed, its line was lost, and the mover tried again
    blocked.unlink()
    assert moved.wait(5)
    log.stop()
    assert log.path == blocked / APP_LOG_FILE


def test_a_log_that_can_t_be_opened_leaves_the_output_alone(tmp_path: Path, spare: int) -> None:
    log = _log(tmp_path / "shared", FakeClock(T), spare, [], stamped=False)
    folder = log_folder(tmp_path / "shared", T)
    (folder / APP_LOG_FILE).mkdir(parents=True)
    with pytest.raises(IsADirectoryError):
        log.open()
    assert log.path is None
    os.write(spare, b"still here\n")
    assert (tmp_path / "before").read_text() == "still here\n"


# --- the launch ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ([], (None, False)),
        (["--log-dir", "build/logs/shared"], (Path("build/logs/shared"), False)),  # MLB alone by default
        (["--log-dir", "x", "--leagues", "nfl,nba", "--favorite", "nfl:CAR"], (Path("x"), True)),
        (["--leagues=nba", "--log-dir=x"], (Path("x"), False)),
        (["--log-dir", "x", "--leagues", "nfl,xfl"], (Path("x"), True)),  # unreadable: stamped all the same
        (["--log-dir", "x", "--leagues", ","], (Path("x"), True)),
    ],
)
def test_the_launch_names_the_log_s_root_and_whether_it_s_stamped(
    argv: list[str], expected: tuple[Path | None, bool]
) -> None:
    assert _log_args(argv) == expected


def test_the_full_parse_takes_the_log_s_root_too() -> None:
    quad = ["--profile", "quad_128x64"]
    assert _parse_args([*quad, "--log-dir", "build/logs/shared"]).log_dir == Path("build/logs/shared")
    assert _parse_args(quad).log_dir is None


def test_the_log_s_root_is_the_sweep_s_or_a_folder_in_it_however_it_s_spelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert SHARED_LOGS in EXPIRY_ROOTS
    managed = tmp_path / "build" / "logs" / "shared"
    managed.mkdir(parents=True)
    resolved = managed.resolve()
    assert contained(managed, managed) == resolved
    assert contained(tmp_path / "build" / "x" / ".." / "logs" / "shared" / "night", managed) == resolved / "night"
    monkeypatch.chdir(tmp_path)
    assert contained(Path("build/logs/shared"), managed) == resolved  # from the working directory
    Path("into").symlink_to(managed, target_is_directory=True)
    assert contained(Path("into"), managed) == resolved  # a link into it
    assert contained(Path("into") / "night", managed) == resolved / "night"


def _paths(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


class _Sweeps:
    """The sweeper's sweep, noting what each pass found under its roots before it swept them."""

    def __init__(
        self, sweep: Callable[[Iterable[Path], datetime, Callable[[str], None]], object] | None = None
    ) -> None:
        self.found: list[list[str]] = []
        self._sweep = sweep

    def __call__(self, roots: Iterable[Path], now: datetime, log: Callable[[str], None]) -> None:
        roots = tuple(roots)
        self.found.append([name for root in roots for name in _paths(root)])
        if self._sweep is not None:
            self._sweep(roots, now, log)


def _refused(tmp_path: Path, spelled: str) -> Path:
    """A ``--log-dir`` that lies outside ``build/logs/shared`` under ``tmp_path``, spelled as ``spelled`` says."""
    shared = tmp_path / "build" / "logs" / "shared"
    if spelled == "renamed":
        return tmp_path / "build" / "logs" / "shared-old"
    if spelled == "climbs out":
        return shared / ".." / ".." / "elsewhere"
    if spelled == "links out":
        (tmp_path / "elsewhere").mkdir()
        (shared / "night").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
        return shared / "night"
    if spelled == "relative, from elsewhere":
        (tmp_path / "other").mkdir()
        os.chdir(tmp_path / "other")
        return Path("build/logs/shared")
    (shared / "loop").symlink_to(shared / "loop")  # a link that loops
    return shared / "loop"


@pytest.mark.parametrize("spelled", ["renamed", "climbs out", "links out", "relative, from elsewhere", "loops"])
def test_a_log_root_outside_the_sweep_s_is_refused_before_anything_is_opened_or_swept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spelled: str
) -> None:
    managed = tmp_path / "build" / "logs" / "shared"
    managed.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    given = _refused(tmp_path, spelled)
    before = _paths(tmp_path)
    made: list[Path] = []
    sweeps = _Sweeps()
    sweeper = ExpirySweeper(FakeClock(T), print, roots=(managed,), sweep=sweeps)

    def make_log(root: Path) -> AppLog:
        made.append(root)
        raise AssertionError("a refused root's log is never made")

    with pytest.raises(ValueError) as refused:
        _open_log(given, sweeper, make_log, managed=managed)
    assert made == [] and sweeps.found == [] and _paths(tmp_path) == before  # nothing opened, swept or made
    why = str(refused.value)
    assert why.startswith(f"--log-dir {given} ") and why.endswith(f"so none was opened. Use --log-dir {managed}")
    if spelled == "loops":
        assert "can't be resolved (RuntimeError), so it isn't inside" in why
    else:
        assert f"is {given.resolve()}, outside {managed}, the root the expiry sweep covers" in why


def test_without_a_log_root_the_sweep_still_runs_at_once(tmp_path: Path) -> None:
    sweeps = _Sweeps()
    sweeper = ExpirySweeper(FakeClock(T), print, roots=(tmp_path,), every=timedelta(hours=1), sweep=sweeps)
    assert _open_log(None, sweeper, lambda root: pytest.fail("no log is made"), managed=tmp_path) is None
    sweeper.stop()
    assert len(sweeps.found) == 2  # the start's sweep and the exit's


def test_a_restart_opens_its_log_first_then_sweeps_what_came_due_while_it_was_down(
    tmp_path: Path, spare: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    managed = tmp_path / "build" / "logs" / "shared"
    previous = managed / "2026-12-05T200005Z"  # the last run's, stamped eight days back
    stamp_recording(previous, DataSource.NFLMETA, T - timedelta(days=8))
    (previous / APP_LOG_FILE).write_text("up 20:00:06: invented line\n")
    unstamped = managed / "2026-12-04T200005Z"  # a run's whose stamp was renamed
    unstamped.mkdir()
    (unstamped / APP_LOG_FILE).write_text("up 20:00:06: invented line\n")
    (unstamped / "RETENTION.json.bak").write_text("{}")
    lines: list[str] = []
    sweep = functools.partial(expire, miners={}, sources={managed: DataSource.NFLMETA})
    sweeps = _Sweeps(sweep)
    clock = FakeClock(T)
    sweeper = ExpirySweeper(clock, lines.append, roots=(managed,), every=timedelta(hours=1), sweep=sweeps)
    said: list[str] = []
    monkeypatch.chdir(tmp_path)
    app_log = _open_log(
        Path("build/logs/shared"),
        sweeper,
        lambda root: _log(root, clock, spare, said, stamped=True, every=timedelta(hours=1)),
        managed=managed,
    )
    assert app_log is not None and app_log.path is not None
    app_log.stop()
    sweeper.stop()
    new = app_log.path.parent
    assert new == managed.resolve() / "2026-12-13T200005Z"
    assert sweeps.found[0][:2] == ["2026-12-04T200005Z", "2026-12-04T200005Z/RETENTION.json.bak"]
    assert "2026-12-13T200005Z/app.log" in sweeps.found[0]  # the log was open before the first sweep
    assert not previous.exists() and not unstamped.exists() and new.is_dir()
    assert lines == [
        f"expiry under {managed}: 2026-12-04T200005Z  nflmeta  unstamped, dated by its name; deleted:"
        " due 2026-12-11 20:00 UTC; no miner",
        f"expiry under {managed}: 2026-12-05T200005Z  nflmeta  deleted: due 2026-12-12 20:00 UTC; no miner",
        f"expiry under {managed}: found 1 unstamped with no stamp to read: 1 dated by name, 0 undated, 0 left by hand",
    ]
