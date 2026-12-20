"""Basketball card payloads; the teams come from the card's contest.

Two payloads cover a game's life:

- `BasketballGameCardPayload` draws a game under way, at a break, and final. A final is the same frame as the live
  card (the marks, the scores, the line score) with the meter settled and the loser dimmed, so the game's card
  can turn into its final in place, as football's does. Its bottom panel rotates as at any break, no caption among
  it, from the line score, which the stack draws as each team's best player. One payload keeps that one frame in
  one renderer, and its state's phase says which moment it is.
- `BasketballPregameCardPayload` draws a game not yet under way, scheduled or postponed. It has no score, no
  clock and no state, but its own numbers: the tip, the standings and the betting line.

Each card's `LayoutSupport` names the compromises its renderer makes on each board (`GAME_LAYOUT`, `FINAL_LAYOUT`,
`PREGAME_LAYOUT`).

A live card's 12 s turn has two 6 s halves, and each team's lane turns twice as fast: 3 s naming the team (its code
over its record), then 3 s of its counts (its fouls this period and its timeouts left). Which half and which phase are
up depends on how long the card has been on the board, so neither is ever part of a payload: the renderer reads both
from the render context. A caption held a whole turn has two halves of its own, the card's two from the one it went
up in: a play's turns to its players' stat lines, which its payload carries, for the second.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from omni.cards.base import LayoutSupport, ScoreboardCard
from omni.core.enum import PanelProfile
from omni.domain.baseball import WinLossRecord, WinProbability
from omni.domain.basketball import (
    UNSTARTED,
    BasketballGameState,
    BasketballPhase,
    BySide,
    FavoriteLine,
    PlayerLine,
    ScoringRun,
    StandingRanks,
    TeamBox,
    best_player,
    by_plus_minus_size,
)
from omni.events.basketball import BasketballCaption, PlayerRole

__all__ = [
    "FINAL_LAYOUT",
    "GAME_LAYOUT",
    "PREGAME_LAYOUT",
    "BasketballGameCard",
    "BasketballGameCardPayload",
    "BasketballPregameCard",
    "BasketballPregameCardPayload",
    "BestPlayers",
    "BlankPanel",
    "BoxLine",
    "BottomPanel",
    "CaptionPanel",
    "LineScorePanel",
    "PlayerLinesPanel",
    "TeamBoxPanel",
]


@dataclass(frozen=True, slots=True)
class LineScorePanel:
    """The bottom panel's default: points by period."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CaptionPanel:
    """One caption: a play, a timeout or a ruling.

    ``players`` are the lines of the players a play features (the scorer then the assister, the shooter, the
    fouler, the stealer then the player who lost the ball), as the read that told it had them, when its caption
    holds a whole turn: its second half shows them in place of its words. None for a caption that keeps its words
    all turn: one in a run, a timeout or a ruling.
    """

    caption: BasketballCaption
    players: tuple[PlayerLine, ...] = ()

    def __post_init__(self) -> None:
        if self.players and not self._featured(self.caption, self.players):
            raise ValueError("a caption's players are the ones it features, in its order")

    @classmethod
    def of(cls, caption: BasketballCaption, players: Sequence[PlayerLine]) -> CaptionPanel:
        """The panel for ``caption``, with ``players``' lines when they're the ones it features; without them
        otherwise, so the caption keeps its words."""
        lines = tuple(players)
        return cls(caption=caption, players=lines if cls._featured(caption, lines) else ())

    @property
    def roles(self) -> tuple[tuple[PlayerLine, PlayerRole], ...]:
        """Each player's line beside the part they played, in the caption's order; none without the lines."""
        return tuple(zip(self.players, (featured.role for featured in self.caption.featured)))

    @staticmethod
    def _featured(caption: BasketballCaption, players: tuple[PlayerLine, ...]) -> bool:
        names = tuple(featured.name for featured in caption.featured)
        return bool(players) and tuple(line.name for line in players) == names


class BoxLine(Enum):
    """Which of the team box's two lines a panel shows (`TeamBox`)."""

    FIRST = "first"  # FG%, threes, rebounds, assists, turnovers
    SECOND = "second"  # free throws, offensive rebounds, steals, blocks, personal fouls


@dataclass(frozen=True, slots=True, kw_only=True)
class TeamBoxPanel:
    """Each team's box score, one of its two lines (``line``)."""

    box: BySide[TeamBox]
    line: BoxLine = BoxLine.FIRST

    @classmethod
    def of(cls, away: Sequence[PlayerLine], home: Sequence[PlayerLine], line: BoxLine = BoxLine.FIRST) -> TeamBoxPanel:
        """Each team's box, summed from its players', showing ``line``."""
        return cls(box=BySide(TeamBox.of(away), TeamBox.of(home)), line=line)


@dataclass(frozen=True, slots=True, kw_only=True)
class PlayerLinesPanel:
    """One player from each team at the same place in its order by the size of the plus-minus (``rank`` 0 for the
    largest, `by_plus_minus_size`), away and home; a side is None when it has no player that far down."""

    rank: int
    players: BySide[PlayerLine | None]

    def __post_init__(self) -> None:
        if self.rank < 0:
            raise ValueError("ranks count from 0")

    @classmethod
    def ranked(cls, rank: int, away: Sequence[PlayerLine], home: Sequence[PlayerLine]) -> PlayerLinesPanel:
        """Each team's player at ``rank`` in its order by the size of the plus-minus."""

        def at(lines: Sequence[PlayerLine]) -> PlayerLine | None:
            order = by_plus_minus_size(lines)
            return order[rank] if 0 <= rank < len(order) else None

        return cls(rank=rank, players=BySide(at(away), at(home)))


@dataclass(frozen=True, slots=True)
class BlankPanel:
    """The panel left blank for the rest of a half: the play it showed went stale against a score that rose
    (`omni.app.nba_score_hold`)."""


BottomPanel = LineScorePanel | CaptionPanel | TeamBoxPanel | PlayerLinesPanel | BlankPanel
"""What the panel under a game card's team rows shows this turn."""


@dataclass(frozen=True, slots=True, kw_only=True)
class BestPlayers:
    """Each team's best player at a final, by plus-minus (the higher points on a tie); None for a team with no
    player lines."""

    players: BySide[PlayerLine | None]

    @classmethod
    def of(cls, away: Sequence[PlayerLine], home: Sequence[PlayerLine]) -> BestPlayers:
        return cls(players=BySide(best_player(away), best_player(home)))


_NO_RECORDS: BySide[WinLossRecord | None] = BySide(None, None)
_NO_FOULS: BySide[int | None] = BySide(None, None)
_NEITHER = BySide(False, False)


@dataclass(frozen=True, slots=True, kw_only=True)
class BasketballGameCardPayload:
    """A game under way, at a break, or final: its state, each club's record, the win meter, and the bottom panel.

    ``bottom`` is what the panel under the team rows shows this turn; a caption, or the blank one that clears it, only
    while play is on. ``run`` is an observed scoring run on while play is on. ``break_ends_at`` is when halftime is
    expected to end, for its countdown. ``best`` is each team's best player, at a final.

    ``just_scored`` is each side whose score has just risen, held green until its scoring play has shown
    (`omni.app.nba_score_hold`); the renderer greens a side while its scoring caption is up besides.

    ``fouls`` is each team's personal fouls in the period on the card, as the pipeline counted them from the players'
    lines (`omni.app.nba_fouls`); None for a team whose count isn't known (no players' lines, or a period the board
    began watching midway). The count is approximate: the data can't tell an offensive foul or a technical from any
    other. Whether a team is in the bonus is the feed's own flag on its side (`BasketballSide.in_bonus`), never this.
    """

    state: BasketballGameState
    records: BySide[WinLossRecord | None] = _NO_RECORDS  # as of tip-off; a final's include its result
    win_probability: WinProbability | None = None  # drives the meter while the game goes on; None hides it
    bottom: BottomPanel = LineScorePanel()
    run: ScoringRun | None = None
    break_ends_at: datetime | None = None
    best: BestPlayers | None = None
    fouls: BySide[int | None] = _NO_FOULS
    just_scored: BySide[bool] = _NEITHER

    def __post_init__(self) -> None:
        if any(count is not None and count < 0 for count in (self.fouls.away, self.fouls.home)):
            raise ValueError("a team's fouls can't be negative")
        phase = self.state.phase
        live = phase is BasketballPhase.LIVE
        if isinstance(self.bottom, CaptionPanel | BlankPanel) and not live:
            raise ValueError("a caption, or the blank that clears one, shows only while play is on")
        if self.run is not None and not live:
            raise ValueError("a run is on only while play is on")
        if self.break_ends_at is not None:
            if self.break_ends_at.tzinfo is None:
                raise ValueError("break_ends_at must be timezone-aware")
            if phase is not BasketballPhase.HALFTIME:
                raise ValueError("only halftime counts down to its end")
        if self.best is not None and phase is not BasketballPhase.FINAL:
            raise ValueError("a game's best players are named at its final")


BasketballGameCard = ScoreboardCard[BasketballGameCardPayload]


_NO_RANKS: BySide[StandingRanks | None] = BySide(None, None)


@dataclass(frozen=True, slots=True, kw_only=True)
class BasketballPregameCardPayload:
    """A game not yet under way: when it tips, each club's record and standing, and the favorite's line.

    ``phase`` is scheduled or postponed. A scheduled game has its ``tip``; a postponed one has its new tip once
    one is set, and None until then.
    """

    phase: BasketballPhase
    tip: datetime | None
    records: BySide[WinLossRecord | None] = _NO_RECORDS
    ranks: BySide[StandingRanks | None] = _NO_RANKS
    line: FavoriteLine | None = None

    def __post_init__(self) -> None:
        if self.phase not in UNSTARTED:
            raise ValueError("a pregame card is for a game not yet under way")
        if self.tip is None and self.phase is BasketballPhase.SCHEDULED:
            raise ValueError("a scheduled game has its tip")
        if self.tip is not None and self.tip.tzinfo is None:
            raise ValueError("tip must be timezone-aware")


BasketballPregameCard = ScoreboardCard[BasketballPregameCardPayload]


_PROFILES = frozenset({PanelProfile.QUAD_128X64, PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32})
_QUAD_RECORD = "quad_128x64: from 100 points the record drops to 5x7, under a 6x10 code"
_STACK_RECORD = "stack_64x64: with a three-digit score the record passes under the score's first two columns"

GAME_LAYOUT = LayoutSupport(
    profiles=_PROFILES,
    compromise_notes=(
        _QUAD_RECORD,
        _STACK_RECORD,
        "stack_64x64: the box score keeps FG% and rebounds, its second line the fouls and the free throws, and a "
        "player's line, held still, its minutes and as many of its stats as fit, the points without their shooting",
        "stack_64x64: a ruling's words split across the turn's halves",
        "stack_64x64: a play's second half shows one player's stats under the headline, without the name; two "
        "players take both lines, each one's name and the one stat that tells its part, the headline left out",
        "stack_64x64: a play's pair leads with its clubs' codes only where both lines have room for them, before a "
        "plus-minus; otherwise the names take the clubs' colors in their place",
        "stack_64x64: a run takes the bottom panel from the line score and the stat panels, though never a caption",
        "stack_64x64: the counts stack the timeouts left over the fouls, without the ×, the fouls in 4x6 under the score"
        " with two blank columns before their label; from 100 the timeouts left in 4x6 sit against theirs",
        "single_64x32: no bottom panel, so no line score, captions, rulings, stat panels or run",
        "single_64x32: a timeout shows T/O over the team's code in place of the clock and the period",
        "single_64x32: the period is a size down, its number in 5x7 and its suffix in 4x6",
        "single_64x32: the counts stack the timeouts left over the fouls, without the ×, the fouls in 4x6 under the score;"
        " boxed from nine (9+), they run against a 1xx score's first column",
    ),
)
"""A live or break card's boards and compromises."""

FINAL_LAYOUT = LayoutSupport(
    profiles=_PROFILES,
    compromise_notes=(
        _QUAD_RECORD,
        _STACK_RECORD,
        "stack_64x64: the final's line score gives its place to each team's best player, winner first",
        "single_64x32: a big F stands for FINAL, with no line score, best players or stat panels",
    ),
)
"""A final's boards and compromises."""

PREGAME_LAYOUT = LayoutSupport(
    profiles=_PROFILES,
    compromise_notes=(
        "quad_128x64: the odds drop their spread when it would leave no blank column before the tip beside them",
        "stack_64x64: no standings, and odds wider than the board drop their spread",
        "single_64x32: no standings, the moneyline without its spread, and no odds on a postponed game",
    ),
)
"""A pregame or postponed card's boards and compromises."""
