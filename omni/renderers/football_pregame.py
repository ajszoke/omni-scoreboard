"""Renderer for the NFL pregame card across all three panel profiles.

A pregame card names the clubs, away above home, with each one's regular-season record, and when the game kicks off:
a label (``KICKOFF``, or ``KICK`` where room is short), the scheduled time in the viewer's zone, and a countdown to it
(``1h 29m``, ``45m``, ``SOON`` inside a minute). The countdown runs off the render clock, so one card stays right as it
ticks; the card itself is gone at kickoff. Times are drawn with a three-pixel space before AM or PM, as NBA's are.

A record is the regular season's W-L-T (``10-6-1``, ``9-8`` with no ties) in teal, a size smaller than the club's code
or set apart from it, so it never reads as a live score. A record that can't be verified shows a gray ``--``, never
0-0. The marks follow the board's clash rules (home keeps its primary, away switches) and fall back to a color bar
when no tile resolves.

- quad_128x64 : tiles, each club's code (white) over its record (teal), both 6x10; between the two clubs, the week
  the records run through (``THRU W12``, gray 4x6). At right, a column: ``KICKOFF`` (8x13B, gold), the time (6x13)
  and the countdown (6x10).
- stack_64x64 : tiles, each club's code over its record as on the quad; then the kickoff in two lines: ``KICK`` and
  the time in 5x7 (``KICK 12:00 PM``), and the countdown under it. COMPROMISE: no record week.
- single_64x32: color bars, each club's code (6x10) over its record (4x6), left of x=32; at right, ``KICK`` (gold),
  the time with its meridiem compact (``1:00P``) and the countdown, each 5x7. COMPROMISE: no logo tiles, no record
  week, and a one-letter meridiem.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo

from omni.cards.base import ScoreboardCard
from omni.cards.football import FootballPregamePayload
from omni.core.colors import RGBColor
from omni.core.enum import HomeAway, PanelProfile
from omni.domain.contest import TeamGame
from omni.domain.teams import Team
from omni.renderers.canvas import Canvas
from omni.renderers.context import RenderContext
from omni.renderers.pregame import start_time_label
from omni.renderers.team_row import draw_matchup_marks, draw_single_bars
from omni.renderers.text import draw_centered, text_width

__all__ = ["FootballPregameRenderer", "kickoff_countdown", "kickoff_time"]

_BLACK = RGBColor(0, 0, 0)
_WHITE = RGBColor(255, 255, 255)
_GOLD = RGBColor(255, 215, 0)  # the pregame label's, as NBA's TIP
_RECORD_TEAL = RGBColor(50, 180, 180)  # the pregame cards' stat teal
_GRAY = RGBColor(120, 120, 120)  # what the card can't say, and the records' week

_TIME_SPACE = 3  # between a time's clock and its AM or PM
_UNKNOWN = "--"  # a record that can't be verified


def kickoff_countdown(now: datetime, kickoff: datetime) -> str:
    """Time left to kickoff: ``1h 29m``, ``45m``, or ``SOON`` inside a minute, as NBA's tip counts down."""
    minutes = int((kickoff - now).total_seconds() // 60)
    if minutes < 1:
        return "SOON"
    if minutes < 60:
        return f"{minutes}m"
    return "{}h {}m".format(*divmod(minutes, 60))


def kickoff_time(kickoff: datetime, zone: tzinfo | None, *, compact: bool = False) -> str:
    """The kickoff as a board clock reads it in ``zone``: ``1:00 PM``, or ``1:00P`` compact."""
    label = start_time_label(kickoff, zone)
    if not compact:
        return label
    clock, _, meridiem = label.partition(" ")
    return clock + meridiem[0]


def _time_width(text: str, font: str) -> int:
    """A time's width (``1:00 PM``), its meridiem a narrow space from its clock."""
    clock, _, meridiem = text.partition(" ")
    return text_width(clock, font) + _TIME_SPACE + text_width(meridiem, font)


def _draw_time(canvas: Canvas, x: int, y: int, text: str, color: RGBColor, font: str) -> None:
    """Draw a time (``1:00 PM``) from ``x``, its meridiem a narrow space from its clock."""
    clock, _, meridiem = text.partition(" ")
    canvas.text(x, y, clock, color, font=font)
    canvas.text(x + text_width(clock, font) + _TIME_SPACE, y, meridiem, color, font=font)


@dataclass(frozen=True, slots=True)
class _Pregame:
    """One frame's reading of the card: its clubs and payload, the kickoff's time and the countdown to it."""

    game: TeamGame
    payload: FootballPregamePayload
    time: str
    countdown: str

    def team(self, side: HomeAway) -> Team:
        return self.game.away if side is HomeAway.AWAY else self.game.home

    def record(self, side: HomeAway) -> tuple[str, RGBColor]:
        """A club's record and its color: teal when verified, a gray dash when not."""
        records = self.payload.records
        record = None if records is None else records.away if side is HomeAway.AWAY else records.home
        return (str(record), _RECORD_TEAL) if record is not None else (_UNKNOWN, _GRAY)

    @property
    def through(self) -> str | None:
        """The week the records run through, ``THRU W12``; None without records."""
        records = self.payload.records
        return f"THRU W{records.through_week}" if records is not None else None


_SIDES = (HomeAway.AWAY, HomeAway.HOME)


# --- quad 128x64 ------------------------------------------------------------------------------------------

_Q_TEXT_X = 24  # just past a tile, as NBA's pregame
_Q_CODE_Y = (6, 38)  # each club's code, level with its tile's top; its record 10 rows down
_Q_RECORD_PITCH = 10
_Q_THROUGH_Y = 29  # the records' week, midway between the two clubs' blocks
_Q_LANE = (64, 128)  # the kickoff's column
_Q_LABEL = ("8x13B", 12)  # KICKOFF, its ink on rows 13-22
_Q_TIME = ("6x13", 26)  # the time, its ink on rows 28-37
_Q_COUNTDOWN = ("6x10", 42)  # the countdown, its ink on rows 43-49


def _quad(canvas: Canvas, context: RenderContext, card: _Pregame) -> None:
    """Tiles, each club's code over its record; the records' week between them; the kickoff's column at right.

    The column holds ``KICKOFF`` in 8x13B, 56 px from x=68, so it keeps a margin each side (9x18B's 63 px would fill
    the column edge to edge) and a clear gap after the widest record, ``10-6-1``, which ends at x=59. The time keeps
    6x13 (``12:00 PM`` is 45 px), the countdown 6x10, as NBA's tip column does.
    """
    game = card.game
    draw_matchup_marks(canvas, context, game.away, game.home, away_top=0, home_top=32)  # tiles land at y6 and y38
    for side, y in zip(_SIDES, _Q_CODE_Y):
        canvas.text(_Q_TEXT_X, y, card.team(side).abbreviation, _WHITE, font="6x10")
        text, color = card.record(side)
        canvas.text(_Q_TEXT_X, y + _Q_RECORD_PITCH, text, color, font="6x10")
    if card.through is not None:
        canvas.text(_Q_TEXT_X, _Q_THROUGH_Y, card.through, _GRAY, font="4x6")
    left, right = _Q_LANE
    label_font, label_y = _Q_LABEL
    draw_centered(canvas, left, right, label_y, "KICKOFF", _GOLD, label_font)
    time_font, time_y = _Q_TIME
    time_x = left + (right - left - _time_width(card.time, time_font)) // 2
    _draw_time(canvas, time_x, time_y, card.time, _WHITE, time_font)
    countdown_font, countdown_y = _Q_COUNTDOWN
    draw_centered(canvas, left, right, countdown_y, card.countdown, _WHITE, countdown_font)


# --- stack 64x64 ------------------------------------------------------------------------------------------

_S_TEXT_X = 24
_S_TOPS = (0, 22)  # each club's row: its tile, and its code over its record beside it
_S_KICK_Y = 45  # the label and the time, their ink on rows 45-50
_S_COUNTDOWN_Y = 55  # the countdown's, on rows 55-60
_S_SPACE = 5  # between KICK and the time: a full space where it leaves a blank column each side, else a narrow one
_S_WIDEST = 62  # the widest the line may be and keep a blank column each side


def _stack(canvas: Canvas, context: RenderContext, card: _Pregame) -> None:
    """Tiles, each club's code over its record; then ``KICK`` and the time on one line, the countdown under it.

    ``KICK 12:00 PM`` with a full space is 63 px in 5x7, its ink against the board's left edge, so a two-digit hour
    takes a narrow space after ``KICK`` instead (61 px). Both lines are centered.
    """
    game = card.game
    away_top, home_top = _S_TOPS
    draw_matchup_marks(canvas, context, game.away, game.home, away_top=away_top, home_top=home_top)
    for side, top in zip(_SIDES, _S_TOPS):
        canvas.text(_S_TEXT_X, top, card.team(side).abbreviation, _WHITE, font="6x10")
        text, color = card.record(side)
        canvas.text(_S_TEXT_X, top + 10, text, color, font="6x10")
    label, font = "KICK", "5x7"
    bare = text_width(label, font) + _time_width(card.time, font)
    gap = _S_SPACE if bare + _S_SPACE <= _S_WIDEST else _TIME_SPACE
    x = (64 - bare - gap) // 2
    canvas.text(x, _S_KICK_Y, label, _GOLD, font=font)
    _draw_time(canvas, x + text_width(label, font) + gap, _S_KICK_Y, card.time, _WHITE, font)
    draw_centered(canvas, 0, 64, _S_COUNTDOWN_Y, card.countdown, _WHITE, font)


# --- single 64x32 -----------------------------------------------------------------------------------------

_I_ROW = 16
_I_TEXT_X = 5
_I_COLUMN = (32, 64)
_I_LINES = (3, 13, 23)  # cell tops of KICK, the time and the countdown


def _single(canvas: Canvas, context: RenderContext, card: _Pregame) -> None:
    """Bars, each club's code over its record; at right, ``KICK`` over the time over the countdown.

    The left lane stops before x=32: a 6x10 code is 18 px and a 4x6 record at most 24 (``10-6-1``), from x=5. The
    right column is 32 px, so the time's meridiem is a letter (``12:00P`` is 30 px in 5x7).
    """
    game = card.game
    draw_single_bars(canvas, context, game.away, game.home)
    for side, top in zip(_SIDES, (0, _I_ROW)):
        canvas.text(_I_TEXT_X, top + 1, card.team(side).abbreviation, _WHITE, font="6x10")
        text, color = card.record(side)
        canvas.text(_I_TEXT_X, top + 10, text, color, font="4x6")
    left, right = _I_COLUMN
    label_y, time_y, countdown_y = _I_LINES
    draw_centered(canvas, left, right, label_y, "KICK", _GOLD, "5x7")
    draw_centered(canvas, left, right, time_y, card.time, _WHITE, "5x7")
    draw_centered(canvas, left, right, countdown_y, card.countdown, _WHITE, "5x7")


# --- the renderer -----------------------------------------------------------------------------------------

_DRAW: dict[PanelProfile, Callable[[Canvas, RenderContext, _Pregame], None]] = {
    PanelProfile.QUAD_128X64: _quad,
    PanelProfile.STACK_64X64: _stack,
    PanelProfile.SINGLE_64X32: _single,
}


class FootballPregameRenderer:
    """Draws an NFL pregame card onto a `Canvas` for any supported profile."""

    supported_profiles = frozenset(_DRAW)

    def render(self, card: ScoreboardCard[FootballPregamePayload], context: RenderContext, canvas: Canvas) -> None:
        game = card.contest
        if not isinstance(game, TeamGame):
            raise TypeError("an NFL pregame card requires a TeamGame contest")
        payload = card.payload
        kickoff = payload.kickoff.at
        zone = context.timezone or context.now.tzinfo
        compact = context.profile is PanelProfile.SINGLE_64X32
        time = kickoff_time(kickoff, zone, compact=compact)
        canvas.fill(_BLACK)
        _DRAW[context.profile](canvas, context, _Pregame(game, payload, time, kickoff_countdown(context.now, kickoff)))
