"""Renderer for the live-football card across all three panel profiles.

The card keeps the live-baseball card's frame, so both sports read the same way at a glance: team
rows down the left, each a logo tile (or color bar), the win meter hugging it, a lane of small
allowances, and the score. Football's allowances are timeouts (yellow squares) and coach's
challenges (red bulbs, round like baseball's ABS challenges), each stack burning down from the top so
what's left sits at the bottom. Where no timeouts show but the challenges do (over halftime, as the
timeouts start over), the challenges take the timeouts' place, so no gap opens before them (above them, in
the single's lane of dots). An orange football, the legacy board's own possession marker, sits
beside the score of the side with the ball. A kickoff, or the try after a touchdown (``PAT``, ``2PT``, or
``TRY`` while its kind is unknown), names itself in the down's place, a size down; the ball is the kicking side's,
or the scoring side's.

- quad_128x64 : the 40px team block beside a state module (the quarter and clock, the down and
  distance, and the spot of the ball, red inside the 20), over a 24px strip with the last play: a
  headline colored by what kind of play it was, and a detail line. Either line marquees when too long. A
  play with a winner and a loser (an interception, a lost fumble, a sack, a touchdown pass) turns to its
  two players every other 6 s, each beside his team's code in green or red
  (`omni.renderers.football_strip`). While no caption is up, between plays, at any break or at the final,
  the strip shows the panel the payload names (`StripPanel`): what's next at a break, the line score, the
  team stats, the passers, or the players in the latest plays. A final's field keeps its score and its
  dimmed loser above it.
- stack_64x64 : the two team rows over a status band: the quarter and clock, then the down and
  distance beside the spot. COMPROMISE: no play strip, so no captions, matchups or panels: the band
  fills the rows under the team rows, and no line has room for a panel; big plays get their own card.
- single_64x32: an explicit COMPROMISE. Each 16px row carries the color bar, the meter, one lane of
  2px dots (timeouts, then challenges), a small football, the abbreviation and the score, with a
  column on the right stacking quarter, clock, down and distance, and the spot. No play strip, so no
  captions, matchups or panels.

At an interval (end of a quarter, halftime) there is no next snap, so the down, distance, spot and
clock give way to a label (``END`` / ``1st``, or ``END`` / ``REG`` at a tied regulation's end).
Halftime keeps the challenges (they last the game) but not the timeouts, which start over. A final
settles the meter, full for the winner (even on a tie), and dims the loser's abbreviation and score as
the baseball final does; the marks stay in full color.

A break's label and the final's sit where the NBA card's do, in its faces and its gold, so the board can cut
between the two leagues' cards without the words moving: on the quad centered right of NBA's score column,
``FINAL`` in the bold face and a period's suffix raised; on the stack along NBA's clock line, the team rows
taking NBA's rows so the home tile ends a row above it; on the single in NBA's module, the final a big ``F``
(over its overtime, ``OT``). The final takes the rest of NBA's final's rows as well, on every profile: each
club's code beside its mark over its regular-season record with the game's result in (the payload's
``records``; the code alone when the record isn't known), the loser's code dimmed and its record a dimmer gold,
and the scores in NBA's face and place. A final shows no timeouts, challenges or ball, since the game is over.
COMPROMISE: at a break the scores keep their live places, as the ball and the allowances beside them still can
show; and on the single, a label with what's next under it keeps the column's top two lines, as NBA's rows would
sit on what's next.

No one has the ball over halftime or before overtime, so no football shows. In its place the card says
what's next, in white under the label: who receives the second half's kickoff (``CAR RECEIVES`` over
``SECOND HALF KICK`` on the quad's strip), or that overtime's coin toss comes first (``OVERTIME`` over
``COIN TOSS``). The quad says it only while its strip holds no caption, as the first of the panels that take
turns there (`StripPanel.NEXT`), or all break long on a card that names no panel. COMPROMISE: the stack has room
for one line under the label, so the receiver's words take turns in it, 3 s each on the board's shared
turns (``CAR RECEIVES``, then ``2ND HALF KICK``), and overtime's fit in one (``OT COIN TOSS``); the single
has room for two short ones in its column (``CAR`` over ``RECV``, ``OT`` over ``NEXT``), and its label
moves up to make room. A halftime whose receiver isn't known says nothing more than its label.
"""

from __future__ import annotations

from dataclasses import dataclass
import functools
import math
from datetime import datetime, timedelta
from enum import Enum
from typing import assert_never

from omni.cards.base import ScoreboardCard
from omni.cards.football import LiveFootballCardPayload, StripPanel
from omni.core.colors import RGBColor
from omni.core.enum import HomeAway, PanelProfile
from omni.domain.baseball import WinProbability
from omni.domain.contest import TeamGame
from omni.domain.football import (
    CHALLENGES_PER_GAME,
    FootballGameState,
    FootballInterval,
    PlaySummary,
    PlayTone,
    SetPiece,
)
from omni.domain.teams import Team
from omni.renderers import alternation
from omni.renderers.canvas import Canvas
from omni.renderers.font import rasterize
from omni.renderers.context import RenderContext
from omni.renderers.football_strip import draw_matchup, draw_strip_panel, matchup_up
from omni.renderers.line_score import RHE_BIG_FONT
from omni.renderers.team_row import draw_treated_mark
from omni.renderers.text import draw_centered, draw_right_aligned, text_width
from omni.renderers.text_lane import TextLane, draw_text_lane
from omni.renderers.visual_treatment import resolve_matchup_treatment
from omni.renderers.win_meter import draw_win_meter

__all__ = ["NO_STRIP_NOTE", "STRIP_PROFILES", "LiveFootballRenderer", "clock_text", "next_words", "period_parts"]

_BLACK = RGBColor(0, 0, 0)
_WHITE = RGBColor(255, 255, 255)
_YELLOW = RGBColor(255, 215, 0)  # the same state yellow the baseball card uses
_RED = RGBColor(255, 50, 50)  # the legacy board's turnover red
_LOSER = RGBColor(110, 110, 110)  # a final's loser, dimmed as on the baseball final but still legible
_DIM_YELLOW = RGBColor(110, 92, 0)  # NBA's: a final's losing record
_GREEN = RGBColor(60, 220, 90)
_DIM = RGBColor(60, 60, 60)
_BALL = RGBColor(255, 120, 0)  # the legacy possession marker's orange

_TONE_COLOR = {
    PlayTone.STANDARD: _WHITE,
    PlayTone.SCORE: _GREEN,
    PlayTone.ALERT: _YELLOW,  # the color of a penalty flag
    PlayTone.TURNOVER: _RED,
}

_TIMEOUTS_PER_HALF = 3
_REGULATION_PERIODS = 4

# The legacy board's possession marker, 8x5, kept pixel for pixel.
_BALL_SPRITE = (
    "..XXXX..",
    ".XXXXXX.",
    "XXXXXXXX",
    ".XXXXXX.",
    "..XXXX..",
)
# The single board's smaller football, 5x3.
_BALL_SPRITE_SMALL = (
    ".XXX.",
    "XXXXX",
    ".XXX.",
)

# quad
_QUAD_ROW_HEIGHT = 20
_QUAD_TILE_LANE_X = 24  # past a flush 20px tile and its meter
_QUAD_BAR_LANE_X = 25  # past the fallback abbreviation
_BAR_ABBR_X = 6  # clear of the color bar and its meter
_QUAD_SCORE_RIGHT = 56  # the score's right edge; the football sits just past it
_QUAD_BALL_X = 58
_QUAD_MODULE_LEFT = 68
_QUAD_MODULE_RIGHT = 128
_QUAD_PERIOD_Y = 1
_QUAD_DOWN_Y = 15
_QUAD_SPOT_Y = 29
_QUAD_INTERVAL_Y = (5, 21)  # NBA's break words' rows
_QUAD_WORDS_LEFT = 84  # a break's words and the final's center right of here, in NBA's module
_QUAD_FINAL_SCORE_RIGHT = 82  # NBA's score column, which the final's scores take
_QUAD_HEADLINE_Y = 42
_QUAD_DETAIL_Y = 55
_QUAD_NEXT_Y = (42, 53)  # what's next at a break: two lines of the headline's face, in the strip's place
_PIP = 4  # quad and stack pip size
_PIP_GAP = 2
# stack
_STACK_ROW_TOPS = (0, 22)
_STACK_SCORE_LEFT = 37
_STACK_SCORE_RIGHT = 56
_STACK_BALL_X = 56
_STACK_ABBR_X = _BAR_ABBR_X
_STACK_PERIOD_Y = 45
_STACK_DOWN_Y = 56
_STACK_BREAK_ROW_TOPS = (0, 20)  # NBA's rows, at a break and the final: the home tile ends a row above the words
_STACK_WORDS_Y = 40  # NBA's clock line, which a break's words and the final's take
_STACK_FINAL_SCORE_FONT = "8x13B"  # NBA's, its scores flush to the right edge
# single
_SINGLE_ROW_HEIGHT = 16
_SINGLE_DOT = 2
_SINGLE_DOT_PITCH = 3
_SINGLE_DOT_X = 5
_SINGLE_TIMEOUT_TOP = 1
_SINGLE_CHALLENGE_TOP = 11
_SINGLE_BALL_X = 8
_SINGLE_ABBR_X = 14
_SINGLE_SCORE_RIGHT = 39
_SINGLE_COLUMN_LEFT = 41
_SINGLE_COLUMN_RIGHT = 64
_SINGLE_LINES_Y = (1, 9, 17, 25)
_SINGLE_INTERVAL_Y = (7, 16)  # NBA's break words' rows
_SINGLE_WORDS_LEFT = 44  # NBA's module, right of its scores
_SINGLE_FINAL_Y = 10  # NBA's big F, alone
_SINGLE_FINAL_SCORE_ROW = 1  # NBA's: the final's score cell a row into its lane
_SINGLE_FINAL_SCORE_RIGHT = 42  # NBA's score column's right edge

_AMP_GAP = 1  # air either side of the down's ampersand
_STACK_RUN_GAP = 4  # between the stack's down and its spot
_STACK_SPOT_GAP = 2  # between the stack's team and yard line: a full space would crowd out the down
_SINGLE_SPOT_GAP = 1  # between the single board's team and yard line

_SCORE_FONT = "6x10"
_STATE_FONT = "8x13"
_FINAL_FONT = "8x13B"  # NBA's FINAL
_SMALL_FONT = "5x7"
_TINY_FONT = "4x6"
_SUFFIX_DROP = {_STATE_FONT: 1, _SCORE_FONT: 0, _SMALL_FONT: 0}  # where a raised suffix sits on each face
_MICRO_FONT = "tom-thumb"
# The next face down, for a label set a size smaller than the line it stands in for.
_SIZE_DOWN = {_STATE_FONT: _SCORE_FONT, _SCORE_FONT: _SMALL_FONT, _SMALL_FONT: _TINY_FONT, _TINY_FONT: _MICRO_FONT}


class _Next(Enum):
    """What a break that a kickoff ends is waiting on, which the card names under its label."""

    RECEIVER = "receiver"  # halftime: the second half's receiver, from the plays
    SECOND_HALF = "second_half"  # halftime, its receiver not known
    TOSS = "toss"  # regulation's end, tied: overtime's coin toss decides who receives


# Each profile's words for what's next, ``{team}`` filled with the receiver's abbreviation; every line fits its
# lane for any club. The quad and the single draw them a line each; the stack has one line for them, which they
# take by turns. An unknown receiver gets none: the label already says it's halftime.
_NEXT_WORDS: dict[PanelProfile, dict[_Next, tuple[str, ...]]] = {
    PanelProfile.QUAD_128X64: {
        _Next.RECEIVER: ("{team} RECEIVES", "SECOND HALF KICK"),
        _Next.SECOND_HALF: (),
        _Next.TOSS: ("OVERTIME", "COIN TOSS"),
    },
    PanelProfile.STACK_64X64: {
        _Next.RECEIVER: ("{team} RECEIVES", "2ND HALF KICK"),
        _Next.SECOND_HALF: (),
        _Next.TOSS: ("OT COIN TOSS",),  # whole in one line, so it needn't wait on a turn
    },
    PanelProfile.SINGLE_64X32: {
        _Next.RECEIVER: ("{team}", "RECV"),
        _Next.SECOND_HALF: (),
        _Next.TOSS: ("OT", "NEXT"),
    },
}


def next_words(game: TeamGame, state: FootballGameState, profile: PanelProfile) -> tuple[str, ...]:
    """What's next at a break that a kickoff ends, in ``profile``'s words, a line each; none at any other moment.

    Over halftime, who receives the second half's kickoff; at the end of a tied regulation, overtime's coin toss.
    """
    if state.interval is FootballInterval.HALFTIME:
        receiver = state.receiving
        if receiver is None:
            return _NEXT_WORDS[profile][_Next.SECOND_HALF]
        team = game.away if receiver is HomeAway.AWAY else game.home
        return tuple(line.format(team=team.abbreviation) for line in _NEXT_WORDS[profile][_Next.RECEIVER])
    if state.overtime_next:
        return _NEXT_WORDS[profile][_Next.TOSS]
    return ()


def period_parts(period: int) -> tuple[str, str]:
    """A period as its number and raised suffix (``3`` + ``rd``), or an overtime label with no suffix."""
    if period > _REGULATION_PERIODS:
        overtime = period - _REGULATION_PERIODS
        return ("OT" if overtime == 1 else f"{overtime}OT"), ""
    return str(period), {1: "st", 2: "nd", 3: "rd"}.get(period, "th")


def clock_text(seconds: int) -> str:
    """The game clock as broadcasts show it: ``12:34``, ``4:05``, ``0:07``."""
    return f"{seconds // 60}:{seconds % 60:02d}"


@dataclass(frozen=True, slots=True)
class _Piece:
    """One piece of a line of state text: its text and face, how far it drops, and the gap before it."""

    text: str
    font: str
    drop: int = 0
    gap: int = 0


def _period_pieces(period: int, font: str) -> list[_Piece]:
    """A period's number with its suffix raised beside it in the tiny face."""
    number, suffix = period_parts(period)
    pieces = [_Piece(number, font)]
    if suffix:
        pieces.append(_Piece(suffix, _TINY_FONT, drop=_SUFFIX_DROP[font]))
    return pieces


class _Suffix(Enum):
    """How a down's ordinal suffix is written."""

    NONE = "none"  # 3&7
    RAISED = "raised"  # 3rd&7, the suffix small and raised, the way a broadcast bug writes it
    INLINE = "inline"  # 3rd&7, the suffix in the number's own face


_STACK_SUFFIX = _Suffix.INLINE  # at the stack's size a raised suffix is barely smaller than the number
# The try after a touchdown, by its kind: short enough for every profile's down line as they are.
_TRY_LABELS = {SetPiece.EXTRA_POINT: "PAT", SetPiece.TWO_POINT: "2PT", SetPiece.TRY: "TRY"}


def _down_pieces(
    state: FootballGameState, font: str, *, suffix: _Suffix, goal: str = "Goal", kickoff: str = "KICKOFF"
) -> list[_Piece] | None:
    """The down and distance, ``3rd & 7``, with ``goal`` standing in for the distance at goal to go.

    A set piece names itself in the down's place: a kickoff (``kickoff``), and the try after a touchdown
    (`_TRY_LABELS`). None with no live down. The ampersand keeps a pixel of air either side, so ``2&3``
    can't run together into ``283``.
    """
    piece = state.set_piece
    if piece is not None:
        smaller = _SIZE_DOWN[font]  # a size down, on the down line's bottom row
        label = kickoff if piece is SetPiece.KICKOFF else _TRY_LABELS[piece]
        return [_Piece(label, smaller, drop=_bottom_row(font) - _bottom_row(smaller))]
    if state.down is None or state.distance is None:
        return None
    number, ordinal = period_parts(state.down)
    pieces = [_Piece(number, font)]
    if suffix is _Suffix.RAISED:
        pieces.append(_Piece(ordinal, _TINY_FONT, drop=_SUFFIX_DROP[font]))
    elif suffix is _Suffix.INLINE:
        pieces.append(_Piece(ordinal, font))
    rest = goal if state.goal_to_go else str(state.distance)
    return [*pieces, _Piece("&", font, gap=_AMP_GAP), _Piece(rest, font, gap=_AMP_GAP)]


@functools.cache
def _bottom_row(font: str) -> int:
    """The lowest lit row of a capital in ``font``, counted from its cell's top."""
    rows = rasterize(font, "E")
    return max(i for i, row in enumerate(rows) if any(row))


def _spot_pieces(game: TeamGame, state: FootballGameState, font: str, *, gap: int) -> list[_Piece] | None:
    """Where the ball sits, named by the side of the field (``CIN 38``), or ``50`` at midfield."""
    spot = state.ball_on
    if spot is None:
        return None
    if spot.side is None:
        return [_Piece(str(spot.yard_line), font)]
    team = game.away if spot.side is HomeAway.AWAY else game.home
    return [_Piece(team.abbreviation, font), _Piece(str(spot.yard_line), font, gap=gap)]


def _pieces_width(pieces: list[_Piece]) -> int:
    return sum(piece.gap + text_width(piece.text, piece.font) for piece in pieces)


def _runs_width(runs: list[tuple[list[_Piece], RGBColor]]) -> int:
    """Runs drawn side by side on the stack's down line, with the gap between them."""
    return sum(_pieces_width(pieces) for pieces, _ in runs) + _STACK_RUN_GAP * (len(runs) - 1)


def _draw_pieces(canvas: Canvas, x: int, y: int, pieces: list[_Piece], color: RGBColor) -> int:
    """Draw ``pieces`` left to right from ``x``; returns the right edge."""
    for piece in pieces:
        x += piece.gap
        canvas.text(x, y + piece.drop, piece.text, color, font=piece.font)
        x += text_width(piece.text, piece.font)
    return x


def _draw_pieces_centered(canvas: Canvas, left: int, right: int, y: int, pieces: list[_Piece], color: RGBColor) -> None:
    _draw_pieces(canvas, left + (right - left - _pieces_width(pieces)) // 2, y, pieces, color)


def _winner(state: FootballGameState) -> HomeAway | None:
    """The side a final went to; None while the game goes on, or for a tie."""
    if state.interval is not FootballInterval.FINAL or state.away_score == state.home_score:
        return None
    return HomeAway.AWAY if state.away_score > state.home_score else HomeAway.HOME


def _meter(state: FootballGameState, payload: LiveFootballCardPayload) -> WinProbability | None:
    """The win meter: the market's reading while the game goes on, then the result, full for the winner."""
    if state.interval is not FootballInterval.FINAL:
        return payload.win_probability
    winner = _winner(state)
    if winner is None:
        return WinProbability(home=50.0, away=50.0)  # a tie splits it
    won = 100.0 if winner is HomeAway.HOME else 0.0
    return WinProbability(home=won, away=100.0 - won)


def _side_color(state: FootballGameState, side: HomeAway) -> RGBColor:
    """White for a side's abbreviation and score; dimmed for a final's loser."""
    winner = _winner(state)
    return _LOSER if winner is not None and side is not winner else _WHITE


@dataclass(frozen=True, slots=True)
class _BreakWords:
    """A break's label, or the final's: its word, then what follows it, a period (``1st``, ``OT``) the board writes
    in its own faces, a word or a countdown (``REG``, ``TIME``, ``12:34``), or nothing (a final in regulation)."""

    word: str
    after: int | str | None


def _break_words(state: FootballGameState, payload: LiveFootballCardPayload, now: datetime) -> _BreakWords:
    """A break as NBA's card words one: ``HALF`` over ``TIME``, ``END`` over the period, ``FINAL`` over its overtime.

    A halftime whose end the payload knows counts down to it instead, ``HALF`` / ``12:34``. A tied regulation's end
    is ``END`` / ``REG``: overtime comes next, so it's regulation that has ended rather than one more quarter.
    """
    if state.interval is FootballInterval.HALFTIME:
        ends = payload.break_ends_at
        return _BreakWords("HALF", _countdown(ends - now) if ends is not None and now < ends else "TIME")
    if state.interval is FootballInterval.FINAL:
        return _BreakWords("FINAL", state.period if state.is_overtime else None)
    if state.overtime_next:
        return _BreakWords("END", "REG")
    return _BreakWords("END", state.period)


def _after_pieces(after: int | str, font: str, suffix_font: str) -> list[_Piece]:
    """What follows a break's word, in ``font``: a period's suffix raised in ``suffix_font``, its ink's top on the
    number's, as NBA's card raises it."""
    if isinstance(after, str):
        return [_Piece(after, font)]
    number, suffix = period_parts(after)
    if not suffix:
        return [_Piece(number, font)]
    return [
        _Piece(number, font),
        _Piece(suffix, suffix_font, drop=_ink_top(font, number) - _ink_top(suffix_font, suffix)),
    ]


@functools.cache
def _ink_top(font: str, text: str) -> int:
    """The first lit row of ``text`` in ``font``, counted from its cell's top."""
    return min(i for i, row in enumerate(rasterize(font, text)) if any(row))


def _countdown(left: timedelta) -> str:
    """Time left on a running clock, ``12:34``, its colon blinking once a second to show it's running."""
    seconds = left.total_seconds()
    shown = clock_text(math.ceil(seconds))
    return shown if seconds % 1.0 >= 0.5 else shown.replace(":", " ")  # the same width: the digits hold still


def _quad_words(canvas: Canvas, state: FootballGameState, words: _BreakWords) -> None:
    """A break's word over what follows it, or a lone ``FINAL`` midway between their rows, centered in NBA's module:
    ``FINAL`` bold, the rest in the state face, a period's suffix raised a size down."""
    left, right = _QUAD_WORDS_LEFT, _QUAD_MODULE_RIGHT
    face = _FINAL_FONT if state.interval is FootballInterval.FINAL else _STATE_FONT
    if words.after is None:
        draw_centered(canvas, left, right, sum(_QUAD_INTERVAL_Y) // 2, words.word, _YELLOW, face)
        return
    draw_centered(canvas, left, right, _QUAD_INTERVAL_Y[0], words.word, _YELLOW, face)
    after = _after_pieces(words.after, _STATE_FONT, _SMALL_FONT)
    _draw_pieces_centered(canvas, left, right, _QUAD_INTERVAL_Y[1], after, _YELLOW)


def _stack_label(words: _BreakWords) -> list[_Piece]:
    """The stack's one line of a break's words, as NBA's: ``END 1st`` (the suffix raised), ``HALF 12:34`` or
    ``HALFTIME``, ``FINAL`` or ``FINAL/OT``."""
    word, after = words.word, words.after
    if after is None:
        return [_Piece(word, _SCORE_FONT)]
    if word == "FINAL":
        assert isinstance(after, int)
        return [_Piece(f"{word}/{period_parts(after)[0]}", _SCORE_FONT)]
    if isinstance(after, str):
        return [_Piece(word + after if after == "TIME" else f"{word} {after}", _SCORE_FONT)]
    return [_Piece(f"{word} ", _SCORE_FONT), *_after_pieces(after, _SCORE_FONT, _TINY_FONT)]


def _single_words(canvas: Canvas, state: FootballGameState, words: _BreakWords) -> None:
    """A break's words in NBA's module, as NBA's: the word over what follows it, a countdown too wide for the small
    face a size down and a row lower; or the final, a big ``F``, over its overtime in the score's face and row."""
    left, right = _SINGLE_WORDS_LEFT, _SINGLE_COLUMN_RIGHT
    after = words.after
    if state.interval is FootballInterval.FINAL:
        if after is None:
            draw_centered(canvas, left, right, _SINGLE_FINAL_Y, "F", _YELLOW, _FINAL_FONT)
            return
        assert isinstance(after, int)
        row = _SINGLE_ROW_HEIGHT + _SINGLE_FINAL_SCORE_ROW
        draw_centered(canvas, left, right, row - 12, "F", _YELLOW, _FINAL_FONT)
        draw_centered(canvas, left, right, row, period_parts(after)[0], _YELLOW, _SCORE_FONT)
        return
    assert after is not None
    draw_centered(canvas, left, right, _SINGLE_INTERVAL_Y[0], words.word, _YELLOW, _SMALL_FONT)
    if isinstance(after, int):
        pieces = _after_pieces(after, _SMALL_FONT, _TINY_FONT)
        _draw_pieces_centered(canvas, left, right, _SINGLE_INTERVAL_Y[1], pieces, _YELLOW)
        return
    fits = text_width(after, _SMALL_FONT) <= right - left
    y = _SINGLE_INTERVAL_Y[1] if fits else _SINGLE_INTERVAL_Y[1] + 1
    draw_centered(canvas, left, right, y, after, _YELLOW, _SMALL_FONT if fits else _TINY_FONT)


@dataclass(frozen=True, slots=True)
class _Names:
    """Where a final's code and record go, as NBA's final sets them: the lane's left edge, and each line's face and
    cell row below its team row's top; the code a size down (``small_code``) beside a three-digit score."""

    x: int
    code: tuple[str, int]
    small_code: tuple[str, int]
    record: tuple[str, int]


_FINAL_NAMES = {
    PanelProfile.QUAD_128X64: _Names(23, ("6x10", 1), ("6x10", 1), ("5x7", 11)),
    PanelProfile.STACK_64X64: _Names(24, ("6x10", 4), ("5x7", 6), ("4x6", 14)),
    PanelProfile.SINGLE_64X32: _Names(5, ("6x10", 1), ("5x7", 3), ("5x7", 10)),
}


def _final_names(
    canvas: Canvas, payload: LiveFootballCardPayload, side: HomeAway, team: Team, top: int, profile: PanelProfile
) -> None:
    """A final's code over its record, beside the mark, as NBA's final draws them: the loser's code dimmed, as its
    score is, and its record a dimmer gold. The code stands alone when the record isn't known."""
    state, names = payload.state, _FINAL_NAMES[profile]
    winner = _winner(state)
    lost = winner is not None and side is not winner
    font, row = names.small_code if max(state.away_score, state.home_score) >= 100 else names.code
    canvas.text(names.x, top + row, team.abbreviation, _LOSER if lost else _WHITE, font=font)
    record = payload.records[side] if payload.records is not None else None
    if record is not None:
        font, row = names.record
        canvas.text(names.x, top + row, str(record), _DIM_YELLOW if lost else _YELLOW, font=font)


# The profiles whose card draws the play strip; the others make the documented compromise without one.
STRIP_PROFILES = frozenset({PanelProfile.QUAD_128X64})
NO_STRIP_NOTE = "stack and single: no play strip, so no captions, matchups or stat panels (plays are logged, not shown)"


class LiveFootballRenderer:
    """Draws a live NFL game card onto a `Canvas` for any supported profile."""

    supported_profiles = frozenset({PanelProfile.SINGLE_64X32, PanelProfile.STACK_64X64, PanelProfile.QUAD_128X64})

    def render(self, card: ScoreboardCard[LiveFootballCardPayload], context: RenderContext, canvas: Canvas) -> None:
        game = card.contest
        if not isinstance(game, TeamGame):
            raise TypeError("live-football card requires a TeamGame contest")
        payload = card.payload
        profile = context.profile
        canvas.fill(_BLACK)
        if profile is PanelProfile.QUAD_128X64:
            self._render_quad(canvas, context, game, payload)
        elif profile is PanelProfile.STACK_64X64:
            self._render_stack(canvas, context, game, payload)
        elif profile is PanelProfile.SINGLE_64X32:
            self._render_single(canvas, context, game, payload)
        else:  # pragma: no cover - exhaustiveness guard; mypy errors if a profile is unhandled
            assert_never(profile)

    # --- quad ---------------------------------------------------------------------------------------

    def _render_quad(
        self, canvas: Canvas, context: RenderContext, game: TeamGame, payload: LiveFootballCardPayload
    ) -> None:
        state = payload.state
        treatment = resolve_matchup_treatment(
            game.away,
            game.home,
            profile=PanelProfile.QUAD_128X64,
            logos=context.logos,
            policy=context.contrast,
            away_top=0,
            home_top=_QUAD_ROW_HEIGHT,
        )
        rows = (
            (HomeAway.AWAY, game.away, treatment.away, 0, state.away_score),
            (HomeAway.HOME, game.home, treatment.home, _QUAD_ROW_HEIGHT, state.home_score),
        )
        final = state.interval is FootballInterval.FINAL
        for side, team, mark, top, score in rows:
            draw_treated_mark(canvas, context, team, mark)
            lane_x = _QUAD_TILE_LANE_X
            color = _side_color(state, side)
            if final:  # NBA's names and score column; the game's over, so no allowances or ball
                _final_names(canvas, payload, side, team, top, PanelProfile.QUAD_128X64)
                draw_right_aligned(canvas, _QUAD_FINAL_SCORE_RIGHT, top + 1, str(score), color, RHE_BIG_FONT)
                continue
            if not mark.is_tile:  # a bare color bar can't name the club, so the abbreviation stays
                canvas.text(_BAR_ABBR_X, top + 5, team.abbreviation, color, font=_SCORE_FONT)
                lane_x = _QUAD_BAR_LANE_X
            self._allowances(canvas, state, side, x=lane_x, row_top=top, row_height=_QUAD_ROW_HEIGHT)
            draw_right_aligned(canvas, _QUAD_SCORE_RIGHT, top + 1, str(score), color, RHE_BIG_FONT)
            if state.possession is side:
                _sprite(canvas, _QUAD_BALL_X, top + 8, _BALL_SPRITE, _BALL)
        if (meter := _meter(state, payload)) is not None:
            draw_win_meter(canvas, treatment, meter)
        self._quad_state_module(canvas, game, state, _break_words(state, payload, context.now))
        if payload.last_play is not None:
            self._play_strip(canvas, context, game, payload.last_play)
        elif payload.panel is not None and payload.panel is not StripPanel.NEXT:
            draw_strip_panel(canvas, context, game, state, payload.box, payload.panel)
        else:  # what's next at a break takes the empty strip; a caption, while up, keeps it
            for line, y in zip(next_words(game, state, PanelProfile.QUAD_128X64), _QUAD_NEXT_Y):
                draw_centered(canvas, 0, 128, y, line, _WHITE, _SCORE_FONT)

    def _quad_state_module(self, canvas: Canvas, game: TeamGame, state: FootballGameState, words: _BreakWords) -> None:
        """Quarter and clock over the down and distance over the spot, right of the score block.

        The quarter's suffix is raised beside its number, the way a broadcast bug writes it, and the
        down's the same way. The spot turns red inside the 20. At a break, or the final, its words, as NBA's.
        """
        left, right = _QUAD_MODULE_LEFT, _QUAD_MODULE_RIGHT
        if state.interval is not None:
            _quad_words(canvas, state, words)
            return
        clock = clock_text(state.clock_seconds)
        period_right = _draw_pieces(canvas, left, _QUAD_PERIOD_Y, _period_pieces(state.period, _STATE_FONT), _YELLOW)
        clock_font = _STATE_FONT if period_right + 3 + text_width(clock, _STATE_FONT) <= right else _SCORE_FONT
        draw_right_aligned(canvas, right, _QUAD_PERIOD_Y, clock, _YELLOW, clock_font)
        down = _down_pieces(state, _STATE_FONT, suffix=_Suffix.RAISED)
        if down is not None:
            _draw_pieces_centered(canvas, left, right, _QUAD_DOWN_Y, down, _YELLOW)
        spot = _spot_pieces(game, state, _SCORE_FONT, gap=text_width(" ", _SCORE_FONT))
        if spot is not None:
            _draw_pieces_centered(canvas, left, right, _QUAD_SPOT_Y, spot, _RED if state.in_red_zone else _YELLOW)

    def _play_strip(self, canvas: Canvas, context: RenderContext, game: TeamGame, play: PlaySummary) -> None:
        """The last play across the bottom: its headline in the play's color, the detail a size down in white; or,
        every other 6 s of a play with a winner and a loser, its two players (`draw_matchup`).

        A headline one letter too long for the strip ("24 YARD PASS, 1ST DOWN") would scroll, so one that overflows
        says its yardage short ("24 YD PASS, 1ST DOWN") and scrolls only if it still doesn't fit."""
        if play.matchup is not None and matchup_up(context, play):
            draw_matchup(canvas, context, game, play.matchup)
            return
        now, marquee = context.now, context.marquee
        headline = TextLane(x=0, y=_QUAD_HEADLINE_Y, width=128, font=_SCORE_FONT, style=marquee.style)
        words = play.headline
        if text_width(words, _SCORE_FONT) > headline.width:
            words = play.short_headline
        draw_text_lane(canvas, headline, words, _TONE_COLOR[play.tone], now=now, clock=marquee.clock)
        if play.detail:
            detail = TextLane(x=0, y=_QUAD_DETAIL_Y, width=128, font=_SMALL_FONT, style=marquee.style)
            draw_text_lane(canvas, detail, play.detail, _WHITE, now=now, clock=marquee.clock)

    # --- stack --------------------------------------------------------------------------------------

    def _render_stack(
        self, canvas: Canvas, context: RenderContext, game: TeamGame, payload: LiveFootballCardPayload
    ) -> None:
        state = payload.state
        away_top, home_top = _STACK_ROW_TOPS if state.interval is None else _STACK_BREAK_ROW_TOPS
        treatment = resolve_matchup_treatment(
            game.away,
            game.home,
            profile=PanelProfile.STACK_64X64,
            logos=context.logos,
            policy=context.contrast,
            away_top=away_top,
            home_top=home_top,
        )
        rows = (
            (HomeAway.AWAY, game.away, treatment.away, away_top, state.away_score),
            (HomeAway.HOME, game.home, treatment.home, home_top, state.home_score),
        )
        for side, team, mark, top, score in rows:
            draw_treated_mark(canvas, context, team, mark)
            color = _side_color(state, side)
            if (
                state.interval is FootballInterval.FINAL
            ):  # NBA's names and scores; the game's over: no allowances or ball
                _final_names(canvas, payload, side, team, top, PanelProfile.STACK_64X64)
                draw_right_aligned(canvas, 64, top + 1, str(score), color, _STACK_FINAL_SCORE_FONT)
                continue
            if not mark.is_tile:
                canvas.text(_STACK_ABBR_X, top + 5, team.abbreviation, color, font=_SCORE_FONT)
            self._allowances(canvas, state, side, x=25, row_top=top, row_height=_QUAD_ROW_HEIGHT)
            draw_centered(canvas, _STACK_SCORE_LEFT, _STACK_SCORE_RIGHT, top + 1, str(score), color, RHE_BIG_FONT)
            if state.possession is side:
                _sprite(canvas, _STACK_BALL_X, top + 8, _BALL_SPRITE, _BALL)
        if (meter := _meter(state, payload)) is not None:
            draw_win_meter(canvas, treatment, meter)
        self._stack_band(canvas, context, game, state, _break_words(state, payload, context.now))

    def _stack_band(
        self, canvas: Canvas, context: RenderContext, game: TeamGame, state: FootballGameState, words: _BreakWords
    ) -> None:
        """The quarter and clock, then the down and distance beside the spot, each line centered.

        At a break, or the final, its label takes NBA's clock line, as NBA's card words it (`_stack_label`); what's
        next goes on the down's line, in white, its words taking turns there when there's more than one line of
        them. That line is centered by its ink: ``2ND HALF KICK`` is 64 px of ink, the band's width, with a blank
        column after its last letter."""
        if state.interval is not None:
            _draw_pieces_centered(canvas, 0, 64, _STACK_WORDS_Y, _stack_label(words), _YELLOW)
            after = next_words(game, state, PanelProfile.STACK_64X64)
            if after:
                line = after[alternation.phase(context, len(after))]
                _draw_ink_centered(canvas, 0, 64, _STACK_DOWN_Y, line, _WHITE, _SMALL_FONT)
            return
        clock = _Piece(clock_text(state.clock_seconds), _SCORE_FONT, gap=text_width(" ", _SCORE_FONT))
        _draw_pieces_centered(
            canvas, 0, 64, _STACK_PERIOD_Y, [*_period_pieces(state.period, _SCORE_FONT), clock], _YELLOW
        )
        spot = _spot_pieces(game, state, _SMALL_FONT, gap=_STACK_SPOT_GAP)
        spot_color = _RED if state.in_red_zone else _YELLOW
        # The full down, "3rd & 7"; at goal to go "& Goal" can crowd the spot off the board, so it shortens to
        # "& G", as "KICKOFF" does to "KICK".
        runs = self._stack_runs(state, spot, spot_color, goal="Goal", kickoff="KICKOFF")
        if _runs_width(runs) > 64:
            runs = self._stack_runs(state, spot, spot_color, goal="G", kickoff="KICK")
        x = (64 - _runs_width(runs)) // 2
        for pieces, color in runs:
            x = _draw_pieces(canvas, x, _STACK_DOWN_Y, pieces, color) + _STACK_RUN_GAP

    @staticmethod
    def _stack_runs(
        state: FootballGameState, spot: list[_Piece] | None, spot_color: RGBColor, *, goal: str, kickoff: str
    ) -> list[tuple[list[_Piece], RGBColor]]:
        down = _down_pieces(state, _SMALL_FONT, suffix=_STACK_SUFFIX, goal=goal, kickoff=kickoff)
        return [(pieces, color) for pieces, color in ((down, _YELLOW), (spot, spot_color)) if pieces]

    # --- single -------------------------------------------------------------------------------------

    def _render_single(
        self, canvas: Canvas, context: RenderContext, game: TeamGame, payload: LiveFootballCardPayload
    ) -> None:
        state = payload.state
        treatment = resolve_matchup_treatment(
            game.away,
            game.home,
            profile=PanelProfile.SINGLE_64X32,
            logos=context.logos,
            policy=context.contrast,
            away_top=0,
            home_top=_SINGLE_ROW_HEIGHT,
        )
        two_digits = max(state.away_score, state.home_score) >= 10
        abbr_font = _TINY_FONT if two_digits else _SMALL_FONT
        rows = (
            (HomeAway.AWAY, game.away, treatment.away, 0, state.away_score),
            (HomeAway.HOME, game.home, treatment.home, _SINGLE_ROW_HEIGHT, state.home_score),
        )
        for side, team, mark, top, score in rows:
            draw_treated_mark(canvas, context, team, mark)  # never a tile here: a 20px tile can't fit a 16px row
            if state.interval is FootballInterval.FINAL:  # NBA's names and score; the game's over: no dots or ball
                _final_names(canvas, payload, side, team, top, PanelProfile.SINGLE_64X32)
                color = _side_color(state, side)
                score_top = top + _SINGLE_FINAL_SCORE_ROW
                draw_right_aligned(canvas, _SINGLE_FINAL_SCORE_RIGHT, score_top, str(score), color, _SCORE_FONT)
                continue
            self._single_dots(canvas, state, side, row_top=top)
            if state.possession is side:
                _sprite(canvas, _SINGLE_BALL_X, top + 6, _BALL_SPRITE_SMALL, _BALL)
            color = _side_color(state, side)
            canvas.text(_SINGLE_ABBR_X, top + 5, team.abbreviation, color, font=abbr_font)
            draw_right_aligned(canvas, _SINGLE_SCORE_RIGHT, top + 3, str(score), color, _SCORE_FONT)
        if (meter := _meter(state, payload)) is not None:
            draw_win_meter(canvas, treatment, meter)
        self._single_column(canvas, game, state, _break_words(state, payload, context.now))

    def _single_column(self, canvas: Canvas, game: TeamGame, state: FootballGameState, words: _BreakWords) -> None:
        """Quarter, clock, down and distance, and spot, stacked and centered in the right-hand column.

        At a break, or the final, its label stands alone in NBA's module, as NBA's card sets it (`_single_words`);
        with what's next, the label takes the quarter's and clock's lines and what's next the two below, in white,
        centered in the column."""
        left, right = _SINGLE_COLUMN_LEFT, _SINGLE_COLUMN_RIGHT
        if state.interval is not None:
            after = next_words(game, state, PanelProfile.SINGLE_64X32)
            if not after:
                _single_words(canvas, state, words)
                return
            assert isinstance(words.after, str)  # what's next comes only at halftime and regulation's end: words
            for word, y in zip((words.word, words.after), _SINGLE_LINES_Y[:2]):
                font = _SMALL_FONT if text_width(word, _SMALL_FONT) <= right - left else _TINY_FONT
                draw_centered(canvas, left, right, y, word, _YELLOW, font)
            for line, y in zip(after, _SINGLE_LINES_Y[2:]):
                draw_centered(canvas, left, right, y, line, _WHITE, _TINY_FONT)
            return
        period_y, clock_y, down_y, spot_y = _SINGLE_LINES_Y
        _draw_pieces_centered(canvas, left, right, period_y, _period_pieces(state.period, _SMALL_FONT), _YELLOW)
        draw_centered(canvas, left, right, clock_y, clock_text(state.clock_seconds), _YELLOW, _TINY_FONT)
        down = _down_pieces(state, _TINY_FONT, suffix=_Suffix.NONE, goal="G", kickoff="KICK")
        if down is not None:
            _draw_pieces_centered(canvas, left, right, down_y, down, _YELLOW)
        spot = _spot_pieces(game, state, _TINY_FONT, gap=_SINGLE_SPOT_GAP)  # a pixel apart: PIT 8, not PIT8
        if spot is not None:
            _draw_pieces_centered(canvas, left, right, spot_y, spot, _RED if state.in_red_zone else _YELLOW)

    # --- allowances ---------------------------------------------------------------------------------

    def _allowances(
        self, canvas: Canvas, state: FootballGameState, side: HomeAway, *, x: int, row_top: int, row_height: int
    ) -> None:
        """A side's timeouts (yellow squares), and beside them its challenges (red bulbs), each centered in the row.

        With no timeouts shown, the challenges take their place."""
        challenges_x = x
        if state.timeouts is not None:
            left = state.timeouts.away if side is HomeAway.AWAY else state.timeouts.home
            _pips(canvas, x, row_top, row_height, left, total=_TIMEOUTS_PER_HALF, color=_YELLOW, round_=False)
            challenges_x += _PIP + _PIP_GAP
        if state.challenges is not None:
            left = state.challenges.away if side is HomeAway.AWAY else state.challenges.home
            _pips(
                canvas,
                challenges_x,
                row_top,
                row_height,
                left,
                total=CHALLENGES_PER_GAME,
                color=_RED,
                round_=True,
            )

    def _single_dots(self, canvas: Canvas, state: FootballGameState, side: HomeAway, *, row_top: int) -> None:
        """Timeouts then challenges as 2px dots in one lane; dim once spent, spent ones on top. With no timeouts
        shown, the challenges take their place at the top of the row."""
        challenges_top = _SINGLE_TIMEOUT_TOP if state.timeouts is None else _SINGLE_CHALLENGE_TOP
        groups = (
            (state.timeouts, _TIMEOUTS_PER_HALF, _YELLOW, _SINGLE_TIMEOUT_TOP),
            (state.challenges, CHALLENGES_PER_GAME, _RED, challenges_top),
        )
        for counts, total, color, offset in groups:
            if counts is None:
                continue
            left = counts.away if side is HomeAway.AWAY else counts.home
            for i in range(total):
                fill = _DIM if i < total - left else color
                canvas.fill_rect(
                    _SINGLE_DOT_X, row_top + offset + i * _SINGLE_DOT_PITCH, _SINGLE_DOT, _SINGLE_DOT, fill
                )


def _pips(
    canvas: Canvas, x: int, row_top: int, row_height: int, left: int, *, total: int, color: RGBColor, round_: bool
) -> None:
    """``total`` pips stacked and centered in the row: the bottom ``left`` lit, the spent ones above them dim."""
    span = total * _PIP + (total - 1) * _PIP_GAP
    top = row_top + (row_height - span) // 2
    for i in range(total):
        fill = _DIM if i < total - left else color
        y = top + i * (_PIP + _PIP_GAP)
        if round_:  # a bulb: the first and last rows inset a pixel, which is all it takes to read round
            for row in range(_PIP):
                inset = 1 if row in (0, _PIP - 1) else 0
                canvas.fill_rect(x + inset, y + row, _PIP - 2 * inset, 1, fill)
        else:
            canvas.fill_rect(x, y, _PIP, _PIP, fill)


@functools.cache
def _ink_columns(font: str, text: str) -> tuple[int, int]:
    """The first and last columns ``text``'s ink reaches in ``font``, from where it's drawn."""
    rows = rasterize(font, text)
    inked = [column for column in range(len(rows[0])) if any(row[column] for row in rows)]
    return inked[0], inked[-1]


def _draw_ink_centered(canvas: Canvas, left: int, right: int, y: int, s: str, color: RGBColor, font: str) -> None:
    """Draw ``s`` with its ink centered in ``[left, right)``: a line whose last letter's blank column would take it
    one past the lane still fits when its ink does."""
    first, last = _ink_columns(font, s)
    canvas.text(left + (right - left - (last - first + 1)) // 2 - first, y, s, color, font=font)


def _sprite(canvas: Canvas, x: int, y: int, rows: tuple[str, ...], color: RGBColor) -> None:
    for dy, row in enumerate(rows):
        for dx, cell in enumerate(row):
            if cell == "X":
                canvas.set_pixel(x + dx, y + dy, color)
