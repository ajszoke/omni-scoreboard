"""Renderer for the NBA pregame card, scheduled or postponed, across all three panel profiles.

A pregame card names the clubs (their marks and codes), their records, and when the game tips. The tip reads as
a label and what it's about: ``TIP`` and the time with a countdown after it (``6:00 PM`` and ``1h 23m``, ``SOON``
inside a minute), or on another day the date and the time (``11/20`` and ``6:00 PM``). A postponed game reads
``PPD`` in the label's place, with its new tip, or with ``TIP TBD`` until one is set. Times are drawn with a
three-pixel space, a pixel narrower than the faces' own. The countdown runs off the render clock, so one card
stays right as it ticks.

- quad_128x64 : the clubs side by side across the top, away at left and home at right, a tale of the tape: each
  club's tile in the board's top corner; beside it, facing the other club's across the middle, its code (6x10,
  white) over its record (5x7, gold); between the two, ``VS`` (9x15B, white) on the tiles' rows; and under the
  tile, its standing on two lines (``11th West`` over ``4th NW``, 5x7, teal) from the tile's outer edge, the home
  club's set flush right. Under the clubs, the odds row
  (``MIN -265 (-6.5)``, 5x7, green) over the tip in one line: the label (gold) and what it's about in 6x13, then the
  countdown, or the time after a date, a size down in 6x10 (``TIP 6:00 PM 1h 23m``, ``PPD 11/17 12:00 PM``,
  ``PPD TIP TBD``). COMPROMISE: the standing's second line crosses the seam between the top panels and the lower
  ones; and the odds sit five blank rows under the standing, not the eight they had under a 4x6 one, so the tip keeps
  five over the board's bottom edge. Odds wider than the board, which no real line is, would drop their spread.
- stack_64x64 : tiles, each club's code (white) over its record (teal), both in 6x10, the odds row between; then
  the tip in two lines: the label and what it's about in 5x7 (``TIP 6:00 PM``), the countdown or the time
  under it in 4x6. COMPROMISE: no standings; no ``VS``, since the odds row holds the rows between the clubs; odds
  too wide for the board drop their spread.
- single_64x32: color bars, each club's code (6x10) over its record (4x6); at right, the tip time (gold) over the
  countdown over the favorite's moneyline. A postponed game puts ``PPD`` in the tip's slot and face and moves
  the tip's lines down one. COMPROMISE: no standings; no ``VS``, since the clubs' rows meet with no row between
  them; the moneyline without its spread; and no odds on a postponed game, whose new tip takes their row.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo

from omni.cards.base import ScoreboardCard
from omni.cards.basketball import BasketballPregameCardPayload
from omni.core.colors import RGBColor
from omni.core.enum import HomeAway, PanelProfile
from omni.domain.basketball import BasketballPhase, BySide, FavoriteLine, StandingRanks
from omni.domain.contest import TeamGame
from omni.domain.teams import BasketballTeam, Team
from omni.renderers.canvas import Canvas
from omni.renderers.context import RenderContext
from omni.renderers.font import rasterize
from omni.renderers.pregame import start_time_label
from omni.renderers.team_row import LOGO_SIZE, draw_matchup_marks, draw_matchup_tiles, draw_single_bars
from omni.renderers.text import draw_centered, text_width

__all__ = ["BasketballPregameRenderer", "TipLines", "Tip", "tip_lines"]

_BLACK = RGBColor(0, 0, 0)
_WHITE = RGBColor(255, 255, 255)
_GOLD = RGBColor(255, 215, 0)
_ODDS_GREEN = RGBColor(50, 180, 50)  # the MLB pregame's odds
_STATS_TEAL = RGBColor(50, 180, 180)  # the MLB pregame's stat lines

_TIME_SPACE = 3  # between a time's clock and its AM or PM
_TBD = "TIP TBD"  # a postponed game's tip, until a new one is set

# A one-word division is cut to three letters in mixed case with a period, so it can't be read as a club's code
# (Atl. for Atlanta's, and the same look for the Central and the Pacific); a compass division keeps its initials.
_DIVISION = {
    "Atlantic": "Atl.",
    "Central": "Cen.",
    "Southeast": "SE",
    "Northwest": "NW",
    "Pacific": "Pac.",
    "Southwest": "SW",
}


@dataclass(frozen=True, slots=True)
class Tip:
    """One line of a tip: its text, and whether it's a clock time (drawn with a narrow space before AM or PM)."""

    text: str
    time: bool = False


@dataclass(frozen=True, slots=True)
class TipLines:
    """What a set tip shows: an upper line (the time, or the date on another day) over a lower one (the countdown,
    or the time under a date)."""

    upper: Tip
    lower: Tip


def tip_lines(now: datetime, tip: datetime, zone: tzinfo | None) -> TipLines:
    """A tip as the board reads it at ``now``, in ``zone``.

    Later today: the time over the countdown (``1h 23m``, ``45m``, ``SOON`` inside a minute or once it's passed).
    On another day: the date (``11/20``) where the time was, over the time where the countdown was.
    """
    clock = Tip(start_time_label(tip, zone), time=True)
    local = tip.astimezone(zone)
    if local.date() != now.astimezone(zone).date():
        return TipLines(Tip(f"{local.month}/{local.day}"), clock)
    minutes = int((tip - now).total_seconds() // 60)
    if minutes < 1:
        countdown = "SOON"
    elif minutes < 60:
        countdown = f"{minutes}m"
    else:
        countdown = "{}h {}m".format(*divmod(minutes, 60))
    return TipLines(clock, Tip(countdown))


def _ink_left(font: str, text: str) -> int:
    """The first column ``text``'s ink reaches in ``font``."""
    return min(x for row in rasterize(font, text) for x, on in enumerate(row) if on)


def _ink_right(font: str, text: str) -> int:
    """The last column ``text``'s ink reaches in ``font``."""
    return max(x for row in rasterize(font, text) for x, on in enumerate(row) if on)


def _tip_width(tip: Tip, font: str) -> int:
    if not tip.time:
        return text_width(tip.text, font)
    clock, _, meridiem = tip.text.partition(" ")
    return text_width(clock, font) + _TIME_SPACE + text_width(meridiem, font)


def _draw_tip(canvas: Canvas, x: int, y: int, tip: Tip, color: RGBColor, font: str) -> None:
    if not tip.time:
        canvas.text(x, y, tip.text, color, font=font)
        return
    clock, _, meridiem = tip.text.partition(" ")
    canvas.text(x, y, clock, color, font=font)
    canvas.text(x + text_width(clock, font) + _TIME_SPACE, y, meridiem, color, font=font)


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _standing_parts(team: Team, ranks: StandingRanks) -> tuple[str, ...]:
    """``11th West`` and ``4th NW``: the conference rank, then the division's when the club's division is known."""
    conference = team.conference if isinstance(team, BasketballTeam) else None
    division = team.division if isinstance(team, BasketballTeam) else None
    text = _ordinal(ranks.conference) + (f" {conference}" if conference else "")
    short = _DIVISION.get(division) if division is not None else None
    return (text, f"{_ordinal(ranks.division)} {short}") if short is not None else (text,)


def _odds_text(game: TeamGame, line: FavoriteLine, *, spread: bool = True) -> str:
    """The favorite's line the way the MLB pregame writes one: the moneyline, then the spread in parentheses."""
    favorite = (game.away if line.favorite is HomeAway.AWAY else game.home).abbreviation
    moneyline = f"{favorite} {line.moneyline:+d}"
    return f"{moneyline} ({line.spread:+g})" if spread else moneyline


@dataclass(frozen=True, slots=True)
class _Pregame:
    """One frame's reading of the card: its clubs, payload, label and tip lines (None with no tip set)."""

    game: TeamGame
    payload: BasketballPregameCardPayload
    tip: TipLines | None

    @property
    def label(self) -> str:
        return "TIP" if self.payload.phase is BasketballPhase.SCHEDULED else "PPD"

    def team(self, which: HomeAway) -> Team:
        return self.game.away if which is HomeAway.AWAY else self.game.home


# --- quad 128x64 ------------------------------------------------------------------------------------------

_Q_HEIGHT, _Q_WIDTH = 64, 128
_Q_TILE_TOP = 0  # the tiles flush with the board's top, as the live card's are
_Q_CODE, _Q_RECORD, _Q_STANDING = "6x10", "5x7", "5x7"
_Q_ODDS = "5x7"
_Q_TIP_UPPER, _Q_TIP_LOWER = "6x13", "6x10"  # the tip's label and what it's about; the countdown, a size down
# The matchup's mark between the clubs: bold and a size over the tip's 6x13, so it reads as a mark, not a line of text.
_Q_VS = "9x15B"
_VS = "VS"
_Q_TIP_GAP = 9  # a space and a half before the countdown, so it reads apart from the time
_Q_GROUP_GAP = 2  # blank rows between the code and the record, and between a tile and the standing under it
_Q_LINE_GAP = 1  # blank rows between the standing's two lines
_Q_ODDS_GAP = 4  # blank rows between the odds and the tip
_Q_MARGIN = 2  # blank columns the odds keep from each edge of the board


@dataclass(frozen=True, slots=True)
class _Column:
    """Where a club's column sits: its tile's left edge; the column its code and record's ink starts at beside the
    tile, or ends at for the mirrored club at right; and the column its standing's ink starts or ends at, under the
    tile."""

    tile_x: int
    ink_edge: int
    outer_edge: int
    mirrored: bool


# The tiles in the board's top corners, two blank columns in from each side. Each club's code and record sit two blank
# columns from its tile, facing the other club's across the middle; its standing runs under the tile from its outer
# edge, where it has the half's width.
_Q_COLUMNS = BySide(
    _Column(tile_x=2, ink_edge=24, outer_edge=2, mirrored=False),
    _Column(tile_x=_Q_WIDTH - 2 - LOGO_SIZE, ink_edge=103, outer_edge=_Q_WIDTH - 3, mirrored=True),
)


@functools.lru_cache(maxsize=None)
def _ink_rows(font: str) -> tuple[int, int]:
    """Where a digit's ink starts in ``font``'s cell, and how many rows it takes: the capitals' and the digits' rows."""
    rows = [y for y, row in enumerate(rasterize(font, "0")) if any(row)]
    return rows[0], rows[-1] - rows[0] + 1


_Q_STANDING_TOP = _Q_TILE_TOP + LOGO_SIZE + _Q_GROUP_GAP  # the standing's first line's ink, under the tile
_Q_LOWER_TOP = _Q_STANDING_TOP + 2 * _ink_rows(_Q_STANDING)[1] + _Q_LINE_GAP  # the first row under the clubs


def _quad(canvas: Canvas, context: RenderContext, card: _Pregame) -> None:
    """The clubs side by side across the top, a tale of the tape; under them, the odds over the tip.

    Beside each tile, the code over the record in the live card's faces (6x10 over 5x7), two blank rows apart, the
    pair centered on the tile's rows: ink on rows 2-16. Under the tile, two blank rows down, the standing's two 5x7
    lines, one blank row apart (rows 22-27 and 29-34): ``15th West`` is 45 px, more than the 38 a column beside a tile
    has, so the standing runs from the tile's outer edge, where it has the half's width. The odds take 5x7, a size
    over the 4x6 the odds had beside the tip column: on a line of their own, the longest real line
    (``MIN -650 (-12.5)``, 80 px) fits whole, and 5x7's digits keep a blank column between them. The tip's 6x13 is
    the tallest 6-wide face whose digits keep one; its widest line (``TIP 11:59 PM 23h 59m``) is 120 px. The odds and
    the tip are centered on the rows under the standing: ink on rows 40-45 and 50-58.

    Between the clubs, ``VS`` is centered on the tiles' rows, as each club's code and record are, and across the
    board: ink on rows 5-14 and columns 55-71, so the V sits on the left top panel and the S on the right, with a
    blank column between them and the seam. Beside the widest records a season reaches (``41-41``, ink on columns
    24-47 and 80-103), it keeps seven blank columns at left and eight at right.
    """
    game = card.game
    away_x, home_x = _Q_COLUMNS.away.tile_x, _Q_COLUMNS.home.tile_x
    draw_matchup_tiles(canvas, context, game.away, game.home, top=_Q_TILE_TOP, away_x=away_x, home_x=home_x)
    for which in HomeAway:
        _quad_club(canvas, card, which, _Q_COLUMNS[which])
    _quad_versus(canvas)
    _quad_lower(canvas, card)


def _quad_club(canvas: Canvas, card: _Pregame, which: HomeAway, column: _Column) -> None:
    """A club's code over its record beside its tile, and its conference standing over its division's under it."""
    record, ranks = card.payload.records[which], card.payload.ranks[which]
    beside = [(card.team(which).abbreviation, _Q_CODE, _WHITE)]
    if record is not None:
        beside.append((str(record), _Q_RECORD, _GOLD))
    height = sum(_ink_rows(font)[1] for _, font, _ in beside) + _Q_GROUP_GAP * (len(beside) - 1)
    ink_top = _Q_TILE_TOP + (LOGO_SIZE - height) // 2
    for text, font, color in beside:
        _quad_text(canvas, column.ink_edge, ink_top, text, font, color, mirrored=column.mirrored)
        ink_top += _ink_rows(font)[1] + _Q_GROUP_GAP
    if ranks is None:
        return
    ink_top = _Q_STANDING_TOP
    for part in _standing_parts(card.team(which), ranks):
        _quad_text(canvas, column.outer_edge, ink_top, part, _Q_STANDING, _STATS_TEAL, mirrored=column.mirrored)
        ink_top += _ink_rows(_Q_STANDING)[1] + _Q_LINE_GAP


def _quad_text(
    canvas: Canvas, edge: int, ink_top: int, text: str, font: str, color: RGBColor, *, mirrored: bool
) -> None:
    """``text`` with its ink's top on row ``ink_top``, its ink starting at column ``edge``, or ending there when
    ``mirrored``."""
    x = edge - (_ink_right(font, text) if mirrored else _ink_left(font, text))
    canvas.text(x, ink_top - _ink_rows(font)[0], text, color, font=font)


def _quad_versus(canvas: Canvas) -> None:
    """``VS`` between the clubs, its ink centered across the board and on the tiles' rows."""
    left = _ink_left(_Q_VS, _VS)
    offset, rows = _ink_rows(_Q_VS)
    x = (_Q_WIDTH - (_ink_right(_Q_VS, _VS) - left + 1)) // 2 - left
    canvas.text(x, _Q_TILE_TOP + (LOGO_SIZE - rows) // 2 - offset, _VS, _WHITE, font=_Q_VS)


def _quad_lower(canvas: Canvas, card: _Pregame) -> None:
    """The odds over the tip, each centered across the board, the pair centered on the rows under the clubs."""
    line = card.payload.line
    odds_rows = _ink_rows(_Q_ODDS)[1]
    tip_rows = _ink_rows(_Q_TIP_UPPER)[1]
    height = tip_rows if line is None else odds_rows + _Q_ODDS_GAP + tip_rows
    ink_top = _Q_LOWER_TOP + (_Q_HEIGHT - _Q_LOWER_TOP - height) // 2
    if line is not None:
        odds = _odds_text(card.game, line)
        if text_width(odds, _Q_ODDS) > _Q_WIDTH - 2 * _Q_MARGIN:
            odds = _odds_text(card.game, line, spread=False)
        draw_centered(canvas, 0, _Q_WIDTH, ink_top - _ink_rows(_Q_ODDS)[0], odds, _ODDS_GREEN, _Q_ODDS)
        ink_top += odds_rows + _Q_ODDS_GAP
    _quad_tip(canvas, card, ink_top + tip_rows - 1)


def _quad_tip(canvas: Canvas, card: _Pregame, base: int) -> None:
    """The tip in one line, its parts' digits standing on row ``base``: the label (``TIP``, ``PPD``) and what it's
    about in the large face, then the countdown, or the time after a date, a size down (``TIP 6:00 PM 1h 23m``,
    ``TIP 11/20 6:00 PM``, ``PPD TIP TBD``)."""
    space = text_width(" ", _Q_TIP_UPPER)
    parts = [(Tip(card.label), _GOLD, _Q_TIP_UPPER, 0)]
    if card.tip is None:
        parts.append((Tip(_TBD), _WHITE, _Q_TIP_UPPER, space))
    else:
        parts.append((card.tip.upper, _WHITE, _Q_TIP_UPPER, space))
        parts.append((card.tip.lower, _WHITE, _Q_TIP_LOWER, _Q_TIP_GAP))
    x = (_Q_WIDTH - sum(gap + _tip_width(tip, font) for tip, _, font, gap in parts)) // 2
    for tip, color, font, gap in parts:
        x += gap
        offset, rows = _ink_rows(font)
        _draw_tip(canvas, x, base - offset - rows + 1, tip, color, font)
        x += _tip_width(tip, font)


# --- stack 64x64 ------------------------------------------------------------------------------------------

_S_TEXT_X = 24
_S_HOME_TOP = 27
_S_ODDS_Y = 21
_S_UPPER_Y = 48  # cell tops under the home record: the label line's ink on rows 48-53
_S_LOWER_Y = 56  # and the countdown's (or the time's) on rows 56-60


def _stack(canvas: Canvas, context: RenderContext, card: _Pregame) -> None:
    """Marks, each club's code over its record the same way; the odds row between; then the tip, in two lines.

    The top line is the label and what it's about, in 5x7: ``TIP 6:00 PM`` (or ``TIP 11/20`` on another day),
    ``PPD 11/17`` for a postponed game with a new tip, ``PPD`` without one. Its widest case, ``TIP 12:00 PM``, is
    58 px in 5x7, 3 px to spare each side. Under it, in 4x6: the countdown, the time when the top line has the
    date, or ``TIP TBD``.
    """
    game, payload = card.game, card.payload
    draw_matchup_marks(canvas, context, game.away, game.home, away_top=0, home_top=_S_HOME_TOP)
    for which, top in ((HomeAway.AWAY, 0), (HomeAway.HOME, _S_HOME_TOP)):
        canvas.text(_S_TEXT_X, top, card.team(which).abbreviation, _WHITE, font="6x10")
        record = payload.records[which]
        if record is not None:
            canvas.text(_S_TEXT_X, top + 10, str(record), _STATS_TEAL, font="6x10")
    if payload.line is not None:
        odds = _odds_text(game, payload.line)
        if text_width(odds, "4x6") > 64:
            odds = _odds_text(game, payload.line, spread=False)
        draw_centered(canvas, 0, 64, _S_ODDS_Y, odds, _ODDS_GREEN, "4x6")
    upper: list[tuple[Tip, RGBColor]] = [(Tip(card.label), _GOLD)]
    if card.tip is None:
        lower = Tip(_TBD)
    else:
        upper.append((card.tip.upper, _WHITE))
        lower = card.tip.lower
    _draw_line_parts(canvas, _S_UPPER_Y, upper, "5x7")
    _draw_line_parts(canvas, _S_LOWER_Y, [(lower, _WHITE)], "4x6")


def _draw_line_parts(canvas: Canvas, y: int, parts: Sequence[tuple[Tip, RGBColor]], font: str) -> None:
    """One line's parts, a space apart and centered across the board, each in its own color."""
    space = text_width(" ", font)
    total = sum(_tip_width(tip, font) for tip, _ in parts) + space * (len(parts) - 1)
    x = (64 - total) // 2
    for tip, color in parts:
        _draw_tip(canvas, x, y, tip, color, font)
        x += _tip_width(tip, font) + space


# --- single 64x32 -----------------------------------------------------------------------------------------

_I_ROW = 16
_I_CODE_X = 5
_I_COLUMN = (26, 64)  # two clear columns past the widest 4x6 record
_I_ROWS = (5, 13, 21)  # cell tops of the tip, the countdown and the favorite's line


def _single(canvas: Canvas, context: RenderContext, card: _Pregame) -> None:
    """Bars, each club's code over its record; at right, the tip over the countdown over the favorite's line.

    The record is 4x6 here: the right column needs the columns a 5x7 record would take. The column is 38 wide, so
    the tip can't take 6x10 (``12:00 PM`` needs 45); the tip and the countdown share 5x7. A tip on another day
    shows its date over its time in their place. A postponed game puts ``PPD`` in the tip's slot and face and
    moves those two down one.
    """
    game, payload = card.game, card.payload
    draw_single_bars(canvas, context, game.away, game.home)
    for which, top in ((HomeAway.AWAY, 0), (HomeAway.HOME, _I_ROW)):
        canvas.text(_I_CODE_X, top + 1, card.team(which).abbreviation, _WHITE, font="6x10")
        record = payload.records[which]
        if record is not None:
            canvas.text(_I_CODE_X, top + 10, str(record), _STATS_TEAL, font="4x6")
    left, right = _I_COLUMN
    tip_y, countdown_y, line_y = _I_ROWS
    tip = card.tip
    if payload.phase is BasketballPhase.POSTPONED:
        draw_centered(canvas, left, right, tip_y, card.label, _GOLD, "5x7")
    if tip is None:
        draw_centered(canvas, left, right, countdown_y, _TBD, _WHITE, "5x7")
        return
    slots: tuple[tuple[Tip, int, RGBColor, str], ...]
    if payload.phase is BasketballPhase.POSTPONED:  # the label takes the tip's slot, so its two lines move down one
        slots = ((tip.upper, countdown_y, _WHITE, "5x7"), (tip.lower, line_y, _WHITE, "4x6"))
    else:
        slots = ((tip.upper, tip_y, _GOLD, "5x7"), (tip.lower, countdown_y, _WHITE, "5x7"))
    for line, y, color, font in slots:
        _draw_tip(canvas, left + (right - left - _tip_width(line, font)) // 2, y, line, color, font)
    if payload.phase is BasketballPhase.SCHEDULED and payload.line is not None:
        draw_centered(canvas, left, right, line_y, _odds_text(game, payload.line, spread=False), _ODDS_GREEN, "4x6")


# --- the renderer -----------------------------------------------------------------------------------------

_DRAW: dict[PanelProfile, Callable[[Canvas, RenderContext, _Pregame], None]] = {
    PanelProfile.QUAD_128X64: _quad,
    PanelProfile.STACK_64X64: _stack,
    PanelProfile.SINGLE_64X32: _single,
}


class BasketballPregameRenderer:
    """Draws an NBA pregame card, scheduled or postponed, onto a `Canvas` for any supported profile."""

    supported_profiles = frozenset(_DRAW)

    def render(
        self, card: ScoreboardCard[BasketballPregameCardPayload], context: RenderContext, canvas: Canvas
    ) -> None:
        game = card.contest
        if not isinstance(game, TeamGame):
            raise TypeError("an NBA pregame card requires a TeamGame contest")
        payload = card.payload
        zone = context.timezone or context.now.tzinfo
        tip = tip_lines(context.now, payload.tip, zone) if payload.tip is not None else None
        canvas.fill(_BLACK)
        _DRAW[context.profile](canvas, context, _Pregame(game, payload, tip))
