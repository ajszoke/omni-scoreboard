"""The NBA cards: a golden per card per profile, both halves where a live turn splits, from the locked design.

Each frame is drawn the way a board draws it: through a lane clock that a card's earlier frames went up on, so the
turn's half, the lanes' phase and every scrolling line read how long the card (and each line) has been up.
"""

from __future__ import annotations

import dataclasses
import functools
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Sequence
from typing import Any

import pytest
from PIL import Image

from omni.cards.base import CardKind, ScoreboardCard
from omni.cards.basketball import (
    BasketballGameCardPayload,
    BestPlayers,
    BlankPanel,
    CaptionPanel,
    LineScorePanel,
    PlayerLinesPanel,
    TeamBoxPanel,
)
from omni.cards.basketball import BoxLine
from omni.core.clock import MonotonicTime
from omni.core.colors import RGBColor
from omni.core.enum import GameStatus, HomeAway, League, PanelProfile
from omni.core.ids import LeagueScopedId, SourceRef
from omni.domain.baseball import WinLossRecord
from omni.domain.basketball import (
    BasketballPhase,
    BasketballSide,
    BySide,
    CallChange,
    GameClock,
    PlayerCallChange,
    PlayerLine,
    ScoringRun,
)
from omni.domain.contest import GolfTournament
from omni.domain.football import PlayTone
from omni.events.basketball import (
    BasketballCaption,
    CallReversed,
    ChallengeWon,
    FieldGoalMade,
    FreeThrow,
    PersonalFoul,
    PlayerRole,
    ShotValue,
    TechnicalFoul,
    TimeoutTaken,
    Turnover,
)
from omni.panels.geometry import geometry_for
from omni.renderers.basketball_pregame import BasketballPregameRenderer
from omni.renderers.canvas import Canvas, DrawOp, RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.font import rasterize
from omni.renderers.image import LogoStore
from omni.renderers import live_basketball
from omni.renderers.live_basketball import _BLACK as BLACK
from omni.renderers.live_basketball import _DIM_GOLD as DIM_GOLD
from omni.renderers.live_basketball import _GOLD as GOLD
from omni.renderers.live_basketball import _GREEN as GREEN
from omni.renderers.live_basketball import _RED as RED
from omni.renderers.live_basketball import _SECONDARY as SECONDARY
from omni.renderers.live_basketball import _WHITE as WHITE
from omni.renderers.live_basketball import _panel_stats, _role_stats
from omni.renderers.live_basketball import _STATS_TEAL as TEAL
from omni.renderers.live_basketball import _TONE_COLOR as TONE
from omni.renderers.live_basketball import (
    LanePhase,
    LiveBasketballRenderer,
    TurnHalf,
    caption_half,
    lane_phase,
    turn_half,
)
from omni.renderers.period_style import PeriodStyle
from omni.renderers.pillow_canvas import PillowCanvas
from omni.renderers.text import text_width
from omni.renderers.text_lane import LaneClock, LaneFrame, Marquee
from tests.basketball_fixtures import (
    MIN_OT,
    MIN_Q3,
    POR_OT,
    POR_Q3,
    SPECIMENS,
    T,
    ZONE,
    Specimen,
    game_card,
    live,
    player,
    side,
)

GOLDEN_DIR = Path(__file__).parent / "golden"
LOGOS = LogoStore()
_START = MonotonicTime(5000.0)  # an arbitrary monotonic moment for the card's first frame
_PRESENTATION = "card"
QUAD, STACK, SINGLE = PanelProfile.QUAD_128X64, PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32
PROFILES = sorted(LiveBasketballRenderer.supported_profiles)


def _render(card: ScoreboardCard[Any], context: RenderContext, canvas: Canvas) -> None:
    if card.kind is CardKind.PREGAME:
        BasketballPregameRenderer().render(card, context, canvas)
    else:
        LiveBasketballRenderer().render(card, context, canvas)


def _context(spec: Specimen, profile: PanelProfile, lanes: LaneFrame) -> RenderContext:
    marquee = Marquee(clock=lanes)
    return RenderContext(
        profile=profile, now=spec.now, logos=LOGOS, timezone=ZONE, marquee=marquee, period_style=spec.period_style
    )


def _ticks(spec: Specimen, moment: float) -> list[float]:
    """The seconds a board draws a specimen's card at, every tick, after it went up and before ``moment``; none for a
    specimen without a tick."""
    if spec.tick is None:
        return []
    count = math.ceil((moment - spec.up_at) / spec.tick) - 1
    return [spec.up_at + i * spec.tick for i in range(1, count + 1)]


def draw_frames(spec: Specimen, profile: PanelProfile) -> list[tuple[str, Image.Image]]:
    """Each of a specimen's frames on ``profile``, named as its golden is, 1 LED = 1 px.

    For each moment, a fresh lane clock takes the turn's earlier cards and this one as they went up, and the card
    every tick on the way for a specimen that names one, then the frame is drawn at the moment.
    """
    width, height = geometry_for(profile).size
    frames = []
    for name, moment in spec.frames():
        clock = LaneClock()
        on_the_way = [(spec.card, at) for at in _ticks(spec, moment)]
        for card, at in (*spec.earlier, (spec.card, spec.up_at), *on_the_way):
            lanes = clock.frame(_PRESENTATION, _START + timedelta(seconds=at))
            _render(card, _context(spec, profile, lanes), RecordingCanvas(width, height))
            lanes.commit()
        canvas = PillowCanvas(width, height)
        drawn = clock.frame(_PRESENTATION, _START + timedelta(seconds=moment))
        _render(spec.card, _context(spec, profile, drawn), canvas)
        frames.append((name, canvas.image()))
    return frames


def golden_name(frame: str, profile: PanelProfile) -> str:
    return f"nba_{frame.replace('-', '_')}_{profile.to_json_value()}.png"


def _assert_matches_golden(image: Image.Image, name: str) -> None:
    path = GOLDEN_DIR / name
    if os.environ.get("OMNI_REGEN_GOLDEN"):
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path)
        return
    assert path.exists(), f"missing golden {name}; regenerate with OMNI_REGEN_GOLDEN=1"
    expected = Image.open(path).convert("RGB")
    assert image.convert("RGB").tobytes() == expected.tobytes(), f"render differs from golden {name}"


_CASES = [
    pytest.param(spec, profile, id=f"{spec.key}-{profile.to_json_value()}")
    for spec in SPECIMENS
    for profile in PROFILES
    if profile in spec.profiles
]


@pytest.mark.parametrize("spec, profile", _CASES)
def test_golden_per_card_and_profile(spec: Specimen, profile: PanelProfile) -> None:
    for name, image in draw_frames(spec, profile):
        _assert_matches_golden(image, golden_name(name, profile))


# --- behavior ------------------------------------------------------------------------------------------------


def _lanes(up: float) -> LaneFrame:
    """A frame of a card that has been up ``up`` seconds."""
    clock = LaneClock()
    clock.frame(_PRESENTATION, _START).commit()
    return clock.frame(_PRESENTATION, _START + timedelta(seconds=up))


def _ops(
    payload: BasketballGameCardPayload,
    profile: PanelProfile,
    *,
    up: float = 1.0,
    style: PeriodStyle = PeriodStyle.ORDINAL,
) -> RecordingCanvas:
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    marquee = Marquee(clock=_lanes(up))
    context = RenderContext(profile=profile, now=T, timezone=ZONE, marquee=marquee, period_style=style)
    LiveBasketballRenderer().render(game_card(payload), context, canvas)
    return canvas


def _texts(
    payload: BasketballGameCardPayload,
    profile: PanelProfile,
    *,
    up: float = 1.0,
    style: PeriodStyle = PeriodStyle.ORDINAL,
) -> list[str]:
    """Each piece of text drawn, a line set in more than one face (``4×FLS``, ``3rd``) joined into one."""
    return [text for text, _ in _joined(_ops(payload, profile, up=up, style=style).texts())]


def _joined(ops: list[DrawOp]) -> list[tuple[str, DrawOp]]:
    """Text ops, each run drawn edge to edge after the last in its color joined to it, with the line's first op; a
    run a column further on (the stack's fouls after their count) joined with a space."""
    lines: list[tuple[str, DrawOp, int]] = []  # the text so far, its first op, and where the next run would start
    for op in ops:
        joins = lines and lines[-1][1].color == op.color and abs(lines[-1][1].y - op.y) <= 2
        if joins and op.x - lines[-1][2] in (0, 1):
            text, first, end = lines[-1]
            lines[-1] = (text + " " * (op.x - end) + op.text, first, op.x + text_width(op.text, op.font))
        else:
            lines.append((op.text, op, op.x + text_width(op.text, op.font)))
    return [(text, first) for text, first, _ in lines]


_SIGNS = ("+", "-", "±")


def _whole(ops: Sequence[DrawOp]) -> list[DrawOp]:
    """Text ops with each plus-minus whole: its sign and its number, drawn apart so the number sits by the sign's ink
    (`test_a_plus_minus_s_number_sits_one_blank_column_past_its_sign_wherever_it_shows`), joined as one op at the
    sign's place, its ``w`` the columns from there to the number's end."""
    whole: list[DrawOp] = []
    for op in ops:
        sign = whole[-1] if whole else None
        if sign is not None and sign.text in _SIGNS and op.text.isdigit() and (sign.y, sign.color) == (op.y, op.color):
            end = op.x + text_width(op.text, op.font)
            whole[-1] = dataclasses.replace(sign, text=sign.text + op.text, w=end - sign.x)
        else:
            whole.append(op)
    return whole


_RECORDS = (WinLossRecord(wins=6, losses=8), WinLossRecord(wins=9, losses=5))


def _thin(text: str) -> str:
    """A stat line as the board sets it, each ``·`` the thin space between a number and its label."""
    return text.replace("·", "\N{THIN SPACE}")


_Q3 = (side(58, 4, False, (26, 25, 7)), side(68, 5, True, (26, 33, 9)))
_HALF = (side(51, 5, False, (26, 25)), side(59, 4, True, (26, 33)))
_FINAL = (side(98, 2, True, (26, 25, 22, 25)), side(106, 1, True, (26, 33, 28, 19)))


def _live(
    *, clock: int | None = 3670, fouls: BySide[int | None] | None = None, **changes: Any
) -> BasketballGameCardPayload:
    payload = live(*_Q3, 3, clock, **{"home_win": 84.0, "records": _RECORDS, **changes})
    return dataclasses.replace(payload, fouls=fouls) if fouls is not None else payload


def _halftime(**changes: Any) -> BasketballGameCardPayload:
    return live(
        *_HALF, 2, None, **{"home_win": 74.0, "records": _RECORDS, "phase": BasketballPhase.HALFTIME, **changes}
    )


def _final(**changes: Any) -> BasketballGameCardPayload:
    return live(*_FINAL, 4, None, **{"home_win": None, "records": _RECORDS, "phase": BasketballPhase.FINAL, **changes})


_COUNTS = {
    QUAD: {"2×FLS", "3×FLS", "4×TOL", "5×TOL"},
    STACK: {"2 FLS", "3 FLS", "4TOL", "5TOL"},  # the fouls a column further from their label, as the 5x7 TOL is
    SINGLE: {"2FLS", "3FLS", "4TOL", "5TOL"},
}


@pytest.mark.parametrize("profile", PROFILES)
def test_the_lanes_name_the_teams_for_3_s_then_show_their_counts_for_3_s_twice_a_turn(profile: PanelProfile) -> None:
    payload = _live(fouls=BySide(2, 3))
    for up in (0.0, 2.9, 6.0, 8.9, 12.0, 14.5):
        texts = set(_texts(payload, profile, up=up))
        assert {"POR", "MIN", "6-8", "9-5"} <= texts and not _COUNTS[profile] & texts
    for up in (3.0, 5.9, 9.0, 11.9, 15.0):
        texts = set(_texts(payload, profile, up=up))
        assert {"6-8", "9-5"}.isdisjoint(texts) and _COUNTS[profile] <= texts


def test_without_a_lane_clock_the_halves_and_the_phases_run_off_the_render_clock() -> None:
    turn = datetime(2026, 11, 17, 2, 39, 36, tzinfo=timezone.utc)
    assert turn.timestamp() % 12 == 0  # a turn's start, as the render clock counts them

    def at(seconds: float) -> RenderContext:
        return RenderContext(profile=QUAD, now=turn + timedelta(seconds=seconds))

    assert turn_half(at(5.9)) is TurnHalf.FIRST and turn_half(at(6)) is TurnHalf.SECOND
    assert [lane_phase(at(seconds)) for seconds in (2.9, 3, 5.9, 6)] == [
        LanePhase.NAMES,
        LanePhase.COUNTS,
        LanePhase.COUNTS,
        LanePhase.NAMES,
    ]


def _ended(away: BasketballSide, home: BasketballSide, period: int) -> BasketballGameCardPayload:
    """The end of ``period``, each team with fouls to count and the home side in the bonus."""
    phase = BasketballPhase.END_OF_PERIOD
    return live(away, home, period, None, home_win=50.0, records=_RECORDS, phase=phase, fouls=(5, 3))


_BREAKS = {
    "end-of-q1": _ended(side(26, 6, False, (26,)), side(24, 6, True, (24,)), 1),
    "halftime": _halftime(fouls=(5, 3)),
    "end-of-q3": _ended(*_Q3, 3),
    "end-of-regulation": _ended(side(98, 2, False, (26, 25, 22, 25)), side(98, 1, True, (26, 33, 28, 11)), 4),
    "overtime-break": _ended(side(105, 2, False, (26, 25, 22, 25, 7)), side(105, 1, True, (26, 33, 28, 11, 7)), 5),
}
_A_TURN = (0.0, 1.5, 3.0, 4.5, 5.9, 6.0, 7.5, 9.0, 10.5, 11.9)  # both halves, each through both of the lanes' phases


def _lanes_drawn(payload: BasketballGameCardPayload, profile: PanelProfile, up: float) -> tuple[set[str], bool]:
    """The words drawn, and whether a bonus box is: a red box at the lanes."""
    canvas = _ops(payload, profile, up=up)
    boxed = any(op.color == RED and op.x == _LANE_X[profile] for op in canvas.rects())
    return {text for text, _ in _joined(canvas.texts())}, boxed


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("payload", [*_BREAKS.values(), _final()], ids=[*_BREAKS, "final"])
def test_a_break_or_a_final_names_the_teams_all_turn_with_no_counts(
    profile: PanelProfile, payload: BasketballGameCardPayload
) -> None:
    for up in _A_TURN:
        texts, boxed = _lanes_drawn(payload, profile, up)
        assert {"POR", "MIN", "6-8", "9-5"} <= texts, up
        assert not any(text.endswith(("FLS", "TOL")) for text in texts) and not boxed, up


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("payload", _BREAKS.values(), ids=list(_BREAKS))
def test_once_play_resumes_the_lanes_turn_to_their_counts_again(
    profile: PanelProfile, payload: BasketballGameCardPayload
) -> None:
    state = dataclasses.replace(payload.state, phase=BasketballPhase.LIVE, clock=GameClock(600))
    resumed = dataclasses.replace(payload, state=state)
    texts, boxed = _lanes_drawn(resumed, profile, 4.0)
    assert {text for text in texts if text.endswith(("FLS", "TOL"))} and boxed
    assert {"POR", "MIN", "6-8", "9-5"} <= _lanes_drawn(resumed, profile, 7.0)[0]


_TIMEOUTS_LINE = {QUAD: "{}×TOL", STACK: "{}TOL", SINGLE: "{}TOL"}


@pytest.mark.parametrize("profile", PROFILES)
def test_a_team_with_no_timeouts_left_has_them_faded_to_the_final_losers_dim_gold_and_any_other_count_gold(
    profile: PanelProfile,
) -> None:
    for left in range(8):
        for which in HomeAway:
            counts = (left, 7 - left) if which is HomeAway.AWAY else (7 - left, left)
            payload = live(
                side(58, counts[0], False, (26, 25, 7)), side(68, counts[1], False, (26, 33, 9)), 3, 3670, home_win=None
            )
            drawn = dict(_joined(_ops(payload, profile, up=4.0).texts()))
            line = drawn[_TIMEOUTS_LINE[profile].format(left)]  # drawn whole in one color: count, sign and label
            assert line.color == (DIM_GOLD if left == 0 else GOLD), (left, which)
    unknown = live(side(58, None, False, (26, 25, 7)), _Q3[1], 3, 3670, home_win=None)
    assert dict(_joined(_ops(unknown, profile, up=4.0).texts()))[_TIMEOUTS_LINE[profile].format("-")].color == GOLD


_DASHES = {QUAD: ("-×TOL", "-×FLS"), STACK: ("-TOL", "- FLS"), SINGLE: ("-TOL", "-FLS")}


@pytest.mark.parametrize("profile", PROFILES)
def test_a_count_not_known_reads_a_dash(profile: PanelProfile) -> None:
    unknown = live(side(58, None, False, (26, 25, 7)), _Q3[1], 3, 3670, home_win=None, fouls=(None, 3))
    texts = _texts(unknown, profile, up=4.0)
    assert all(text in texts for text in _DASHES[profile])  # the away side's timeouts and fouls alike


# The eight's line (the highest plain count), its face, where the label starts after a 9, and the plus's rows under
# the 9's top: a row on the stack.
# The eight's line (the highest plain count), its face, where the label starts after a 9, the plus's rows under the
# 9's top (a row on the stack), and the plus's arm: a 5x5 cross on the quad, a 3x3 one on the stack and the single.
_EIGHTS = {
    QUAD: ("8×FLS", "6x10", 12, 0, 2),
    STACK: ("8 FLS", "4x6", 9, 1, 1),
    SINGLE: ("8FLS", "4x6", 8, 0, 1),
}


@pytest.mark.parametrize("profile", PROFILES)
def test_a_count_of_nine_or_more_reads_9_plus_the_plus_an_even_cross_raised_to_the_9s_top(
    profile: PanelProfile,
) -> None:
    eight, font, label_at, lower, arm = _EIGHTS[profile]
    plain = _texts(_live(fouls=BySide(8, 3)), profile, up=4.0)
    assert eight in plain  # eight, as any count under nine, reads plain
    drawn = {fouls: _ops(_live(fouls=BySide(fouls, 8)), profile, up=4.0) for fouls in (9, 10, 14)}
    assert drawn[9].ops == drawn[10].ops == drawn[14].ops  # from nine, every count reads alike: 8, then 9+
    for fouls, canvas in drawn.items():
        texts = _joined(canvas.texts())
        lines = [text for text, _ in texts]
        assert eight in lines and not {"9×FLS", "9 FLS", "9FLS", f"{fouls}×FLS", f"{fouls} FLS", f"{fouls}FLS"} & set(
            lines
        )
        count = next(op for text, op in texts if text == "9")  # the away side's nine or more
        label = next(op for text, op in texts if text == "FLS" and op.y == count.y)
        assert label.x - count.x == label_at  # the 9, the plus, and the fouls' own gap on the stack
        plus = {(op.x - count.x, op.y - count.y) for op in canvas.ops if op.op == "set_pixel" and op.y < _ROW[profile]}
        top = _ink_top(font, "9") + lower
        width = text_width("9", font)
        side = range(2 * arm + 1)
        assert plus == {(width + arm, top + i) for i in side} | {(width + i, top + arm) for i in side}
    if profile is QUAD:  # 5 wide and 5 tall, its top on the 9's; a blank column from the 9's ink and from the F's
        assert {x for x, _ in plus} == set(range(width, width + 5)) and min(y for _, y in plus) == _ink_top(font, "9")
        assert width - 1 - _ink_columns(font, "9")[1] == 1 and label_at - (width + 5) == 1
        assert _ink_columns(font, "F")[0] == 0


_LANE_X = {QUAD: 23, STACK: 24, SINGLE: 5}
_ROW = {QUAD: 20, STACK: 20, SINGLE: 16}


def _fouls_drawn(payload: BasketballGameCardPayload, profile: PanelProfile) -> dict[HomeAway, tuple[RGBColor, bool]]:
    """Each side's fouls as drawn in the counts phase: the color of its words, and whether a red box is behind them."""
    canvas = _ops(payload, profile, up=4.0)
    boxes = [op for op in canvas.rects() if op.color == RED and op.x == _LANE_X[profile]]
    drawn = {}
    for text, first in _joined(canvas.texts()):
        if text.endswith("FLS"):
            which = HomeAway.AWAY if first.y < _ROW[profile] else HomeAway.HOME
            boxed = any(box.y <= first.y + 3 <= box.y + box.h for box in boxes)
            assert first.color is not None
            drawn[which] = (first.color, boxed)
    return drawn


@pytest.mark.parametrize("profile", PROFILES)
def test_a_teams_fouls_are_boxed_while_they_have_the_other_side_in_the_bonus(profile: PanelProfile) -> None:
    home_in_bonus = _live(fouls=BySide(5, 3))  # the home side's bonus flag is on: the away side's fouls put it there
    assert _fouls_drawn(home_in_bonus, profile) == {HomeAway.AWAY: (BLACK, True), HomeAway.HOME: (WHITE, False)}
    neither = live(side(58, 4, False, (26, 25, 7)), side(68, 5, False, (26, 33, 9)), 3, 3670, home_win=None)
    assert _fouls_drawn(neither, profile) == {HomeAway.AWAY: (WHITE, False), HomeAway.HOME: (WHITE, False)}


@pytest.mark.parametrize("profile", PROFILES)
def test_with_no_records_the_lane_names_the_team_alone(profile: PanelProfile) -> None:
    named = set(_texts(_live(), profile)) - set(_texts(_live(records=(None, None)), profile))
    assert named == {"6-8", "9-5"}


@pytest.mark.parametrize("profile", PROFILES)
def test_a_clock_the_feed_hasnt_given_reads_dashes(profile: PanelProfile) -> None:
    assert "--:--" in _texts(live(*_Q3, 3, None, home_win=None), profile)


@pytest.mark.parametrize("profile", PROFILES)
def test_no_market_reading_draws_no_meter_until_a_final_settles_it(profile: PanelProfile) -> None:
    assert len(_ops(_live(), profile).rects()) > len(_ops(_live(home_win=None), profile).rects())
    settled = _ops(_final(), profile).rects()
    assert settled == _ops(_final(home_win=37.0), profile).rects()  # a final's meter reads the result, not a market


_DIVIDER_ROW = {QUAD: 40, STACK: 50}  # where the divider was: the single has no panel under its team rows


@pytest.mark.parametrize("profile", PROFILES)
def test_no_divider_parts_the_team_rows_from_the_panel_its_row_left_blank(
    profile: PanelProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _DIVIDER_ROW.get(profile)
    cards = (_live(), _live(bottom=_FOUL), _halftime(), _final())
    for payload in cards:
        assert not [op for op in _ops(payload, profile).ops if op.op != "text" and op.y == row]
    monkeypatch.setattr(live_basketball, "_DIVIDER", WHITE)  # the one switch that draws it again
    width = geometry_for(profile).width
    drawn = [(op.x, op.w, op.h) for op in _ops(_live(), profile).rects() if op.color == WHITE and op.y == row]
    assert drawn == ([(0, width, 1)] if row is not None else [])


@pytest.mark.parametrize("profile", PROFILES)
def test_a_final_dims_its_loser(profile: PanelProfile) -> None:
    colors = {op.text: op.color for op in _ops(_final(), profile).texts() if op.text in ("98", "106")}
    assert colors["98"] != colors["106"]


_NO_END_WORDS = {QUAD: ["HALF"], STACK: ["HALFTIME"], SINGLE: ["HALF", "TIME"]}


@pytest.mark.parametrize("profile", PROFILES)
def test_halftime_counts_down_to_its_end_when_its_known(profile: PanelProfile) -> None:
    assert any("12:35" in text for text in _texts(_halftime(break_ends_at=T + timedelta(seconds=754.6)), profile))
    assert any("0:00" in text for text in _texts(_halftime(break_ends_at=T - timedelta(seconds=30)), profile))
    plain = _texts(_halftime(), profile)
    assert all(word in plain for word in _NO_END_WORDS[profile]) and not any(":" in text for text in plain)


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("style", list(PeriodStyle))
def test_the_end_of_an_overtime_names_it(profile: PanelProfile, style: PeriodStyle) -> None:
    tied = (side(105, 2, False, (26, 25, 22, 25, 7)), side(105, 1, True, (26, 33, 28, 11, 7)))
    payload = live(*tied, 5, None, home_win=50.0, phase=BasketballPhase.END_OF_PERIOD)
    assert "OT" in " ".join(_texts(payload, profile, style=style))


def _in_period(period: int) -> BasketballGameCardPayload:
    """A live card in ``period``, with every earlier period scored."""
    periods = (20,) * period
    return live(side(20 * period, 3, False, periods), side(20 * period, 3, False, periods), period, 3000, home_win=None)


_WORDS = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 5: "OT", 6: "2OT", 7: "3OT"}


@pytest.mark.parametrize("profile", PROFILES)
def test_the_period_reads_in_words_by_default_its_suffix_raised_to_the_numbers_top(profile: PanelProfile) -> None:
    for period, words in _WORDS.items():
        assert words in _texts(_in_period(period), profile)
    ops = _ops(_in_period(3), profile).texts()
    number, suffix = next((a, b) for a, b in zip(ops, ops[1:]) if (a.text, b.text) == ("3", "rd"))
    assert suffix.x == number.x + text_width("3", number.font)  # right beside it
    assert number.y + _ink_top(number.font, "3") == suffix.y + _ink_top(suffix.font, "rd")  # the tops level
    assert _ink_bottom(suffix.font, "rd") + suffix.y < _ink_bottom(number.font, "3") + number.y  # so it's raised
    assert number.color == suffix.color == GOLD


def _ink_rows(font: str, text: str) -> list[int]:
    return [i for i, row in enumerate(rasterize(font, text)) if any(row)]


def _ink_top(font: str, text: str) -> int:
    return _ink_rows(font, text)[0]


def _ink_bottom(font: str, text: str) -> int:
    return _ink_rows(font, text)[-1]


@pytest.mark.parametrize("profile", PROFILES)
def test_with_the_pips_chosen_a_quarter_is_a_pip_and_an_overtime_its_label(profile: PanelProfile) -> None:
    for period in range(1, 5):
        canvas = _ops(_in_period(period), profile, style=PeriodStyle.PIPS)
        assert not set(_WORDS.values()) & set(_texts(_in_period(period), profile, style=PeriodStyle.PIPS))
        filled = {op.color for op in canvas.ops if op.op == "set_pixel"}
        assert GOLD in filled  # a begun quarter's pip
    for period in (5, 6):
        texts = _texts(_in_period(period), profile, style=PeriodStyle.PIPS)
        assert _WORDS[period] in texts and not any(
            op.op == "set_pixel" for op in _ops(_in_period(period), profile, style=PeriodStyle.PIPS).ops
        )


_END_WORDS = {
    (QUAD, PeriodStyle.ORDINAL): ["END", "3rd"],
    (QUAD, PeriodStyle.PIPS): ["END", "Q3"],
    (STACK, PeriodStyle.ORDINAL): ["END 3rd"],
    (STACK, PeriodStyle.PIPS): ["END Q3"],
    (SINGLE, PeriodStyle.ORDINAL): ["END", "3rd"],
    (SINGLE, PeriodStyle.PIPS): ["END", "Q3"],
}


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("style", list(PeriodStyle))
def test_the_end_of_a_quarter_names_it_in_the_boards_style(profile: PanelProfile, style: PeriodStyle) -> None:
    ended = _live(phase=BasketballPhase.END_OF_PERIOD, clock=None)
    texts = _texts(ended, profile, style=style)
    words = _END_WORDS[(profile, style)]
    assert texts[texts.index(words[0]) : texts.index(words[0]) + len(words)] == words


def test_the_quads_line_score_lights_the_period_under_way_or_just_ended_but_none_at_a_final() -> None:
    def headers(payload: BasketballGameCardPayload) -> dict[str, RGBColor | None]:
        return {op.text: op.color for op in _ops(payload, QUAD).texts() if op.y == 42}

    assert headers(_live())["Q3"] == GOLD
    assert headers(_live(phase=BasketballPhase.END_OF_PERIOD, clock=None))["Q3"] == GOLD
    assert set(headers(_final()).values()) == {SECONDARY}


def test_the_quads_box_score_labels_the_turnovers_to() -> None:
    texts = _texts(_live(bottom=TeamBoxPanel.of(POR_Q3, MIN_Q3)), QUAD)
    assert "TO" in texts and "TOV" not in texts


def _box_table(lines: tuple[Sequence[PlayerLine], Sequence[PlayerLine]], line: BoxLine) -> dict[int, list[DrawOp]]:
    """The quad's box score on ``line``, each row's text ops by their row, left to right."""
    ops = _ops(_live(bottom=TeamBoxPanel.of(*lines, line)), QUAD).texts()
    return {y: sorted((op for op in ops if op.y == y), key=lambda op: op.x) for y in (42, 49, 56)}


def _right(op: DrawOp) -> int:
    return op.x + text_width(op.text, op.font)


def test_the_quads_second_box_line_keeps_the_first_s_shape_a_count_then_a_made_att_pair_to_the_same_edges() -> None:
    first, second = (_box_table((POR_Q3, MIN_Q3), line) for line in BoxLine)
    assert [op.text for op in second[42]] == ["PF", "FT", "OREB", "STL", "BLK"]
    assert [op.text for op in second[49]] == ["POR", "12", "6-9", "6", "5", "3"]  # each team's game total of fouls
    assert [op.text for op in second[56]] == ["MIN", "10", "6-9", "6", "4", "4"]
    for row in (42, 49, 56):
        edges = [_right(op) for op in second[row] if op.text not in ("POR", "MIN")]
        assert edges == [44, 72, 92, 109, 126]
        assert edges[:2] == [_right(op) for op in first[row] if op.text not in ("POR", "MIN")][:2]
    for table in (first, second):  # alike in their colors: gray labels over white codes and numbers
        assert {op.color for op in table[42]} == {SECONDARY}
        assert {op.color for op in table[49] + table[56]} == {WHITE}


def test_the_quads_second_box_line_at_its_widest_leaves_a_blank_column_between_every_two_columns() -> None:
    table = _box_table((POR_OT, MIN_OT), BoxLine.SECOND)
    assert [op.text for op in table[49]] == ["POR", "25", "35-44", "10", "7", "5"]
    assert [op.text for op in table[56]] == ["MIN", "35", "30-39", "13", "10", "4"]
    for ops in table.values():
        for before, after in zip(ops, ops[1:]):
            assert after.x >= _right(before) + 1  # the text's own trailing blank column, and one more
        assert _right(ops[-1]) <= 128


@pytest.mark.parametrize(
    "lines, drawn",
    [
        ((POR_Q3, MIN_Q3), ["PF", "12-10", "FT", "6/9 6/9"]),
        ((POR_OT, MIN_OT), ["PF", "25-35", "FT", "35/44 30/39"]),  # the widest the free throws read
    ],
    ids=["q3", "widest"],
)
def test_the_stacks_second_box_line_keeps_the_fouls_over_the_free_throws_centered(
    lines: tuple[Sequence[PlayerLine], Sequence[PlayerLine]], drawn: list[str]
) -> None:
    ops = [op for op in _ops(_live(bottom=TeamBoxPanel.of(*lines, BoxLine.SECOND)), STACK).texts() if op.y > 50]
    assert [op.text for op in ops] == drawn and [op.y for op in ops] == [52, 52, 58, 58]
    assert [op.color for op in ops] == [SECONDARY, WHITE, SECONDARY, WHITE]
    for label, values in (ops[:2], ops[2:]):
        assert (64 - _right(values)) - label.x in (0, 1)  # centered, as the line's text runs


def test_past_three_overtimes_the_quads_line_score_gives_up_its_earliest_periods() -> None:
    periods = ((26, 25, 22, 25, 7, 6, 5, 9), (26, 33, 28, 11, 7, 6, 5, 4))
    payload = live(side(125, 1, False, periods[0]), side(120, 0, True, periods[1]), 8, 400, home_win=80.0)
    texts = _texts(payload, QUAD)
    assert "Q1" not in texts and {"Q2", "OT1", "OT4"} <= set(texts)


# Level, with 8 PTS on 4/5 (61), 2 REB (6) and a foul (-4): ranked alike as ±0 (by size) and as a plus.
_EVEN = player("J.Doe", 0, 4, 5, 0, 0, 0, 0, 0, 2, 0, 0, 0, 0, 1)


@pytest.mark.parametrize(
    "profile, stats",
    [(QUAD, "8·PTS 4/5 2·REB 1·PF"), (STACK, "8·PTS 2·REB 1·PF")],
    ids=lambda each: each.to_json_value() if isinstance(each, PanelProfile) else "",
)
def test_a_player_line_reads_an_even_plus_minus_in_gray_then_its_stats_its_minutes_left_out_when_not_known(
    profile: PanelProfile, stats: str
) -> None:
    panel = PlayerLinesPanel(rank=0, players=BySide(_EVEN, None))
    texts = _whole(_ops(_live(bottom=panel), profile).texts())
    assert any(op.text == "±0" and op.color == SECONDARY for op in texts)
    (drawn,) = [op.text for op in texts if op.color == TEAL]  # minutes not known show nothing: no dash, never 0
    assert _thin(stats).startswith(drawn) and drawn.startswith(_thin("8·PTS"))  # the quad's scrolls in a lane
    assert profile is STACK or _panel_stats(_EVEN) == _thin(stats)


_GRANT = player("J.Grant", 8, 4, 10, 1, 4, 0, 0, 0, 3, 2, 4, 0, 1, 2, minutes=31)  # 4 STL, 9 PTS on 4/10
_RANDLE = player("J.Randle", -7, 6, 11, 1, 3, 3, 4, 1, 4, 4, 0, 0, 5, 3, minutes=29)  # 5 TO, 3 PF, 16 PTS


def test_the_player_panels_lead_with_the_minutes_then_the_stats_most_impactful_to_the_plus_minus() -> None:
    panel = PlayerLinesPanel(rank=2, players=BySide(_GRANT, _RANDLE))
    # Grant's rebounds (0.9) helped his plus but are worth less than a point, so they come after his turnover (-1).
    lines = (_thin("31·MIN 4·STL 9·PTS 4/10 2·AST 1·TO 3·REB 2·PF"), _thin("29·MIN 5·TO 3·PF 16·PTS 6/11 4·AST 5·REB"))
    assert (_panel_stats(_GRANT), _panel_stats(_RANDLE)) == lines  # each whole in its lane, which scrolls it
    drawn = [op.text for op in _ops(_live(bottom=panel), QUAD).texts() if op.color == TEAL]
    assert [text[: len(head)] for text, head in zip(lines, drawn)] == drawn
    # The stack holds its line still: as many as fit, the points without their shooting.
    assert _bottom(_live(bottom=panel))[-1] == _thin("31·MIN 4·STL")  # 9 PTS would take it to 66 columns
    assert _bottom(_live(bottom=panel), up=7.0)[-1] == _thin("29·MIN 5·TO 3·PF")
    quiet = player("J.Doe", 2, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, minutes=3)  # a basket, and nothing else
    assert _bottom(_live(bottom=PlayerLinesPanel(rank=0, players=BySide(quiet, None))))[-1] == _thin("3·MIN 2·PTS")
    free_throws = dataclasses.replace(_RANDLE, fg_made=0, fg_attempted=0, threes_made=0, threes_attempted=0, points=3)
    assert _panel_stats(free_throws).endswith(_thin(" 4·AST 3·PTS 5·REB"))  # no field goal tried: no shooting


@pytest.mark.parametrize(
    "made, tried, threes",
    [(2, 3, " 2/3·3PT"), (1, 5, " 1/5·3PT"), (0, 6, " 0/6·3PT"), (1, 4, ""), (0, 0, "")],
)
def test_a_players_threes_join_his_points_on_the_quads_panel_once_he_has_made_two_or_tried_five(
    made: int, tried: int, threes: str
) -> None:
    shooter = player("J.Doe", 5, 4, 9, made, tried, 0, 0, 0, 2, 1, 0, 0, 0, 0, minutes=20)
    points = f"{shooter.points}·PTS 4/9{threes}"
    assert _panel_stats(shooter).startswith(_thin(f"20·MIN {points}"))  # beside the points, in the line's type
    stack = _bottom(_live(bottom=PlayerLinesPanel(rank=0, players=BySide(shooter, None))))[-1]
    assert "3PT" not in stack  # the stack's line keeps the points without their shooting
    caption = _role_stats(shooter, PlayerRole.SCORER)[0]
    assert caption == _thin(f"{shooter.points}·PTS 4/9")  # a caption's scorer, his points and field goals alone


@pytest.mark.parametrize("made, tried", [(made, tried) for tried in range(8) for made in range(min(tried, 4) + 1)])
def test_a_players_threes_read_as_makes_over_tries_never_a_bare_count(made: int, tried: int) -> None:
    shooter = player("J.Doe", 5, 4, 9, made, tried, 0, 0, 0, 2, 1, 0, 0, 0, 0, minutes=20)
    shown = made >= 2 or tried >= 5
    assert (_thin(f" {made}/{tried}·3PT") in _panel_stats(shooter)) is shown
    assert _panel_stats(shooter).count("3PT") == shown  # and in no other form


_FRESH = player("J.Doe", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, minutes=4)  # checked in, nothing recorded yet


@pytest.mark.parametrize("plus_minus", [5, -3, 0])
@pytest.mark.parametrize("minutes, stats", [(4, "4·MIN 0/0·FG"), (None, "0/0·FG")])
def test_a_player_yet_to_record_a_stat_reads_0_for_0_from_the_field_after_his_minutes_whatever_his_plus_minus(
    plus_minus: int, minutes: int | None, stats: str
) -> None:
    fresh = dataclasses.replace(_FRESH, plus_minus=plus_minus, minutes=minutes)
    panel = PlayerLinesPanel(rank=0, players=BySide(fresh, None))
    assert _panel_stats(fresh) == _thin(stats)
    assert [op.text for op in _ops(_live(bottom=panel), QUAD).texts() if op.color == TEAL] == [_thin(stats)]
    assert _bottom(_live(bottom=panel))[-1] == _thin(stats)


@pytest.mark.parametrize(
    "recorded",
    [{"fta": 2}, {"dreb": 1}, {"ast": 1}, {"stl": 1}, {"blk": 1}, {"tov": 1}, {"pf": 1}, {"fga": 1}],
    ids=lambda each: next(iter(each)),
)
def test_a_player_reads_his_stats_once_he_records_any(recorded: dict[str, int]) -> None:
    counts = dict(fgm=0, fga=0, tpm=0, tpa=0, ftm=0, fta=0, oreb=0, dreb=0, ast=0, stl=0, blk=0, tov=0, pf=0)
    line = player("J.Doe", 0, **(counts | recorded), minutes=4)
    assert "0/0" not in _panel_stats(line) and _thin("0·PTS") in _panel_stats(line)


_LONG = player("N.Alexander-Walker", 12, 6, 11, 2, 5, 2, 2, 0, 3, 4, 1, 0, 1, 2)  # 18 letters, a two-digit +/-


def test_a_name_too_long_for_the_quads_player_row_scrolls_and_leaves_the_stats_their_room() -> None:
    panel = PlayerLinesPanel(rank=0, players=BySide(_LONG, _EVEN))
    ops = _whole(_ops(_live(bottom=panel), QUAD).texts())  # drew: a name this long used to leave the stats no width
    plus_minus = next(op for op in ops if op.text.strip() == "+12")
    stats = next(op for op in ops if "PTS" in op.text and op.y == plus_minus.y)
    assert stats.x <= 128 - 30  # the stats keep their least
    assert plus_minus.x < stats.x
    even = next(op for op in ops if op.text == "J.Doe")  # a short name holds still, as before
    assert even.x == 18


@pytest.mark.parametrize("profile", PROFILES)
def test_a_non_team_contest_is_refused(profile: PanelProfile) -> None:
    golf = GolfTournament(
        id=LeagueScopedId(League.PGA, SourceRef("x"), "t"),
        league=League.PGA,
        status=GameStatus.LIVE,
        scheduled_start=T,
        tournament_name="Open",
    )
    card = dataclasses.replace(game_card(_live()), contest=golf)
    with pytest.raises(TypeError):
        LiveBasketballRenderer().render(card, RenderContext(profile=profile, now=T), RecordingCanvas(128, 64))


def _module(payload: BasketballGameCardPayload, style: PeriodStyle = PeriodStyle.ORDINAL) -> dict[str, DrawOp]:
    """The quad's state column above the divider: each line drawn, by its text, with its first op."""
    return {text: op for text, op in _joined(_ops(payload, QUAD, style=style).texts()) if op.x >= 84 and op.y < 40}


def test_a_run_on_the_quad_raises_the_clock_and_the_period_over_its_score_and_how_long_it_has_run() -> None:
    run = ScoringRun(team=HomeAway.HOME, scored=7, allowed=0, span_seconds=88)
    drawn = {text: (op.y, op.color) for text, op in _module(_live(run=run)).items()}
    assert drawn == {"6:07": (4, GOLD), "3rd": (16, GOLD), "MIN 7-0": (26, WHITE), "LAST 1:28": (33, SECONDARY)}
    assert {text: op.y for text, op in _module(_live()).items()} == {"6:07": 8, "3rd": 22}
    pips = {text: op.y for text, op in _module(_live(run=run), PeriodStyle.PIPS).items()}
    assert pips == {"6:07": 1, "MIN 7-0": 26, "LAST 1:28": 33}


def _clock_and_period(payload: BasketballGameCardPayload) -> tuple[tuple[int, int], tuple[int, int], DrawOp, DrawOp]:
    """The quad's clock and period, above the divider: the rows of each one's ink, and their first ops."""
    column = [op for op in _ops(payload, QUAD).texts() if op.x >= 84 and op.y < 40]
    clock, number = column[0], column[1]
    clock_ink = (clock.y + _ink_top(clock.font, clock.text), clock.y + _ink_bottom(clock.font, clock.text))
    number_ink = (number.y + _ink_top(number.font, number.text), number.y + _ink_bottom(number.font, number.text))
    return clock_ink, number_ink, clock, number


def test_the_quads_period_is_a_size_down_four_blank_rows_under_the_clock_with_its_suffix_as_it_was() -> None:
    clock_ink, number_ink, clock, number = _clock_and_period(_live())
    suffix = next(op for op in _ops(_live(), QUAD).texts() if op.text == "rd")
    assert (clock.font, number.font, suffix.font) == ("8x13B", "6x10", "5x7")
    assert clock_ink == (9, 18) and number_ink == (23, 29)  # four blank rows between them
    assert suffix.y + _ink_top(suffix.font, "rd") == number_ink[0]  # the suffix's top on the number's
    for period, label in ((5, "OT"), (6, "2OT")):
        overtime = live(*_Q3, period, 1360, home_win=None)
        clock_ink, number_ink, _, number = _clock_and_period(overtime)
        assert (number.text, number.font, clock_ink, number_ink) == (label, "6x10", (9, 18), (23, 29))
    run = ScoringRun(team=HomeAway.HOME, scored=7, allowed=0, span_seconds=88)
    clock_ink, number_ink, _, _ = _clock_and_period(_live(run=run))
    assert number_ink[0] - clock_ink[1] - 1 == 2  # over a run, the clock and the period keep together


def test_at_the_half_no_period_is_lit_in_any_line_score() -> None:
    quad = _ops(_halftime(), QUAD).texts()
    assert [(op.text, op.color) for op in quad if op.y == 42] == [
        ("Q1", SECONDARY),
        ("Q2", SECONDARY),
        ("Q3", SECONDARY),
        ("Q4", SECONDARY),
    ]
    live_q2 = _ops(live(*_HALF, 2, 1200, home_win=None), QUAD).texts()
    assert ("Q2", GOLD) in [(op.text, op.color) for op in live_q2 if op.y == 42]  # lit while the period is under way
    stack = _ops(_halftime(), STACK).texts()
    assert [(op.text, op.color) for op in stack if op.y > 50 and op.text.startswith("Q")] == [
        ("Q1", SECONDARY),
        ("Q2", SECONDARY),
    ]


def test_on_the_quad_two_blank_rows_part_a_runs_lines_from_the_period_above_and_the_divider_below() -> None:
    run = ScoringRun(team=HomeAway.HOME, scored=10, allowed=0, span_seconds=599)  # the widest a run reads
    column = _module(_live(run=run))
    number, score, words = column["3rd"], column["MIN 10-0"], column["LAST 9:59"]
    period_bottom = number.y + _ink_bottom(number.font, "3")
    assert score.y + _ink_top(score.font, "MIN 10-0") - period_bottom - 1 == 2
    assert 40 - (words.y + _ink_bottom(words.font, "LAST 9:59")) - 1 == 2
    for text, op in (("MIN 10-0", score), ("LAST 9:59", words)):
        assert op.x >= 84 and op.x + text_width(text, op.font) <= 128  # it fits the column


# --- a caption's own halves -----------------------------------------------------------------------------------

_SCORER = player("A.Edwards", 12, 9, 16, 4, 9, 6, 6, 0, 4, 3, 1, 0, 2, 1)  # 28 PTS 4/9 3PT 9/16 FG
_ASSISTER = player("N.Reid", 5, 4, 8, 0, 0, 1, 2, 1, 3, 3, 0, 1, 1, 1)  # 9 PTS 4/8 FG
_FOULER = player("D.Clingan", -6, 3, 5, 0, 0, 0, 2, 3, 6, 1, 0, 2, 1, 4)  # 6 PTS 3/5 FG
_ASSISTED = CaptionPanel(
    caption=FieldGoalMade(side=HomeAway.HOME, shooter="A.Edwards", value=ShotValue.TWO, assister="N.Reid"),
    players=(_SCORER, _ASSISTER),
)
_FOUL = CaptionPanel(caption=PersonalFoul(side=HomeAway.AWAY, player="D.Clingan", count=4), players=(_FOULER,))


def _turn(
    panels: Sequence[tuple[float, BasketballCaption | CaptionPanel]],
    profile: PanelProfile,
    at: float,
    *,
    whole: bool = True,
) -> list[Any]:
    """A card up from 0 whose bottom panel changes at each given second, drawn at ``at``: what it draws under the
    divider, each plus-minus ``whole`` or as drawn. A frame a second shows each panel up to then."""
    width, height = geometry_for(profile).size
    clock = LaneClock()

    def bottom(second: float) -> CaptionPanel:
        panel = [each for start, each in panels if start <= second][-1]
        return panel if isinstance(panel, CaptionPanel) else CaptionPanel(caption=panel)

    def draw(second: float, canvas: RecordingCanvas) -> None:
        lanes = clock.frame(_PRESENTATION, _START + timedelta(seconds=second))
        context = RenderContext(profile=profile, now=T, timezone=ZONE, marquee=Marquee(clock=lanes))
        LiveBasketballRenderer().render(game_card(_live(bottom=bottom(second))), context, canvas)
        lanes.commit()

    second = 0.0
    while second < at:
        draw(second, RecordingCanvas(width, height))
        second += 1.0
    canvas = RecordingCanvas(width, height)
    draw(at, canvas)
    drawn = [op for op in canvas.texts() if op.y > {QUAD: 40, STACK: 50}[profile]]
    return _whole(drawn) if whole else drawn


def test_a_caption_has_halves_of_its_own_counted_from_the_cards_half_it_went_up_in() -> None:
    panels: list[tuple[float, BasketballCaption | CaptionPanel]] = [
        (0.0, TimeoutTaken(side=HomeAway.AWAY, left=3)),
        (6.0, _FOUL),  # up at the card's second half: its words hold its first 6 s
    ]
    for at, words in ((7.0, True), (11.5, True), (12.0, False), (17.0, False)):
        texts = [op.text for op in _turn(panels, QUAD, at)]
        assert ("D.Clingan (4th foul)" in texts) is words and ("D.Clingan" in texts) is not words
    late = [(0.0, _FOUL)]
    assert "D.Clingan (4th foul)" in [op.text for op in _turn(late, QUAD, 5.0)]
    assert "D.Clingan" in [op.text for op in _turn(late, QUAD, 6.0)]


def test_without_a_lane_clock_a_captions_halves_are_the_cards() -> None:
    turn = datetime(2026, 11, 17, 2, 39, 36, tzinfo=timezone.utc)
    for seconds, half in ((5.9, TurnHalf.FIRST), (6.0, TurnHalf.SECOND)):
        context = RenderContext(profile=QUAD, now=turn + timedelta(seconds=seconds))
        assert caption_half(context, _FOUL) is half


def test_a_ruling_splits_its_words_across_its_own_halves_on_the_stack() -> None:
    challenge = ChallengeWon(side=HomeAway.AWAY, change=PlayerCallChange(change=CallChange.FOUL_OFF, player="T.Camara"))
    panels: list[tuple[float, BasketballCaption | CaptionPanel]] = [(0.0, TimeoutTaken(side=HomeAway.AWAY, left=3))]
    panels.append((6.0, challenge))
    assert [op.text for op in _turn(panels, STACK, 7.0)] == ["POR: CHALLENGE", "CALL REVERSED"]
    assert [op.text for op in _turn(panels, STACK, 13.0)] == ["FOUL OFF", "T.Camara"]


_LOSER = player("D.Clingan", -6, 3, 5, 0, 0, 0, 2, 3, 6, 1, 0, 2, 3, 3)  # 3 TO, 6 PTS
_STEALER = player("N.Reid", 5, 4, 8, 0, 0, 1, 2, 1, 3, 3, 2, 1, 1, 1)  # 2 STL, 9 PTS
_STEAL = CaptionPanel(
    caption=Turnover(side=HomeAway.HOME, player="D.Clingan", stealer="N.Reid"), players=(_STEALER, _LOSER)
)


def _rows(panel: CaptionPanel, profile: PanelProfile) -> list[tuple[str, int, RGBColor | None]]:
    """What a caption's second half draws under the divider: each text, where it starts, and its color."""
    return [(op.text, op.x, op.color) for op in _turn([(0.0, panel)], profile, 7.0)]


def test_on_the_quad_a_plays_second_half_puts_its_players_where_its_words_were_each_with_the_stats_of_its_part() -> (
    None
):
    assert _rows(_FOUL, QUAD) == [
        ("POR: PERSONAL FOUL", 0, TONE[PlayTone.ALERT]),
        ("D.Clingan", 0, WHITE),
        ("-6", 50, RED),  # the plus-minus after the name, in its sign's color
        (_thin("4·PF 1·TO"), 65, TEAL),  # his foul, then his stats by their impact: 9 REB would take 130 columns
    ]
    assert _rows(_ASSISTED, QUAD) == [  # the scorer's line takes the headline's row; both clubs scored: green
        ("MIN", 3, GREEN),
        ("A.Edwards", 18, WHITE),
        (_thin("28·PTS 9/16"), 68, TEAL),  # no room for +12: 122 columns from 18, the row's 110
        ("MIN", 3, GREEN),
        ("N.Reid", 18, WHITE),
        ("+5", 53, GREEN),
        (_thin("3·AST 9·PTS"), 69, TEAL),  # his part's stat first, then the rest by their impact
    ]
    assert _rows(_STEAL, QUAD) == [  # the stealer's club won the ball, green; the club that lost it, red
        ("MIN", 3, GREEN),
        ("N.Reid", 18, WHITE),
        ("+5", 53, GREEN),
        (_thin("2·STL 9·PTS"), 69, TEAL),
        ("POR", 3, RED),
        ("D.Clingan", 18, WHITE),
        ("-6", 68, RED),
        (_thin("3·TO 3·PF"), 83, TEAL),
    ]


@pytest.mark.parametrize(
    "event, line, stats",
    [
        (
            FreeThrow(side=HomeAway.HOME, shooter="A.Edwards", place=1, made=True, game_made=6, game_attempted=6),
            _SCORER,
            "28·PTS 6/6·FT",
        ),
        (FieldGoalMade(side=HomeAway.HOME, shooter="A.Edwards", value=ShotValue.TWO), _SCORER, "28·PTS 9/16"),
        (Turnover(side=HomeAway.AWAY, player="D.Clingan"), _LOSER, "3·TO 3·PF"),
    ],
    ids=["free-throw", "basket", "turnover"],
)
def test_one_players_line_shows_the_stats_of_its_part_on_both_boards(
    event: BasketballCaption, line: PlayerLine, stats: str
) -> None:
    panel = CaptionPanel(caption=event, players=(line,))
    plus_minus = f"{line.plus_minus:+d}"
    assert [text for text, _, _ in _rows(panel, QUAD)][1:] == [line.name, plus_minus, _thin(stats)]
    assert [text for text, _, _ in _rows(panel, STACK)][1:] == [plus_minus, _thin(stats)]  # under the headline


def test_a_players_line_without_room_for_the_plus_minus_goes_without_it() -> None:
    shooter = player("A.Edwards", 15, 8, 15, 4, 9, 16, 17, 0, 4, 3, 1, 0, 2, 1)  # 36 PTS 16/17 FT
    shot = FreeThrow(side=HomeAway.HOME, shooter="A.Edwards", place=1, made=True, game_made=16, game_attempted=17)
    panel = CaptionPanel(caption=shot, players=(shooter,))
    assert [text for text, _, _ in _rows(panel, STACK)][1:] == [_thin("36·PTS 16/17·FT")]  # with +15, 72 columns
    assert [text for text, _, _ in _rows(panel, QUAD)][1:] == ["A.Edwards", _thin("36·PTS 16/17·FT")]  # 139


def test_a_name_too_long_for_its_quad_row_scrolls_in_the_room_left_before_its_stats() -> None:
    long = player("N.Alexander-Walker", 12, 6, 11, 2, 5, 2, 2, 0, 3, 14, 1, 0, 1, 2)  # 16 PTS 14 AST
    basket = FieldGoalMade(side=HomeAway.HOME, shooter="A.Edwards", value=ShotValue.TWO, assister=long.name)
    panel = CaptionPanel(caption=basket, players=(_SCORER, long))
    name, stats = [op for op in _turn([(0.0, panel)], QUAD, 7.0) if op.y == 55 and op.x > 3]
    assert long.name.startswith(name.text) and name.text != long.name and name.x == 18
    assert stats.text == _thin("14·AST 16·PTS") and stats.x + text_width(stats.text, "5x7") == 128  # at its end


def test_on_the_stack_a_plays_second_half_shows_its_player_under_the_headline_or_a_pair_by_name_and_part() -> None:
    assert [(text, color) for text, _, color in _rows(_FOUL, STACK)] == [
        ("POR: FOUL", TONE[PlayTone.ALERT]),
        ("-6", RED),
        (_thin("4·PF 1·TO"), TEAL),
    ]
    # A pair whose lines haven't both room for their clubs' codes: the names take the clubs' colors instead.
    assert [(text, color) for text, _, color in _rows(_ASSISTED, STACK)] == [
        ("A.Edwards", GREEN),  # no room for +12: 78 columns, the line's 64
        (_thin("28·PTS"), TEAL),
        ("N.Reid", GREEN),
        ("+5", GREEN),
        (_thin("3·AST"), TEAL),
    ]
    assert [(text, color) for text, _, color in _rows(_STEAL, STACK)] == [
        ("N.Reid", GREEN),
        ("+5", GREEN),
        (_thin("2·STL"), TEAL),
        ("D.Clingan", RED),  # no room for -6: 66 columns
        (_thin("3·TO"), TEAL),
    ]


def test_on_the_stack_a_pair_with_room_for_both_codes_leads_each_line_with_its_clubs_in_the_plays_colors() -> None:
    short = dataclasses.replace(_LOSER, name="J.Doe")  # 7 letters
    steal = CaptionPanel(
        caption=Turnover(side=HomeAway.HOME, player="J.Doe", stealer="N.Reid"), players=(_STEALER, short)
    )
    assert [(text, x, color) for text, x, color in _rows(steal, STACK)] == [
        ("MIN", 1, GREEN),  # no room for +5 beside the code: 74 columns
        ("N.Reid", 17, WHITE),
        (_thin("2·STL"), 45, TEAL),
        ("POR", 5, RED),  # nor for -6: 66
        ("J.Doe", 21, WHITE),
        (_thin("3·TO"), 45, TEAL),
    ]
    one_long = CaptionPanel(
        caption=Turnover(side=HomeAway.HOME, player="D.Clingan", stealer="N.Reid"), players=(_STEALER, _LOSER)
    )
    assert ("MIN", GREEN) not in [(text, color) for text, _, color in _rows(one_long, STACK)]  # the lines read alike


def test_a_name_too_long_for_the_stacks_line_scrolls_left_of_its_points() -> None:
    long = player("N.Alexander-Walker", 12, 6, 11, 2, 5, 2, 2, 0, 3, 4, 1, 0, 1, 2)
    panel = CaptionPanel(
        caption=FieldGoalMade(side=HomeAway.HOME, shooter=long.name, value=ShotValue.TWO, assister="N.Reid"),
        players=(long, _ASSISTER),
    )
    first, points, *_ = _turn([(0.0, panel)], STACK, 7.0)
    assert first.x == 0 and long.name.startswith(first.text) and first.text != long.name
    assert points.text == _thin("16·PTS") and points.x == 64 - text_width(points.text, "4x6")  # at the right edge


@functools.cache
def _places(line: PlayerLine) -> dict[str, tuple[DrawOp, ...]]:
    """What every place a plus-minus shows draws under the divider for ``line``: a play's one player and its pair
    (the line second) in a caption's second half on the quad and the stack, the player lines, and the stack's best
    player at a final. The single shows no plus-minus: it has no bottom panel."""
    foul = CaptionPanel(caption=PersonalFoul(side=HomeAway.AWAY, player=line.name, count=line.fouls), players=(line,))
    lost = dataclasses.replace(line, turnovers=line.turnovers + 1)
    steal = CaptionPanel(
        caption=Turnover(side=HomeAway.HOME, player=line.name, stealer=_STEALER.name), players=(_STEALER, lost)
    )
    # A stealer too long for the stack's codes, so its pair's lines keep the room for a plus-minus they had.
    long_stealer = dataclasses.replace(_STEALER, name="N.Alexander-Walker")
    stack_steal = CaptionPanel(
        caption=Turnover(side=HomeAway.HOME, player=line.name, stealer=long_stealer.name), players=(long_stealer, lost)
    )
    lines = _live(bottom=PlayerLinesPanel(rank=0, players=BySide(line, None)))
    best = dataclasses.replace(_final(), best=BestPlayers(players=BySide(None, line)))  # the winner's, up first

    def under(payload: BasketballGameCardPayload, profile: PanelProfile) -> tuple[DrawOp, ...]:
        return tuple(op for op in _ops(payload, profile).texts() if op.y > {QUAD: 40, STACK: 50}[profile])

    return {
        "quad-caption": tuple(_turn([(0.0, foul)], QUAD, 7.0, whole=False)),
        "quad-pair": tuple(_turn([(0.0, steal)], QUAD, 7.0, whole=False)),
        "quad-player-lines": under(lines, QUAD),
        "stack-caption": tuple(_turn([(0.0, foul)], STACK, 7.0, whole=False)),
        "stack-pair": tuple(_turn([(0.0, stack_steal)], STACK, 7.0, whole=False)),
        "stack-player-lines": under(lines, STACK),
        "stack-final-best": under(best, STACK),
    }


@pytest.mark.parametrize("place", list(_places(_EVEN)))
def test_an_even_plus_minus_reads_plus_minus_zero_in_gray_in_a_face_that_draws_the_sign(place: str) -> None:
    (sign,) = [op for op in _whole(_places(_EVEN)[place]) if op.text in ("0", "±0")]
    assert (sign.text, sign.color) == ("±0", SECONDARY)
    assert any(any(row) for row in rasterize(sign.font, "±"))  # a face without the glyph would leave a blank


@pytest.mark.parametrize("name", ["J.Doe", "M.Conley", "J.Valanciunas", "D.Finney-Smith"])
def test_an_even_plus_minus_takes_the_room_a_one_digit_minus_does_wherever_it_shows(name: str) -> None:
    """So it fits where ``-2`` fits and nowhere else: dropped from a stack's line too tight for it, a quad row's name
    scrolling for it. (A one-digit plus may take a column more: 5x7's plus fills its cell.)"""
    even, down = (dataclasses.replace(_EVEN, name=name, plus_minus=plus_minus) for plus_minus in (0, -2))
    for place, ops in _places(even).items():
        drawn = [(op.text, op.x, op.y) for op in _whole(ops)]
        assert drawn == [(op.text.replace("-2", "±0"), op.x, op.y) for op in _whole(_places(down)[place])], place


def _ink_columns(font: str, text: str) -> tuple[int, int]:
    grid = rasterize(font, text)
    columns = [x for x in range(len(grid[0])) if any(row[x] for row in grid)]
    return columns[0], columns[-1]


@pytest.mark.parametrize("plus_minus", [5, -6, 1, -1, 12, -12, 0])
def test_a_plus_minus_s_number_sits_one_blank_column_past_its_sign_wherever_it_shows(plus_minus: int) -> None:
    """Whatever blank columns the face's glyphs carry: 5x7's plus fills its cell where its minus leaves one, and its 0
    and 1 sit a column in, so set as plain text ``+5`` touched while ``-6`` had one blank column and ``-1`` two."""
    line = dataclasses.replace(_EVEN, plus_minus=plus_minus)
    for place, ops in _places(line).items():
        signed = [(sign, number) for sign, number in zip(ops, ops[1:]) if sign.text in _SIGNS]  # a pair's, both lines'
        assert (line.plus_minus, place) in [(int(f"{s.text}{n.text}".replace("±", "")), place) for s, n in signed]
        for sign, number in signed:
            assert number.text.isdigit() and (number.font, number.color, number.y) == (sign.font, sign.color, sign.y)
            sign_ink = sign.x + _ink_columns(sign.font, sign.text)[1]
            assert number.x + _ink_columns(number.font, number.text)[0] - sign_ink - 1 == 1, place


def test_a_play_without_its_players_keeps_its_words_all_turn() -> None:
    plain = [(0.0, FieldGoalMade(side=HomeAway.HOME, shooter="A.Edwards", value=ShotValue.TWO))]
    for profile in (QUAD, STACK):
        assert "A.Edwards" in [op.text for op in _turn(plain, profile, 7.0)]


# --- stack ---------------------------------------------------------------------------------------------------


def _bottom(payload: BasketballGameCardPayload, *, up: float = 1.0) -> list[str]:
    """The stack's two lines under the divider."""
    return [op.text for op in _ops(payload, STACK, up=up).texts() if op.y > 50]


def test_a_finals_rotation_draws_its_stat_panels_the_stack_its_best_players_in_the_line_scores_place() -> None:
    best = BestPlayers.of(POR_Q3, MIN_Q3)
    first = dataclasses.replace(_final(), best=best)
    assert _bottom(first)[0] == "A.Edwards "  # the line score's place: the winner's best player first, as before
    box = dataclasses.replace(first, bottom=TeamBoxPanel.of(POR_Q3, MIN_Q3))
    assert _bottom(box)[:2] == ["FG%", "44-54"] and "FG%" in _texts(box, QUAD)  # the box score, on both boards
    second = dataclasses.replace(first, bottom=TeamBoxPanel.of(POR_Q3, MIN_Q3, BoxLine.SECOND))
    assert _bottom(second)[:2] == ["PF", "12-10"] and "OREB" in _texts(second, QUAD)  # its second line, as well
    players = dataclasses.replace(first, bottom=PlayerLinesPanel.ranked(1, POR_Q3, MIN_Q3))
    assert _bottom(players)[0] == "S.Sharpe " and "R.Gobert" in _texts(players, QUAD)  # a rank's players, by name
    single = _texts(players, SINGLE)
    assert single == _texts(first, SINGLE)  # the single has no panel: its final reads alike whatever is up


def test_the_stacks_player_lines_show_one_team_a_half_and_nothing_for_a_team_with_no_one_there() -> None:
    panel = PlayerLinesPanel(rank=0, players=BySide(_EVEN, None))
    assert _thin("8·PTS 2·REB 1·PF") in _bottom(_live(bottom=panel))
    assert _bottom(_live(bottom=panel), up=7.0) == []


def test_a_run_takes_the_stacks_panel_from_the_line_score_but_never_from_a_caption() -> None:
    run = ScoringRun(team=HomeAway.HOME, scored=9, allowed=0, span_seconds=95)
    drawn = [(op.text, op.y, op.color) for op in _ops(_live(run=run), STACK).texts() if op.y > 50]
    assert drawn == [("MIN 9-0", 52, WHITE), ("LAST 1:35", 58, SECONDARY)]
    timeout = CaptionPanel(caption=TimeoutTaken(side=HomeAway.AWAY, left=3))
    assert _bottom(_live(run=run, bottom=timeout)) == ["POR: TIMEOUT", "3 LEFT"]


@pytest.mark.parametrize("profile", PROFILES)
def test_an_answered_run_reads_as_the_interval_it_is_on_the_quad_and_the_stack_and_the_single_shows_no_run(
    profile: PanelProfile,
) -> None:
    run = ScoringRun(team=HomeAway.HOME, scored=7, allowed=2, span_seconds=95)
    texts = _texts(_live(run=run), profile)
    shown = {"MIN 7-2", "LAST 1:35"} & set(texts)
    assert shown == (set() if profile is SINGLE else {"MIN 7-2", "LAST 1:35"})


def test_a_finals_best_player_line_takes_as_many_numbers_as_fit() -> None:
    quiet = player("J.Doe", 4, 4, 5, 0, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1)  # a steal is too few to mention
    best = BestPlayers(players=BySide(None, quiet))
    named = dataclasses.replace(_final(), best=best)
    assert _bottom(named)[-1] == _thin("8·PTS 1·REB")
    assert _bottom(named, up=7.0) == []  # the loser has no line
    assert _bottom(_final()) == []  # no best players named


def _name_rows(payload: BasketballGameCardPayload, *, step: float = 0.25) -> list[tuple[float, list[DrawOp]]]:
    """The stack's card drawn every ``step`` seconds through a whole turn and one frame on, through one lane clock as
    a board draws it: each frame's moment and what it draws on the line under the divider that names a player."""
    clock = LaneClock()
    rows = []
    for i in range(int(12 / step) + 1):
        lanes = clock.frame(_PRESENTATION, _START + timedelta(seconds=i * step))
        canvas = RecordingCanvas(64, 64)
        context = RenderContext(profile=STACK, now=T, timezone=ZONE, marquee=Marquee(clock=lanes))
        LiveBasketballRenderer().render(game_card(payload), context, canvas)
        lanes.commit()
        rows.append((i * step, _whole([op for op in canvas.texts() if op.y == 52])))
    return rows


_GIANNIS = player("G.Antetokounmpo", 4, 11, 19, 1, 3, 8, 11, 3, 9, 6, 1, 1, 3, 3)  # 15 letters, one digit
_SGA = player("S.Gilgeous-Alexander", 12, 12, 21, 2, 5, 9, 10, 0, 5, 7, 2, 1, 2, 2)  # 20, two digits
_DFS = player("D.Finney-Smith", 0, 3, 7, 3, 6, 0, 0, 0, 4, 1, 1, 0, 0, 2)  # 14, even
# Each stack line that names a player beside his plus-minus, with a long name in each half: the player lines away
# then home (their signs as wide, so one name gives way to the other through the lane's beat), and a final's winner
# (home) then loser.
_LONG_NAMED = {
    "player-lines": (_live(bottom=PlayerLinesPanel(rank=0, players=BySide(_GIANNIS, _DFS))), (_GIANNIS, _DFS)),
    "final-best": (dataclasses.replace(_final(), best=BestPlayers(players=BySide(_DFS, _SGA))), (_SGA, _DFS)),
}


@pytest.mark.parametrize("place", list(_LONG_NAMED))
def test_a_long_name_on_the_stack_scrolls_left_of_its_plus_minus_which_holds_whole_at_the_right_edge(
    place: str,
) -> None:
    payload, halves = _LONG_NAMED[place]
    seen: dict[str, set[tuple[str, int]]] = {line.name: set() for line in halves}
    for second, ops in _name_rows(payload):
        line = halves[int(second // 6) % 2]
        sign = f"{line.plus_minus:+d}" if line.plus_minus else "±0"
        *name, plus_minus = ops
        assert (plus_minus.text, plus_minus.color) == (sign, {4: GREEN, 12: GREEN, 0: SECONDARY}[line.plus_minus])
        assert plus_minus.x + plus_minus.w == 64, second  # every glyph of it on the board
        for op in name:  # none in the beat between one scrolling name and the next
            assert op.text in line.name and op.color == WHITE, second
            assert 0 <= op.x and op.x + text_width(f"{op.text} ", "4x6") <= plus_minus.x, second  # a space before it
            seen[line.name].add((op.text, op.x))
    assert all(len(phases) > 3 for phases in seen.values())  # each name scrolls


def test_a_name_that_fits_beside_its_plus_minus_holds_still_and_centered_on_the_stack() -> None:
    widest = dataclasses.replace(_DFS, name="J.Valanciunas")  # 13 letters: with ±0, the line's 64 columns
    for line in (_EVEN, widest):
        payload = _live(bottom=PlayerLinesPanel(rank=0, players=BySide(line, None)))
        first_half = {tuple((op.text, op.x, op.w) for op in ops) for second, ops in _name_rows(payload) if second < 6}
        ((name, plus_minus),) = first_half
        width = text_width(name[0], "4x6") + plus_minus[2]
        assert name[1] == (64 - width) // 2 and plus_minus[1] == name[1] + text_width(name[0], "4x6")


# --- every board's scores ------------------------------------------------------------------------------------


def _scores(payload: BasketballGameCardPayload, profile: PanelProfile) -> dict[str, RGBColor | None]:
    return {op.text: op.color for op in _ops(payload, profile).texts() if op.text in ("58", "68")}


@pytest.mark.parametrize("profile", PROFILES)
def test_a_scoring_play_turns_its_teams_score_green_and_nothing_else_does(profile: PanelProfile) -> None:
    basket = CaptionPanel(caption=FieldGoalMade(side=HomeAway.HOME, shooter="A.Edwards", value=ShotValue.TWO))
    foul = CaptionPanel(caption=PersonalFoul(side=HomeAway.AWAY, player="D.Clingan", count=4))
    reversal = CaptionPanel(
        caption=CallReversed(change=PlayerCallChange(change=CallChange.FOUL_OFF, player="J.Randle"))
    )
    assert _scores(_live(bottom=basket), profile) == {"58": WHITE, "68": GREEN}
    assert _scores(_live(bottom=foul), profile) == _scores(_live(bottom=reversal), profile)
    assert _scores(_live(bottom=foul), profile) == _scores(_live(), profile) == {"58": WHITE, "68": WHITE}


@pytest.mark.parametrize("profile", [QUAD, STACK])
def test_a_scoring_plays_score_stays_green_all_its_turn_through_its_players_half(profile: PanelProfile) -> None:
    width, height = geometry_for(profile).size
    clock = LaneClock()
    for second in range(12):
        lanes = clock.frame(_PRESENTATION, _START + timedelta(seconds=second))
        context = RenderContext(profile=profile, now=T, timezone=ZONE, marquee=Marquee(clock=lanes))
        canvas = RecordingCanvas(width, height)
        LiveBasketballRenderer().render(game_card(_live(bottom=_ASSISTED)), context, canvas)
        lanes.commit()
        texts = canvas.texts()
        assert {op.text: op.color for op in texts if op.text in ("58", "68")} == {"58": WHITE, "68": GREEN}
        assert any(_thin("28·PTS") in op.text for op in texts) is (second >= 6)  # the scorer's line, in the second half


@pytest.mark.parametrize("profile", PROFILES)
def test_a_made_technical_greens_the_shooters_score_and_a_missed_one_nothing(profile: PanelProfile) -> None:
    def scores(made: bool) -> dict[str, RGBColor | None]:
        technical = TechnicalFoul(side=HomeAway.AWAY, shooter="A.Edwards", made=made, game_made=7, game_attempted=8)
        return _scores(_live(bottom=CaptionPanel(caption=technical)), profile)  # charged away: the home side shot it

    assert scores(True) == {"58": WHITE, "68": GREEN}
    assert scores(False) == {"58": WHITE, "68": WHITE}


@pytest.mark.parametrize("profile", PROFILES)
def test_a_side_that_just_scored_has_its_score_green_before_its_caption_whatever_the_panel(
    profile: PanelProfile,
) -> None:
    foul = CaptionPanel(caption=PersonalFoul(side=HomeAway.AWAY, player="J.Grant", count=3))
    for bottom in (LineScorePanel(), BlankPanel(), foul):
        for scored, colors in ((BySide(False, True), (WHITE, GREEN)), (BySide(True, False), (GREEN, WHITE))):
            payload = dataclasses.replace(_live(bottom=bottom), just_scored=scored)
            assert _scores(payload, profile) == {"58": colors[0], "68": colors[1]}
    both = dataclasses.replace(_live(), just_scored=BySide(True, True))
    assert _scores(both, profile) == {"58": GREEN, "68": GREEN}


@pytest.mark.parametrize("profile", [QUAD, STACK])
def test_a_blank_panel_draws_nothing_under_the_team_rows_not_even_a_run(profile: PanelProfile) -> None:
    run = ScoringRun(team=HomeAway.HOME, scored=7, allowed=0, span_seconds=88)
    for payload in (_live(bottom=BlankPanel()), _live(bottom=BlankPanel(), run=run)):
        canvas = _ops(payload, profile)
        under = [op for op in canvas.ops if op.y >= _DIVIDER_ROW[profile] + 1]
        assert under == []


@pytest.mark.parametrize("profile", [QUAD, STACK])
def test_an_and_one_s_pair_sets_the_scorer_green_against_the_fouler_red(profile: PanelProfile) -> None:
    and_one = FieldGoalMade(side=HomeAway.HOME, shooter="A.Edwards", value=ShotValue.TWO, fouler="D.Clingan")
    edwards = player("A.Edwards", 12, 9, 16, 4, 9, 6, 6, 0, 4, 3, 1, 0, 2, 1)
    clingan = player("D.Clingan", -6, 3, 5, 0, 0, 0, 2, 3, 6, 1, 0, 2, 1, 4)
    card = game_card(_live(bottom=CaptionPanel(caption=and_one, players=(edwards, clingan))))
    width, height = geometry_for(profile).size
    clock = LaneClock()
    for second in range(8):  # up from the turn's start, into its second half
        lanes = clock.frame(_PRESENTATION, _START + timedelta(seconds=second))
        canvas = RecordingCanvas(width, height)
        context = RenderContext(profile=profile, now=T, timezone=ZONE, marquee=Marquee(clock=lanes))
        LiveBasketballRenderer().render(card, context, canvas)
        lanes.commit()
    drawn = {op.text: op.color for op in canvas.texts() if op.y >= _DIVIDER_ROW[profile] + 1}
    if profile is QUAD:
        assert drawn["MIN"] == GREEN and drawn["POR"] == RED  # the codes lead each line
    else:
        assert drawn["A.Edwards"] == GREEN and drawn["D.Clingan"] == RED  # the names take the clubs' colors
    assert any(_thin("4·PF") in text for text in drawn)  # the fouler's part: his fouls


# --- single --------------------------------------------------------------------------------------------------


def test_the_single_has_no_room_for_a_run() -> None:
    run = ScoringRun(team=HomeAway.HOME, scored=7, allowed=0, span_seconds=88)
    assert _ops(_live(run=run), SINGLE).ops == _ops(_live(), SINGLE).ops


def test_the_single_shows_whose_timeout_play_is_stopped_for_in_place_of_the_clock_as_t_o() -> None:
    texts = _texts(live(*_Q3, 3, 4380, home_win=83.0, timeout=HomeAway.HOME), SINGLE)
    assert {"T/O", "MIN"} <= set(texts) and "7:18" not in texts and "TO" not in texts  # TO is the turnovers' label
