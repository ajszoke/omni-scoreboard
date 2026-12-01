"""What a registered model may be used for: its lifecycle, the uses granted to it, and the grant a reading carries.

A model's readings say how complete their inputs were (`omni.policy.leverage.ModelStatus`). That is a different
question from what the model is allowed to do. Permission is separate and explicit:

- **the lifecycle**: a *candidate* is pinned and checked but runs beside nothing; a model in *shadow* runs beside the
  board, and its grants reach shadow traces only; an *approved* model's grants reach live decisions; a *retired* one
  is never loaded;
- **the grants**: one per use (the base rotation weight, the touchdown reference, a predecessor's value for a
  promotion that may cut into a favorite's action, a figure shown to viewers). A candidate or a retired model has
  none;
- **a grant on a reading** (`UseGrant`): the one use a reading may serve, from the model that made it. A decision
  checks that grant, never the reading's status alone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from omni.core.enum import StrEnumMixin

__all__ = ["Capability", "ModelId", "ModelLifecycle", "ModelUse", "Sha256", "UseGrant"]

_SHA256 = re.compile(r"[0-9a-f]{64}")
_SHORT = 12  # hex characters of a digest in a versions line, as the config's digest


class ModelId(StrEnumMixin, str, Enum):
    """A registered model, by its registry id."""

    NFL_WP_FASTR_2_1_0 = "wp-fastr-2.1.0"  # nflfastR's non-spread win probability, fastrmodels 2.1.0


class ModelLifecycle(StrEnumMixin, str, Enum):
    """Where a model stands in the registry."""

    CANDIDATE = "candidate"  # pinned and checked; runs beside nothing yet
    SHADOW = "shadow"  # runs beside the board: its grants reach shadow traces only
    APPROVED = "approved"  # its grants reach live decisions
    RETIRED = "retired"  # never loaded


class ModelUse(StrEnumMixin, str, Enum):
    """One use a model's readings can be granted."""

    BASE_ROTATION = "rotation"  # the game's leverage weight in rotation
    TD_REFERENCE = "td-ref"  # the red-zone touchdown reference branch
    COMPETITIVE_PROMOTION = "promotion"  # a predecessor's value for a promotion that may cut into a favorite's action
    USER_DISPLAY = "display"  # a figure shown to viewers


_GRANTING = frozenset({ModelLifecycle.SHADOW, ModelLifecycle.APPROVED})


@dataclass(frozen=True, slots=True)
class Sha256:
    """A SHA-256 digest, as 64 lowercase hex characters."""

    hex: str

    def __post_init__(self) -> None:
        if not _SHA256.fullmatch(self.hex):
            raise ValueError("a SHA-256 digest is 64 lowercase hex characters")

    @property
    def short(self) -> str:
        """Its first 12 hex characters, as a versions line names it."""
        return self.hex[:_SHORT]

    def __str__(self) -> str:
        return self.hex


@dataclass(frozen=True, slots=True, kw_only=True)
class UseGrant:
    """One use a reading may serve, granted by the model that made it, at that model's lifecycle."""

    model: ModelId
    use: ModelUse
    lifecycle: ModelLifecycle

    def __post_init__(self) -> None:
        if self.lifecycle not in _GRANTING:
            raise ValueError("only a model in shadow or approved grants a use")

    def permits(self, *, model: ModelId | None, use: ModelUse) -> bool:
        """Whether this grant lets ``model``'s reading serve ``use`` in a live decision: the same model, the same
        use, and an approved model's grant (a shadow grant reaches shadow traces only)."""
        return self.model is model and self.use is use and self.lifecycle is ModelLifecycle.APPROVED


@dataclass(frozen=True, slots=True, kw_only=True)
class Capability:
    """A model's effective capability: its lifecycle and the uses granted to it."""

    lifecycle: ModelLifecycle
    grants: frozenset[ModelUse] = frozenset()

    def __post_init__(self) -> None:
        if self.grants and self.lifecycle not in _GRANTING:
            raise ValueError(f"a {self.lifecycle} model has no grants")

    def grant(self, model: ModelId, use: ModelUse) -> UseGrant | None:
        """The grant a reading of ``model``'s carries for ``use``, or None when that use isn't granted."""
        if use not in self.grants:
            return None
        return UseGrant(model=model, use=use, lifecycle=self.lifecycle)

    def __str__(self) -> str:
        """``candidate``, or the lifecycle and its grants in a fixed order: ``shadow:td-ref``."""
        granted = ",".join(use.value for use in ModelUse if use in self.grants)
        return f"{self.lifecycle}:{granted}" if granted else str(self.lifecycle)
