"""Football card payloads; the teams come from the card's contest.

A pregame card (`FootballPregamePayload`) names when the game is scheduled to kick off, and by whose schedule, with
the clubs' regular-season records when they can be verified; a final's card carries them with its result counted in
(`LiveFootballCardPayload.records`). The records are for the cards alone: the board's policy never reads them.

A caption names the play-feed entry it is (`StagedCaption`), with the bounds it airs within on the monotonic clock, so
whatever draws a card can tell one entry from another, and when one may first go up. A final can name the entry that
decided it (`LiveFootballCardPayload.decided_by`).

While no caption is up, the play strip shows one of the game's panels instead (`StripPanel`), from the numbers the
plays vouch for (`FootballBox`); which panels those are is `strip_panels`, and which is up is the pipeline's to say.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from omni.cards.base import ScoreboardCard
from omni.core.clock import MonotonicTime
from omni.core.enum import StrEnumMixin
from omni.core.ids import SourceRef
from omni.domain.baseball import WinProbability
from omni.domain.basketball import BySide
from omni.domain.football import FootballGameState, FootballInterval, PlaySummary
from omni.domain.football_box import FootballBox
from omni.domain.football_records import FootballRecord, RegularSeasonRecords

__all__ = [
    "FootballPregameCard",
    "FootballPregamePayload",
    "LiveFootballCard",
    "LiveFootballCardPayload",
    "PlayRef",
    "ScheduledKickoff",
    "StagedCaption",
    "StripPanel",
    "strip_panels",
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


class StripPanel(StrEnumMixin, str, Enum):
    """What the play strip shows while no caption is up, in the order the panels take turns."""

    NEXT = "next"  # at a break a kickoff ends: who receives the second half's, or overtime's coin toss
    LINE_SCORE = "line_score"  # each side's points by quarter
    TEAM_STATS = "team_stats"  # each team's yards, first downs, turnovers and penalties
    PASSERS = "passers"  # each side's passer, away over home
    RECENT = "recent"  # the players in the latest plays


def strip_panels(state: FootballGameState, box: FootballBox | None) -> tuple[StripPanel, ...]:
    """The panels a strip with no caption up may show beside ``state``, in turn order: one rule for every state, between
    plays, at a break (a quarter's end, the half, regulation's end, an overtime period's end) or at the final. They
    are the panels whose numbers ``box`` vouches for, after what's next at a break a kickoff ends (over halftime once
    its receiver is known, or at a tied regulation's end)."""
    panels: list[StripPanel] = []
    halftime = state.interval is FootballInterval.HALFTIME
    if (halftime and state.receiving is not None) or state.overtime_next:
        panels.append(StripPanel.NEXT)
    if box is not None:
        known = (
            (StripPanel.LINE_SCORE, box.line_score is not None),
            (StripPanel.TEAM_STATS, box.teams is not None),
            (StripPanel.PASSERS, box.passers is not None),
            (StripPanel.RECENT, bool(box.recent)),
        )
        panels += [panel for panel, shown in known if shown]
    return tuple(panels)


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveFootballCardPayload:
    """What a live football card shows: the game's state, the last play, and the win meter.

    ``box`` is the game's numbers as the plays vouch for them, and ``panel`` the one the strip shows while no caption
    is up; it must be one of `strip_panels`. None shows nothing there but what's next at a break. ``records`` are a
    final's: each club's regular-season record with the game's result in (`RegularSeasonRecords.after`), a side None
    when it can't be verified, or None with no records at all.
    """

    state: FootballGameState
    last_play: PlaySummary | None = None  # None hides the play strip
    win_probability: WinProbability | None = None  # drives the per-team meter; None hides it
    break_ends_at: datetime | None = None  # when a break is expected to end; halftime counts down to it
    caption: StagedCaption | None = None  # which entry ``last_play`` is, and its bounds
    decided_by: PlayRef | None = None  # a final: the entry that decided it, once known
    box: FootballBox | None = None
    panel: StripPanel | None = None
    records: BySide[FootballRecord | None] | None = None

    def __post_init__(self) -> None:
        if self.panel is not None and self.panel not in strip_panels(self.state, self.box):
            raise ValueError(f"the strip can't show its {self.panel.value} panel beside this state and box")
        if self.records is not None and self.state.interval is not FootballInterval.FINAL:
            raise ValueError("a card carries the clubs' records only at the final")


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
