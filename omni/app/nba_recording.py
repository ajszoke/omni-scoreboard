"""What the board showed of NBA, recorded beside what it read: the panel's half of the board's BALLDONTLIE recording.

The shared app records every answer its NBA source gets (`omni.providers.balldontlie_recording`) and, here, what it
put on the panel, each in its night's folder under `BOARD_RECORDINGS` (``build/recordings/balldontlie/nba/board/``)
and on the same monotonic clock, so a reader can line up a read's arrival with what the panel showed of it.

`NbaPanelRecorder` is a `omni.app.loop.PanelWatcher`. It hears of every frame the display said it showed, and writes
a line to the night's ``shown.jsonl`` (`NbaShown`) only when what an NBA card shows changes:

- ``up``: an NBA card's first frame after another card, a frame of the board's own, an interruption, or nothing;
- ``changed``: what the card up shows changed (its score, its clock, its panel, ...);
- ``down``: another card or a board frame went up in its place (``replaced_by`` names the frame: idle, held or
  offline), or the board took in an interruption (``interruption``: the host's sleep or stall, or the display's
  loss), stamped at the last moment the display was known to show the card.

Each line carries the display's word: ``at`` (UTC) and ``monotonic`` (the board's monotonic clock, as the reads'
records do), with the game's BALLDONTLIE id, the card's id and the matchup. What a card shows (`ShownCard`) is its
payload as the renderer reads it, in words rather than pixels:

- the card's kind and the game's phase; the clock as the board names it (``Q3 6:07``, ``Q4 :48.2``, ``END Q1``,
  ``HALF``, ``FINAL``, ``FINAL OT``), or a pregame card's ``tip``;
- the score as the card shows it, away then home, which can trail the slate: while a risen score is held, the points
  of its scoring plays still waiting behind the caption up stay off it (`omni.app.nba_score_hold`), so an and-one
  reads 12 beside its basket and 13 beside its free throw; and ``green``, away then home, whether each side's score
  is drawn green (`omni.renderers.live_basketball.greened_sides`: just risen, or a scoring caption up for it);
- each side's timeouts left and fouls this period, whether each side is in the bonus, and the side whose timeout is
  on;
- the bottom panel (`ShownPanel`): a caption's tone, headline and detail, with the full lines of the players its
  second half shows; the line score's points by period, as shown (a held point off its period too); each team's box
  line, the first or the second (``box_line``), in the board's columns; the players' duel, its rank and each side's
  line; or a blank, where a play gone stale came off;
- the run on, worded as the board draws it (`omni.renderers.live_basketball.run_lines`, its two lines on one: ``MIN
  7-2 LAST 1:28``, an answer's points after the dash), halftime's end, a final's best players, and whether the card
  was drawn stale.

Each is read from the payload the renderer draws, through the renderer's own rule where it has one, so the record
says what the panel showed rather than what the slate said. Which half of a turn a panel is in follows from when it
went up, so it isn't written. Nothing about another league's card is: an NBA card going down says only that something
else went up. The meter's market reading and the pregame odds come from sources whose terms allow no recording, so
neither is kept.

A recorder that fails is off for the rest of the run, and says so once (`NightFolders.stop`); the board paints on.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from omni.app.expiry import RECORDINGS
from omni.cards.base import CardId, CardKind, ScoreboardCard
from omni.cards.basketball import (
    BasketballGameCardPayload,
    BasketballPregameCardPayload,
    BestPlayers,
    BlankPanel,
    BottomPanel,
    BoxLine,
    CaptionPanel,
    PlayerLinesPanel,
    TeamBoxPanel,
)
from omni.core.clock import ClockReading
from omni.core.enum import HomeAway, League, StrEnumMixin
from omni.core.ids import LeagueScopedId
from omni.domain.basketball import (
    BasketballGameState,
    BasketballPhase,
    BySide,
    PlayerLine,
    ScoringRun,
    TeamBox,
    period_label,
)
from omni.domain.contest import TeamGame
from omni.domain.football import PlayTone
from omni.providers.balldontlie_recording import NightFolders, instant_text
from omni.renderers.live_basketball import greened_sides, run_lines
from omni.tower.board import BoardFrame, BoardPayload, FrameKind
from omni.tower.interruption import Interruption, InterruptionReason

__all__ = [
    "BOARD_RECORDINGS",
    "SHOWN_FILE",
    "NbaPanelRecorder",
    "NbaShown",
    "PanelKind",
    "ShownCard",
    "ShownChange",
    "ShownPanel",
    "clock_text",
    "line_text",
]

BOARD_RECORDINGS = RECORDINGS / "balldontlie" / "nba" / "board"  # beside the recorder's own nights
SHOWN_FILE = "shown.jsonl"
_NBA_PAYLOADS = (BasketballGameCardPayload, BasketballPregameCardPayload)


class ShownChange(StrEnumMixin, str, Enum):
    """What a line of ``shown.jsonl`` says happened to an NBA card on the panel."""

    UP = "up"
    CHANGED = "changed"
    DOWN = "down"


class PanelKind(StrEnumMixin, str, Enum):
    """What the bottom panel holds."""

    CAPTION = "caption"
    LINE_SCORE = "line score"
    TEAM_BOX = "team box"
    PLAYERS = "players"
    BLANK = "blank"


@dataclass(frozen=True, slots=True, kw_only=True)
class ShownPanel:
    """A game card's bottom panel in words: a caption's tone, headline and detail, and the lines it shows (a
    caption's players, each team's points by period or box line, the duel's two players), each led by its club's
    code but a caption's; the duel's rank, from 1. A blank panel has its kind alone."""

    kind: PanelKind
    tone: PlayTone | None = None
    headline: str | None = None
    detail: str | None = None
    rank: int | None = None
    box_line: BoxLine | None = None
    lines: tuple[str, ...] = ()

    @classmethod
    def of(cls, bottom: BottomPanel, codes: BySide[str], state: BasketballGameState) -> ShownPanel:
        sides = (HomeAway.AWAY, HomeAway.HOME)
        if isinstance(bottom, CaptionPanel):
            words = bottom.caption.words(codes)
            lines = tuple(line_text(player) for player in bottom.players)
            return cls(
                kind=PanelKind.CAPTION, tone=words.tone, headline=words.headline, detail=words.detail, lines=lines
            )
        if isinstance(bottom, TeamBoxPanel):
            boxes = tuple(_box_text(codes[side], bottom.box[side], bottom.line) for side in sides)
            return cls(kind=PanelKind.TEAM_BOX, box_line=bottom.line, lines=boxes)
        if isinstance(bottom, PlayerLinesPanel):
            duel = tuple(_coded(codes[side], bottom.players[side]) for side in sides)
            return cls(kind=PanelKind.PLAYERS, rank=bottom.rank + 1, lines=duel)
        if isinstance(bottom, BlankPanel):
            return cls(kind=PanelKind.BLANK)
        periods = tuple(" ".join((codes[side], *map(str, state.side(side).periods))) for side in sides)
        return cls(kind=PanelKind.LINE_SCORE, lines=periods)

    def record(self) -> dict[str, Any]:
        record: dict[str, Any] = {"kind": self.kind.value}
        if self.tone is not None:
            record["tone"] = self.tone.value
        if self.headline is not None:
            record["headline"] = self.headline
        if self.detail is not None:
            record["detail"] = self.detail
        if self.rank is not None:
            record["rank"] = self.rank
        if self.box_line is not None:
            record["box_line"] = self.box_line.value
        if self.lines:
            record["lines"] = list(self.lines)
        return record


@dataclass(frozen=True, slots=True, kw_only=True)
class ShownCard:
    """What an NBA card shows, as a line of ``shown.jsonl`` keeps it (the module's docstring lists it). A pregame card
    has its phase and tip alone."""

    kind: CardKind
    phase: BasketballPhase
    stale: bool = False
    tip: datetime | None = None
    clock: str | None = None
    score: BySide[int] | None = None
    green: BySide[bool] | None = None
    timeouts: BySide[int | None] | None = None
    fouls: BySide[int | None] | None = None
    bonus: BySide[bool] | None = None
    timeout: HomeAway | None = None
    panel: ShownPanel | None = None
    run: str | None = None
    break_ends: datetime | None = None
    best: tuple[str, ...] = ()

    @classmethod
    def of(cls, card: ScoreboardCard[Any], game: TeamGame, *, stale: bool) -> ShownCard:
        """What ``card``, of ``game``, shows, drawn stale or not."""
        payload = card.payload
        if isinstance(payload, BasketballPregameCardPayload):
            return cls(kind=card.kind, phase=payload.phase, stale=stale, tip=payload.tip)
        assert isinstance(payload, BasketballGameCardPayload)  # an NBA card is one or the other
        codes = BySide(game.away.abbreviation, game.home.abbreviation)
        state = payload.state
        return cls(
            kind=card.kind,
            phase=state.phase,
            stale=stale,
            clock=clock_text(state),
            score=BySide(state.away.score, state.home.score),
            green=greened_sides(payload),
            timeouts=BySide(state.away.timeouts, state.home.timeouts),
            fouls=payload.fouls,
            bonus=BySide(state.away.in_bonus, state.home.in_bonus),
            timeout=state.timeout,
            panel=ShownPanel.of(payload.bottom, codes, state),
            run=_run_text(payload.run, codes),
            break_ends=payload.break_ends_at,
            best=_best(payload.best, codes),
        )

    def record(self) -> dict[str, Any]:
        record: dict[str, Any] = {"kind": self.kind.value, "phase": self.phase.value}
        if self.stale:
            record["stale"] = True
        if self.tip is not None:
            record["tip"] = instant_text(self.tip)
        if self.clock is not None:
            record["clock"] = self.clock
        if self.score is not None:
            record["score"] = [self.score.away, self.score.home]
        for name, pair in (
            ("green", self.green),
            ("timeouts", self.timeouts),
            ("fouls", self.fouls),
            ("bonus", self.bonus),
        ):
            if pair is not None:
                record[name] = [pair.away, pair.home]
        if self.timeout is not None:
            record["timeout"] = self.timeout.value
        if self.panel is not None:
            record["panel"] = self.panel.record()
        if self.run is not None:
            record["run"] = self.run
        if self.break_ends is not None:
            record["break_ends"] = instant_text(self.break_ends)
        if self.best:
            record["best"] = list(self.best)
        return record


@dataclass(frozen=True, slots=True, kw_only=True)
class NbaShown:
    """A line of ``shown.jsonl``: what happened to an NBA card on the panel, and when the display said so."""

    change: ShownChange
    at: ClockReading
    game: LeagueScopedId
    card: CardId
    matchup: BySide[str]
    shown: ShownCard | None = None  # what it shows, up or changed; None as it goes down
    replaced_by: FrameKind | None = None  # the board's own frame that took its place
    interruption: InterruptionReason | None = None  # the interruption that took it down

    def __post_init__(self) -> None:
        if (self.shown is None) != (self.change is ShownChange.DOWN):
            raise ValueError("a card up or changed says what it shows, and one going down doesn't")
        if self.change is not ShownChange.DOWN and (self.replaced_by is not None or self.interruption is not None):
            raise ValueError("only a card going down was replaced or interrupted")

    def record(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "change": self.change.value,
            "at": instant_text(self.at.utc),
            "monotonic": round(self.at.monotonic.seconds, 3),
            "game": self.game.raw,
            "card": self.card.raw,
            "matchup": f"{self.matchup.away}@{self.matchup.home}",
        }
        if self.shown is not None:
            record.update(self.shown.record())
        if self.replaced_by is not None:
            record["replaced_by"] = self.replaced_by.value
        if self.interruption is not None:
            record["interruption"] = self.interruption.value
        return record


@dataclass(frozen=True, slots=True)
class _Up:
    """The NBA card on the panel, as last written: the card, what it shows, whether it was drawn stale, and the
    reading of its last line."""

    card: ScoreboardCard[Any]
    game: TeamGame
    shown: ShownCard
    stale: bool
    since: ClockReading


class NbaPanelRecorder:
    """Writes what the panel showed of NBA to each night's ``shown.jsonl`` in ``folders``, a line a change. Told only
    from the frame loop, so it keeps no lock of its own; ``folders`` keeps theirs."""

    def __init__(self, folders: NightFolders) -> None:
        self._folders = folders
        self._up: _Up | None = None

    def shown(self, payload: BoardPayload, at: ClockReading, *, stale: bool) -> None:
        if not self._folders.recording:
            return
        try:
            self._shown(payload, at, stale)
        except Exception as exc:  # a record that can't be written never holds up the board's frame
            self._folders.stop(exc)

    def interrupted(self, interruption: Interruption) -> None:
        if not self._folders.recording:
            return
        try:
            self._down(interruption.before, interruption=interruption.reason)
        except Exception as exc:  # as above
            self._folders.stop(exc)

    def _shown(self, payload: BoardPayload, at: ClockReading, stale: bool) -> None:
        up = self._up
        if up is not None and payload is up.card and stale == up.stale:
            return  # the frame of the card up, as last written
        if isinstance(payload, BoardFrame):
            self._down(at, replaced_by=payload.kind)
            return
        if not _nba(payload):
            self._down(at)
            return
        game = payload.contest
        assert isinstance(game, TeamGame)  # `_nba` checked
        shown = ShownCard.of(payload, game, stale=stale)
        if up is not None and up.card.id == payload.id:
            changed = shown != up.shown
            self._up = _Up(payload, game, shown, stale, at if changed else up.since)
            if changed:
                self._write(game, NbaShown(change=ShownChange.CHANGED, at=at, **_names(game, payload), shown=shown))
            return
        self._down(at)
        self._up = _Up(payload, game, shown, stale, at)
        self._write(game, NbaShown(change=ShownChange.UP, at=at, **_names(game, payload), shown=shown))

    def _down(
        self, at: ClockReading, *, replaced_by: FrameKind | None = None, interruption: InterruptionReason | None = None
    ) -> None:
        """The card up came down at ``at``, or as of its last line when that's later."""
        up = self._up
        if up is None:
            return
        self._up = None
        when = at if at.monotonic >= up.since.monotonic else up.since
        names = _names(up.game, up.card)
        self._write(
            up.game,
            NbaShown(change=ShownChange.DOWN, at=when, **names, replaced_by=replaced_by, interruption=interruption),
        )

    def _write(self, game: TeamGame, line: NbaShown) -> None:
        """Write ``line`` in its game's night, as BALLDONTLIE files the game; today's for a game it files under none."""
        day = game.provider_date if game.provider_date is not None else self._folders.today()
        self._folders.append(day, SHOWN_FILE, line.record())


def _names(game: TeamGame, card: ScoreboardCard[Any]) -> dict[str, Any]:
    return {"game": game.id, "card": card.id, "matchup": BySide(game.away.abbreviation, game.home.abbreviation)}


def _nba(card: ScoreboardCard[Any]) -> bool:
    """Whether a card is one of NBA's game or pregame cards."""
    return card.league is League.NBA and isinstance(card.contest, TeamGame) and isinstance(card.payload, _NBA_PAYLOADS)


def clock_text(state: BasketballGameState) -> str:
    """The game's clock as the board names it: ``Q3 6:07``, ``Q4 :48.2`` (``Q3 --:--`` while the feed hasn't said),
    ``END Q1``, ``HALF``, ``FINAL``, ``FINAL OT``."""
    label = period_label(state.period)
    if state.phase is BasketballPhase.LIVE:
        return f"{label} {state.clock.text if state.clock is not None else '--:--'}"
    if state.phase is BasketballPhase.END_OF_PERIOD:
        return f"END {label}"
    if state.phase is BasketballPhase.HALFTIME:
        return "HALF"
    return f"FINAL {label}" if state.is_overtime else "FINAL"


def line_text(line: PlayerLine) -> str:
    """A player's whole line, whatever the board's lane had room for: ``N.Jokic +12 31 MIN 28 PTS 11/18 FG 2/5 3PT 4/4
    FT 12 REB 9 AST 1 STL 0 BLK 3 TO 2 PF`` (the minutes left out when they aren't known)."""
    minutes = f" {line.minutes} MIN" if line.minutes is not None else ""
    return (
        f"{line.name} {line.plus_minus:+d}{minutes} {line.points} PTS {line.fg_made}/{line.fg_attempted} FG"
        f" {line.threes_made}/{line.threes_attempted} 3PT {line.ft_made}/{line.ft_attempted} FT {line.rebounds} REB"
        f" {line.assists} AST {line.steals} STL {line.blocks} BLK {line.turnovers} TO {line.fouls} PF"
    )


def _coded(code: str, line: PlayerLine | None) -> str:
    """A side's player in the duel, led by the club's code; a dash for a side with no player that far down."""
    return f"{code} {line_text(line) if line is not None else '-'}"


def _box_text(code: str, box: TeamBox, line: BoxLine) -> str:
    """A team's numbers on the box line shown, in the board's column order, each before its label."""
    if line is BoxLine.FIRST:
        return (
            f"{code} {box.fg_pct}% FG {box.threes_made}/{box.threes_attempted} 3PT {box.rebounds} REB"
            f" {box.assists} AST {box.turnovers} TO"
        )
    return (
        f"{code} {box.fouls} PF {box.ft_made}/{box.ft_attempted} FT {box.offensive_rebounds} OREB {box.steals} STL"
        f" {box.blocks} BLK"
    )


def _run_text(run: ScoringRun | None, codes: BySide[str]) -> str | None:
    """A run as the board words it (`run_lines`), its two lines on one: ``MIN 7-0 LAST 1:28``."""
    return " ".join(run_lines(run, codes)) if run is not None else None


def _best(best: BestPlayers | None, codes: BySide[str]) -> tuple[str, ...]:
    """A final's best player on each side, away then home, each led by the club's code."""
    if best is None:
        return ()
    return tuple(_coded(codes[side], best.players[side]) for side in (HomeAway.AWAY, HomeAway.HOME))
