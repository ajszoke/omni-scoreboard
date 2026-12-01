"""Words that take turns in one place, on the card's time on the board.

A card with more to say than room for it says it by turns, each `PHASE_SECONDS` long, counted from when the card went
up by the board's lane clock (`LaneFrame.up_for`), never from the payload, so a replay or a golden draws the same words
for the same moment. With no lane clock (a still preview) the render clock itself stands in, as it does for a marquee.
The NBA card's team lanes turn this way (code and record, then fouls and timeouts), and so does the NFL stack's line
under a halftime label (who receives, then the second half's kick).
"""

from __future__ import annotations

from omni.renderers.context import RenderContext

__all__ = ["PHASE_SECONDS", "phase", "up_for"]

PHASE_SECONDS = 3.0


def up_for(context: RenderContext) -> float:
    """How long the card has been on the board, as its lane clock tells it, or the render clock without one."""
    clock = context.marquee.clock
    return clock.up_for() if clock is not None else context.now.timestamp()


def phase(context: RenderContext, count: int) -> int:
    """Which of ``count`` turns is up: the first for the card's first `PHASE_SECONDS`, the next after, and round."""
    return int(up_for(context) // PHASE_SECONDS) % count
