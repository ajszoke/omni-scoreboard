"""The quad's NFL play strip when no caption is up, and a caption's players: the panels and the matchup rows.

The strip sits under the team rows and holds one panel at a time (`StripPanel`), the one the payload names:

- **The line score**, NBA's layout: the quarters' headers over each side's points, the period under way (or just
  ended) gold, none at the half or a final; a period not yet reached reads ``-``. Overtime adds a column (``OT``, or
  ``OT1`` ``OT2`` once there's a second), and past three overtimes the earliest periods give way.
- **The team stats**, as NBA's box-score table: total yards, net passing and rushing yards, first downs, turnovers,
  and penalties with their yards (``7-55``).
- **The passers**, away over home, and **the players in the latest plays**, one a side where both have one: each line
  modeled on the baseball card's pitcher line, the name in white with the stats a size smaller in teal beside it,
  after the team's code in gray. A passer's line is ``18/27 241 YDS 2 TD 1 INT 104.1 RTG``, his interceptions from
  the first (a passer yet to throw one reads ``22/31 268 YDS 1 TD 108.0 RTG``) and the rating once he has thrown
  `RATING_MIN_ATTEMPTS` passes; anyone else's leads with what he mostly did. Stats too long for the room left scroll,
  the name holding still, as NBA's player lines do.

A play with a winner and a loser (`PlayMatchup`) shows its two players by turns with its words, each 6 s from when the
caption went up: the words first, then the two players as NBA's held caption shows its pair, each row the team's code
(green for the side that won the play, red for the side that lost it), the name in white, and the stats that tell his
part in teal, held still; a name too long for the row scrolls in the room left before them.

Every stat parts a number from its label by half a space (``241 YDS``), and its groups by a full one.
"""

from __future__ import annotations

from omni.cards.football import StripPanel
from omni.core.colors import RGBColor
from omni.core.enum import HomeAway
from omni.domain.basketball import BySide
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState, FootballInterval, PlaySummary
from omni.domain.football_box import FootballBox, MatchupLine, PlayerGameLine, PlayMatchup, PlayRole, TeamGameStats
from omni.domain.teams import Team
from omni.renderers.canvas import Canvas
from omni.renderers.context import RenderContext
from omni.renderers.player_lines import STATS_TEAL, draw_name_with_stats
from omni.renderers.text import draw_centered, draw_right_aligned, text_width
from omni.renderers.text_lane import TextLane, draw_text_lane

__all__ = [
    "MATCHUP_HALF_SECONDS",
    "draw_matchup",
    "draw_strip_panel",
    "matchup_up",
    "passer_stats",
    "player_stats",
    "role_stats",
]

MATCHUP_HALF_SECONDS = 6.0  # a caption's words, then its players, by turns: NBA's halves

_WHITE = RGBColor(255, 255, 255)
_GOLD = RGBColor(255, 215, 0)  # the card's state yellow
_SECONDARY = RGBColor(180, 180, 180)
_LOSER = RGBColor(110, 110, 110)
_GREEN = RGBColor(60, 220, 90)
_RED = RGBColor(255, 50, 50)

_THIN = "\N{THIN SPACE}"  # half a space in 4x6 and 5x7, between a number and its label
_REGULATION_PERIODS = 4

# The line score and the team stats: NBA's table rows.
_HEADER_Y = 42
_ROWS_Y = BySide(49, 56)
_CODE_X = 4
_LINE_CENTERS = (30, 45, 60, 75, 90, 105, 120)  # Q1-Q4 and three overtimes
_TEAM_COLUMNS = (("YDS", 34), ("PASS", 54), ("RUSH", 74), ("1ST", 90), ("TO", 104), ("PEN", 128))  # label, right
# The players' lines: the baseball strip's, a name in 6x10 over stats in 4x6 on its baseline.
_PLAYER_Y = BySide(42, 53)
_PLAYER_CODE = (3, 3)  # the code's x, and its rows below the name's top: on the stats' baseline
_NAME_X = 18
# The matchup: NBA's held-caption pair.
_MATCHUP_Y = (44, 55)
_MATCHUP_FONT = "5x7"


def _stat(value: int | float | str, label: str) -> str:
    return f"{value}{_THIN}{label}"


def _counted(count: int, label: str) -> list[str]:
    """``count`` as a stat, or nothing when it's none: a count that only says a player hasn't done something yet is
    no news on a line that has room for so little."""
    return [_stat(count, label)] if count else []


# --- the panels --------------------------------------------------------------------------------------------


def draw_strip_panel(
    canvas: Canvas,
    context: RenderContext,
    game: TeamGame,
    state: FootballGameState,
    box: FootballBox | None,
    panel: StripPanel,
) -> None:
    """Draw ``panel`` in the strip, from ``box``; one whose numbers ``box`` lacks draws nothing (the card's payload
    allows none, `strip_panels`). What's next at a break is the card's own to draw."""
    if box is None:
        return
    if panel is StripPanel.LINE_SCORE and box.line_score is not None:
        _line_score(canvas, game, state, box.line_score)
    elif panel is StripPanel.TEAM_STATS and box.teams is not None:
        _team_stats(canvas, game, box.teams)
    elif panel is StripPanel.PASSERS and box.passers is not None:
        _player_rows(canvas, context, game, box.passers.away, box.passers.home)
    elif panel is StripPanel.RECENT and box.recent:
        _player_rows(canvas, context, game, *box.recent)


def _side_color(state: FootballGameState, side: HomeAway) -> RGBColor:
    """White, or dimmed for a final's loser, as the team rows above."""
    if state.interval is not FootballInterval.FINAL or state.away_score == state.home_score:
        return _WHITE
    won = HomeAway.AWAY if state.away_score > state.home_score else HomeAway.HOME
    return _WHITE if side is won else _LOSER


def _period_headers(entered: int) -> list[str]:
    """The four quarters, then ``OT`` for a lone overtime, or ``OT1`` ``OT2`` once there's a second."""
    overtimes = max(0, entered - _REGULATION_PERIODS)
    quarters = [f"Q{i}" for i in range(1, _REGULATION_PERIODS + 1)]
    if overtimes == 1:
        return [*quarters, "OT"]
    return [*quarters, *(f"OT{i}" for i in range(1, overtimes + 1))]


def _line_score(canvas: Canvas, game: TeamGame, state: FootballGameState, periods: BySide[tuple[int, ...]]) -> None:
    """Quarter by quarter: the headers (the period under way, or just ended, gold; none at the half or a final), then
    the away and home rows, a period not yet reached ``-``."""
    entered = max(len(periods.away), state.period)
    headers = _period_headers(entered)
    first = max(0, len(headers) - len(_LINE_CENTERS))
    columns = list(zip(range(first, len(headers)), _LINE_CENTERS))
    lit = state.interval is None or state.interval is FootballInterval.END_OF_QUARTER
    current = state.period - 1 if lit else None
    for i, center in columns:
        color = _GOLD if i == current else _SECONDARY
        draw_centered(canvas, center - 7, center + 7, _HEADER_Y, headers[i], color, "4x6")
    for side in HomeAway:
        y, points, color = _ROWS_Y[side], periods[side], _side_color(state, side)
        canvas.text(_CODE_X, y, _team(game, side).abbreviation, color, font="4x6")
        for i, center in columns:
            value, value_color = (str(points[i]), color) if i < len(points) else ("-", _SECONDARY)
            draw_centered(canvas, center - 7, center + 7, y, value, value_color, "4x6")


def _team_stats(canvas: Canvas, game: TeamGame, teams: BySide[TeamGameStats]) -> None:
    """Each team's totals as a table under their labels, laid out as the line score is."""
    for label, right in _TEAM_COLUMNS:
        draw_right_aligned(canvas, right, _HEADER_Y, label, _SECONDARY, "4x6")
    for side in HomeAway:
        y, stats = _ROWS_Y[side], teams[side]
        canvas.text(_CODE_X, y, _team(game, side).abbreviation, _WHITE, font="4x6")
        values = (
            str(stats.total_yards),
            str(stats.passing_yards),
            str(stats.rushing_yards),
            str(stats.first_downs),
            str(stats.turnovers),
            f"{stats.penalties}-{stats.penalty_yards}",
        )
        for (_, right), value in zip(_TEAM_COLUMNS, values):
            draw_right_aligned(canvas, right, y, value, _WHITE, "4x6")


def _player_rows(canvas: Canvas, context: RenderContext, game: TeamGame, *lines: PlayerGameLine | None) -> None:
    """Up to two players' lines, one a row: the team's code (gray), the name (white), then the stats (teal), a
    size smaller on the name's baseline, scrolling when they overflow while the name holds still."""
    code_x, code_drop = _PLAYER_CODE
    for line, y in zip(lines, (_PLAYER_Y.away, _PLAYER_Y.home)):
        if line is None:
            continue
        canvas.text(code_x, y + code_drop, _team(game, line.side).abbreviation, _SECONDARY, font="4x6")
        draw_name_with_stats(
            canvas,
            line.name,
            player_stats(line),
            x=_NAME_X,
            y=y,
            right=128,
            name_color=_WHITE,
            stats_color=STATS_TEAL,
            now=context.now,
            marquee=context.marquee,
        )


def passer_stats(line: PlayerGameLine) -> str:
    """A passer's line: completions over attempts, yards, touchdowns, his interceptions from the first, then his rating
    once he has thrown enough to have one: ``18/27 241 YDS 2 TD 1 INT 104.1 RTG``, or ``22/31 268 YDS 1 TD 108.0 RTG``
    before he has been picked off."""
    parts = [
        f"{line.completions}/{line.attempts}",
        _stat(line.passing_yards, "YDS"),
        _stat(line.passing_touchdowns, "TD"),
        *_counted(line.interceptions_thrown, "INT"),
    ]
    rating = line.passer_rating
    if rating is not None:
        parts.append(_stat(f"{rating:.1f}", "RTG"))
    return " ".join(parts)


def player_stats(line: PlayerGameLine) -> str:
    """A player's line, leading with what he mostly did: passing, then carries or catches (whichever he has more of),
    returns, touchdowns with the ball, then the defense's tackles, sacks, interceptions and recoveries, and fumbles.
    Only what he has done shows."""
    groups: list[str] = []
    if line.attempts:
        groups.append(passer_stats(line))
    handled = [
        (line.carries, f"{_stat(line.carries, 'CAR')} {_stat(line.rushing_yards, 'YDS')}"),
        (line.receptions, f"{_stat(line.receptions, 'REC')} {_stat(line.receiving_yards, 'YDS')}"),
    ]
    groups += [words for count, words in sorted(handled, key=lambda each: -each[0]) if count]
    if line.returns:
        groups.append(f"{_stat(line.returns, 'RET')} {_stat(line.return_yards, 'YDS')}")
    counts = (
        (line.touchdowns, "TD"),
        (line.tackles, "TKL"),
        (line.sacks, "SCK"),
        (line.interceptions, "INT"),
        (line.recoveries, "FR"),
        (line.fumbles, "FUM"),
    )
    groups += [_stat(f"{count:g}", label) for count, label in counts if count]
    return " ".join(groups)


# --- a caption's players -----------------------------------------------------------------------------------


def matchup_up(context: RenderContext, play: PlaySummary) -> bool:
    """Whether ``play``'s players are up rather than its words: its second 6 s, and every other 6 s after, counted
    from when the caption went up by the lane clock (by the render clock without one)."""
    if play.matchup is None:
        return False
    clock = context.marquee.clock
    up = clock.up_for() - clock.went_up(play) if clock is not None else context.now.timestamp()
    return int(up // MATCHUP_HALF_SECONDS) % 2 == 1


def draw_matchup(canvas: Canvas, context: RenderContext, game: TeamGame, matchup: PlayMatchup) -> None:
    """A play's two players in the strip, the offense's first: each the team's code, green for the side that won the
    play and red for the side that lost it, then the name and the stats that tell his part."""
    for entry, y in zip(matchup.lines, _MATCHUP_Y):
        code = _team(game, entry.line.side).abbreviation
        canvas.text(3, y + 1, code, _GREEN if entry.won else _RED, font="4x6")
        _matchup_row(canvas, context, y, entry)


def _matchup_row(canvas: Canvas, context: RenderContext, y: int, entry: MatchupLine) -> None:
    """The name (white) then the stats (teal) from `_NAME_X`, held still; a name too long for the row scrolls in the
    room left before the stats. The last glyph's blank column may run off the board."""
    font, line = _MATCHUP_FONT, entry.line
    stats = role_stats(entry)
    space = text_width(" ", font)
    if text_width(f"{line.name} {stats}", font) - 1 <= 128 - _NAME_X:
        canvas.text(_NAME_X, y, line.name, _WHITE, font=font)
        canvas.text(_NAME_X + text_width(line.name, font) + space, y, stats, STATS_TEAL, font=font)
        return
    room = 128 - _NAME_X - text_width(stats, font) - space
    marquee = context.marquee
    lane = TextLane(x=_NAME_X, y=y, width=room, font=font, style=marquee.style)
    draw_text_lane(canvas, lane, line.name, _WHITE, now=context.now, clock=marquee.clock)
    canvas.text(_NAME_X + room + space, y, stats, STATS_TEAL, font=font)


def role_stats(entry: MatchupLine) -> str:
    """The stats that tell a player's part in a play, its telling stat first: ``2 INT 14/22`` for a passer picked
    off, ``2 TD 241 YDS`` for one who threw a touchdown, ``1 TD 88 YDS`` for its receiver, ``1 INT 4 TKL`` for an
    interceptor, ``3 SKD`` for a passer sacked (``3 SKD 1 FUM`` once he has fumbled), ``1.5 SCK 4 TKL`` for a
    sacker, ``1 FUM 54 YDS`` for a fumbler, ``1 FR 6 TKL`` for the recoverer. A count of tackles shows only once
    there's one, and a passer's interceptions from his first."""
    line, role = entry.line, entry.role
    passing = f"{line.completions}/{line.attempts}"
    tackles = f" {_stat(line.tackles, 'TKL')}" if line.tackles else ""
    if role is PlayRole.PASSER:
        if entry.won:
            return f"{_stat(line.passing_touchdowns, 'TD')} {_stat(line.passing_yards, 'YDS')}"
        return " ".join([*_counted(line.interceptions_thrown, "INT"), passing])
    if role is PlayRole.RECEIVER:
        return f"{_stat(line.touchdowns, 'TD')} {_stat(line.receiving_yards, 'YDS')}"
    if role is PlayRole.INTERCEPTOR:
        return _stat(line.interceptions, "INT") + tackles
    if role is PlayRole.SACKED:  # what the sack did to him, not how his passing has gone
        return " ".join([_stat(line.times_sacked, "SKD"), *_counted(line.fumbles, "FUM")])
    if role is PlayRole.SACKER:
        return _stat(f"{line.sacks:g}", "SCK") + tackles
    if role is PlayRole.FUMBLER:
        lead = passing if line.attempts else _stat(line.all_purpose_yards, "YDS")
        return f"{_stat(line.fumbles, 'FUM')} {lead}"
    return _stat(line.recoveries, "FR") + tackles


def _team(game: TeamGame, side: HomeAway) -> Team:
    return game.away if side is HomeAway.AWAY else game.home
