"""Football card payloads; the teams come from the card's contest.

A pregame card (`FootballPregamePayload`) names when the game is scheduled to kick off, and by whose schedule, with
the clubs' regular-season records when they can be verified. The records are for the card alone: the board's policy
never reads them.

A caption names the play-feed entry it is (`StagedCaption`), with the bounds it airs within on the monotonic clock, so
whatever draws a card can tell one entry from another, and when one may first go up. A final can name the entry that
decided it (`LiveFootballCardPayload.decided_by`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from omni.cards.base import ScoreboardCard
from omni.core.clock import MonotonicTime
from omni.core.ids import SourceRef
from omni.domain.baseball import WinProbability
from omni.domain.football import FootballGameState, PlaySummary
from omni.domain.football_records import RegularSeasonRecords

__all__ = [
    "FootballPregameCard",
    "FootballPregamePayload",
    "LiveFootballCard",
    "LiveFootballCardPayload",
    "PlayRef",
    "ScheduledKickoff",
    "StagedCaption",
]


@dataclass(frozen=True, slots=True)
class PlayRef:
    """Which play-feed entry: its key, stable across reads; the play it's about (a ruling and a try share their
    play's); and how many rulings that play had had by it."""

    entry: str
    moment: str
    revision: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class StagedCaption:
    """Which entry a card's caption is, and when it may air, on the monotonic clock: it never first goes up at or
    after ``latest_start``, and it's gone by ``hard_end``, up or not."""

    play: PlayRef
    latest_start: MonotonicTime
    hard_end: MonotonicTime


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveFootballCardPayload:
    """What a live football card shows: the game's state, the last play, and the win meter."""

    state: FootballGameState
    last_play: PlaySummary | None = None  # None hides the play strip
    win_probability: WinProbability | None = None  # drives the per-team meter; None hides it
    break_ends_at: datetime | None = None  # when a break is expected to end; halftime counts down to it
    caption: StagedCaption | None = None  # which entry ``last_play`` is, and its bounds
    decided_by: PlayRef | None = None  # a final: the entry that decided it, once known


LiveFootballCard = ScoreboardCard[LiveFootballCardPayload]


@dataclass(frozen=True, slots=True)
class ScheduledKickoff:
    """When a game is scheduled to kick off, and whose schedule says so."""

    at: datetime
    source: SourceRef

    def __post_init__(self) -> None:
        if self.at.tzinfo is None:
            raise ValueError("a kickoff must be timezone-aware")


@dataclass(frozen=True, slots=True, kw_only=True)
class FootballPregamePayload:
    """A game not yet under way: its scheduled kickoff, and the clubs' regular-season records when they're verified
    (None until then, or when they can't be). The records are frozen once the card may first show."""

    kickoff: ScheduledKickoff
    records: RegularSeasonRecords | None = None


FootballPregameCard = ScoreboardCard[FootballPregamePayload]
