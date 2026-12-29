"""The shared app's expiry sweep: at start, on a steady cadence while it runs, and at exit, never stopping the board.

Each test gives the sweeper its clock, its roots and its sweep, so nothing here touches the checkout's own
``build/`` folders.
"""

from __future__ import annotations

import errno
import functools
import os
import threading
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from omni.app.app_log import APP_LOG_FILE
from omni.app.expiry import (
    NFLMETA_RUN_LOGS,
    ROOT_SOURCES,
    SHARED_LOGS,
    SWEEP_EVERY,
    ExpirySweeper,
    expire,
    held_by,
)
from omni.app.run_log import RUN_LOG_FILE
from omni.core.clock import FakeClock
from omni.providers.rights import RETENTION_FILE, DataSource, Mining, SweepAction, stamp_recording
from omni.telemetry.digest import MINED_FILE
from omni.telemetry.miners import NflMetaMiner
from tests.nflmeta_recording import PHRASE
from tests.test_telemetry_runner_log import NIGHT_ONE
from tests.test_telemetry_shared_log import LOG

NOW = datetime(2026, 11, 25, 21, 0, tzinfo=timezone.utc)
_SOON = 5.0  # seconds a test waits for the sweeper's thread before calling it stuck
_ROOTED = os.geteuid() == 0  # the superuser reads any folder, so one it can't read can't be made


def _full(line: str) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


class _Sweeps:
    """A sweep that notes what it was given, and fails when told to."""

    def __init__(self, *, failing: Iterable[int] = (), enough: int = 0) -> None:
        self.calls: list[tuple[tuple[Path, ...], datetime]] = []
        self.failing = frozenset(failing)
        self.enough = enough
        self.reached = threading.Event()

    def __call__(self, roots: Iterable[Path], now: datetime, log: Callable[[str], None]) -> None:
        self.calls.append((tuple(roots), now))
        if self.enough and len(self.calls) >= self.enough:
            self.reached.set()
        if len(self.calls) in self.failing:
            raise RuntimeError(f"PROVIDER PLAY TEXT: {PHRASE}")


def test_the_cadence_is_an_hour() -> None:
    assert SWEEP_EVERY == timedelta(hours=1)


def test_the_sweep_runs_as_the_app_starts_and_as_it_stops_mining_a_run_s_log_before_it_goes(
    tmp_path: Path,
) -> None:
    recordings, logs = tmp_path / "recordings", tmp_path / "logs"
    folder = logs / "2026-11-15-PIT-CIN"
    stamp_recording(folder, DataSource.NFLMETA, NOW - timedelta(days=10))
    (folder / RUN_LOG_FILE).write_text("\n".join(NIGHT_ONE) + "\n")
    telemetry = tmp_path / "telemetry"
    sweep = functools.partial(expire, miners={DataSource.NFLMETA: NflMetaMiner(telemetry)})
    lines: list[str] = []
    sweeper = ExpirySweeper(FakeClock(NOW), lines.append, roots=(recordings, logs), sweep=sweep)
    sweeper.start()
    assert not folder.exists()
    digest = telemetry / "nfl-runner" / "2026-11-15.json"
    assert lines == [
        f"expiry under {logs}: 2026-11-15-PIT-CIN  nflmeta  deleted: due 2026-11-22 21:00 UTC; mined to {digest}"
    ]
    assert PHRASE not in digest.read_text()
    assert sorted(path.name for path in digest.parent.iterdir()) == ["2026-11-15.json", "2026-11-15.md"]  # no log
    sweeper.stop()
    assert len(lines) == 1  # nothing more was due: the exit's sweep said nothing


def test_a_folder_the_sweep_couldn_t_delete_isn_t_counted_twice(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    folder = logs / "2026-11-15-PIT-CIN"
    stamp_recording(folder, DataSource.NFLMETA, NOW - timedelta(days=10))
    (folder / RUN_LOG_FILE).write_text("\n".join(NIGHT_ONE) + "\n")
    telemetry = tmp_path / "telemetry"
    miners = {DataSource.NFLMETA: NflMetaMiner(telemetry)}

    def refuse(path: Path) -> None:
        raise PermissionError(f"{PHRASE}: {path}")

    lines: list[str] = []
    expire((logs,), NOW, lines.append, miners=miners, remove=refuse)
    expire((logs,), NOW, lines.append, miners=miners, remove=refuse)
    digest = telemetry / "nfl-runner" / "2026-11-15.json"
    assert lines == [
        f"expiry under {logs}: 2026-11-15-PIT-CIN  nflmeta  not deleted (PermissionError): due 2026-11-22 21:00 UTC;"
        f" mined to {digest}",
        f"expiry under {logs}: 2026-11-15-PIT-CIN  nflmeta  not deleted (PermissionError): due 2026-11-22 21:00 UTC;"
        f" already mined to {folder / MINED_FILE}",
    ]
    assert '"mined": 1' in digest.read_text()


def test_the_sweep_runs_on_its_cadence_until_stopped_with_the_clock_s_time_and_the_roots() -> None:
    sweeps = _Sweeps(enough=4)
    roots = (Path("recordings"), Path("logs"))
    sweeper = ExpirySweeper(FakeClock(NOW), print, roots=roots, every=timedelta(milliseconds=1), sweep=sweeps)
    sweeper.start()
    assert sweeps.reached.wait(_SOON)  # the start's sweep, then the cadence's
    sweeper.stop()
    ran = len(sweeps.calls)
    assert ran >= 5 and set(sweeps.calls) == {(roots, NOW)}  # the exit's sweep, last
    sweeper.stop()  # stopped already: only the sweep
    assert len(sweeps.calls) == ran + 1


def test_a_sweep_that_fails_is_logged_by_its_type_and_the_next_one_still_runs() -> None:
    sweeps = _Sweeps(failing=(1, 2), enough=3)
    lines: list[str] = []
    sweeper = ExpirySweeper(FakeClock(NOW), lines.append, roots=(), every=timedelta(milliseconds=1), sweep=sweeps)
    sweeper.start()  # its own sweep fails, and it starts all the same
    assert sweeps.reached.wait(_SOON)
    sweeper.stop()
    failed = "expiry: the sweep failed (RuntimeError); the next one tries again"
    assert lines == [failed, failed]
    assert len(sweeps.calls) >= 4


def test_a_sweeper_stopped_without_starting_sweeps_once() -> None:
    sweeps = _Sweeps(failing=(1,))
    lines: list[str] = []
    ExpirySweeper(FakeClock(NOW), lines.append, roots=(), sweep=sweeps).stop()
    assert len(sweeps.calls) == 1 and lines == ["expiry: the sweep failed (RuntimeError); the next one tries again"]


@pytest.mark.parametrize("every", [timedelta(0), timedelta(seconds=-1)])
def test_a_sweep_s_cadence_is_positive(every: timedelta) -> None:
    with pytest.raises(ValueError, match="cadence must be positive"):
        ExpirySweeper(FakeClock(NOW), print, every=every)


# --- what stands in the sweep's way ---------------------------------------------------------------------------------


def test_each_log_root_holds_nflmeta_s_runs_and_the_recordings_name_their_sources(tmp_path: Path) -> None:
    assert ROOT_SOURCES == {NFLMETA_RUN_LOGS: DataSource.NFLMETA, SHARED_LOGS: DataSource.NFLMETA}
    assert held_by(SHARED_LOGS) is DataSource.NFLMETA and held_by(SHARED_LOGS / "night") is DataSource.NFLMETA
    assert held_by(tmp_path) is None
    assert (
        held_by(tmp_path / "x" / ".." / "logs", {tmp_path / "logs": DataSource.BALLDONTLIE}) is DataSource.BALLDONTLIE
    )


def _app_log(folder: Path) -> Path:
    folder.mkdir(parents=True)
    (folder / APP_LOG_FILE).write_text("\n".join(LOG) + "\n")
    return folder


def test_a_log_root_s_folders_with_no_stamp_to_read_expire_by_their_names_mined_first_and_counted(
    tmp_path: Path,
) -> None:
    logs, telemetry = tmp_path / "shared", tmp_path / "telemetry"
    renamed = _app_log(logs / "2026-11-15T200000Z")  # its stamp renamed out of the way
    (renamed / f"{RETENTION_FILE}.old").write_text("{}")
    corrupt = _app_log(logs / "2026-11-16T200000Z")
    (corrupt / RETENTION_FILE).write_text("{")
    cut = _app_log(logs / "2026-11-20T200000Z")  # a stamp cut short: due a week from its name, not yet
    stamp_recording(cut, DataSource.NFLMETA, NOW)
    whole = (cut / RETENTION_FILE).read_text()
    (cut / RETENTION_FILE).write_text(whole[: len(whole) // 2])
    undated = _app_log(logs / "keep-this")  # renamed to drop its date: due at once
    lines: list[str] = []
    miners = {DataSource.NFLMETA: NflMetaMiner(telemetry)}
    (report,) = expire((logs,), NOW, lines.append, miners=miners, sources={logs: DataSource.NFLMETA})
    assert [(str(swept.due.path), swept.action, swept.mining) for swept in report.recordings] == [
        ("2026-11-15T200000Z", SweepAction.DELETED, Mining.MINED),
        ("2026-11-16T200000Z", SweepAction.DELETED, Mining.MINED),
        ("2026-11-20T200000Z", SweepAction.KEPT, None),
        ("keep-this", SweepAction.DELETED, Mining.MINED),
    ]
    assert not renamed.exists() and not corrupt.exists() and not undated.exists() and cut.is_dir()
    assert [line.split(";")[0] for line in lines[:3]] == [
        f"expiry under {logs}: 2026-11-15T200000Z  nflmeta  unstamped, dated by its name",
        f"expiry under {logs}: 2026-11-16T200000Z  nflmeta  unreadable, dated by its name",
        f"expiry under {logs}: keep-this  nflmeta  unstamped, undated",
    ]
    assert [line.split("; ")[1].split(";")[0] for line in lines[:3]] == [
        "deleted: due 2026-11-22 20:00 UTC",
        "deleted: due 2026-11-23 20:00 UTC",
        "deleted: due 2026-11-25 21:00 UTC",
    ]
    assert lines[3:] == [
        f"expiry under {logs}: found 2 unstamped, 2 unreadable with no stamp to read: 3 dated by name, 1 undated,"
        " 0 left by hand"
    ]
    assert all(PHRASE not in line for line in lines)
    digests = [path.read_text() for path in telemetry.rglob("*") if path.is_file()]
    assert digests and all(PHRASE not in digest and "40217" not in digest for digest in digests)


@pytest.mark.skipif(_ROOTED, reason="the superuser reads any folder")
@pytest.mark.parametrize(("mode", "failure"), [(0o300, "PermissionError"), (0o000, "ValueError")])
def test_a_root_that_can_t_be_read_is_named_by_its_failure_and_the_roots_after_it_are_swept(
    tmp_path: Path, mode: int, failure: str
) -> None:
    blocked, logs = tmp_path / "recordings", tmp_path / "logs"
    stamp_recording(blocked / "nflmeta" / "2026-11-14-AAA-BBB", DataSource.NFLMETA, NOW - timedelta(days=10))
    folder = logs / "2026-11-15-AAA-BBB"
    stamp_recording(folder, DataSource.NFLMETA, NOW - timedelta(days=10))
    blocked.chmod(mode)  # its names can't be listed (0o300), nor its stamp looked for (0o000)
    try:
        lines: list[str] = []
        reports = expire((blocked, logs), NOW, lines.append, miners={})
    finally:
        blocked.chmod(0o700)
    assert (reports[0].failed, reports[0].recordings) == (failure, ())
    assert reports[0].summary() == f"swept {blocked}: couldn't sweep it ({failure})"
    assert reports[1].failed is None and not folder.exists()
    assert lines == [
        f"expiry under {blocked}: couldn't sweep it ({failure}); the next sweep tries again",
        f"expiry under {logs}: 2026-11-15-AAA-BBB  nflmeta  deleted: due 2026-11-22 21:00 UTC; no miner",
    ]
    assert (blocked / "nflmeta" / "2026-11-14-AAA-BBB").is_dir()  # left for the next sweep


def test_a_full_disk_loses_the_sweep_s_lines_and_never_its_deletes_nor_the_roots_after_a_failure(
    tmp_path: Path,
) -> None:
    looped, logs = tmp_path / "looped", tmp_path / "logs"
    looped.symlink_to(looped)  # a root that can't be resolved, so can't be swept
    folder = logs / "2026-11-15-AAA-BBB"
    stamp_recording(folder, DataSource.NFLMETA, NOW - timedelta(days=10))
    reports = expire((looped, logs), NOW, _full, miners={})  # every line, the failure's too, is lost
    assert reports[0].failed == "RuntimeError" and reports[1].count(SweepAction.DELETED) == 1
    assert not folder.exists()


def test_a_full_disk_never_ends_the_sweeper_s_thread() -> None:
    sweeps = _Sweeps(failing=(1, 2, 3), enough=5)
    sweeper = ExpirySweeper(FakeClock(NOW), _full, roots=(), every=timedelta(milliseconds=1), sweep=sweeps)
    sweeper.start()  # its own sweep fails, and the line saying so is lost
    assert sweeps.reached.wait(_SOON)  # it swept on after two more failures, each line lost
    sweeper.stop()
    assert len(sweeps.calls) >= 6
