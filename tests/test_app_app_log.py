"""The shared app's own log: its output pointed at ``app.log`` in a folder stamped before the first byte, a new folder
every day, and the launch flags that ask for it.

The tests point a spare file descriptor, never the test run's own stdout or stderr, and flush nothing of Python's.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from omni.app.__main__ import _log_args, _parse_args, _swept
from omni.app.app_log import APP_LOG_FILE, ROTATE_EVERY, AppLog, _flush_streams, log_folder
from omni.app.expiry import EXPIRY_ROOTS, SHARED_LOGS
from omni.core.clock import FakeClock
from omni.providers.rights import RETENTION_FILE, read_stamp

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


def test_the_sweep_covers_the_shared_root_however_it_s_spelled(tmp_path: Path) -> None:
    assert SHARED_LOGS in EXPIRY_ROOTS and _swept(SHARED_LOGS)
    assert _swept(tmp_path / "a" / ".." / "shared", roots=(tmp_path / "shared",))
    assert not _swept(tmp_path / "elsewhere", roots=(tmp_path / "shared",))
