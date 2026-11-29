"""Each team's fouls in the period under way, counted from the feed deriver's personal fouls.

The live card's lanes show how many personal fouls each team has committed this period. The feed doesn't count them,
so the pipeline does, one game at a time: each personal foul the deriver calls (a player's line up a foul) counts for
the player's side in the period of the read that showed it, and each call taken back (a line down a foul) comes off
that count.

The count is approximate. The players' lines can't tell an offensive foul or a technical from any other, and a foul
that posts only in the next period's first read counts there. So the count only informs: whether a side is in the
bonus is the feed's own flag, never this count.

The deriver's first lines read is its baseline, and the fouls already in it are never called. In the first period
every one of them is the period's, so the baseline's own lines seed its count. In a later period the board can't tell
which of them fell in the period under way, so that period's count is unknown, and the next period is counted whole;
a baseline at a period's full clock has seen none of that period yet, so it's counted whole from there.
"""

from __future__ import annotations

from dataclasses import dataclass

from omni.core.enum import HomeAway
from omni.domain.basketball import BySide, full_clock
from omni.domain.basketball_reads import BasketballRead, LinesRead
from omni.events.basketball_feed import FeedUpdate

__all__ = ["FoulTally", "TeamFouls"]

_SIDES = (HomeAway.AWAY, HomeAway.HOME)
_UNKNOWN: BySide[int | None] = BySide(None, None)


@dataclass(frozen=True, slots=True)
class TeamFouls:
    """A game's foul count as it stood after one lines read: each side's fouls in each period counted, from the
    first period counted whole."""

    whole_from: int
    counts: tuple[tuple[int, BySide[int]], ...] = ()  # (period, each side's fouls), periods with a foul only

    def in_period(self, period: int) -> BySide[int | None]:
        """Each side's fouls in ``period``; None for both while the period wasn't counted whole."""
        if period < self.whole_from:
            return _UNKNOWN
        counted = dict(self.counts).get(period, BySide(0, 0))
        return BySide(counted.away, counted.home)


class FoulTally:
    """One game's foul count, kept beside its deriver and started over with it."""

    def __init__(self) -> None:
        self._whole_from: int | None = None
        self._counts: dict[tuple[int, HomeAway], int] = {}

    def read(self, read: BasketballRead, update: FeedUpdate) -> TeamFouls | None:
        """Take one read and what the deriver told of it. After a lines read, the count as it now stands; None after a
        slate read, which tells no fouls."""
        if not isinstance(read, LinesRead):
            return None
        if self._whole_from is None:
            self._whole_from = self._baseline(read)
        for call in update.fouls:
            key = (call.period, call.side)
            self._counts[key] = max(0, self._counts.get(key, 0) + (-1 if call.taken_back else 1))
        periods = sorted({period for period, _ in self._counts})
        counts = tuple(
            (period, BySide(self._counts.get((period, HomeAway.AWAY), 0), self._counts.get((period, HomeAway.HOME), 0)))
            for period in periods
        )
        return TeamFouls(whole_from=self._whole_from, counts=counts)

    def _baseline(self, read: LinesRead) -> int:
        """The first period counted whole, from the deriver's baseline; in the first period, its lines seed it."""
        if read.period == 1:
            for side in _SIDES:
                self._counts[(1, side)] = sum(roster.line.fouls for roster in read.side(side))
            return 1
        if read.clock == full_clock(read.period):
            return read.period
        return read.period + 1
