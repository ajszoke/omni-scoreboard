"""An NFL club's regular-season record, as the pregame card shows it: wins, losses and ties through a settled week.

These records are for the card alone. The board's policy never reads them: NFL's `GameFacts.records` stays unknown,
so a record's arrival moves no share, turn or stake. A policy that weighs them is a new, versioned policy.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["FootballRecord", "RegularSeasonRecords"]


@dataclass(frozen=True, slots=True, kw_only=True)
class FootballRecord:
    """A club's regular-season wins, losses and ties. A tie counts for both clubs."""

    wins: int
    losses: int
    ties: int = 0

    def __post_init__(self) -> None:
        if min(self.wins, self.losses, self.ties) < 0:
            raise ValueError("a record can't be negative")

    def __str__(self) -> str:
        """``10-6-1``, or ``9-8`` with no ties, as the league's standings write it."""
        return f"{self.wins}-{self.losses}-{self.ties}" if self.ties else f"{self.wins}-{self.losses}"


@dataclass(frozen=True, slots=True, kw_only=True)
class RegularSeasonRecords:
    """Both clubs' regular-season records for one game, counted through ``through_week``: the latest week of
    ``season`` settled before the game's own. ``snapshot`` names the schedule snapshot they were counted from (its
    revision), so a replay can say which. A side is None when its record can't be verified, as when a game of its own
    through that week has no final yet."""

    away: FootballRecord | None
    home: FootballRecord | None
    season: int
    through_week: int
    snapshot: str

    def __post_init__(self) -> None:
        if self.through_week < 1:
            raise ValueError("records run through a week of the season")
        if not self.snapshot:
            raise ValueError("records name the snapshot they were counted from")
