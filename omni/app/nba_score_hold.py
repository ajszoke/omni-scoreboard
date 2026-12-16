"""A side's score held green once it rises, and the play its rise makes stale: NBA's live card.

The slate's score often clears the delay a read or two before the players' lines tell the play behind it, so the
board greens a side's score from the moment the score it shows rises, whether or not the caption is ready. The rules
are one policy's (`ScoreHoldPolicy`), applied each pass by the game's `ScoreHold`:

- **Green on any rise.** When the newest slate state to clear the delay shows a side's score above the last one shown,
  that side's score turns green.
- **A stale play goes.** A caption up when a score rises, whose play the board saw no later than the slate read that
  rose, and that isn't a scoring play for a side that rose, comes off the panel at once; the panel stays blank to the
  next half boundary (`BottomPanelQueue.blank`).
- **Held through the scoring play.** The green holds until a scoring caption for the side has gone up and come down.
  A play after it ends the hold sooner: a caption the board saw after the rise that doesn't score for the side, or
  the other side's score rising.
- **A bound** when no scoring caption comes: `ScoreHoldPolicy.with_captions` (60 s, the latest a routine caption may
  start after its release) while play is on and the players' lines are read; otherwise, on the slate alone or at a
  break, which show no caption, `ScoreHoldPolicy.without_captions` (one 12 s turn).

The renderer greens a side while its scoring caption is up besides; the hold is what carries the green before it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from omni.app.nba_panel import PanelView, QueuedCaption
from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway
from omni.domain.basketball import BasketballGameState, BySide
from omni.events.basketball import scoring_side

__all__ = ["ScoreHold", "ScoreHoldPolicy", "ScoreRise"]


@dataclass(frozen=True, slots=True)
class ScoreRise:
    """The sides whose shown score rose, and the arrival of the slate read that showed it."""

    sides: frozenset[HomeAway]
    arrived: MonotonicTime


@dataclass(frozen=True, slots=True, kw_only=True)
class ScoreHoldPolicy:
    """When a risen score stays green, and which caption its rise clears: the rules in one place (the module's
    docstring)."""

    with_captions: timedelta = timedelta(seconds=60)
    without_captions: timedelta = timedelta(seconds=12)

    def bound(self, view: PanelView) -> timedelta:
        """The longest a rise holds green without its scoring caption: the caption window while one can come (play on,
        with the players' lines), one turn otherwise."""
        return self.with_captions if view.live and view.lines is not None else self.without_captions

    @staticmethod
    def stale(up: QueuedCaption, rise: ScoreRise) -> bool:
        """Whether the caption up goes for a rise: its play seen no later than the read that rose, and no scoring play
        for a side that rose."""
        return up.seen <= rise.arrived and scoring_side(up.caption) not in rise.sides

    @staticmethod
    def carries(up: QueuedCaption, side: HomeAway) -> bool:
        """Whether the caption up is a scoring play for ``side``: the hold runs through it."""
        return scoring_side(up.caption) is side

    def supersedes(self, up: QueuedCaption, side: HomeAway, rose: MonotonicTime) -> bool:
        """Whether the caption up ends ``side``'s hold before its scoring play shows: a play seen after the rise, and
        not one that scored for the side."""
        return up.seen > rose and not self.carries(up, side)


@dataclass(slots=True)
class _Hold:
    """A side's green: the pass that showed its rise, the arrival of the read that rose, and the order of its scoring
    caption once one is up."""

    began: MonotonicTime
    rose: MonotonicTime
    carrier: int | None = None


class ScoreHold:
    """One game's risen scores and how long each stays green."""

    def __init__(self, policy: ScoreHoldPolicy = ScoreHoldPolicy()) -> None:
        self._policy = policy
        self._scores: BySide[int] | None = None
        self._arrived: MonotonicTime | None = None
        self._holds: dict[HomeAway, _Hold] = {}

    @property
    def policy(self) -> ScoreHoldPolicy:
        return self._policy

    def shown(self, state: BasketballGameState, arrived: MonotonicTime, now: MonotonicTime) -> ScoreRise | None:
        """The newest state on the card, from the slate read that arrived at ``arrived``, as of the pass at ``now``: a
        side whose score it shows above the last state's begins a hold, and ends the other side's. None when no score
        rose (the same state, or the first)."""
        if self._arrived is not None and arrived <= self._arrived:
            return None
        before, self._scores = self._scores, BySide(state.away.score, state.home.score)
        self._arrived = arrived
        if before is None:
            return None
        rose = frozenset(side for side in HomeAway if self._scores[side] > before[side])
        if not rose:
            return None
        self._holds = {side: hold for side, hold in self._holds.items() if side in rose}
        for side in rose:
            self._holds[side] = _Hold(began=now, rose=arrived)
        return ScoreRise(rose, arrived)

    def greens(self, now: MonotonicTime, up: QueuedCaption | None, view: PanelView) -> BySide[bool]:
        """Which sides' scores are green as of ``now``, with ``up`` the caption the panel shows (None for none): each
        hold runs through the side's scoring caption, and ends at a play after it or at the bound."""
        self._holds = {side: hold for side, hold in self._holds.items() if not self._over(side, hold, now, up, view)}
        return BySide(HomeAway.AWAY in self._holds, HomeAway.HOME in self._holds)

    def next_change(self, view: PanelView) -> MonotonicTime | None:
        """When a hold next ends by itself: the bound of the first not yet carried by its scoring caption."""
        ends = [hold.began + self._policy.bound(view) for hold in self._holds.values() if hold.carrier is None]
        return min(ends, default=None)

    def reset(self) -> None:
        """A host's gap: the scores before it are history, and so is any hold."""
        self._scores, self._arrived, self._holds = None, None, {}

    def _over(self, side: HomeAway, hold: _Hold, now: MonotonicTime, up: QueuedCaption | None, view: PanelView) -> bool:
        if hold.carrier is not None:
            return up is None or up.order != hold.carrier  # its scoring caption came down
        if up is not None and self._policy.carries(up, side):
            hold.carrier = up.order
            return False
        if up is not None and self._policy.supersedes(up, side, hold.rose):
            return True
        return now >= hold.began + self._policy.bound(view)
