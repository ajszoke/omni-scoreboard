"""Renderer for the NBA game card, live through final, across all three panel profiles.

The card keeps the house frame: team rows down the left, each a logo tile (or a color bar) with the win meter
hugging it, a lane of the team's own words, and the score; the game's state at right; and, on the boards with
room, a panel under them, a blank row between where a divider was (`_DIVIDER`, off).

A turn on the board is 12 s, in two 6 s halves (`turn_half`), which time the bottom panel's halves. Each team's lane
turns twice as fast (`lane_phase`): 3 s naming the team, its code (white) over its record (gold), then 3 s of its
counts, its fouls this period (``4×FLS``, white) and its timeouts left (``4×TOL``, gold; dim gold once none are left,
``0×TOL``, as a final's losing record is dimmed). A count of nine or more reads ``9+FLS`` (8 is the highest plain
count), the plus an even cross raised to the 9's top (5x5 on the quad, 3x3 on the stack and the single); a count not
known reads a dash, ``-×FLS`` (the fouls without
the players' lines). While a team's fouls have the other side in the bonus (the feed's flag on that side), its fouls are
inverted: black on a red box. Both clocks follow how long the card has been on the board, never the payload. The lanes
turn to their counts only while play is on: at a break (a period's end, the half, the end of regulation, an overtime's)
the teams stay named all turn, as at a final, whatever the panel shows, and their counts come back with play. A period's
fouls start over with the next one anyway.

The period under way is named in the card's period style (`PeriodStyle`, from the render context): in words by
default, ``1st`` to ``4th`` with the suffix raised (its ink's top on the number's), then ``OT``, ``2OT``; or as four
quarter pips (filled gold once begun, a dim ring before), then ``OT``. A break's words follow the style: ``END`` over
``1st``, or ``END`` over ``Q1`` with the pips.

A side's score is green from the moment it rises until its scoring play has shown (`just_scored`, held by the
pipeline), and while a scoring play's caption is up, on every board (`greened_sides`, the one rule, which the
board's record of what it showed reads too). A ruling that changed a call (a won challenge, a call taken back) reads in
the turnover's red. A blank panel (a stale play cleared) draws nothing.

Every player's stat line parts a number from its label by a thin space, half a space (``26 PTS``, ``6/7 FT``),
and its stat groups, and its name, by a full one. A caption's players show their plus-minus after the name, in its
sign's color, wherever it fits their line without the line scrolling; where it doesn't, the line goes without it. An
even plus-minus reads ``±0``, in gray, and a plus-minus's number sits one blank column past its sign's ink, whatever
the face's glyphs would leave (`_Signed`).

A player's stats run most impactful to their plus-minus first, by Hollinger's Game Score (`by_impact`; a stat worth
less than a point never leads, and a plus-minus within two of even ranks by size alone): the points with their field
goals as makes over tries (``18 PTS 7/12``), the rebounds, assists, steals, blocks, turnovers and fouls, each shown
once the player has one, the points always. A plus-minus panel leads with the minutes played (``31 MIN``; nothing
when they aren't known) and runs every stat, the threes as makes over tries beside the points once two are made or
five tried (``18 PTS 7/12 3/6 3PT``); a player yet to record a stat reads ``4 MIN 0/0 FG``, or ``0/0 FG`` alone. A
caption's player leads with the stat that tells its part, then as many of the rest as fit, the points without their
shooting; it keeps its part's stat and one more (a scorer's or a shooter's points and shooting, alone) before the
plus-minus, and the plus-minus before any more.

A caption has halves of its own: the card's halves, counted from the one it went up in (`caption_half`), so one
that goes up partway into the card's time keeps its words for its first 6 s. Only a caption held a whole turn
reaches its second half; one in a run is gone at its first half's end.

- quad_128x64 : 20-row team rows over the panel, row 40 blank between them. The code is 6x10 and the record 5x7 at any score: the logo
  names the team, so the lane stays small and keeps its blank space. The counts are 6x10 at any score, the fouls on the
  code's row and the timeouts a row above the record's, the × between a count and its label in 5x7, and the plus of
  ``9+FLS`` a 5x5 cross, a column wider than the ×'s ink: boxed beside a 1xx score, it leaves one blank column before
  the score's ink where ``8×FLS`` leaves two. The 9x18B scores end
  at x82; right of them, the clock (8x13B) over the period, centered in x84-127, four blank rows between them: the
  period a size down in 6x10 with its suffix in 5x7, or the pips; a run raises them, two blank rows between them, and
  sits under the period, ``MIN 7-0`` over how long it has run, ``LAST 1:28``, with two blank rows above it and above
  row 40; a break shows its words instead (``END`` over ``1st``, ``HALF`` over ``12:35``, ``FINAL`` over ``2OT``).
  In the panel: the line score by default (the period under way, or just finished, gold; no period gold at the half
  or a final); a caption, NFL's way, a headline in the event's tone over a white detail line; the two teams' box score,
  a line a turn, its labels gray over white numbers: ``FG% 3PT REB AST TO``, then ``PF FT OREB STL BLK`` (the game's
  fouls, not the period's), the second in the first's shape, a count then a made-att pair to the same right edges; or
  one player a team, away over home, the duel's rank in each team's order by the size of the plus-minus
  (`by_plus_minus_size`), the minutes and the stats scrolling when they overflow (``J.Grant +8 31 MIN 4 STL 9 PTS 4/10 2
  AST``). A play's caption held a whole turn shows its players in its second half, each by name, plus-minus and stats,
  sized to fit: the headline over the one player (``D.Clingan -6 4 PF 1 TO``), or the main player over the second, each
  beside its club's code in the color the play gives the club, green for the side that won the play and red for the side
  that lost it: a steal's stealer green over the player who lost the ball red (``MIN N.Reid +5 2 STL 11 PTS`` over ``POR
  D.Clingan -6 3 TO 3 PF``), a basket's scorer and assister both green. A break (a period's end, the half, the final)
  has no caption: the line score, the box scores and the players rotate on under the break's words.
- stack_64x64 : 20-row team rows; the clock pinned left on row 40 and the period pinned right, in the clock's 6x10 with
  its suffix in 4x6 (or the pips, or the overtime); row 50 blank, and two 4x6 lines under it. The code is 6x10
  with two-digit scores and 5x7 from 100; the record is 4x6 at any score, under the code with two blank rows below the
  score's ink. Under row 50: the line score as two rows (``Q1`` over ``Q2``, the first half's total ``H1`` over
  ``Q3``, ``Q3`` over ``Q4``, the last two periods in overtime); a caption, its rulings split across the halves; a run
  (``MIN 7-0`` over ``LAST 1:28``); FG% over rebounds, then the fouls over the free throws, a slash in each made-att
  pair (``PF 25-35`` over ``FT 35/44 30/39``); one player a half, away first, rotating on at a break as on the quad;
  and at a final, in the line score's place, the winner's best player, then the loser's; in either, a name too long for
  its line with its plus-minus scrolls left of it, the plus-minus held at the right edge. A play's caption held
  a whole turn shows its players in its second half: the headline over the one player's plus-minus and stats for its
  part, or the main player over the second, each by name, plus-minus and the one stat that tells its part, led by its
  club's code in the quad's colors where both lines have room for one. COMPROMISE: with a 1xx score, the record passes
  under the score's first two columns; the box score keeps FG% and rebounds, its second line the fouls and the free
  throws, and a player's line, held still, its minutes and as many of its stats as fit, the points without their
  shooting (``31 MIN 4 STL``). COMPROMISE: the counts stack the other way up, the timeouts left on the code's rows (5x7,
  4x6 from 100) over the fouls in 4x6 where the record sits, since only the line under the score has the width for
  ``9+FLS`` boxed; and neither has the ×, the fouls parted from their label by two blank columns instead (``4 FLS``), as
  the 5x7 ``4 TOL`` is by its own glyphs. From 100 the timeouts left drop to 4x6 against their label (``4TOL``): two
  blank columns there would leave one before a 1xx score's ink. COMPROMISE: a play's one player goes unnamed in its
  second half, and a pair leaves out the headline and all but one stat each. COMPROMISE: a pair's codes take the room of
  a plus-minus, and where either line hasn't room for its code, neither line shows one: the names take their clubs'
  colors instead (``N.Reid`` green over ``D.Clingan`` red).
- single_64x32: 16-row team rows with color bars. The code is 6x10 with two-digit scores and 5x7 from 100, over
  a 5x7 record that may run beneath a three-digit score. The 6x10 scores end at x42; right of them, the clock
  (4x6) over the period, ``T/O`` over the team's code while a timeout lasts, a break's words, or a big ``F`` at a
  final (over ``2OT`` in overtime). COMPROMISE: there is no bottom panel, so no line score, captions, rulings, stat
  panels or run. COMPROMISE: the period is a size down from the stack's, its number in 5x7 and its suffix in 4x6.
  COMPROMISE: the counts stack as the stack's do, without the ×: the timeouts left on the score's rows (5x7, 4x6
  from 100) over the fouls in 4x6, under the score; boxed from nine (``9+FLS``), they run against a 1xx score's
  first column, with no blank row between.

A final settles the meter, full for the winner, and dims the loser's code, record and score.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum

from omni.cards.base import ScoreboardCard
from omni.cards.basketball import (
    BasketballGameCardPayload,
    BlankPanel,
    BoxLine,
    CaptionPanel,
    LineScorePanel,
    PlayerLinesPanel,
    TeamBoxPanel,
)
from omni.core.colors import RGBColor
from omni.core.enum import HomeAway, PanelProfile
from omni.domain.baseball import WinProbability
from omni.domain.basketball import (
    REGULATION_PERIODS,
    BasketballGameState,
    BasketballPhase,
    BoxStat,
    BySide,
    PlayerLine,
    ScoringRun,
    TeamBox,
    by_impact,
    period_label,
    period_ordinal,
)
from omni.domain.contest import TeamGame
from omni.domain.football import PlayTone, other_side
from omni.domain.teams import Team
from omni.events.basketball import CaptionWords, FieldGoalMade, PlayerRole, Turnover, scoring_side
from omni.renderers import alternation
from omni.renderers.canvas import Canvas
from omni.renderers.context import RenderContext
from omni.renderers.font import rasterize
from omni.renderers.period_style import PeriodStyle
from omni.renderers.team_row import draw_treated_mark
from omni.renderers.text import draw_centered, draw_right_aligned, text_width
from omni.renderers.text_lane import LaneAnchor, TextLane, draw_text_lane
from omni.renderers.visual_treatment import MatchupVisualTreatment, resolve_matchup_treatment
from omni.renderers.win_meter import draw_win_meter

__all__ = [
    "LanePhase",
    "LiveBasketballRenderer",
    "TurnHalf",
    "caption_half",
    "greened_sides",
    "lane_phase",
    "run_lines",
    "turn_half",
]

_BLACK = RGBColor(0, 0, 0)
_WHITE = RGBColor(255, 255, 255)
_GOLD = RGBColor(255, 215, 0)  # the house state color: clocks, periods, pips, records, timeouts
_DIM_GOLD = RGBColor(110, 92, 0)  # an unbegun quarter's pip ring, a final's losing record, and no timeouts left
_SECONDARY = RGBColor(180, 180, 180)
_LOSER = RGBColor(110, 110, 110)
# The rule between the team rows and the bottom panel: off, its row left blank and the panel's lines where they were.
# A color here draws it again (it was RGBColor(55, 55, 55)).
_DIVIDER: RGBColor | None = None
_RED = RGBColor(255, 50, 50)  # the bonus box, and a minus
_GREEN = RGBColor(60, 220, 90)  # a scoring play, and a plus
_STATS_TEAL = RGBColor(50, 180, 180)

_TONE_COLOR = {PlayTone.SCORE: _GREEN, PlayTone.ALERT: _GOLD, PlayTone.TURNOVER: _RED, PlayTone.STANDARD: _WHITE}
_TIMES = "×"  # the multiplication sign every face used here carries
_THIN = "\N{THIN SPACE}"  # two columns in 4x6 and 5x7: half a space, between a number and its stat's label
_EVEN = "±"  # an even plus-minus's sign: ``±0`` reads as the plus-minus, not as a stat that lost its label
_FOULS = "FLS"
_TIMEOUTS_LEFT = "TOL"
_TIMEOUT_ON = "T/O"  # the single's word for a timeout in progress: "TO" is the turnovers' label
_HALF_SECONDS = 6.0


class TurnHalf(Enum):
    """Which 6 s of a 12 s turn is up, which the bottom panel's halves follow."""

    FIRST = "first"
    SECOND = "second"


class LanePhase(Enum):
    """Which 3 s of a team lane's 6 s cycle is up: the first names the team, the second shows its counts."""

    NAMES = "names"
    COUNTS = "counts"


def turn_half(context: RenderContext) -> TurnHalf:
    """The half of the turn up for how long the card has been on the board (`alternation.up_for`)."""
    return TurnHalf.FIRST if int(alternation.up_for(context) // _HALF_SECONDS) % 2 == 0 else TurnHalf.SECOND


def lane_phase(context: RenderContext) -> LanePhase:
    """The team lanes' phase up for how long the card has been on the board: two of them in each half, by the
    board's shared turns (`alternation.phase`)."""
    return LanePhase.NAMES if alternation.phase(context, 2) == 0 else LanePhase.COUNTS


def caption_half(context: RenderContext, panel: CaptionPanel) -> TurnHalf:
    """The half of its own a caption is in: its first while the card's half it went up in lasts, its second after,
    as the lane clock tells it. With no lane clock, the card's half."""
    clock = context.marquee.clock
    if clock is None:
        return turn_half(context)
    began = int(clock.went_up(panel) // _HALF_SECONDS)
    return TurnHalf.FIRST if int(clock.up_for() // _HALF_SECONDS) <= began else TurnHalf.SECOND


@dataclass(frozen=True, slots=True)
class _Card:
    """One frame's reading of the card: its clubs, payload and state, the half and the lanes' phase up, and the
    board's period style."""

    game: TeamGame
    payload: BasketballGameCardPayload
    half: TurnHalf
    phase: LanePhase
    style: PeriodStyle

    @property
    def state(self) -> BasketballGameState:
        return self.payload.state

    @property
    def codes(self) -> BySide[str]:
        return BySide(self.game.away.abbreviation, self.game.home.abbreviation)

    def team(self, which: HomeAway) -> Team:
        return self.game.away if which is HomeAway.AWAY else self.game.home

    @property
    def shows_counts(self) -> bool:
        """Whether the teams' lanes show their counts: a live card's second phase, while play is on. A break keeps the
        teams named all turn, as a final does."""
        return self.phase is LanePhase.COUNTS and self.state.phase is BasketballPhase.LIVE

    @property
    def three_digits(self) -> bool:
        """Whether either score has reached 100, which shrinks the lanes' words on the stack and the single."""
        return max(self.state.away.score, self.state.home.score) >= 100

    def has_in_bonus(self, which: HomeAway) -> bool:
        """Whether ``which``'s fouls have the other side in the bonus, by the feed's flag on it: drawn only while play
        is on, the one time the counts show (`shows_counts`)."""
        return self.state.side(other_side(which)).in_bonus

    def lost(self, which: HomeAway) -> bool:
        winner = self.state.winner
        return winner is not None and which is not winner

    def text_color(self, which: HomeAway) -> RGBColor:
        return _LOSER if self.lost(which) else _WHITE

    def score_color(self, which: HomeAway) -> RGBColor:
        """Green for a side the card greens (`greened_sides`): its score just risen, or a scoring caption up for it;
        otherwise as the side's text."""
        return _GREEN if greened_sides(self.payload)[which] else self.text_color(which)

    def treatment(self, context: RenderContext, profile: PanelProfile, home_top: int) -> MatchupVisualTreatment:
        return resolve_matchup_treatment(
            self.game.away,
            self.game.home,
            profile=profile,
            logos=context.logos,
            policy=context.contrast,
            away_top=0,
            home_top=home_top,
        )


def _meter(card: _Card) -> WinProbability | None:
    """The market's reading while the game goes on; at a final, full for the winner."""
    winner = card.state.winner
    if winner is None:
        return card.payload.win_probability
    won = 100.0 if winner is HomeAway.HOME else 0.0
    return WinProbability(home=won, away=100.0 - won)


def _draw_meter(canvas: Canvas, treatment: MatchupVisualTreatment, card: _Card) -> None:
    meter = _meter(card)
    if meter is not None:
        draw_win_meter(canvas, treatment, meter)


def greened_sides(payload: BasketballGameCardPayload) -> BySide[bool]:
    """Each side whose score the card greens: one whose score has just risen (`just_scored`, held by the pipeline
    until its play has shown), or that a scoring caption up scored for (`scoring_side`: a scoring play's, or, for a
    technical whose free throw went in, the shooter's, the side the technical wasn't charged to)."""
    bottom = payload.bottom
    scorer = scoring_side(bottom.caption) if isinstance(bottom, CaptionPanel) else None
    scored = payload.just_scored
    return BySide(scored.away or scorer is HomeAway.AWAY, scored.home or scorer is HomeAway.HOME)


def _names(canvas: Canvas, card: _Card, which: HomeAway, x: int, ys: tuple[int, int], fonts: tuple[str, str]) -> None:
    """A team's code (white) over its record (gold), each at its own row and face; a final's loser dimmed."""
    lost = card.lost(which)
    canvas.text(x, ys[0], card.team(which).abbreviation, _LOSER if lost else _WHITE, font=fonts[0])
    record = card.payload.records[which]
    if record is not None:
        canvas.text(x, ys[1], str(record), _DIM_GOLD if lost else _GOLD, font=fonts[1])


# --- lines in more than one face ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Run:
    """A stretch of a line in one face, set ``drop`` rows below the line's cell top; or, with a ``sprite``, a glyph
    of the board's own drawn in its place, with a blank column after it as a face's glyphs have. A ``gap`` adds that
    many blank columns after the text (a run without text is the gap alone), or takes them back where it's negative,
    to set the next run against this one's ink."""

    text: str
    font: str
    drop: int = 0
    sprite: tuple[str, ...] | None = None
    gap: int = 0


_Line = tuple[_Run, ...]


def _run_width(run: _Run) -> int:
    if run.sprite is not None:
        return len(run.sprite[0]) + 1
    return text_width(run.text, run.font) + run.gap


def _width(line: _Line) -> int:
    return sum(_run_width(run) for run in line)


def _draw_line(canvas: Canvas, x: int, y: int, line: _Line, color: RGBColor) -> None:
    """``line`` from ``x``, its cell top at ``y``, each run after the last."""
    for run in line:
        if run.sprite is not None:
            _sprite(canvas, x, y + run.drop, run.sprite, color)
        elif run.text:  # a gap draws nothing
            canvas.text(x, y + run.drop, run.text, color, font=run.font)
        x += _run_width(run)


def _draw_line_centered(canvas: Canvas, left: int, right: int, y: int, line: _Line, color: RGBColor) -> None:
    """``line`` centered within ``[left, right)``."""
    _draw_line(canvas, left + (right - left - _width(line)) // 2, y, line, color)


@functools.cache
def _ink_rows(font: str, text: str) -> tuple[int, int]:
    """The first and last rows ``text``'s ink spans in ``font``, from the cell top."""
    rows = [i for i, row in enumerate(rasterize(font, text)) if any(row)]
    return rows[0], rows[-1]


@functools.cache
def _ink_columns(font: str, text: str) -> tuple[int, int]:
    """The first and last columns ``text``'s ink spans in ``font``, from the cell's left."""
    grid = rasterize(font, text)
    columns = [x for x in range(len(grid[0])) if any(row[x] for row in grid)]
    return columns[0], columns[-1]


def _period_line(card: _Card, period: int, font: str, suffix_font: str) -> _Line:
    """A period in the card's style: in words, ``1st`` in ``font`` with its suffix raised in ``suffix_font``, the
    suffix's ink top on the number's, or an overtime's ``OT``; with the pips, its label, ``Q1``."""
    if card.style is PeriodStyle.PIPS:
        return (_Run(period_label(period), font),)
    number, suffix = period_ordinal(period)
    if not suffix:
        return (_Run(number, font),)
    raised = _ink_rows(font, number)[0] - _ink_rows(suffix_font, suffix)[0]
    return _Run(number, font), _Run(suffix, suffix_font, drop=raised)


_CROSS_FONT = "4x6"  # the face whose plus the stack's and the single's ``9+`` are drawn in: a 3x3 cross


@functools.cache
def _even_cross(font: str) -> tuple[str, ...]:
    """``font``'s plus with both arms cut to the shorter's length, so it reads as a cross rather than a dagger."""
    lit = [(x, y) for y, row in enumerate(rasterize(font, "+")) for x, on in enumerate(row) if on]
    xs, ys = [x for x, _ in lit], [y for _, y in lit]
    arm = min((max(xs) - min(xs)) // 2, (max(ys) - min(ys)) // 2)
    side = 2 * arm + 1
    return tuple("X" * side if row == arm else "." * arm + "X" + "." * arm for row in range(side))


def _raised_plus(font: str, drop: int = 0, cross: tuple[str, ...] | None = None) -> _Run:
    """The plus of ``9+``: an even cross (``cross``, or the 4x6 plus's), its top on the top of a 9 in ``font``, as a
    superscript; ``drop`` rows lower on a board that sets it so."""
    sprite = cross if cross is not None else _even_cross(_CROSS_FONT)
    return _Run("+", font, drop=_ink_rows(font, "9")[0] + drop, sprite=sprite)


# A count of nine or more reads ``9+``: the count goes from 8 straight to 9+, so a plain 9 never shows, and the
# fouls never claim an exact count past what one digit and the box hold. Timeouts left never reach it (seven a game).
_COUNT_CAP = 9


@dataclass(frozen=True, slots=True)
class _Signs:
    """What a board sets between a count and its label: the times sign, and the plus of ``9+``."""

    times: _Run
    cross: tuple[str, ...]


def _timeouts_color(card: _Card, which: HomeAway) -> RGBColor:
    """A team's timeouts left in gold, faded to dim gold once it has none: a count not known stays gold."""
    return _DIM_GOLD if card.state.side(which).timeouts == 0 else _GOLD


def _count_line(
    count: int | None, label: str, font: str, signs: _Signs | None = None, gap: int = 0, plus_drop: int = 0
) -> _Line:
    """A count and what it counts, ``4×FLS``; ``9+FLS`` from nine, the plus raised (``plus_drop`` rows less so);
    ``-×FLS`` for a count not known. With no ``signs`` the count sits ``gap`` blank columns more from its label
    (``4 FLS``)."""
    label_run = _Run(label, font)
    if count is not None and count >= _COUNT_CAP:
        plus = _raised_plus(font, plus_drop, signs.cross if signs is not None else None)
        return (
            (_Run("9", font), plus, label_run)
            if gap == 0
            else (_Run("9", font), plus, _Run("", font, gap=gap), label_run)
        )
    number = _Run("-" if count is None else str(count), font)
    if signs is not None:
        return number, signs.times, label_run
    return (number, label_run) if gap == 0 else (number, _Run("", font, gap=gap), label_run)


def _draw_boxed(canvas: Canvas, x: int, y: int, line: _Line) -> None:
    """``line`` inverted, black on a red box with a pixel of red around its capitals: the box's left edge at ``x``,
    the line's cell top at ``y``, where it would sit unboxed. The last glyph's blank column is the box's right
    margin; the label's face sizes the box."""
    top, bottom = _ink_rows(line[-1].font, _FOULS)
    canvas.fill_rect(x, y + top - 1, _width(line) + 1, bottom - top + 3, _RED)
    _draw_line(canvas, x + 1, y, line, _BLACK)


def _draw_fouls(canvas: Canvas, card: _Card, which: HomeAway, x: int, y: int, line: _Line) -> None:
    """A team's fouls: white, or boxed while they have the other side in the bonus."""
    if card.has_in_bonus(which):
        _draw_boxed(canvas, x, y, line)
    else:
        _draw_line(canvas, x, y, line, _WHITE)


# Quarter pips: filled once the quarter has begun, a ring before.
_PIP_QUAD = ("..XXX..", ".XXXXX.", "XXXXXXX", "XXXXXXX", "XXXXXXX", ".XXXXX.", "..XXX..")


@functools.cache
def _ring(sprite: tuple[str, ...]) -> tuple[str, ...]:
    """The outline of a filled sprite: each lit cell with an unlit (or off-sprite) neighbor."""

    def lit(x: int, y: int) -> bool:
        return 0 <= y < len(sprite) and 0 <= x < len(sprite[y]) and sprite[y][x] == "X"

    return tuple(
        "".join(
            "X" if lit(x, y) and not all(lit(x + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))) else "."
            for x in range(len(row))
        )
        for y, row in enumerate(sprite)
    )


def _sprite(canvas: Canvas, x: int, y: int, rows: tuple[str, ...], color: RGBColor) -> None:
    for dy, row in enumerate(rows):
        for dx, cell in enumerate(row):
            if cell == "X":
                canvas.set_pixel(x + dx, y + dy, color)


def _pips_width(sprite: tuple[str, ...], gap: int) -> int:
    return REGULATION_PERIODS * len(sprite[0]) + (REGULATION_PERIODS - 1) * gap


def _draw_pips(canvas: Canvas, x: int, y: int, sprite: tuple[str, ...], gap: int, begun: int) -> None:
    """Four quarter pips from ``x``: the first ``begun`` filled gold, the rest dim gold rings."""
    for i in range(REGULATION_PERIODS):
        px = x + i * (len(sprite[0]) + gap)
        if i < begun:
            _sprite(canvas, px, y, sprite, _GOLD)
        else:
            _sprite(canvas, px, y, _ring(sprite), _DIM_GOLD)


def _period_headers(entered: int) -> list[str]:
    """Line-score headers: the four quarters, then ``OT`` for a lone overtime, or ``OT1`` ``OT2`` once there's a
    second."""
    overtimes = max(0, entered - REGULATION_PERIODS)
    quarters = [f"Q{i}" for i in range(1, REGULATION_PERIODS + 1)]
    if overtimes == 1:
        return [*quarters, "OT"]
    return [*quarters, *(f"OT{i}" for i in range(1, overtimes + 1))]


def _countdown(left: timedelta) -> str:
    """Time left in a break, ``12:35``; ``0:00`` once it's run out."""
    seconds = max(0, round(left.total_seconds()))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _clock_text(state: BasketballGameState) -> str:
    return state.clock.text if state.clock is not None else "--:--"


def _break(context: RenderContext, card: _Card) -> tuple[str, int | str | None]:
    """A break as its word and what follows it: ``END`` and the period just ended; ``HALF`` and its countdown (None
    with no known end); ``FINAL`` and its overtime (None in regulation)."""
    state = card.state
    if state.phase is BasketballPhase.END_OF_PERIOD:
        return "END", state.period
    if state.phase is BasketballPhase.HALFTIME:
        ends = card.payload.break_ends_at
        return "HALF", _countdown(ends - context.now) if ends is not None else None
    return "FINAL", state.period if state.is_overtime else None


def _span_text(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def run_lines(run: ScoringRun, codes: BySide[str]) -> tuple[str, str]:
    """A run, for clubs coded ``codes``, in the two lines the board draws it in: its side and score, ``MIN 7-0`` (an
    answer's points after the dash), over the game clock it has spanned, ``LAST 1:28``."""
    return f"{codes[run.team]} {run.scored}-{run.allowed}", f"LAST {_span_text(run.span_seconds)}"


def _run_lines(card: _Card) -> tuple[str, str] | None:
    """The card's run on, in its two lines (`run_lines`); None with no run."""
    run = card.payload.run
    return run_lines(run, card.codes) if run is not None else None


_SIGN_GAP = 1  # blank columns between a signed number's sign and its first digit, in any face


@dataclass(frozen=True, slots=True)
class _Signed:
    """A signed number as a line sets it, ``+12``, ``-6``, an even one ``±0``: the sign, then the number with
    `_SIGN_GAP` blank columns between their ink. Set as plain text, the gap would follow each glyph's own blank
    columns, and 5x7's differ: its plus fills its cell where its minus leaves one blank column, and its 0 and 1 sit one
    column in, so ``+5`` would touch while ``-6`` had one blank column and ``-1`` two. Both faces a plus-minus is drawn
    in (4x6, 5x7) carry their own ``±``."""

    value: int

    def runs(self, font: str) -> _Line:
        """The sign, kerned to set the number `_SIGN_GAP` columns past its ink, then the number."""
        sign = "+" if self.value > 0 else "-" if self.value < 0 else _EVEN
        number = str(abs(self.value))
        number_x = _ink_columns(font, sign)[1] + 1 + _SIGN_GAP - _ink_columns(font, number)[0]
        return _Run(sign, font, gap=number_x - text_width(sign, font)), _Run(number, font)


def _plus_minus(line: PlayerLine) -> _Signed:
    return _Signed(line.plus_minus)


def _plus_minus_color(line: PlayerLine) -> RGBColor:
    if line.plus_minus > 0:
        return _GREEN
    return _RED if line.plus_minus < 0 else _SECONDARY


def _stat(value: int | str, label: str) -> str:
    """A number and its stat's label, a thin space between: ``26 PTS``."""
    return f"{value}{_THIN}{label}"


_LABELS = {
    BoxStat.REBOUNDS: "REB",
    BoxStat.ASSISTS: "AST",
    BoxStat.STEALS: "STL",
    BoxStat.BLOCKS: "BLK",
    BoxStat.TURNOVERS: "TO",
    BoxStat.FOULS: "PF",
}
_COUNTS: dict[BoxStat, Callable[[PlayerLine], int]] = {
    BoxStat.POINTS: lambda line: line.points,
    BoxStat.REBOUNDS: lambda line: line.rebounds,
    BoxStat.ASSISTS: lambda line: line.assists,
    BoxStat.STEALS: lambda line: line.steals,
    BoxStat.BLOCKS: lambda line: line.blocks,
    BoxStat.TURNOVERS: lambda line: line.turnovers,
    BoxStat.FOULS: lambda line: line.fouls,
}


def _minutes_text(line: PlayerLine) -> tuple[str, ...]:
    """The minutes played, ``31 MIN``; nothing when they aren't known, so the line starts with its stats."""
    return () if line.minutes is None else (_stat(line.minutes, "MIN"),)


# Threes join the points once they say something of their own: two made, or five tried.
_THREES_MADE = 2
_THREES_TRIED = 5


def _stat_text(line: PlayerLine, stat: BoxStat, shooting: bool = True, threes: bool = False) -> str:
    """One stat: ``5 REB``; the points with their field goals as makes over tries, ``18 PTS 7/12`` (alone, without
    ``shooting`` or a field goal tried), and with ``threes`` the threes beside them where they tell
    (``18 PTS 7/12 3/6 3PT``)."""
    if stat is not BoxStat.POINTS:
        return _stat(_COUNTS[stat](line), _LABELS[stat])
    points = _stat(line.points, "PTS")
    if not shooting or not line.fg_attempted:
        return points
    text = f"{points} {line.fg_made}/{line.fg_attempted}"
    if threes and (line.threes_made >= _THREES_MADE or line.threes_attempted >= _THREES_TRIED):
        return f"{text} {_stat(f'{line.threes_made}/{line.threes_attempted}', '3PT')}"
    return text


def _ranked(line: PlayerLine, *, leaving: BoxStat | None = None, shooting: bool = True) -> tuple[str, ...]:
    """The player's stats most impactful to their plus-minus first (`by_impact`), each one they have: the points
    always, the rest from one. ``leaving`` out one a line has shown already; with ``shooting``, the points' threes
    too, where they tell."""
    shown = (stat for stat in by_impact(line) if stat is not leaving)
    kept = (stat for stat in shown if stat is BoxStat.POINTS or _COUNTS[stat](line))
    return tuple(_stat_text(line, stat, shooting, threes=shooting) for stat in kept)


_NOTHING_YET = _stat("0/0", "FG")  # a player yet to record a stat: no shot tried, so far


def _recorded(line: PlayerLine) -> bool:
    """Whether the player has recorded a counting stat: a shot or a free throw tried (any points come from one), a
    rebound, an assist, a steal, a block, a turnover or a foul."""
    tried = (line.fg_attempted, line.ft_attempted)
    return any((*tried, line.rebounds, line.assists, line.steals, line.blocks, line.turnovers, line.fouls))


def _line_stats(line: PlayerLine, *, shooting: bool = True) -> tuple[str, ...]:
    """A plus-minus panel's stats after the minutes (`_ranked`); ``0/0 FG`` for a player yet to record one, whatever
    their plus-minus, rather than points they haven't scored."""
    return _ranked(line, shooting=shooting) if _recorded(line) else (_NOTHING_YET,)


def _panel_stats(line: PlayerLine) -> str:
    """A plus-minus panel's stats: the minutes where known, then every stat the player has, most impactful to their
    plus-minus first: ``31 MIN 4 STL 18 PTS 7/12 3/6 3PT 5 REB``; ``4 MIN 0/0 FG`` before they've recorded one."""
    return " ".join((*_minutes_text(line), *_line_stats(line)))


def _words(panel: CaptionPanel, card: _Card) -> CaptionWords:
    return panel.caption.words(card.codes)


_ROLE_STAT = {
    PlayerRole.SCORER: BoxStat.POINTS,
    PlayerRole.SHOOTER: BoxStat.POINTS,
    PlayerRole.ASSISTER: BoxStat.ASSISTS,
    PlayerRole.FOULER: BoxStat.FOULS,
    PlayerRole.STEALER: BoxStat.STEALS,
    PlayerRole.BALL_LOSER: BoxStat.TURNOVERS,
}


def _role_stats(line: PlayerLine, role: PlayerRole) -> tuple[str, ...]:
    """The stats of a featured player, for a caption's second half: first the one that tells their part, ``28 PTS
    9/16`` for a scorer, ``26 PTS 6/7 FT`` a shooter, ``6 AST`` an assister, ``4 PF`` a fouler, ``2 STL`` a stealer,
    ``3 TO`` the player who lost the ball; then the rest, most impactful to their plus-minus first (`_ranked`), the
    points without their shooting. A line shows as many as fit it."""
    stat = _ROLE_STAT[role]
    if role is PlayerRole.SHOOTER:
        lead = f"{_stat(line.points, 'PTS')} {_stat(f'{line.ft_made}/{line.ft_attempted}', 'FT')}"
    else:
        lead = _stat_text(line, stat)
    return lead, *_ranked(line, leaving=stat, shooting=False)


def _role_lead(line: PlayerLine, role: PlayerRole) -> str:
    """The one stat that tells a part, for a line too narrow for more: ``6 AST`` for an assister, ``4 PF`` for an
    and-one's fouler."""
    return {
        PlayerRole.ASSISTER: _stat(line.assists, "AST"),
        PlayerRole.FOULER: _stat(line.fouls, "PF"),
        PlayerRole.STEALER: _stat(line.steals, "STL"),
        PlayerRole.BALL_LOSER: _stat(line.turnovers, "TO"),
    }.get(role, _stat(line.points, "PTS"))


_Piece = str | _Signed
_Pieces = tuple[tuple[_Piece, RGBColor], ...]  # a line's words, each in its own color, a full space between


def _piece_runs(piece: _Piece, font: str) -> _Line:
    return (_Run(piece, font),) if isinstance(piece, str) else piece.runs(font)


def _pieces_width(pieces: _Pieces, font: str) -> int:
    words = sum(_width(_piece_runs(piece, font)) for piece, _ in pieces)
    return words + text_width(" ", font) * (len(pieces) - 1)


def _draw_pieces(canvas: Canvas, x: int, y: int, pieces: _Pieces, font: str) -> None:
    for piece, color in pieces:
        runs = _piece_runs(piece, font)
        _draw_line(canvas, x, y, runs, color)
        x += _width(runs) + text_width(" ", font)


def _fitted(
    line: PlayerLine,
    stats: Sequence[str],
    fits: Callable[[_Pieces], bool],
    *,
    before: _Pieces = (),
    named: bool = True,
    name_color: RGBColor = _WHITE,
    keep: int = 1,
) -> _Pieces | None:
    """A player's line as it ``fits``: ``before``, the name (unless not ``named``), the plus-minus, then as many of
    ``stats`` as fit, in order (``A.Edwards +12 28 PTS 9/16 5 REB``). The first ``keep`` stats go before the
    plus-minus does, and it goes before any more; the first stat stays, and None where even it doesn't fit."""
    name: _Pieces = ((line.name, name_color),) if named else ()
    sign: _Pieces = ((_plus_minus(line), _plus_minus_color(line)),)
    for least in (keep, 1):
        for signed in (sign, ()):
            for count in range(len(stats), least - 1, -1):
                pieces = (*before, *name, *signed, (" ".join(stats[:count]), _STATS_TEAL))
                if fits(pieces):
                    return pieces
    return None


def _keeps(role: PlayerRole) -> int:
    """How many stats a caption's player keeps before the plus-minus: the stat of its part and one more, as a
    scorer's and a shooter's part, their points and their shooting, already is."""
    return 1 if role in (PlayerRole.SCORER, PlayerRole.SHOOTER) else 2


def _quad_fits(x: int) -> Callable[[_Pieces], bool]:
    """Whether a row from ``x`` fits the quad, the last glyph's blank column free to run off the board."""
    return lambda pieces: _pieces_width(pieces, "5x7") - 1 <= 128 - x


def _stack_fits(pieces: _Pieces) -> bool:
    return _pieces_width(pieces, "4x6") <= 64


@dataclass(frozen=True, slots=True)
class _Featured:
    """One of a play's pair: the player's line and part, their club's side, and the color the play gives the club:
    green for the side that won the play, red for the side that lost it."""

    line: PlayerLine
    role: PlayerRole
    side: HomeAway
    color: RGBColor


@dataclass(frozen=True, slots=True)
class _Pair:
    """A play's two featured players, the main one first."""

    main: _Featured
    second: _Featured


def _pair(panel: CaptionPanel) -> _Pair | None:
    """A caption's two featured players: a basket's scorer and assister, both green, for one club scored; a steal's
    stealer, green, and the player who lost the ball, red, on the other club; or an and-one's scorer, green, and the
    fouler, red. None for a play with fewer."""
    event = panel.caption
    if not isinstance(event, (FieldGoalMade, Turnover)) or len(panel.players) != 2:
        return None
    (main, main_role), (second, second_role) = panel.roles
    against = isinstance(event, Turnover) or event.fouler is not None  # the second player on the other club
    second_side, second_color = (other_side(event.side), _RED) if against else (event.side, _GREEN)
    return _Pair(
        _Featured(main, main_role, event.side, _GREEN), _Featured(second, second_role, second_side, second_color)
    )


# --- quad 128x64 ------------------------------------------------------------------------------------------

_Q_ROW = 20
_Q_LANE_X = 23
_Q_SCORE_RIGHT = 82
_Q_MODULE = (84, 128)  # the clock, the period and the break words center in what's right of the scores
_Q_CODE = ("6x10", 1)  # (face, cell row below the team row's top), at any score
# A size down from the code at any score: the logo names the team, so the lane can stay small and keep the blank
# space beside the score, in one face whatever the score.
_Q_RECORD = ("5x7", 11)
_Q_COUNTS_FONT = "6x10"
_Q_COUNTS_ROWS = (1, 10)  # the fouls on the code's row, the timeouts left a row above the record's
# The times sign a size down, so a boxed five-character count keeps two blank columns before a 1xx score's ink,
# centered on the capitals.
# The plus of 9+ is the 6x10 plus's 5x5 cross, top-aligned on the 9: a blank column each side, as the ×'s, and one
# ink column more than its four.
_Q_SIGNS = _Signs(times=_Run(_TIMES, "5x7", drop=1), cross=_even_cross("6x10"))
# The clock's cell row, its ink from row 9, over the period; raised for a run, so the run's lines have two blank
# rows above them.
_Q_CLOCK_Y = {
    (PeriodStyle.ORDINAL, False): 8,
    (PeriodStyle.ORDINAL, True): 4,
    (PeriodStyle.PIPS, False): 8,
    (PeriodStyle.PIPS, True): 1,
}
# The period's cell top below the clock's: four blank rows between their inks, or two over a run, which keeps the
# clock and the period together so the run has room under them.
_Q_PERIOD_DROP = {False: 14, True: 12}
_Q_PERIOD_FONTS = ("6x10", "5x7")  # the period's number a size down from the clock's face, its suffix's
_Q_PIP_DROP = 15  # the pips' top below the clock's cell top
_Q_PIP_GAP = 4
_Q_RUN_Y = (26, 33)  # a run under the period: two blank rows above it, and above the divider's row
_Q_WORDS_Y = (5, 21)
_Q_WORDS_FONTS = ("8x13", "5x7")  # a break's period, and its suffix
_Q_DIVIDER_Y = 40
_Q_LINE_CENTERS = (30, 45, 60, 75, 90, 105, 120)  # the line score's columns: Q1-Q4 and three overtimes
# The team box's two lines, each column's label and right edge. The second keeps the first's shape, a count then a
# made-att pair to the same right edges, so the panel turning from one to the other changes the labels and numbers in
# place. OREB, a letter wider than REB, sets its last three a column or two right of the first's, which keeps five or
# six blank columns between its labels.
_Q_BOX_COLUMNS = {
    BoxLine.FIRST: (("FG%", 44), ("3PT", 72), ("REB", 90), ("AST", 108), ("TO", 126)),
    BoxLine.SECOND: (("PF", 44), ("FT", 72), ("OREB", 92), ("STL", 109), ("BLK", 126)),
}
_Q_NAME_X = 18
_Q_STATS_LEAST = 30  # the width a player row keeps for its stats, however long the name before them


def _divider(canvas: Canvas, y: int, width: int) -> None:
    """The divider's row across the board: the rule where one is drawn (`_DIVIDER`), blank where it isn't."""
    if _DIVIDER is not None:
        canvas.fill_rect(0, y, width, 1, _DIVIDER)


def _quad(canvas: Canvas, context: RenderContext, card: _Card) -> None:
    treatment = card.treatment(context, PanelProfile.QUAD_128X64, _Q_ROW)
    record_font, record_row = _Q_RECORD
    code_font, code_row = _Q_CODE
    rows = ((HomeAway.AWAY, treatment.away, 0), (HomeAway.HOME, treatment.home, _Q_ROW))
    for which, mark, top in rows:
        side = card.state.side(which)
        draw_treated_mark(canvas, context, card.team(which), mark)
        if card.shows_counts:
            _quad_counts(canvas, card, which, top)
        else:
            _names(canvas, card, which, _Q_LANE_X, (top + code_row, top + record_row), (code_font, record_font))
        draw_right_aligned(canvas, _Q_SCORE_RIGHT, top + 1, str(side.score), card.score_color(which), "9x18B")
    _draw_meter(canvas, treatment, card)
    _quad_module(canvas, context, card)
    _divider(canvas, _Q_DIVIDER_Y, 128)
    bottom = card.payload.bottom
    if isinstance(bottom, CaptionPanel):
        _quad_caption(canvas, context, card, bottom)
    elif isinstance(bottom, TeamBoxPanel):
        _quad_box(canvas, card, bottom)
    elif isinstance(bottom, PlayerLinesPanel):
        _quad_player_lines(canvas, context, card, bottom)
    elif not isinstance(bottom, BlankPanel):
        _quad_line_score(canvas, card)


def _quad_counts(canvas: Canvas, card: _Card, which: HomeAway, top: int) -> None:
    """A team's counts: its fouls this period over its timeouts left."""
    fouls_row, timeouts_row = _Q_COUNTS_ROWS
    fouls = _count_line(card.payload.fouls[which], _FOULS, _Q_COUNTS_FONT, _Q_SIGNS)
    _draw_fouls(canvas, card, which, _Q_LANE_X, top + fouls_row, fouls)
    timeouts = _count_line(card.state.side(which).timeouts, _TIMEOUTS_LEFT, _Q_COUNTS_FONT, _Q_SIGNS)
    _draw_line(canvas, _Q_LANE_X, top + timeouts_row, timeouts, _timeouts_color(card, which))


def _quad_module(canvas: Canvas, context: RenderContext, card: _Card) -> None:
    """Right of the scores: the clock over the period (or the pips), raised over a run when one is on (``MIN 7-0``
    over ``LAST 1:28``); at a break, its words."""
    state = card.state
    left, right = _Q_MODULE
    if state.phase is BasketballPhase.LIVE:
        run = _run_lines(card)
        clock_y = _Q_CLOCK_Y[(card.style, run is not None)]
        draw_centered(canvas, left, right, clock_y, _clock_text(state), _GOLD, "8x13B")
        if card.style is PeriodStyle.ORDINAL:
            period = _period_line(card, state.period, *_Q_PERIOD_FONTS)
            _draw_line_centered(canvas, left, right, clock_y + _Q_PERIOD_DROP[run is not None], period, _GOLD)
        elif state.is_overtime:  # the label's ink rows match the pips'
            pip_y = clock_y + _Q_PIP_DROP
            draw_centered(canvas, left, right, pip_y - 1, period_label(state.period), _GOLD, "6x10")
        else:
            width = _pips_width(_PIP_QUAD, _Q_PIP_GAP)
            x = left + (right - left - width) // 2
            _draw_pips(canvas, x, clock_y + _Q_PIP_DROP, _PIP_QUAD, _Q_PIP_GAP, state.period)
        if run is not None:
            draw_centered(canvas, left, right, _Q_RUN_Y[0], run[0], _WHITE, "5x7")
            draw_centered(canvas, left, right, _Q_RUN_Y[1], run[1], _SECONDARY, "4x6")
        return
    word, after = _break(context, card)
    bold = "8x13B" if state.phase is BasketballPhase.FINAL else "8x13"  # FINAL bold; its overtime in the regular face
    if after is None:
        draw_centered(canvas, left, right, sum(_Q_WORDS_Y) // 2, word, _GOLD, bold)
        return
    draw_centered(canvas, left, right, _Q_WORDS_Y[0], word, _GOLD, bold)
    font, suffix_font = _Q_WORDS_FONTS
    line = _period_line(card, after, font, suffix_font) if isinstance(after, int) else (_Run(after, font),)
    _draw_line_centered(canvas, left, right, _Q_WORDS_Y[1], line, _GOLD)


def _quad_line_score(canvas: Canvas, card: _Card) -> None:
    """Quarter by quarter in the panel: headers (the period under way, or just finished, gold; none at the half or
    a final), then the away and home rows; a period not yet scored reads ``-``. Past three overtimes the earliest
    periods give way."""
    state = card.state
    entered = max(len(state.away.periods), len(state.home.periods), state.period)
    headers = _period_headers(entered)
    first = max(0, len(headers) - len(_Q_LINE_CENTERS))
    columns = list(zip(range(first, len(headers)), _Q_LINE_CENTERS))
    unlit = (BasketballPhase.HALFTIME, BasketballPhase.FINAL)
    current = state.period - 1 if state.phase not in unlit else None
    for i, center in columns:
        color = _GOLD if i == current else _SECONDARY
        draw_centered(canvas, center - 7, center + 7, 42, headers[i], color, "4x6")
    for which, y in ((HomeAway.AWAY, 49), (HomeAway.HOME, 56)):
        side = state.side(which)
        color = card.text_color(which)
        canvas.text(4, y, card.team(which).abbreviation, color, font="4x6")
        for i, center in columns:
            known = i < len(side.periods)
            value, value_color = (str(side.periods[i]), color) if known else ("-", _SECONDARY)
            draw_centered(canvas, center - 7, center + 7, y, value, value_color, "4x6")


def _quad_caption(canvas: Canvas, context: RenderContext, card: _Card, panel: CaptionPanel) -> None:
    """The event as it happens, NFL's way: a headline in its tone, a detail line a size down in white.

    In a play's second half its players' lines take over, each its name and the stats that tell its part: one
    player's in place of the detail, under the headline; a pair in the player panel's two rows, each beside its
    club's code in the color the play gives the club (`_pair`).
    """
    words = _words(panel, card)
    tone = _TONE_COLOR[words.tone]
    second = caption_half(context, panel) is TurnHalf.SECOND and bool(panel.players)
    pair = _pair(panel)
    if second and pair is not None:
        for featured, y in ((pair.main, 44), (pair.second, 55)):
            canvas.text(3, y + 1, card.codes[featured.side], featured.color, font="4x6")
            _quad_caption_row(canvas, context, _Q_NAME_X, y, featured.line, featured.role)
        return
    marquee = context.marquee
    headline = TextLane(x=0, y=42, width=128, font="6x10", style=marquee.style)
    draw_text_lane(canvas, headline, words.headline, tone, now=context.now, clock=marquee.clock)
    if second:
        ((line, role),) = panel.roles
        _quad_caption_row(canvas, context, 0, 55, line, role)
        return
    detail = TextLane(x=0, y=55, width=128, font="5x7", style=marquee.style)
    draw_text_lane(canvas, detail, words.detail, _WHITE, now=context.now, clock=marquee.clock)


def _quad_caption_row(
    canvas: Canvas, context: RenderContext, x: int, y: int, line: PlayerLine, role: PlayerRole
) -> None:
    """A featured player from ``x``: the name (white), the plus-minus (its sign's color) where the row has room for it
    beside the stats it keeps (`_keeps`), then the stats (teal), the one that tells its part first and as many more
    as fit (`_role_stats`), held still. The last glyph's blank column may run off the board. The stats it keeps fit
    the row for any name a board commonly shows; a longer name scrolls in the room left before them."""
    stats = _role_stats(line, role)
    keep = _keeps(role)
    pieces = _fitted(line, stats, _quad_fits(x), keep=keep)
    if pieces is not None:
        _draw_pieces(canvas, x, y, pieces, "5x7")
        return
    kept = " ".join(stats[:keep])
    space = text_width(" ", "5x7")
    room = 128 - x - text_width(kept, "5x7") - space  # the name's, before a space and the stats
    marquee = context.marquee
    lane = TextLane(x=x, y=y, width=room, font="5x7", style=marquee.style)
    draw_text_lane(canvas, lane, line.name, _WHITE, now=context.now, clock=marquee.clock)
    canvas.text(x + room + space, y, kept, _STATS_TEAL, font="5x7")


def _quad_box(canvas: Canvas, card: _Card, panel: TeamBoxPanel) -> None:
    """One of the two teams' box-score lines as a table, laid out like the line score; ``TO`` is the turnovers',
    ``PF`` the personal fouls."""
    columns = _Q_BOX_COLUMNS[panel.line]
    for label, right in columns:
        draw_right_aligned(canvas, right, 42, label, _SECONDARY, "4x6")
    for which, y in ((HomeAway.AWAY, 49), (HomeAway.HOME, 56)):
        canvas.text(4, y, card.team(which).abbreviation, _WHITE, font="4x6")
        for (_, right), value in zip(columns, _box_values(panel.box[which], panel.line)):
            draw_right_aligned(canvas, right, y, value, _WHITE, "4x6")


def _box_values(box: TeamBox, line: BoxLine) -> tuple[str, ...]:
    """A team's numbers on one of the box's lines, in its columns' order, a made-att pair as ``8-20``."""
    if line is BoxLine.FIRST:
        threes = f"{box.threes_made}-{box.threes_attempted}"
        return str(box.fg_pct), threes, str(box.rebounds), str(box.assists), str(box.turnovers)
    free_throws = f"{box.ft_made}-{box.ft_attempted}"
    return str(box.fouls), free_throws, str(box.offensive_rebounds), str(box.steals), str(box.blocks)


def _quad_player_lines(canvas: Canvas, context: RenderContext, card: _Card, panel: PlayerLinesPanel) -> None:
    """One player a team, away over home. Each row runs on its own: the code, the name, the plus-minus, then the
    minutes and the stats most impactful to the plus-minus first (`_panel_stats`), which scroll when they overflow
    while everything before them holds still. A name so long it would leave
    the stats less than `_Q_STATS_LEAST` scrolls too, in the room left before the plus-minus."""
    marquee = context.marquee
    for which, y in ((HomeAway.AWAY, 44), (HomeAway.HOME, 55)):
        canvas.text(3, y + 1, card.team(which).abbreviation, _SECONDARY, font="4x6")
        line = panel.players[which]
        if line is None:
            continue
        plus_minus = _plus_minus(line).runs("5x7")
        space = text_width(" ", "5x7")
        # The name holds still unless it would leave the stats less than their least: then it scrolls in what's left.
        room = 128 - _Q_NAME_X - _width(plus_minus) - space - _Q_STATS_LEAST
        name_width = text_width(f"{line.name} ", "5x7")
        if name_width <= room:
            canvas.text(_Q_NAME_X, y, line.name, _WHITE, font="5x7")
        else:
            name = TextLane(x=_Q_NAME_X, y=y, width=room - space, font="5x7", style=marquee.style)
            draw_text_lane(canvas, name, line.name, _WHITE, now=context.now, clock=marquee.clock)
            name_width = room
        pm_x = _Q_NAME_X + name_width
        _draw_line(canvas, pm_x, y, plus_minus, _plus_minus_color(line))
        stats_x = pm_x + _width(plus_minus) + space
        lane = TextLane(x=stats_x, y=y, width=128 - stats_x, font="5x7", style=marquee.style)
        draw_text_lane(canvas, lane, _panel_stats(line), _STATS_TEAL, now=context.now, clock=marquee.clock)


# --- stack 64x64 ------------------------------------------------------------------------------------------

_S_ROW = 20
_S_LANE_X = 24  # the code, record, counts and bonus box all start here
# The code is 6x10 with two-digit scores and 5x7 from 100, where a 6x10 code would touch the score's first column;
# its ink ends on the score's last row. The record is 4x6 at any score, with two blank rows under the score: it
# clears a two-digit score, and passes under a 1xx's first two columns, since no face fits a five-character record
# in the 16 columns left of one. Each is (face, cell row below the team row's top).
_S_CODE = {False: ("6x10", 4), True: ("5x7", 6)}
_S_RECORD = ("4x6", 14)
# The timeouts left sit where the code does, their ink ending on the score's last row; the fouls where the record
# does, the bonus box filling the rows between the score and the next team row.
_S_TIMEOUTS = {False: ("5x7", 6), True: ("4x6", 7)}
_S_FOULS = ("4x6", 14)
_S_CLOCK_Y = 40
_S_CLOCK_MARGIN = 2  # the clock this far from the left edge, the period or the pips this far from the right
_S_PERIOD_FONTS = ("6x10", "4x6")  # the period's number in the clock's face, its suffix's
_S_PIP_GAP = 2
_S_DIVIDER_Y = 50
_S_LINES_Y = (52, 58)
# A column more between the fouls and their label: two blank, as the 5x7 ``4 TOL`` has. The timeouts left in 4x6
# (from 100) go without: beside a 1xx score it would leave a single blank column before the score's ink.
_S_FOULS_GAP = 1
_S_PLUS_DROP = 1  # the plus of 9+ a row under the 9's top: on the stack it sits better centered on the capitals
_PIP_STACK = (".XXX.", "XXXXX", "XXXXX", "XXXXX", ".XXX.")


def _counting(line: PlayerLine) -> tuple[str, ...]:
    """The line's other numbers worth a mention, biggest first: ``11 AST``, ``8 REB``, ``3 BLK``.

    Rebounds and assists count from one; blocks and steals from two. A tie keeps that order.
    """
    found = [(line.rebounds, "REB", 1), (line.assists, "AST", 1), (line.blocks, "BLK", 2), (line.steals, "STL", 2)]
    kept = [(value, label) for value, label, least in found if value >= least]
    return tuple(_stat(value, label) for value, label in sorted(kept, key=lambda item: -item[0]))


def _stack(canvas: Canvas, context: RenderContext, card: _Card) -> None:
    treatment = card.treatment(context, PanelProfile.STACK_64X64, _S_ROW)
    three = card.three_digits
    code_font, code_row = _S_CODE[three]
    record_font, record_row = _S_RECORD
    rows = ((HomeAway.AWAY, treatment.away, 0), (HomeAway.HOME, treatment.home, _S_ROW))
    for which, mark, top in rows:
        side = card.state.side(which)
        draw_treated_mark(canvas, context, card.team(which), mark)
        if card.shows_counts:
            places = (_S_TIMEOUTS[three], _S_FOULS)
            _small_counts(canvas, card, which, _S_LANE_X, top, places, _S_FOULS_GAP, _S_PLUS_DROP)
        else:
            _names(canvas, card, which, _S_LANE_X, (top + code_row, top + record_row), (code_font, record_font))
        draw_right_aligned(canvas, 64, top + 1, str(side.score), card.score_color(which), "8x13B")
    _draw_meter(canvas, treatment, card)
    _stack_clock_line(canvas, context, card)
    _divider(canvas, _S_DIVIDER_Y, 64)
    _stack_bottom(canvas, context, card)


def _small_counts(
    canvas: Canvas,
    card: _Card,
    which: HomeAway,
    x: int,
    top: int,
    places: tuple[tuple[str, int], tuple[str, int]],
    gap: int = 0,
    plus_drop: int = 0,
) -> None:
    """The stack's and the single's counts, each (face, cell row below ``top``): the timeouts left on the score's
    rows, over the fouls under the score, without the ×; the fouls ``gap`` columns more from their label, and the plus
    of their ``9+`` ``plus_drop`` rows lower than the 9's top."""
    (timeouts_font, timeouts_row), (fouls_font, fouls_row) = places
    timeouts = _count_line(card.state.side(which).timeouts, _TIMEOUTS_LEFT, timeouts_font)
    _draw_line(canvas, x, top + timeouts_row, timeouts, _timeouts_color(card, which))
    fouls = _count_line(card.payload.fouls[which], _FOULS, fouls_font, gap=gap, plus_drop=plus_drop)
    _draw_fouls(canvas, card, which, x, top + fouls_row, fouls)


def _stack_clock_line(canvas: Canvas, context: RenderContext, card: _Card) -> None:
    """The clock pinned left and the period (or the pips, or the overtime) pinned right; at a break, its words."""
    state = card.state
    font, y = "6x10", _S_CLOCK_Y
    if state.phase is BasketballPhase.LIVE:
        canvas.text(_S_CLOCK_MARGIN, y, _clock_text(state), _GOLD, font=font)
        right = 64 - _S_CLOCK_MARGIN
        if card.style is PeriodStyle.ORDINAL or state.is_overtime:
            # The last face's trailing blank column stands in for one pixel of the margin.
            period = _period_line(card, state.period, *_S_PERIOD_FONTS)
            _draw_line(canvas, right + 1 - _width(period), y, period, _GOLD)
        else:
            width = _pips_width(_PIP_STACK, _S_PIP_GAP)
            _draw_pips(canvas, right - width, y + 2, _PIP_STACK, _S_PIP_GAP, state.period)
        return
    word, after = _break(context, card)
    line: _Line
    if state.phase is BasketballPhase.END_OF_PERIOD:
        assert isinstance(after, int)
        line = (_Run(f"{word} ", font), *_period_line(card, after, *_S_PERIOD_FONTS))
    elif state.phase is BasketballPhase.HALFTIME:
        line = (_Run(f"{word} {after}" if after is not None else "HALFTIME", font),)
    else:
        line = (_Run(f"{word}/{period_label(state.period)}" if after is not None else word, font),)
    _draw_line_centered(canvas, 0, 64, y, line, _GOLD)


def _stack_bottom(canvas: Canvas, context: RenderContext, card: _Card) -> None:
    """Two small lines in the panel: the caption, a run, or the rotation's panel, a final's line score drawn as
    its best players.

    A caption keeps the panel, and so does the blank that clears a stale one; otherwise a run on takes it from the
    stat panels and the line score.
    """
    first, second = _S_LINES_Y
    bottom = card.payload.bottom
    run = _run_lines(card)
    if isinstance(bottom, BlankPanel):
        return
    if card.state.phase is BasketballPhase.FINAL and isinstance(bottom, LineScorePanel):
        _stack_best(canvas, context, card)
    elif isinstance(bottom, CaptionPanel):
        _stack_caption(canvas, context, card, bottom)
    elif run is not None:
        draw_centered(canvas, 0, 64, first, run[0], _WHITE, "4x6")
        draw_centered(canvas, 0, 64, second, run[1], _SECONDARY, "4x6")
    elif isinstance(bottom, TeamBoxPanel):
        for (label, values), y in zip(_stack_box(bottom), _S_LINES_Y):
            _stack_labeled(canvas, y, label, _SECONDARY, values)
    elif isinstance(bottom, PlayerLinesPanel):
        # One player a half, away first, as the tiles above sit: the name and plus-minus, then the stats.
        line = bottom.players[HomeAway.AWAY if card.half is TurnHalf.FIRST else HomeAway.HOME]
        if line is not None:
            _stack_name_line(canvas, context, first, line)
            draw_centered(canvas, 0, 64, second, _stack_player_stats(line), _STATS_TEAL, "4x6")
    else:
        _stack_line_score(canvas, card)


def _stack_box(panel: TeamBoxPanel) -> tuple[tuple[str, str], tuple[str, str]]:
    """The two of a box line's stats the stack keeps, each (label, away and home): FG% over rebounds, or the fouls over
    the free throws. A made-att pair takes a slash, ``24/31``, and a space parts the teams' pairs, where every other
    line's hyphen parts the teams."""
    away, home = panel.box.away, panel.box.home
    if panel.line is BoxLine.FIRST:
        return ("FG%", f"{away.fg_pct}-{home.fg_pct}"), ("REB", f"{away.rebounds}-{home.rebounds}")
    free_throws = f"{away.ft_made}/{away.ft_attempted} {home.ft_made}/{home.ft_attempted}"
    return ("PF", f"{away.fouls}-{home.fouls}"), ("FT", free_throws)


def _stack_player_stats(line: PlayerLine) -> str:
    """A plus-minus panel's stats on the stack, held still: the minutes, then as many of the stats most impactful to
    the plus-minus as fit, in order, the points without their shooting (``31 MIN 4 STL 18 PTS``), or ``0/0 FG`` before
    the player has recorded one. Minutes not known leave the first stat to lead, which fits any line."""
    items = (*_minutes_text(line), *_line_stats(line, shooting=False))
    text = items[0]
    for item in items[1:]:
        trial = f"{text} {item}"
        if text_width(trial, "4x6") > 64:
            break
        text = trial
    return text


def _stack_caption(canvas: Canvas, context: RenderContext, card: _Card, panel: CaptionPanel) -> None:
    """The caption's two lines, centered, scrolling when they overflow; in fewer words where the full ones don't
    fit, a ruling's a pair of lines a half.

    In a play's second half its players take over: one player's plus-minus and the stats that tell its part in place
    of the detail, under the headline (``-6 4 PF 1 TO``); a pair, the main player over the second (`_stack_pair`).
    A line without room for the plus-minus goes without it.
    """
    words = _words(panel, card)
    half = caption_half(context, panel)
    second = half is TurnHalf.SECOND and bool(panel.players)
    pair = _pair(panel)
    if second and pair is not None:
        _stack_pair(canvas, context, card, pair)
        return
    if words.narrow is None:
        headline, detail = words.headline, words.detail
    else:
        lines = words.narrow[0 if half is TurnHalf.FIRST else 1]
        headline, detail = lines.headline, lines.detail
    marquee = context.marquee
    lane = TextLane(x=0, y=_S_LINES_Y[0], width=64, font="4x6", anchor=LaneAnchor.CENTER, style=marquee.style)
    draw_text_lane(canvas, lane, headline, _TONE_COLOR[words.tone], now=context.now, clock=marquee.clock)
    if second:
        ((line, role),) = panel.roles
        stats = _role_stats(line, role)
        pieces = _fitted(line, stats, _stack_fits, named=False, keep=_keeps(role)) or ((stats[0], _STATS_TEAL),)
        _draw_pieces(canvas, (64 - _pieces_width(pieces, "4x6")) // 2, _S_LINES_Y[1], pieces, "4x6")
        return
    lane = TextLane(x=0, y=_S_LINES_Y[1], width=64, font="4x6", anchor=LaneAnchor.CENTER, style=marquee.style)
    draw_text_lane(canvas, lane, detail, _WHITE, now=context.now, clock=marquee.clock)


def _stack_pair(canvas: Canvas, context: RenderContext, card: _Card, pair: _Pair) -> None:
    """A play's pair, the main player over the second, each by name, plus-minus and the one stat that tells its part,
    centered. Where both lines have room for it, each leads with its club's code in the color the play gives the club
    (``MIN N.Reid 2 STL`` over ``POR J.Grant 2 TO``), the plus-minus going first where a line is short of room; where
    either hasn't, neither shows its code, and the names take their clubs' colors instead (`_stack_named_stat`), so
    the two lines read alike."""
    featured = (pair.main, pair.second)
    coded = [_stack_coded(card, each) for each in featured]
    for each, pieces, y in zip(featured, coded, _S_LINES_Y):
        if all(coded):
            _draw_pieces(canvas, (64 - _pieces_width(pieces, "4x6")) // 2, y, pieces, "4x6")
        else:
            _stack_named_stat(canvas, context, y, each.line, _role_lead(each.line, each.role), each.color)


def _stack_coded(card: _Card, featured: _Featured) -> _Pieces:
    """One of a pair's lines led by its club's code, with the plus-minus where it fits and without it where it doesn't;
    nothing for a line too narrow for either."""
    code = ((card.codes[featured.side], featured.color),)
    return _fitted(featured.line, (_role_lead(featured.line, featured.role),), _stack_fits, before=code) or ()


def _stack_named_stat(
    canvas: Canvas, context: RenderContext, y: int, line: PlayerLine, stat: str, name_color: RGBColor = _WHITE
) -> None:
    """A player by name (``name_color``), plus-minus (its sign's color) where the line has room for it, and one stat
    (teal), ``N.Reid +5 6 AST``, centered; a name too long for the line even without the plus-minus scrolls in the
    room left of the stat, held at the right edge."""
    pieces = _fitted(line, (stat,), _stack_fits, name_color=name_color)
    if pieces is not None:
        _draw_pieces(canvas, (64 - _pieces_width(pieces, "4x6")) // 2, y, pieces, "4x6")
        return
    room = 64 - text_width(stat, "4x6") - text_width(" ", "4x6")
    marquee = context.marquee
    lane = TextLane(x=0, y=y, width=room, font="4x6", style=marquee.style)
    draw_text_lane(canvas, lane, line.name, name_color, now=context.now, clock=marquee.clock)
    draw_right_aligned(canvas, 64, y, stat, _STATS_TEAL, "4x6")


def _stack_name_line(canvas: Canvas, context: RenderContext, y: int, line: PlayerLine) -> None:
    """A player's name (white) and plus-minus (in its sign's color), centered; a name too long for the line with its
    plus-minus scrolls in the room left of it, the plus-minus held at the right edge, as the quad's player rows keep
    theirs."""
    name, plus_minus, color = f"{line.name} ", _plus_minus(line).runs("4x6"), _plus_minus_color(line)
    width = text_width(name, "4x6") + _width(plus_minus)
    if width <= 64:
        x = (64 - width) // 2
        canvas.text(x, y, name, _WHITE, font="4x6")
        _draw_line(canvas, x + text_width(name, "4x6"), y, plus_minus, color)
        return
    room = 64 - _width(plus_minus) - text_width(" ", "4x6")
    marquee = context.marquee
    lane = TextLane(x=0, y=y, width=room, font="4x6", style=marquee.style)
    draw_text_lane(canvas, lane, line.name, _WHITE, now=context.now, clock=marquee.clock)
    _draw_line(canvas, 64 - _width(plus_minus), y, plus_minus, color)


def _stack_best(canvas: Canvas, context: RenderContext, card: _Card) -> None:
    """A final's bottom panel: the winner's best player in the first half, the loser's in the second.

    The name and plus-minus fill the first line; the points and then the line's biggest other numbers follow on
    the second, as many as fit.
    """
    best = card.payload.best
    winner = card.state.winner
    if best is None or winner is None:
        return
    loser = HomeAway.HOME if winner is HomeAway.AWAY else HomeAway.AWAY
    line = best.players[winner if card.half is TurnHalf.FIRST else loser]
    if line is None:
        return
    first, second = _S_LINES_Y
    _stack_name_line(canvas, context, first, line)
    text = _stat(line.points, "PTS")
    for item in _counting(line):
        trial = f"{text} {item}"
        if text_width(trial, "4x6") > 64:
            break
        text = trial
    draw_centered(canvas, 0, 64, second, text, _STATS_TEAL, "4x6")


def _stack_labeled(canvas: Canvas, y: int, label: str, label_color: RGBColor, values: str) -> None:
    """``label away-home``, centered."""
    x = (64 - text_width(f"{label} {values}", "4x6")) // 2
    canvas.text(x, y, label, label_color, font="4x6")
    canvas.text(x + text_width(f"{label} ", "4x6"), y, values, _WHITE, font="4x6")


def _stack_line_rows(card: _Card) -> list[tuple[str, int, int, bool]]:
    """The line score's two rows, (label, away, home, under way), latest last.

    Q1 alone after the first; Q1 over Q2 through the half; the first half's total (H1) over Q3; Q3 over Q4; in
    overtime the last two periods, ``Q4`` over ``OT`` or ``OT1`` over ``OT2``.
    """
    state = card.state
    away, home = state.away.periods, state.home.periods
    entered = min(len(away), len(home))
    headers = _period_headers(entered)

    def row(i: int) -> tuple[str, int, int, bool]:
        return headers[i], away[i], home[i], state.phase is BasketballPhase.LIVE and i == state.period - 1

    if entered == 3:
        return [("H1", away[0] + away[1], home[0] + home[1], False), row(2)]
    return [row(i) for i in range(max(0, entered - 2), entered)]


def _stack_line_score(canvas: Canvas, card: _Card) -> None:
    """The line score as two rows, ``Q2 25-33``: the period under way gold, a finished one gray."""
    for (label, away, home, live), y in zip(_stack_line_rows(card), _S_LINES_Y):
        _stack_labeled(canvas, y, label, _GOLD if live else _SECONDARY, f"{away}-{home}")


# --- single 64x32 -----------------------------------------------------------------------------------------

_I_ROW = 16
_I_CODE_X = 5
_I_SCORE_RIGHT = 42
_I_SCORE_ROW = 1  # the score's cell sits a row into its lane, so its ink is on rows 2-8
_I_MODULE = (44, 64)
_I_CLOCK_Y = 10  # the clock and the period (or the pips) together, centered in the module
_I_PERIOD_Y = 17
_I_PERIOD_FONTS = ("5x7", "4x6")  # a size down from the stack's: the period's number, and its suffix
_I_PIP_Y = 18
_I_PIP_GAP = 1
_I_WORDS_Y = (7, 16)
_I_CODE = {False: ("6x10", 1), True: ("5x7", 3)}  # its ink ends on the score's last row
_I_RECORD = ("5x7", 10)  # rows 10-15, under both, on every card
# The timeouts left start on the score's first row; the fouls sit under the score, their box filling the rest of
# the lane, a blank row from the timeouts and two from the next lane's.
_I_TIMEOUTS = {False: ("5x7", 2), True: ("4x6", 2)}
_I_FOULS = ("4x6", 10)
_PIP_SINGLE = (".XX.", "XXXX", "XXXX", ".XX.")


def _single(canvas: Canvas, context: RenderContext, card: _Card) -> None:
    treatment = card.treatment(context, PanelProfile.SINGLE_64X32, _I_ROW)
    code_font, code_row = _I_CODE[card.three_digits]
    record_font, record_row = _I_RECORD
    rows = ((HomeAway.AWAY, treatment.away, 0), (HomeAway.HOME, treatment.home, _I_ROW))
    for which, mark, top in rows:
        side = card.state.side(which)
        draw_treated_mark(canvas, context, card.team(which), mark)  # a color bar: a 20px tile can't fit a 16px row
        if card.shows_counts:
            _small_counts(canvas, card, which, _I_CODE_X, top, (_I_TIMEOUTS[card.three_digits], _I_FOULS))
        else:
            _names(canvas, card, which, _I_CODE_X, (top + code_row, top + record_row), (code_font, record_font))
        draw_right_aligned(canvas, _I_SCORE_RIGHT, top + _I_SCORE_ROW, str(side.score), card.score_color(which), "6x10")
    _draw_meter(canvas, treatment, card)
    _single_module(canvas, context, card)


def _single_module(canvas: Canvas, context: RenderContext, card: _Card) -> None:
    """Right of the scores: the clock and the period; ``T/O`` over the code while a timeout lasts; a break's words."""
    state = card.state
    left, right = _I_MODULE
    if state.timeout is not None:
        draw_centered(canvas, left, right, _I_WORDS_Y[0], _TIMEOUT_ON, _GOLD, "5x7")
        draw_centered(canvas, left, right, _I_WORDS_Y[1], card.codes[state.timeout], _WHITE, "5x7")
        return
    if state.phase is BasketballPhase.LIVE:
        draw_centered(canvas, left, right, _I_CLOCK_Y, _clock_text(state), _GOLD, "4x6")
        if card.style is PeriodStyle.ORDINAL:
            period = _period_line(card, state.period, *_I_PERIOD_FONTS)
            _draw_line_centered(canvas, left, right, _I_PERIOD_Y, period, _GOLD)
        elif state.is_overtime:
            draw_centered(canvas, left, right, _I_PIP_Y - 1, period_label(state.period), _GOLD, "4x6")
        else:
            width = _pips_width(_PIP_SINGLE, _I_PIP_GAP)
            _draw_pips(canvas, left + (right - left - width) // 2, _I_PIP_Y, _PIP_SINGLE, _I_PIP_GAP, state.period)
        return
    if state.phase is BasketballPhase.FINAL:
        # A big F; in overtime, over the overtime in the largest face that fits the module, on the home score's
        # rows (the score's face and cell row) with two blank rows under the F.
        if state.is_overtime:
            ot_row = _I_ROW + _I_SCORE_ROW
            draw_centered(canvas, left, right, ot_row - 12, "F", _GOLD, "8x13B")
            draw_centered(canvas, left, right, ot_row, period_label(state.period), _GOLD, "6x10")
        else:
            draw_centered(canvas, left, right, 10, "F", _GOLD, "8x13B")
        return
    word, after = _break(context, card)
    draw_centered(canvas, left, right, _I_WORDS_Y[0], word, _GOLD, "5x7")
    if isinstance(after, int):
        _draw_line_centered(canvas, left, right, _I_WORDS_Y[1], _period_line(card, after, *_I_PERIOD_FONTS), _GOLD)
        return
    countdown = after if after is not None else "TIME"
    fits = text_width(countdown, "5x7") <= right - left  # 4x6 for a countdown too wide for 5x7, a row lower
    y = _I_WORDS_Y[1] if fits else _I_WORDS_Y[1] + 1
    draw_centered(canvas, left, right, y, countdown, _GOLD, "5x7" if fits else "4x6")


# --- the renderer -----------------------------------------------------------------------------------------

_DRAW: dict[PanelProfile, Callable[[Canvas, RenderContext, _Card], None]] = {
    PanelProfile.QUAD_128X64: _quad,
    PanelProfile.STACK_64X64: _stack,
    PanelProfile.SINGLE_64X32: _single,
}


class LiveBasketballRenderer:
    """Draws an NBA game card, from tip-off through the final, onto a `Canvas` for any supported profile."""

    supported_profiles = frozenset(_DRAW)

    def render(self, card: ScoreboardCard[BasketballGameCardPayload], context: RenderContext, canvas: Canvas) -> None:
        game = card.contest
        if not isinstance(game, TeamGame):
            raise TypeError("an NBA game card requires a TeamGame contest")
        canvas.fill(_BLACK)
        reading = _Card(game, card.payload, turn_half(context), lane_phase(context), context.period_style)
        _DRAW[context.profile](canvas, context, reading)
