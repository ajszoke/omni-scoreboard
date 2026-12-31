"""The expiry trigger: what the sweep sweeps, which miners it offers each recording to, and what it logs.

A recording or run log of a source whose terms allow no standing copy is stamped to expire, and
`omni.providers.rights.sweep_expired` deletes each one past its delete-by, mining it first. `expire` runs it
over the roots this checkout writes to (`EXPIRY_ROOTS`: the recordings, the NFL runner's logs and the shared app's
logs), each root on its own, so one that can't be swept leaves the others to be: ``tools/recordings_due.py
--expire`` runs it, the NFL runner at start and at exit, and the shared app (`ExpirySweeper`) as soon as its log is
open, every `SWEEP_EVERY` while it runs, and at exit. Each source's miner is wired in `MINERS` (NFLMeta's adds each
folder's counts to the day's digests under `TELEMETRY`, and keeps nothing else); a source without one is deleted
unmined once overdue. A folder in a log root with no stamp to read is taken for NFLMeta's (`ROOT_SOURCES`), so it's
dated by its name rather than kept for good.

The sweep's lines name folders and counts, never what a folder holds, and a line that can't be written (a full disk)
is dropped rather than raised: what the sweep deletes matters more than what it says.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType

from omni.core.clock import Clock
from omni.core.log_line import try_log
from omni.providers.rights import (
    DataSource,
    Miner,
    SweepAction,
    SweepReport,
    remove_recording,
    sweep_expired,
)
from omni.telemetry.miners import NflMetaMiner

__all__ = [
    "EXPIRY_ROOTS",
    "MINERS",
    "NFLMETA_RUN_LOGS",
    "RECORDINGS",
    "ROOT_SOURCES",
    "SHARED_LOGS",
    "SWEEP_EVERY",
    "TELEMETRY",
    "ExpirySweeper",
    "contained",
    "expire",
    "held_by",
]

_REPO_ROOT = Path(__file__).resolve().parents[2]
RECORDINGS = _REPO_ROOT / "build" / "recordings"  # recordings made to diagnose a feed
NFLMETA_RUN_LOGS = _REPO_ROOT / "build" / "logs" / "nflmeta"  # the NFL runner's full logs, a folder a run
SHARED_LOGS = _REPO_ROOT / "build" / "logs" / "shared"  # the shared app's logs (``--log-dir``), a folder a day a run
EXPIRY_ROOTS = (RECORDINGS, NFLMETA_RUN_LOGS, SHARED_LOGS)
TELEMETRY = _REPO_ROOT / "build" / "telemetry"  # our own counts, mined before a recording expires; kept
MINERS: Mapping[DataSource, Miner] = MappingProxyType({DataSource.NFLMETA: NflMetaMiner(TELEMETRY)})
# What a folder under each log root holds when it has no stamp to read: its runs' logs, which name NFLMeta's games
# whenever NFL ran. The recordings hold many sources, each under a folder named for it (``nflmeta/``).
ROOT_SOURCES: Mapping[Path, DataSource] = MappingProxyType(
    {NFLMETA_RUN_LOGS: DataSource.NFLMETA, SHARED_LOGS: DataSource.NFLMETA}
)
# How often a run that lasts days sweeps between its start and its exit. A sweep reads only stamps until something
# is due, and a delete-by is days out, so an hour late is nothing.
SWEEP_EVERY = timedelta(hours=1)


def contained(given: Path, root: Path) -> Path:
    """``given``, a log's root, resolved from the working directory through every link and ``..``, when that's
    ``root`` or a folder in it. `ValueError`, saying where it is, otherwise: the sweep covers no other, so nothing
    would ever delete a log written there."""
    try:
        resolved = given.resolve()
        inside = resolved.is_relative_to(root.resolve())
    except (OSError, RuntimeError) as exc:  # a link that loops, say
        where = f"can't be resolved ({type(exc).__name__}), so it isn't inside"
    else:
        if inside:
            return resolved
        where = f"is {resolved}, outside"
    raise ValueError(
        f"--log-dir {given} {where} {root}, the root the expiry sweep covers: nothing would delete a log there, so"
        f" none was opened. Use --log-dir {root}"
    )


def held_by(root: Path, sources: Mapping[Path, DataSource] = ROOT_SOURCES) -> DataSource | None:
    """The source every folder under ``root`` holds, when it's one of ``sources``' roots or a folder in one; None
    for a root of many sources."""
    resolved = root.resolve()
    return next((source for held, source in sources.items() if resolved.is_relative_to(held.resolve())), None)


def expire(
    roots: Iterable[Path],
    now: datetime,
    log: Callable[[str], None],
    *,
    miners: Mapping[DataSource, Miner] = MINERS,
    remove: Callable[[Path], None] = remove_recording,
    sources: Mapping[Path, DataSource] = ROOT_SOURCES,
) -> tuple[SweepReport, ...]:
    """Sweep each root at ``now``, on its own: the sweeps' reports, one a root, in order.

    It logs a line for each recording deleted, or that failed to delete; one a root counting what it found with no
    stamp to read, by kind; and one for a root it couldn't sweep, by the failure's type, before it goes on to the
    next root. A line names a recording and counts, never its content."""
    reports: list[SweepReport] = []
    for root in roots:
        try:
            report = sweep_expired(root, now, miners=miners, remove=remove, holds=held_by(root, sources))
        except Exception as exc:  # this root waits for the next sweep; the others are swept now
            report = SweepReport(root, (), failed=type(exc).__name__)
            try_log(log, f"expiry under {root}: couldn't sweep it ({report.failed}); the next sweep tries again")
            reports.append(report)
            continue
        reports.append(report)
        for swept in report.recordings:
            if swept.action is not SweepAction.KEPT:
                try_log(log, f"expiry under {report.root}: {swept.line()}")
        unread = report.unread()
        if unread is not None:
            try_log(log, f"expiry under {report.root}: {unread}")
    return tuple(reports)


class ExpirySweeper:
    """The expiry sweep for a run that lasts days: once as it starts (`start`), every ``every`` on a thread of its
    own while it runs, so a sweep that mines never holds up a frame, and once as it stops (`stop`).

    Each sweep runs `expire` over ``roots`` at the clock's time and logs only its own lines, which name folders
    and counts. A sweep that fails is logged by the failure's type and never raised, and a line that can't be
    written is dropped: the board carries on, and the next sweep tries again. Sweeps never overlap.
    """

    def __init__(
        self,
        clock: Clock,
        log: Callable[[str], None],
        *,
        roots: Iterable[Path] = EXPIRY_ROOTS,
        every: timedelta = SWEEP_EVERY,
        sweep: Callable[[Iterable[Path], datetime, Callable[[str], None]], object] = expire,
    ) -> None:
        if every <= timedelta(0):
            raise ValueError("a sweep's cadence must be positive")
        self._clock = clock
        self._log = log
        self._roots = tuple(roots)
        self._every = every
        self._sweep = sweep
        self._sweeping = threading.Lock()
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, name="expiry", daemon=True)

    def sweep(self) -> None:
        """Sweep once, now."""
        with self._sweeping:
            try:
                self._sweep(self._roots, self._clock.now(), self._log)
            except Exception as exc:  # the sweep's failure is logged; the board it serves carries on
                try_log(self._log, f"expiry: the sweep failed ({type(exc).__name__}); the next one tries again")

    def start(self) -> None:
        """Sweep now, then every ``every`` until stopped."""
        self.sweep()
        self._thread.start()

    def stop(self) -> None:
        """Stop the cadence, waiting out a sweep under way, and sweep once more."""
        self._stopped.set()
        if self._thread.is_alive():
            self._thread.join()
        self.sweep()

    def _run(self) -> None:
        while not self._stopped.wait(self._every.total_seconds()):
            self.sweep()
