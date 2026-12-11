"""The board policies a run can decide with, by their published names.

Kept apart from the app (`omni.app.versions` re-exports it), so the policy's own modules and the board can name a
policy without importing the running app.

A policy whose constants change gets a new name, so a trace's header always says which arithmetic made its
decisions. The name it replaces stays known, so the traces written under it still read back as a typed name, but no
run decides under it again (`SUPERSEDED`). A candidate runs in shadow first (`SHADOW_ONLY`): beside the board, for the
trace, never deciding for it.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from types import MappingProxyType

from omni.core.enum import StrEnumMixin

__all__ = ["PolicyName", "SHADOW_ONLY", "SUPERSEDED"]


class PolicyName(StrEnumMixin, str, Enum):
    """A board policy a run can decide with, by its published name."""

    BOARD_V1 = "omni-board-policy/1"  # the shared board's scheduler bands (`omni.queue.scheduler`)
    # Retired: its traces span the favorite floor's change from 30-70% to 60-90%, so the name can't say which ran.
    BOARD_V2 = "omni-board-policy/2"
    BOARD_V3 = "omni-board-policy/3"  # `BOARD_POLICY.md`: v2's design with the 60-90% favorite floor
    BOARD_V4 = "omni-board-policy/4"  # /3, with a primetime NFL game ranked as a favorite (`BOARD_POLICY.md` §3.2)
    # `BOARD_POLICY.md` §3.6: the red-zone factor over the board's own policy (/4, or /3), in shadow only.
    BOARD_V5 = "omni-board-policy/5"
    NFL_SOLO_V1 = "omni-nfl-solo/1"  # the NFL single-game runner's own focus (`omni.app.football_board`)


# Each retired policy, and the one that took its place.
SUPERSEDED: Mapping[PolicyName, PolicyName] = MappingProxyType({PolicyName.BOARD_V2: PolicyName.BOARD_V3})

# The candidates that run only in shadow, beside the board: no setting may choose one to decide.
SHADOW_ONLY = frozenset({PolicyName.BOARD_V5})
