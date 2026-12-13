"""Mine an NFLMeta recording, or a run of the NFL runner, into our own counts before the raw data has to go.

    .venv/bin/python tools/nflmeta_mine.py recording build/recordings/nflmeta/2026-11-15-PIT-CIN
    .venv/bin/python tools/nflmeta_mine.py runner-log build/logs/nflmeta/2026-11-19-NYJ-NE

A recording's counts go into its day's digest, ``build/telemetry/nflmeta/<date>.json``, and a run's log's, night by
night, into ``build/telemetry/nfl-runner/<date>.json``, each with a Markdown summary beside it (`omni.telemetry`).
They hold counts alone (no ids, times of day or scores, and spans counted in buckets), pooled with everything else
mined for the day, so they may be kept after the recording and the log are deleted. The folder is marked mined, so
the expiry sweep doesn't count it again. This prints the digests' paths and nothing from the recording or the log.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))  # so `omni` resolves when this script is run directly

from omni.app.expiry import TELEMETRY
from omni.telemetry.digest import folder_day
from omni.telemetry.nflmeta_mine import mine_recording
from omni.telemetry.runner_log_mine import mine_runner_log


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=TELEMETRY, help="the telemetry root (default build/telemetry)")
    kinds = parser.add_subparsers(dest="what", required=True)
    recording = kinds.add_parser("recording", help="mine one NFLMeta recording folder")
    recording.add_argument("folder", type=Path)
    log = kinds.add_parser("runner-log", help="mine a run's log folder (its runner.log), night by night")
    log.add_argument("folder", type=Path)
    log.add_argument("--first-date", type=date.fromisoformat, help="its first night (default: the folder's date)")
    args = parser.parse_args(argv)
    if args.what == "recording":
        path = mine_recording(args.folder, args.out)
        if path is None:
            print(f"{args.folder.name}: not an NFLMeta recording, or marked mined already; nothing written")
            return 1
        print(f"{path}\n{path.with_suffix('.md')}")
        return 0
    first = args.first_date or folder_day(args.folder, date.min)
    if first == date.min:
        parser.error("give --first-date: the folder isn't named for its first night")
    for path in mine_runner_log(args.folder, args.out, first):
        print(f"{path}\n{path.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
