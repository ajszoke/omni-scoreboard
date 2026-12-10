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

**Across a gap.** A restart or a host's gap starts the deriver over, so its next lines read is a fresh baseline. The
count needn't start over with it: what it stood at (`TallyState`: the counts, the first period counted whole, the
fouls of each player who had one as last read, and the period, clock and arrival of that read) can be taken up again
from the first lines read after the gap, when that read agrees with it:

- it arrived no more than `RESUME_WITHIN` after the last read the count took, and not before it;
- it's in the same period, and no further back in it (a stale answer would undo fouls the count already has);
- every player kept is in it, none more than a foul down: one down is a call taken back.

Then the gap's fouls are the read's period's, as the deriver would have counted them across one read: each player's
fouls up count for their side, then each one down comes off. A player kept without a foul counts from none, as a
substitute who entered does. A read that doesn't agree (a later period, above all, where the board can't tell which
period the gap's fouls fell in) is a fresh baseline, as it would be with nothing kept.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from omni.core.enum import HomeAway
from omni.domain.basketball import BySide, GameClock, full_clock
from omni.domain.basketball_reads import BasketballRead, LinesRead, PlayerKey
from omni.events.basketball_feed import FeedUpdate

__all__ = ["RESUME_WITHIN", "FoulTally", "TallyState", "TeamFouls"]

RESUME_WITHIN = timedelta(minutes=15)  # a kept count is taken up only from a lines read this soon after its last

_SIDES = (HomeAway.AWAY, HomeAway.HOME)
_UNKNOWN: BySide[int | None] = BySide(None, None)
_AT_BREAK = 1  # how far into its period a read at the break after it is: past any running clock's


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


@dataclass(frozen=True, slots=True, kw_only=True)
class TallyState:
    """What a game's foul count needs to be taken up again after a gap: its counts and the first period counted
    whole, the fouls of each player who had one as last read (by the feed's key), and the period, clock and arrival
    (UTC) of that read. Nothing else from the feed."""

    whole_from: int
    counts: tuple[tuple[int, BySide[int]], ...]  # (period, each side's fouls), in period order
    fouls: tuple[tuple[PlayerKey, int], ...]  # (player, fouls as last read), each with one, in key order
    period: int
    clock: GameClock | None  # None at the break after the period
    read_at: datetime

    def __post_init__(self) -> None:
        if self.whole_from < 1 or self.period < 1:
            raise ValueError("periods count from 1")
        periods = [period for period, _ in self.counts]
        if periods != sorted(set(periods)) or (periods and periods[0] < 1):
            raise ValueError("each period counted once, in order, from 1")
        if any(fouls.away < 0 or fouls.home < 0 for _, fouls in self.counts):
            raise ValueError("a count can't be negative")
        keys = [key for key, _ in self.fouls]
        if keys != sorted(set(keys)) or any(fouls < 1 for _, fouls in self.fouls):
            raise ValueError("each player with a foul once, in key order")
        if self.read_at.tzinfo is None:
            raise ValueError("a read's arrival must be timezone-aware")

    def recent(self, at: datetime, within: timedelta = RESUME_WITHIN) -> bool:
        """Whether ``at`` is no more than ``within`` after the read the count last took, and not before it."""
        return timedelta(0) <= at - self.read_at <= within


@dataclass(frozen=True, slots=True)
class _Last:
    """The last lines read the count took: its period and clock, and when it arrived."""

    period: int
    clock: GameClock | None
    at: datetime


class FoulTally:
    """One game's foul count, kept beside its deriver and started over with it: from nothing, or from ``kept``, a count
    kept before a gap, taken up at its first lines read if that read agrees with it."""

    def __init__(self, kept: TallyState | None = None, *, within: timedelta = RESUME_WITHIN) -> None:
        self._kept = kept  # until the first lines read takes it up, or starts afresh without it
        self._within = within
        self._whole_from: int | None = None
        self._counts: dict[tuple[int, HomeAway], int] = {}
        self._fouls: dict[PlayerKey, int] = {}  # each player's fouls as last read
        self._last: _Last | None = None

    def read(self, read: BasketballRead, update: FeedUpdate, *, arrived: datetime) -> TeamFouls | None:
        """Take one read, what the deriver told of it, and when it arrived. After a lines read, the count as it now
        stands; None after a slate read, which tells no fouls."""
        if not isinstance(read, LinesRead):
            return None
        if self._whole_from is None:
            kept, self._kept = self._kept, None
            whole_from = self._take_up(kept, read, arrived) if kept is not None else None
            self._whole_from = whole_from if whole_from is not None else self._baseline(read)
        for call in update.fouls:
            key = (call.period, call.side)
            self._counts[key] = max(0, self._counts.get(key, 0) + (-1 if call.taken_back else 1))
        self._fouls.update((roster.key, roster.line.fouls) for roster in read.lines)
        self._last = _Last(read.period, read.clock, arrived)
        return TeamFouls(whole_from=self._whole_from, counts=self._by_period())

    def state(self) -> TallyState | None:
        """The count as it stands, to be taken up after a gap: None before its first lines read, unless it's still
        holding a kept count to take up, which it hands on as it was."""
        if self._whole_from is None or self._last is None:
            return self._kept
        return TallyState(
            whole_from=self._whole_from,
            counts=self._by_period(),
            fouls=tuple(sorted((key, fouls) for key, fouls in self._fouls.items() if fouls)),
            period=self._last.period,
            clock=self._last.clock,
            read_at=self._last.at,
        )

    def _by_period(self) -> tuple[tuple[int, BySide[int]], ...]:
        periods = sorted({period for period, _ in self._counts})
        return tuple(
            (period, BySide(self._counts.get((period, HomeAway.AWAY), 0), self._counts.get((period, HomeAway.HOME), 0)))
            for period in periods
        )

    def _baseline(self, read: LinesRead) -> int:
        """The first period counted whole, from the deriver's baseline; in the first period, its lines seed it."""
        if read.period == 1:
            for side in _SIDES:
                self._counts[(1, side)] = sum(roster.line.fouls for roster in read.side(side))
            return 1
        if read.clock == full_clock(read.period):
            return read.period
        return read.period + 1

    def _take_up(self, kept: TallyState, read: LinesRead, arrived: datetime) -> int | None:
        """The kept count's first period counted whole, once it's restored with the gap's fouls counted in ``read``'s
        period, when ``read`` (the first lines read after the gap) agrees with it; None, restoring nothing, when not."""
        if not kept.recent(arrived, self._within):
            return None
        if read.period != kept.period or _progress(read.period, read.clock) < _progress(kept.period, kept.clock):
            return None
        lines = {roster.key: roster.line.fouls for roster in read.lines}
        if any(key not in lines or lines[key] < fouls - 1 for key, fouls in kept.fouls):
            return None  # a player with a foul gone, or down more than a call taken back: not the count it was
        self._counts = {(period, side): fouls[side] for period, fouls in kept.counts for side in _SIDES}
        before = dict(kept.fouls)
        changes = [(roster.side, roster.line.fouls - before.get(roster.key, 0)) for roster in read.lines]
        for side, change in sorted(changes, key=lambda each: each[1] < 0):  # the fouls, then the calls taken back
            if not change:
                continue
            key = (read.period, side)
            self._counts[key] = max(0, self._counts.get(key, 0) + change)
        self._fouls = before
        return kept.whole_from


def _progress(period: int, clock: GameClock | None) -> tuple[int, int]:
    """How far into the game a read is: its period, then how far into that period (a break's read the furthest)."""
    return period, _AT_BREAK if clock is None else -clock.tenths
