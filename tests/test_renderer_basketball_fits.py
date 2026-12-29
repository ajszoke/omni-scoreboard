"""The team lanes against the scores: every lane element at its widest never touches a score's ink.

Each check draws a live card's away row the way the board does, with the widest NBA code, a five-character record
ending in the widest digit, seven timeouts left, and its fouls boxed for the bonus (a single digit with the ×, and
from nine), against a score whose ink starts as far left as a score can (a two-digit score with the leading digit
that reaches furthest left, or a 1xx), in both of the lanes' phases. An element on the score's rows must leave a
blank column before its ink; one under the score must sit wholly below it. The blank columns are the design's.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from omni.cards.basketball import BasketballGameCardPayload, CaptionPanel
from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway, PanelProfile
from omni.domain.baseball import WinLossRecord
from omni.domain.basketball import BasketballPhase, BySide
from omni.domain.basketball import CallChange, PlayerCallChange
from omni.events.basketball import (
    BasketballCaption,
    CallReversed,
    CaptionLines,
    ChallengeWon,
    FieldGoalMade,
    FoulOut,
    FreeThrow,
    FreeThrows,
    PersonalFoul,
    ShotValue,
    TechnicalFoul,
    TimeoutTaken,
    Turnover,
)
from omni.panels.geometry import geometry_for
from omni.providers.nba_teams import NBA_TEAMS
from omni.renderers.canvas import DrawOp, RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.font import rasterize
from omni.renderers.live_basketball import _DIM_GOLD as DIM_GOLD
from omni.renderers.live_basketball import _GOLD as GOLD
from omni.renderers.live_basketball import _RED as RED
from omni.renderers.live_basketball import LiveBasketballRenderer
from omni.renderers.text import text_width
from omni.renderers.text_lane import LaneClock, Marquee
from tests.basketball_fixtures import T, game_card, live, player, side

QUAD, STACK, SINGLE = PanelProfile.QUAD_128X64, PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32
A, H = HomeAway.AWAY, HomeAway.HOME
_ROW_HEIGHT = {QUAD: 20, STACK: 20, SINGLE: 16}
_MODULE_LEFT = {QUAD: 84, STACK: 64, SINGLE: 44}  # where the clock and the period begin, right of the scores
_LANE_X = {QUAD: 23, STACK: 24, SINGLE: 5}
_DIGITS = "0123456789"


@dataclass(frozen=True)
class _Ink:
    """The board columns and rows an element's ink (or box) covers, inclusive."""

    left: int
    right: int
    top: int
    bottom: int

    def clear_of(self, score: _Ink) -> int | None:
        """Blank columns between this and the score, or None when it sits wholly above or below the score's ink."""
        if self.bottom < score.top or self.top > score.bottom:
            return None
        return score.left - self.right - 1


def _glyph_ink(font: str, text: str) -> _Ink:
    lit = [(x, y) for y, row in enumerate(rasterize(font, text)) for x, on in enumerate(row) if on]
    return _Ink(min(x for x, _ in lit), max(x for x, _ in lit), min(y for _, y in lit), max(y for _, y in lit))


def _text_ink(op: DrawOp) -> _Ink:
    ink = _glyph_ink(op.font, op.text)
    return _Ink(op.x + ink.left, op.x + ink.right, op.y + ink.top, op.y + ink.bottom)


def _widest(font: str) -> tuple[str, str]:
    """The NBA code whose ink reaches furthest right, and the digit that does."""
    code = max(NBA_TEAMS, key=lambda code: _glyph_ink(font, code).right)
    digit = max(_DIGITS, key=lambda digit: _glyph_ink(font, digit).right)
    return code, digit


def _leading(font: str) -> str:
    """The leading digit whose ink starts furthest left."""
    return min("123456789", key=lambda digit: _glyph_ink(font, digit).left)


def _draw(profile: PanelProfile, three: bool, up: float, fouls: int = 7) -> list[DrawOp]:
    """The away row of a live card at its widest: ``up`` seconds into the turn. The home side's bonus flag is on, so
    the away side's fouls are boxed."""
    code, digit = _widest("6x10")  # the faces agree: ATL and 0 are the widest in every face used here
    score = (100 if three else 40) + int(digit)  # the score's leftmost ink is worked out from its face, below
    record = WinLossRecord(wins=40 + int(digit), losses=40 + int(digit))  # five characters, ending in the digit
    payload: BasketballGameCardPayload = live(
        side(score, 7, True, (score,)),
        side(12, 7, True, (12,)),
        1,
        3000,
        home_win=None,
        records=(record, None),
        fouls=(fouls, 0),
    )
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    lanes = LaneClock()
    lanes.frame("card", MonotonicTime(0.0)).commit()
    context = RenderContext(profile=profile, now=T, marquee=Marquee(clock=lanes.frame("card", MonotonicTime(up))))
    LiveBasketballRenderer().render(game_card(payload, away=code), context, canvas)
    return [op for op in canvas.ops if op.y < _ROW_HEIGHT[profile] and op.x < _MODULE_LEFT[profile]]


def _line_ink(ops: list[DrawOp]) -> _Ink:
    """The ink of a line drawn as runs in more than one face."""
    inks = [_text_ink(op) for op in ops]
    return _Ink(
        min(i.left for i in inks), max(i.right for i in inks), min(i.top for i in inks), max(i.bottom for i in inks)
    )


def _runs_ending(ops: list[DrawOp], last: str) -> list[DrawOp]:
    """The runs of the line whose last run is ``last``: it, and each drawn just before it edge to edge."""
    end = next(i for i, op in enumerate(ops) if op.op == "text" and op.text == last)
    line = [ops[end]]
    for op in reversed(ops[:end]):
        if op.op != "text" or op.x + text_width(op.text, op.font) != line[0].x:
            break
        line.insert(0, op)
    return line


def _lane(profile: PanelProfile, three: bool, fouls: int = 7) -> tuple[dict[str, _Ink], _Ink]:
    """Each team-lane element's ink in the away row, by name, and the score's at its leftmost."""
    names = _draw(profile, three, up=1.0)
    counts = _draw(profile, three, up=4.0, fouls=fouls)
    score_op = next(op for op in names if op.op == "text" and op.text.isdigit())
    font = score_op.font
    lead = "1" if three else _leading(font)
    full = _glyph_ink(font, _DIGITS)
    score = _Ink(
        score_op.x + _glyph_ink(font, lead).left,
        score_op.x + _glyph_ink(font, score_op.text).right,
        score_op.y + full.top,
        score_op.y + full.bottom,
    )
    code, record = [op for op in names if op.op == "text" and not op.text.isdigit()]
    box = next(op for op in counts if op.op == "fill_rect" and op.color == RED and op.x == _LANE_X[profile])
    elements = {
        "code": _text_ink(code),
        "record": _text_ink(record),
        "timeouts": _line_ink(_runs_ending(counts, "TOL")),
        "fouls": _Ink(box.x, box.x + box.w - 1, box.y, box.y + box.h - 1),
    }
    return elements, score


# Blank columns before the score's ink for each element on the score's rows; None for one wholly below it. The fouls
# are boxed, at a single digit with the × (7) and from nine (10, drawn as nine is).
_CLEAR: dict[tuple[PanelProfile, bool, int], dict[str, int | None]] = {
    (QUAD, False, 7): {"code": 24, "record": 17, "timeouts": 13, "fouls": 11},
    (QUAD, False, 10): {"code": 24, "record": 17, "timeouts": 13, "fouls": 10},
    (QUAD, True, 7): {"code": 15, "record": 8, "timeouts": 4, "fouls": 2},
    # The boxed 9+FLS's 5x5 plus is a column wider than the ×'s ink: one blank column before a 1xx score, where
    # 7×FLS keeps two.
    (QUAD, True, 10): {"code": 15, "record": 8, "timeouts": 4, "fouls": 1},
    (STACK, False, 7): {"code": 7, "record": None, "timeouts": 5, "fouls": None},
    (STACK, False, 10): {"code": 7, "record": None, "timeouts": 5, "fouls": None},
    (STACK, True, 7): {"code": 3, "record": None, "timeouts": 2, "fouls": None},
    (STACK, True, 10): {"code": 3, "record": None, "timeouts": 2, "fouls": None},
    (SINGLE, False, 7): {"code": 8, "record": None, "timeouts": 6, "fouls": None},
    (SINGLE, False, 10): {"code": 8, "record": None, "timeouts": 6, "fouls": None},
    (SINGLE, True, 7): {"code": 5, "record": None, "timeouts": 4, "fouls": None},
    (SINGLE, True, 10): {"code": 5, "record": None, "timeouts": 4, "fouls": None},
}
_CASES = [
    pytest.param(profile, three, fouls, id=f"{profile.to_json_value()}-{'1xx' if three else 'two-digit'}-{fouls}-fouls")
    for profile in sorted(LiveBasketballRenderer.supported_profiles)
    for three in (False, True)
    for fouls in (7, 10)
]


@pytest.mark.parametrize("profile, three, fouls", _CASES)
def test_no_lane_element_touches_the_score(profile: PanelProfile, three: bool, fouls: int) -> None:
    elements, score = _lane(profile, three, fouls)
    for name, ink in elements.items():
        clear = ink.clear_of(score)
        assert clear is None or clear >= 1, f"{name} touches the score"
        if clear is None:
            assert ink.top > score.bottom, f"{name} runs over the score"
    assert {name: ink.clear_of(score) for name, ink in elements.items()} == _CLEAR[(profile, three, fouls)]


def test_the_quads_counts_are_6x10_at_any_score_their_times_sign_a_size_down_and_their_plus_the_boards_own() -> None:
    for three in (False, True):
        counts = [op for op in _draw(QUAD, three, up=4.0) if op.op == "text" and not op.text.isdigit()]
        assert {op.text: op.font for op in counts if op.font != "9x18B"} == {"FLS": "6x10", "TOL": "6x10", "×": "5x7"}
        ten = _draw(QUAD, three, up=4.0, fouls=10)
        assert not [op for op in ten if op.op == "text" and op.text == "+"]
        assert len([op for op in ten if op.op == "set_pixel"]) == 9  # an even cross, five by five


def test_the_boxed_fouls_sit_a_blank_row_under_the_stacks_score_and_against_the_singles_from_nine() -> None:
    stack, stack_score = _lane(STACK, three=True, fouls=10)
    assert stack["fouls"].top - stack_score.bottom - 1 == 1
    single, single_score = _lane(SINGLE, three=True, fouls=10)
    # COMPROMISE: a boxed count from nine under a 1xx score runs under its first column with no blank row between.
    assert single["fouls"].top - single_score.bottom - 1 == 0 and single["fouls"].right >= single_score.left
    four, _ = _lane(SINGLE, three=True, fouls=4)
    assert four["fouls"].right < single_score.left  # a single digit clears it


def test_the_quads_code_is_6x10_over_a_5x7_record_at_any_score() -> None:
    for three in (False, True):
        names = _draw(QUAD, three, up=1.0)
        assert [op.font for op in names if op.op == "text" and not op.text.isdigit()] == ["6x10", "5x7"]


@pytest.mark.parametrize("score", [(68, 58), (118, 104)], ids=["two-digit", "1xx"])
@pytest.mark.parametrize(
    "phase", [BasketballPhase.LIVE, BasketballPhase.END_OF_PERIOD, BasketballPhase.FINAL], ids=lambda p: p.value
)
def test_the_quads_records_are_5x7_on_both_rows_live_at_a_periods_end_and_at_a_final(
    phase: BasketballPhase, score: tuple[int, int]
) -> None:
    """Five-character records ending in the widest digit: each row's record is 5x7 on its row at any score, the final's
    loser dimmed."""
    _, digit = _widest("5x7")
    widest = 40 + int(digit)
    records = (WinLossRecord(wins=41, losses=widest), WinLossRecord(wins=widest, losses=widest))
    clock = 2520 if phase is BasketballPhase.LIVE else None
    away, home = score
    payload = live(
        side(away, 2, False, (away,)),
        side(home, 1, False, (home,)),
        4,
        clock,
        home_win=None,
        records=records,
        phase=phase,
    )
    canvas = RecordingCanvas(*geometry_for(QUAD).size)
    lanes = LaneClock()
    lanes.frame("card", MonotonicTime(0.0)).commit()
    context = RenderContext(profile=QUAD, now=T, marquee=Marquee(clock=lanes.frame("card", MonotonicTime(1.0))))
    LiveBasketballRenderer().render(game_card(payload), context, canvas)
    home_gold = DIM_GOLD if phase is BasketballPhase.FINAL else GOLD  # the home side loses the final
    for top, record, color in zip((0, _ROW_HEIGHT[QUAD]), records, (GOLD, home_gold)):
        drawn = next(op for op in canvas.ops if op.op == "text" and op.text == str(record))
        assert (drawn.font, drawn.y, drawn.color) == ("5x7", top + 11, color)


def test_the_stacks_record_passes_under_a_1xx_score_two_columns_with_two_blank_rows_between() -> None:
    elements, score = _lane(STACK, three=True)
    record = elements["record"]
    assert record.right - score.left + 1 == 2
    assert record.top - score.bottom - 1 == 2


def test_two_blank_rows_part_the_stacks_record_from_a_two_digit_score() -> None:
    elements, score = _lane(STACK, three=False)
    assert elements["record"].top - score.bottom - 1 == 2 and elements["record"].right < score.left


def test_the_widest_code_and_digit() -> None:
    assert _widest("6x10") == _widest("5x7") == _widest("4x6") == ("ATL", "0")


# --- the captions in the bottom panel ----------------------------------------------------------------------------

_PANEL_TOP = {QUAD: 40, STACK: 50}  # the divider's row: the caption's lines sit under it


def _panel_texts(caption: BasketballCaption, profile: PanelProfile, up: float) -> list[str]:
    """The text a live card draws under its divider ``up`` seconds into the turn, with ``caption`` in the panel since
    the turn began."""
    payload = live(
        side(58, 4, False, (26, 25, 7)),
        side(68, 5, True, (26, 33, 9)),
        3,
        3670,
        home_win=None,
        bottom=CaptionPanel(caption=caption),
    )
    width, height = geometry_for(profile).size
    card = game_card(payload, away="ATL")  # the widest code
    lanes = LaneClock()
    first = lanes.frame("card", MonotonicTime(0.0))
    context = RenderContext(profile=profile, now=T, marquee=Marquee(clock=first))
    LiveBasketballRenderer().render(card, context, RecordingCanvas(width, height))
    first.commit()
    canvas = RecordingCanvas(width, height)
    context = RenderContext(profile=profile, now=T, marquee=Marquee(clock=lanes.frame("card", MonotonicTime(up))))
    LiveBasketballRenderer().render(card, context, canvas)
    return [op.text for op in canvas.texts() if op.y > _PANEL_TOP[profile]]


# The widest each new caption reads with an eight-character name (the common short form) and two-digit game lines.
_EDWARDS = "A.George"
_WIDEST = (
    FreeThrow(side=H, shooter=_EDWARDS, place=3, made=False, game_made=18, game_attempted=19),
    TechnicalFoul(side=A, shooter=_EDWARDS, made=False, game_made=8, game_attempted=9),
    FoulOut(side=A, player=_EDWARDS),
)


@pytest.mark.parametrize("caption", _WIDEST, ids=lambda caption: type(caption).__name__)
def test_the_quads_free_throw_technical_and_foul_out_lines_fit_whole(caption: BasketballCaption) -> None:
    words = caption.words(BySide("ATL", "MIN"))
    texts = _panel_texts(caption, QUAD, 1.0)
    assert texts == [words.headline, words.detail]  # drawn whole: a line that overflowed would be clipped
    assert text_width(words.headline, "6x10") <= 128  # the headline's lane, the board's whole width


@pytest.mark.parametrize("caption", _WIDEST, ids=lambda caption: type(caption).__name__)
def test_the_stacks_narrow_words_fit_its_16_character_lanes_whole_at_both_halves(caption: BasketballCaption) -> None:
    words = caption.words(BySide("ATL", "MIN"))
    assert words.narrow is not None
    for up, lines in ((1.0, words.narrow[0]), (7.0, words.narrow[1])):
        assert _panel_texts(caption, STACK, up) == [lines.headline, lines.detail]
        assert all(text_width(line, "4x6") <= 64 for line in (lines.headline, lines.detail))


# The widest each caption's headline reads: the widest code, the longest words and two-digit counts.
_HEADLINES = (
    FieldGoalMade(side=A, shooter=_EDWARDS, value=ShotValue.THREE, assister="J.Holiday"),
    FieldGoalMade(side=A, shooter=_EDWARDS, value=ShotValue.THREE, assister="J.Holiday", fouler="D.Avdija"),
    FreeThrows(side=A, shooter=_EDWARDS, made=2, attempted=2, game_made=18, game_attempted=19),
    FreeThrows(side=A, shooter=_EDWARDS, made=1, attempted=1, game_made=18, game_attempted=19),
    FreeThrows(side=A, shooter=_EDWARDS, made=2, attempted=3, game_made=18, game_attempted=19),
    FreeThrows(side=A, shooter=_EDWARDS, made=0, attempted=2, game_made=17, game_attempted=19),
    FreeThrows(side=A, shooter=_EDWARDS, made=0, attempted=1, game_made=17, game_attempted=19),
    FreeThrow(side=A, shooter=_EDWARDS, place=3, made=False, game_made=18, game_attempted=19),
    PersonalFoul(side=A, player=_EDWARDS, count=5),
    FoulOut(side=A, player=_EDWARDS),
    Turnover(side=A, player=_EDWARDS, stealer="J.Holiday"),
    Turnover(side=A, player=_EDWARDS),
    TechnicalFoul(side=A, shooter=_EDWARDS, made=False, game_made=8, game_attempted=9),
    TimeoutTaken(side=A, left=6),
    ChallengeWon(side=A, change=PlayerCallChange(change=CallChange.FOUL_TO_BLOCK, player=_EDWARDS)),
    CallReversed(change=PlayerCallChange(change=CallChange.OFFENSIVE_FOUL_OFF, player=_EDWARDS)),
)


@pytest.mark.parametrize("caption", _HEADLINES, ids=lambda caption: repr(caption.words(BySide("ATL", "MIN")).headline))
def test_every_headline_fits_the_quads_lane_and_the_stacks_whole_at_both_halves(caption: BasketballCaption) -> None:
    words = caption.words(BySide("ATL", "MIN"))
    assert text_width(words.headline, "6x10") <= 128
    assert _panel_texts(caption, QUAD, 1.0)[0] == words.headline  # drawn whole: one that overflowed would be clipped
    full = CaptionLines(words.headline, words.detail)
    halves = words.narrow if words.narrow is not None else (full, full)
    for up, lines in zip((1.0, 7.0), halves):
        assert text_width(lines.headline, "4x6") <= 64
        assert _panel_texts(caption, STACK, up)[0] == lines.headline


# --- a play's second half ------------------------------------------------------------------------------------------

# Each part's stats at their widest (two-digit counts), beside an eight-letter name.
_P = player  # name, +/-, FGM, FGA, 3PM, 3PA, FTM, FTA, OREB, DREB, AST, STL, BLK, TOV, PF
_SCORER = _P("A.George", 9, 14, 25, 0, 0, 9, 10, 0, 1, 0, 0, 0, 0, 0)  # 37 PTS 14/25
_ASSISTER = _P("D.Avdija", 9, 12, 20, 0, 0, 9, 10, 0, 1, 15, 0, 0, 0, 0)  # 33 PTS 15 AST
_SHOOTER = _P("A.George", 9, 9, 20, 0, 0, 15, 18, 0, 1, 0, 0, 0, 0, 0)  # 33 PTS 15/18 FT
_FOULER = _P("A.George", 9, 12, 20, 0, 0, 9, 10, 0, 1, 0, 0, 0, 0, 5)  # 5 PF 33 PTS
_FOULED_OUT = _P("A.George", -19, 12, 20, 0, 0, 9, 10, 0, 1, 0, 0, 0, 0, 6)  # 6 PF 33 PTS, a two-digit minus
_STEALER = _P("D.Avdija", 9, 12, 20, 0, 0, 9, 10, 0, 1, 0, 9, 0, 0, 0)  # 9 STL 33 PTS
_LOSER = _P("A.George", 9, 12, 20, 0, 0, 9, 10, 0, 1, 0, 0, 0, 9, 0)  # 9 TO 33 PTS
_DEFENDER = _P("J.Holiday", 9, 12, 20, 0, 0, 9, 10, 0, 1, 0, 0, 0, 0, 6)  # 6 PF 33 PTS
_SECOND_HALVES = (
    CaptionPanel(
        caption=FieldGoalMade(side=A, shooter=_SCORER.name, value=ShotValue.TWO, assister=_ASSISTER.name),
        players=(_SCORER, _ASSISTER),
    ),
    CaptionPanel(caption=Turnover(side=H, player=_LOSER.name, stealer=_STEALER.name), players=(_STEALER, _LOSER)),
    CaptionPanel(
        caption=FieldGoalMade(
            side=A, shooter=_SCORER.name, value=ShotValue.TWO, assister=_ASSISTER.name, fouler=_DEFENDER.name
        ),
        players=(_SCORER, _DEFENDER),
    ),
    CaptionPanel(caption=FieldGoalMade(side=A, shooter=_SCORER.name, value=ShotValue.TWO), players=(_SCORER,)),
    CaptionPanel(
        caption=FreeThrows(side=A, shooter=_SHOOTER.name, made=2, attempted=2, game_made=15, game_attempted=18),
        players=(_SHOOTER,),
    ),
    CaptionPanel(caption=PersonalFoul(side=A, player=_FOULER.name, count=5), players=(_FOULER,)),
    CaptionPanel(caption=FoulOut(side=A, player=_FOULED_OUT.name), players=(_FOULED_OUT,)),
    CaptionPanel(caption=Turnover(side=A, player=_LOSER.name), players=(_LOSER,)),
)


def _second_half(panel: CaptionPanel, profile: PanelProfile) -> list[DrawOp]:
    """What a live card draws under its divider in the second half of ``panel``, up since the turn began."""
    payload = live(
        side(58, 4, False, (26, 25, 7)), side(68, 5, True, (26, 33, 9)), 3, 3670, home_win=None, bottom=panel
    )
    width, height = geometry_for(profile).size
    card = game_card(payload, away="ATL")
    lanes = LaneClock()
    first = lanes.frame("card", MonotonicTime(0.0))
    LiveBasketballRenderer().render(
        card, RenderContext(profile=profile, now=T, marquee=Marquee(clock=first)), RecordingCanvas(width, height)
    )
    first.commit()
    canvas = RecordingCanvas(width, height)
    context = RenderContext(profile=profile, now=T, marquee=Marquee(clock=lanes.frame("card", MonotonicTime(7.0))))
    LiveBasketballRenderer().render(card, context, canvas)
    return [op for op in canvas.texts() if op.y > _PANEL_TOP[profile]]


@pytest.mark.parametrize(
    "panel", _SECOND_HALVES, ids=lambda panel: f"{type(panel.caption).__name__}-{len(panel.players)}"
)
@pytest.mark.parametrize("profile", [QUAD, STACK], ids=lambda profile: profile.to_json_value())
def test_a_plays_second_half_rows_fit_whole_at_their_widest_beside_an_eight_letter_name(
    panel: CaptionPanel, profile: PanelProfile
) -> None:
    ops = _second_half(panel, profile)
    width = geometry_for(profile).width
    # Drawn whole on the board: the last glyph's blank column may run off its edge.
    assert all(op.x >= 0 and op.x + text_width(op.text, op.font) - 1 <= width for op in ops)
    texts = " ".join(op.text for op in ops)
    named = [line.name for line in panel.players] if profile is QUAD or len(panel.players) == 2 else []
    assert all(name in texts for name in named)  # drawn whole: a name that scrolled would be clipped
