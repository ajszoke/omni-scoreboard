"""An NFL card's play strip while no caption is up: which panel it shows, turn by turn.

One rotation serves the live card, between plays and at every break, and the final. It is NBA's
(`omni.app.nba_panel`), for the stat panels alone: each panel (`StripPanel`) holds its card's whole turn (12 s live,
8 s on the final), counted from the first confirmed frame whose strip carried it, then gives way to the next the
game's numbers vouch for (`strip_panels`, one rule for every state), in their order, picking up where it left off whenever the strip is free again or the
card comes back. A caption always takes the strip at once: the payload carries both, and the renderer draws the
caption. The panel's turn runs on while the caption is up, so the strip comes back to the panel it was on, or the next
once that one's turn is over.

A panel cut short by the card's leaving starts again if the card is back on the board within the panel's turn, as
NBA's does; once that time has passed, it gives way, on the board or off.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta

from omni.cards.football import StripPanel
from omni.core.clock import MonotonicTime

__all__ = ["StripRotation"]

_ORDER = tuple(StripPanel)


class StripRotation:
    """One game's strip panels: the panel up, since when, and the card's turn on the board it went up in."""

    def __init__(self, turn: timedelta = timedelta(seconds=12)) -> None:
        if turn <= timedelta(0):
            raise ValueError("a panel's turn must be positive")
        self._turn = turn
        self._panel: StripPanel | None = None
        self._started: MonotonicTime | None = None
        self._occurrence: int | None = None  # the card's latest turn on the board

    @property
    def turn(self) -> timedelta:
        return self._turn

    def shown(self, occurrence: int, at: MonotonicTime, panel: StripPanel | None) -> None:
        """A frame of the card was confirmed shown at ``at``, in its turn ``occurrence``, its strip carrying ``panel``
        (None for a caption): the panel up starts, if it hadn't. A new turn on the board starts again a panel cut
        short by the card's leaving."""
        if occurrence != self._occurrence:
            self._occurrence = occurrence
            if self._started is not None and at < self._started + self._turn:
                self._started = None
        if panel is not None and panel is self._panel and self._started is None:
            self._started = at

    def panel(self, now: MonotonicTime, panels: Sequence[StripPanel]) -> StripPanel | None:
        """The panel the strip shows as of ``now``, of ``panels`` (those the numbers vouch for, in order): the one up
        until its turn is over, then the next; None when there are none, the rotation keeping its place."""
        if not panels:
            return None
        current = self._panel
        if current in panels and (self._started is None or now < self._started + self._turn):
            return current
        following = panels[0] if current is None else _after(current, panels)
        self._panel, self._started = following, None
        return following

    def next_change(self, now: MonotonicTime) -> MonotonicTime | None:
        """When the panel up has had its turn, if that's still to come."""
        if self._started is None:
            return None
        ends = self._started + self._turn
        return ends if ends > now else None

    def reset(self) -> None:
        """A host's gap: the panel up and the card's turn are history. The rotation's place stays."""
        self._started, self._occurrence = None, None


def _after(current: StripPanel, panels: Sequence[StripPanel]) -> StripPanel:
    """The first of ``panels`` after ``current`` in the rotation's order, round to the first."""
    place = _ORDER.index(current)
    return next((panel for panel in panels if _ORDER.index(panel) > place), panels[0])
