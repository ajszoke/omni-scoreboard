"""Settings given in an older form, read as today's.

Each rewrite is a named migration (`ConfigMigration`). Each one applied is reported with the entry as given beside what
it became (`AppliedMigration`), so a run can say which it applied and the original can be shown or written back.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from omni.core.enum import StrEnumMixin
from omni.policy.names import PolicyName

__all__ = ["AppliedMigration", "ConfigMigration"]


class ConfigMigration(StrEnumMixin, str, Enum):
    """A rewrite that reads a setting's older form as today's."""

    BARE_FAVORITE_IS_MLB = "bare_favorite_is_mlb"  # ``--favorite ATL`` is ``mlb:ATL``
    BOARD_POLICY_2_IS_3 = "board_policy_2_is_3"  # ``--board-policy 2`` is ``3``: policy 2 is retired


# What each migration says when it reads an entry, filled with the entry as given and what it became.
_SAYS = {
    ConfigMigration.BARE_FAVORITE_IS_MLB: "--favorite {original} read as {migrated} (a team without a league is MLB's)",
    ConfigMigration.BOARD_POLICY_2_IS_3: (
        "--board-policy {original} read as {migrated}: this run decides under "
        f"{PolicyName.BOARD_V3.value} (v2's design with the 60-90% favorite floor), not {PolicyName.BOARD_V2.value}"
    ),
}


@dataclass(frozen=True, slots=True)
class AppliedMigration:
    """One entry a migration rewrote: the entry exactly as given, kept beside what it became."""

    migration: ConfigMigration
    original: str
    migrated: str

    def __str__(self) -> str:
        return _SAYS[self.migration].format(original=self.original, migrated=self.migrated)
