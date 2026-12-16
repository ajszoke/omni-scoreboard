"""An NFL club's regular-season record, as the pregame card shows it: wins, losses and ties through a settled week;
and, on the final's card, with the game's own result counted in (`RegularSeasonRecords.after`).

These records are for the cards alone. The board's policy never reads them: NFL's `GameFacts.records` stays unknown,
so a record's arrival moves no share, turn or stake. A policy that weighs them is a new, versioned policy.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from omni.domain.basketball import BySide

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
    through that week has no final yet. ``game_week`` is the game's own week when it's a regular-season game; None
    for a postseason game, whose result the regular season's records don't count."""

    away: FootballRecord | None
    home: FootballRecord | None
    season: int
    through_week: int
    snapshot: str
    game_week: int | None = None

    def __post_init__(self) -> None:
        if self.through_week < 1:
            raise ValueError("records run through a week of the season")
        if not self.snapshot:
            raise ValueError("records name the snapshot they were counted from")
        if self.game_week is not None and self.game_week <= self.through_week:
            raise ValueError("records count through a week before the game's own")

    def after(self, away_score: int, home_score: int) -> BySide[FootballRecord | None]:
        """Each club's record once the game is final, as NBA's final shows its clubs' with the night's game in.

        A regular-season game's result is counted into each club's known record when they run through the week right
        before the game's. When they stop short of it, a game of either club's in between may be missing, so neither
        is shown: never a guess. A postseason game's records stand as the regular season left them.
        """
        week = self.game_week
        if week is None:
            return BySide(self.away, self.home)
        if self.through_week != week - 1:
            return BySide(None, None)
        away_won, home_won = away_score > home_score, home_score > away_score
        return BySide(
            _with(self.away, won=away_won, lost=home_won),
            _with(self.home, won=home_won, lost=away_won),
        )


def _with(record: FootballRecord | None, *, won: bool, lost: bool) -> FootballRecord | None:
    """``record`` with one more game: a win, a loss, or (neither) a tie."""
    if record is None:
        return None
    if won:
        return replace(record, wins=record.wins + 1)
    if lost:
        return replace(record, losses=record.losses + 1)
    return replace(record, ties=record.ties + 1)
