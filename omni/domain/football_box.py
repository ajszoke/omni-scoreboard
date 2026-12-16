"""A football game in numbers, as its plays tell it: each player's line, each team's totals, and the line score.

The play feed is the only source of these: the scoreboard row carries the score and the field, never a box score. So
everything here is counted from the plays, and a board shows only what the plays can vouch for (`FootballBox`): the
line score only while its totals agree with the scoreboard's, and the rest only once the feed has been read through,
since a partial read undercounts every total.

A play with a clear winner and loser names both players in its caption (`PlayMatchup`): an interception, a sack, a
lost fumble, and a touchdown pass, whose passer and receiver both won it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from omni.core.enum import HomeAway, StrEnumMixin
from omni.domain.basketball import BySide

__all__ = [
    "RATING_MIN_ATTEMPTS",
    "FootballBox",
    "MatchupLine",
    "PlayMatchup",
    "PlayRole",
    "PlayerGameLine",
    "TeamGameStats",
    "passer_rating",
]

RATING_MIN_ATTEMPTS = 5  # a passer rating over fewer attempts swings too wildly to mean much
_RATING_CAP = 2.375  # each of the rating's four parts is held to 0..2.375


def passer_rating(*, completions: int, attempts: int, yards: int, touchdowns: int, interceptions: int) -> float:
    """The NFL passer rating, to one decimal: completion rate, yards, touchdowns and interceptions per attempt, each
    scaled and held to 0..2.375, then averaged and put on a 0..158.3 scale."""
    if attempts <= 0:
        raise ValueError("a passer rating needs an attempt")
    parts = (
        (completions / attempts - 0.3) * 5,
        (yards / attempts - 3) * 0.25,
        touchdowns / attempts * 20,
        _RATING_CAP - interceptions / attempts * 25,
    )
    return round(sum(min(max(part, 0.0), _RATING_CAP) for part in parts) / 6 * 100, 1)


@dataclass(frozen=True, slots=True, kw_only=True)
class PlayerGameLine:
    """One player's game so far, and the side the plays put him on. ``touchdowns`` are those scored with the ball
    (rushing, receiving, returns); a passer's are ``passing_touchdowns``. ``recoveries`` are fumbles he recovered."""

    name: str
    side: HomeAway
    completions: int = 0
    attempts: int = 0
    passing_yards: int = 0
    passing_touchdowns: int = 0
    interceptions_thrown: int = 0
    times_sacked: int = 0
    carries: int = 0
    rushing_yards: int = 0
    receptions: int = 0
    receiving_yards: int = 0
    returns: int = 0
    return_yards: int = 0
    touchdowns: int = 0
    fumbles: int = 0
    tackles: int = 0
    sacks: float = 0.0
    interceptions: int = 0
    recoveries: int = 0

    @property
    def all_purpose_yards(self) -> int:
        return self.rushing_yards + self.receiving_yards + self.return_yards

    @property
    def passer_rating(self) -> float | None:
        """His passer rating (`passer_rating`), once he has thrown `RATING_MIN_ATTEMPTS` passes; None before."""
        if self.attempts < RATING_MIN_ATTEMPTS:
            return None
        return passer_rating(
            completions=self.completions,
            attempts=self.attempts,
            yards=self.passing_yards,
            touchdowns=self.passing_touchdowns,
            interceptions=self.interceptions_thrown,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamGameStats:
    """A team's game so far, from its own plays: net passing yards (less what its sacks lost), rushing yards, first
    downs, turnovers (interceptions thrown and fumbles lost on its snaps), and the penalties enforced against it."""

    passing_yards: int = 0
    rushing_yards: int = 0
    first_downs: int = 0
    turnovers: int = 0
    penalties: int = 0
    penalty_yards: int = 0

    @property
    def total_yards(self) -> int:
        return self.passing_yards + self.rushing_yards


@dataclass(frozen=True, slots=True, kw_only=True)
class FootballBox:
    """What a board may show of a game's numbers, each part None (or empty) while the plays can't vouch for it.

    ``line_score`` is each side's points by period, from the first through the one under way. ``teams`` is each
    team's totals, and ``passers`` each side's passer with the most attempts (None for a side yet to throw). ``recent``
    is up to two players from the latest plays, for a board to show as they come: one a side, away first, where both
    sides have one; otherwise the side's two latest.
    """

    line_score: BySide[tuple[int, ...]] | None = None
    teams: BySide[TeamGameStats] | None = None
    passers: BySide[PlayerGameLine | None] | None = None
    recent: tuple[PlayerGameLine, ...] = ()

    def __post_init__(self) -> None:
        if self.line_score is not None and len(self.line_score.away) != len(self.line_score.home):
            raise ValueError("both sides' line scores run through the same periods")
        if len(self.recent) > 2:
            raise ValueError("a box names at most two recent players")
        if self.passers is not None and not (self.passers.away or self.passers.home):
            raise ValueError("a box names passers only once one has thrown")


class PlayRole(StrEnumMixin, str, Enum):
    """A player's part in a play with a winner and a loser."""

    PASSER = "passer"  # threw it: a touchdown pass, or one picked off
    RECEIVER = "receiver"  # caught a touchdown pass
    INTERCEPTOR = "interceptor"
    SACKED = "sacked"  # the passer brought down behind the line
    SACKER = "sacker"
    FUMBLER = "fumbler"  # lost the ball
    RECOVERER = "recoverer"  # took it for the other side


@dataclass(frozen=True, slots=True, kw_only=True)
class MatchupLine:
    """One player in a play's matchup: whether his side won the play, his part in it, and his line as of it."""

    won: bool
    role: PlayRole
    line: PlayerGameLine


@dataclass(frozen=True, slots=True, kw_only=True)
class PlayMatchup:
    """A play's two players, the offense's first: the passer and the interceptor, the sacked passer and the sacker,
    the fumbler and the recoverer, or a touchdown's passer and receiver."""

    first: MatchupLine
    second: MatchupLine

    @property
    def lines(self) -> tuple[MatchupLine, MatchupLine]:
        return self.first, self.second
