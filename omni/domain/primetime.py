"""Primetime: a league's national night window, read from a game's scheduled start (`BOARD_POLICY.md` §3.2).

An NFL game is primetime when its scheduled kickoff, read in Eastern time (the league's own time zone), is at or after
6:00 PM, the user's cutoff (2026-12-07). Every national night game kicks off after it (Thursday, Sunday and Monday
nights, a Monday doubleheader's both, late-season Saturday nights, Thanksgiving and Christmas night) and no afternoon
game does: Sunday's early and late windows start at 1:00 and 4:05-4:25 PM, a holiday or late-season Saturday's late
game at 4:30 PM, and an international game in the morning. The schedule's start is an instant, so the reading follows
daylight saving time. A start still to be set (`Contest.start_tbd`) or without a time zone can't be placed, so it
isn't primetime.

Only the NFL has a window. The NBA's national games have none (most of its games tip at 7:00 PM Eastern or later) and
its source carries no national-TV flag, so no NBA game is primetime; nor is any other league's.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time
from types import MappingProxyType
from zoneinfo import ZoneInfo

from omni.core.enum import League
from omni.domain.contest import Contest

__all__ = ["PRIMETIME_WINDOWS", "PrimetimeWindow", "is_primetime"]


@dataclass(frozen=True, slots=True)
class PrimetimeWindow:
    """A league's national night: a start at or after ``opens``, read in the league's own ``zone``, until midnight."""

    zone: ZoneInfo
    opens: time

    def holds(self, start: datetime) -> bool:
        """Whether a game starting at ``start`` (timezone-aware) is in the window."""
        return start.astimezone(self.zone).time() >= self.opens


PRIMETIME_WINDOWS: Mapping[League, PrimetimeWindow] = MappingProxyType(
    {League.NFL: PrimetimeWindow(ZoneInfo("America/New_York"), time(18, 0))}
)


def is_primetime(contest: Contest) -> bool:
    """Whether ``contest`` is its league's primetime game, from its scheduled start alone."""
    window = PRIMETIME_WINDOWS.get(contest.league)
    if window is None or contest.start_tbd or contest.scheduled_start.tzinfo is None:
        return False
    return window.holds(contest.scheduled_start)
