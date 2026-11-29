"""How a basketball card names the period under way beside its clock: a board's display setting.

It reaches the renderer through the render context (`omni.renderers.context.RenderContext`), as the scroll speed does,
and the running app sets it with ``--nba-period``.
"""

from __future__ import annotations

from enum import Enum

from omni.core.enum import StrEnumMixin

__all__ = ["PeriodStyle"]


class PeriodStyle(StrEnumMixin, str, Enum):
    """The period in words, ``1st`` to ``4th`` and then ``OT``, ``2OT`` (the default); or as four quarter pips, filled
    once each quarter has begun. A break's words follow it: ``END`` over ``1st``, or over ``Q1`` with the pips."""

    ORDINAL = "ordinal"
    PIPS = "pips"
