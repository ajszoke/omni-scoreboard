"""Primetime: a league's national window, read from a game's scheduled start (`BOARD_POLICY.md` §3.2).

An NFL game is primetime when its scheduled kickoff, read in Eastern time (the league's own time zone), falls on any day
but Sunday, whatever the hour, or on a Sunday at or after 6:00 PM: the user's rule (2026-12-07, widened 2026-12-10 to
every game off Sunday). Off Sunday every game is a national window: Thursday's, Monday's (a doubleheader's both),
Saturday's and Friday's, Thanksgiving's and Christmas's afternoons among them. On Sunday only the night game is: the
early and late windows start at 1:00 and 4:05-4:25 PM, and an international game in the morning. The day and the hour
are both read in Eastern time, so a kickoff late on a Saturday night Eastern is Saturday's, though it's already Sunday
in UTC; the schedule's start is an instant, so the reading follows daylight saving time. Most preseason games are
played off Sunday, so they count too, and the preseason nerf then drops each a tier, to a matinee, wherever the source
marks the preseason (`omni.policy.season_stage`). A start still to be set (`Contest.start_tbd`) or without a time zone
can't be placed, so it isn't primetime.

Only the NFL has a window. The NBA's national games have none (most of its games tip at 7:00 PM Eastern or later) and
its source carries no national-TV flag, so no NBA game is primetime; nor is any other league's.
"""

from __future__ import annotations

from calendar import Day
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
    """A league's national window, read in the league's own ``zone``: a start on any day but ``regional``, whatever
    the hour, and on that day one at or after ``opens``, until midnight."""

    zone: ZoneInfo
    opens: time
    regional: Day = Day.SUNDAY  # the day whose games before ``opens`` are regional, not national

    def holds(self, start: datetime) -> bool:
        """Whether a game starting at ``start`` (timezone-aware) is in the window: its day and its hour both read in
        the league's zone."""
        local = start.astimezone(self.zone)
        return local.weekday() != self.regional or local.time() >= self.opens


PRIMETIME_WINDOWS: Mapping[League, PrimetimeWindow] = MappingProxyType(
    {League.NFL: PrimetimeWindow(ZoneInfo("America/New_York"), time(18, 0))}
)


def is_primetime(contest: Contest) -> bool:
    """Whether ``contest`` is its league's primetime game, from its scheduled start alone."""
    window = PRIMETIME_WINDOWS.get(contest.league)
    if window is None or contest.start_tbd or contest.scheduled_start.tzinfo is None:
        return False
    return window.holds(contest.scheduled_start)
