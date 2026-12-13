"""NFLMeta's miner for the expiry sweep: before an overdue folder is deleted, its counts are kept.

The sweep (`omni.providers.rights.sweep_expired`) offers each overdue NFLMeta folder to this miner, which tells
them apart by what they hold: a recording (its scoreboards and play feed) is counted by `mine_recording`, the NFL
runner's log folder (``runner.log``) by `mine_runner_log`, a night at a time, and the shared app's log folder
(``app.log``) by `mine_app_log`. Each adds its counts to the day's digest of its kind under the telemetry root,
outside every folder the sweep deletes (`omni.telemetry.digest`), and marks the folder mined. Nothing else is kept:
no redacted log, no timeline, nothing that names a game.
"""

from __future__ import annotations

from pathlib import Path

from omni.app.app_log import APP_LOG_FILE
from omni.app.run_log import RUN_LOG_FILE
from omni.providers.rights import RetentionStamp
from omni.telemetry.digest import MINED_FILE, folder_day
from omni.telemetry.nflmeta_mine import mine_recording
from omni.telemetry.runner_log_mine import mine_runner_log
from omni.telemetry.shared_log_mine import mine_app_log

__all__ = ["NflMetaMiner"]


class NflMetaMiner:
    """Mines an NFLMeta recording, the NFL runner's log or the shared app's log into the day's digests under
    ``root``."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def digest_for(self, folder: Path, stamp: RetentionStamp) -> Path:
        """The folder's own mark, once its counts are in the day's digests: a digest pools a day, so only the folder
        can say whether it's been counted."""
        return folder / MINED_FILE

    def mine(self, folder: Path, stamp: RetentionStamp) -> Path | None:
        """Add ``folder``'s counts to the day's digests: the first digest's path, or None when it holds nothing to
        mine."""
        if (folder / APP_LOG_FILE).is_file():
            return mine_app_log(folder, self._root, stamp)
        if (folder / RUN_LOG_FILE).is_file():
            paths = mine_runner_log(folder, self._root, folder_day(folder, stamp.created.date()))
            return paths[0] if paths else None
        return mine_recording(folder, self._root)
