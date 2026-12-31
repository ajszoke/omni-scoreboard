"""List the stamped recordings and run logs with their source and delete-by date; with ``--expire``, delete
the overdue ones.

    .venv/bin/python tools/recordings_due.py [--root build/recordings] [--root build/logs/shared] [--expire]

Each recording folder (and each log folder of an NFL run, or of the shared app's run with NFL on) carries a
``RETENTION.json`` stamp from when it was made (`omni.providers.rights`). This prints each folder's name and what its
stamp says, marking the ones past their delete-by date as OVERDUE. A folder with no stamp to read is dated by where it
lies and its name, as the sweep dates it, or listed to follow its source's rule by hand when neither tells its source.

``--expire`` runs the app's own sweep (`omni.app.expiry.expire`) over each root on its own: it deletes each overdue
folder, after offering it to its source's miner, and never one whose terms allow keeping it. It prints a line for each
folder deleted or that failed to delete, one counting what it found with no stamp to read, and a line of counts for
each root. It reads the stamps and nothing else, so it never prints a recording's content, and a root it can't read
is named and left for the next sweep while the rest are swept. By default it looks under every root the sweep covers
(`omni.app.expiry.EXPIRY_ROOTS`). It exits 0, or 1 when a root couldn't be read or a folder couldn't be deleted.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))  # so `omni` resolves when this script is run directly

from omni.app.expiry import EXPIRY_ROOTS, MINERS, expire, held_by
from omni.providers.rights import DataSource, DueStatus, Miner, SweepAction, recordings_due


def main(
    argv: Sequence[str] | None = None, *, now: datetime | None = None, miners: Mapping[DataSource, Miner] = MINERS
) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--root",
        type=Path,
        action="append",
        help="a folder of stamped recordings (repeatable; default every root the sweep covers)",
    )
    parser.add_argument("--expire", action="store_true", help="delete the overdue stamped recordings, mined first")
    args = parser.parse_args(argv)
    at = now if now is not None else datetime.now(timezone.utc)
    roots: Sequence[Path] = args.root or EXPIRY_ROOTS
    if args.expire:
        reports = expire(roots, at, print, miners=miners)
        for report in reports:
            print(report.summary())
        failed = any(report.failed is not None or report.count(SweepAction.DELETE_FAILED) for report in reports)
        return 1 if failed else 0
    unlisted = False
    for root in roots:
        try:
            due = recordings_due(root, at, holds=held_by(root))
        except Exception as exc:  # this root is named, and the rest are listed
            print(f"{root}: couldn't list it ({type(exc).__name__})")
            unlisted = True
            continue
        for recording in due:
            print(recording.line())
        overdue = sum(1 for recording in due if recording.status is DueStatus.OVERDUE)
        unread = sum(1 for recording in due if recording.stamp is None or recording.unread is not None)
        print(f"{len(due)} recordings under {root}: {overdue} overdue, {unread} without a readable stamp")
    return 1 if unlisted else 0


if __name__ == "__main__":
    raise SystemExit(main())
