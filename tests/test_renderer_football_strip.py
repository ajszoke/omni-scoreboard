"""The quad's NFL play strip with no caption up: goldens and behavior.

Every number here is synthetic, a typed fixture: no provider's data. PIT is away, CIN home.
"""

from __future__ import annotations

import dataclasses

import pytest
from PIL import Image

from omni.cards.base import ScoreboardCard
from omni.cards.football import LiveFootballCardPayload, StripPanel
from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway, PanelProfile
from omni.domain.baseball import WinProbability
from omni.domain.basketball import BySide
from omni.domain.football import FootballGameState, FootballInterval
from omni.domain.football_box import FootballBox, PlayerGameLine, TeamGameStats
from omni.panels.geometry import geometry_for
from omni.renderers.canvas import RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.football_strip import passer_stats, player_stats
from omni.renderers.live_football import LiveFootballRenderer
from omni.renderers.pillow_canvas import PillowCanvas
from omni.renderers.text_lane import LaneClock, Marquee
from tests.football_fixtures import T, live_football_card
from tests.test_renderer_live_football import LOGOS, STATES, _assert_matches_golden

A, H = HomeAway.AWAY, HomeAway.HOME
QUAD = PanelProfile.QUAD_128X64
THIN = "\N{THIN SPACE}"

ROGERS = PlayerGameLine(
    name="A.Rodgers",
    side=A,
    completions=18,
    attempts=27,
    passing_yards=241,
    passing_touchdowns=2,
    interceptions_thrown=1,
    carries=2,
    rushing_yards=6,
)
BURROW = PlayerGameLine(
    name="J.Burrow", side=H, completions=22, attempts=31, passing_yards=268, passing_touchdowns=1, times_sacked=3
)
METCALF = PlayerGameLine(name="D.Metcalf", side=A, receptions=6, receiving_yards=88, touchdowns=1)
BATTLE = PlayerGameLine(name="J.Battle", side=H, tackles=4, interceptions=1)
TEAMS = BySide(
    TeamGameStats(passing_yards=241, rushing_yards=88, first_downs=17, turnovers=1, penalties=5, penalty_yards=45),
    TeamGameStats(passing_yards=268, rushing_yards=54, first_downs=15, turnovers=2, penalties=7, penalty_yards=55),
)


def box(line_score: BySide[tuple[int, ...]]) -> FootballBox:
    return FootballBox(line_score=line_score, teams=TEAMS, passers=BySide(ROGERS, BURROW), recent=(METCALF, BATTLE))


DRIVE, _, DRIVE_METER = STATES["drive"]  # 17-14 in the third
DRIVE_BOX = box(BySide((7, 3, 7), (0, 14, 0)))
HALF = FootballGameState(
    period=2, clock_seconds=0, away_score=10, home_score=14, interval=FootballInterval.HALFTIME, receiving=H
)
HALF_BOX = box(BySide((7, 3), (0, 14)))
HALF_METER = WinProbability(home=55.0, away=45.0)


def _render(card: ScoreboardCard[LiveFootballCardPayload], up: float | None = 0.0) -> Image.Image:
    """The quad's frame of ``card``, ``up`` seconds into its time on the board by the lane clock (or none)."""
    canvas = PillowCanvas(128, 64)
    _draw(card, canvas, QUAD, up)
    return canvas.image()


def _draw(
    card: ScoreboardCard[LiveFootballCardPayload],
    canvas: PillowCanvas | RecordingCanvas,
    profile: PanelProfile,
    up: float | None,
) -> None:
    """Draw ``card`` as a board would: with a lane clock, a first frame at 0 s taken, then the frame at ``up``."""
    if up is None:
        LiveFootballRenderer().render(card, RenderContext(profile=profile, now=T, logos=LOGOS), canvas)
        return
    clock = LaneClock()
    first = clock.frame("card", MonotonicTime(0.0))
    width, height = geometry_for(profile).size
    LiveFootballRenderer().render(
        card,
        RenderContext(profile=profile, now=T, logos=LOGOS, marquee=Marquee(clock=first)),
        RecordingCanvas(width, height),
    )
    first.commit()
    frame = clock.frame("card", MonotonicTime(up))
    LiveFootballRenderer().render(
        card, RenderContext(profile=profile, now=T, logos=LOGOS, marquee=Marquee(clock=frame)), canvas
    )


# --- the panels ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("panel", [StripPanel.LINE_SCORE, StripPanel.TEAM_STATS, StripPanel.PASSERS, StripPanel.RECENT])
@pytest.mark.parametrize("moment", ["drive", "halftime"])
def test_golden_strip_panel_mid_game_and_at_halftime(panel: StripPanel, moment: str) -> None:
    if moment == "drive":
        card = live_football_card(DRIVE, win_probability=DRIVE_METER, box=DRIVE_BOX, panel=panel)
    else:
        card = live_football_card(HALF, win_probability=HALF_METER, box=HALF_BOX, panel=panel)
    _assert_matches_golden(_render(card), f"live_football_{moment}_{panel.value}_quad_128x64.png")


def test_golden_a_passer_line_too_long_for_its_row_scrolls_the_name_held_still() -> None:
    card = live_football_card(DRIVE, win_probability=DRIVE_METER, box=DRIVE_BOX, panel=StripPanel.PASSERS)
    _assert_matches_golden(_render(card, up=5.0), "live_football_drive_passers_scrolled_quad_128x64.png")


def test_golden_overtime_adds_a_column_to_the_line_score() -> None:
    state, _, meter = STATES["overtime"]  # 20-20, in overtime
    ot_box = FootballBox(line_score=BySide((7, 3, 7, 3, 0), (0, 14, 0, 6, 0)))
    card = live_football_card(state, win_probability=meter, box=ot_box, panel=StripPanel.LINE_SCORE)
    _assert_matches_golden(_render(card), "live_football_overtime_line_score_quad_128x64.png")


def test_golden_a_final_shows_its_line_score_the_loser_dimmed() -> None:
    state = STATES["final"][0]  # 27-24
    final_box = FootballBox(line_score=BySide((7, 3, 7, 10), (0, 14, 0, 10)))
    card = live_football_card(state, box=final_box, panel=StripPanel.LINE_SCORE)
    _assert_matches_golden(_render(card), "live_football_final_line_score_quad_128x64.png")


def _texts(
    card: ScoreboardCard[LiveFootballCardPayload], profile: PanelProfile = QUAD, up: float | None = 0.0
) -> list[str]:
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    _draw(card, canvas, profile, up)
    return [op.text for op in canvas.texts() if op.text]


def test_the_line_score_lights_the_period_under_way_and_marks_one_not_reached() -> None:
    card = live_football_card(DRIVE, box=DRIVE_BOX, panel=StripPanel.LINE_SCORE)
    width, height = 128, 64
    canvas = RecordingCanvas(width, height)
    _draw(card, canvas, QUAD, 0.0)
    headers = {op.text: op.color for op in canvas.texts() if op.text in ("Q1", "Q2", "Q3", "Q4")}
    assert headers["Q3"] != headers["Q1"] == headers["Q2"] == headers["Q4"]
    assert _texts(card).count("-") == 2  # the fourth, for each side


@pytest.mark.parametrize(
    ("period", "headers"),
    [(5, ["Q1", "Q2", "Q3", "Q4", "OT"]), (6, ["Q1", "Q2", "Q3", "Q4", "OT1", "OT2"])],
)
def test_overtime_names_its_columns(period: int, headers: list[str]) -> None:
    state = dataclasses.replace(STATES["overtime"][0], period=period)
    line_score = BySide((0,) * period, (0,) * period)
    card = live_football_card(state, box=FootballBox(line_score=line_score), panel=StripPanel.LINE_SCORE)
    assert _strip_headers(card) == headers


def _strip_headers(card: ScoreboardCard[LiveFootballCardPayload]) -> list[str]:
    canvas = RecordingCanvas(128, 64)
    _draw(card, canvas, QUAD, 0.0)
    return [op.text for op in canvas.texts() if op.y == 42]


def test_past_three_overtimes_the_earliest_quarters_give_way() -> None:
    state = dataclasses.replace(STATES["overtime"][0], period=8)
    line_score: BySide[tuple[int, ...]] = BySide((0,) * 8, (0,) * 8)
    card = live_football_card(state, box=FootballBox(line_score=line_score), panel=StripPanel.LINE_SCORE)
    assert _strip_headers(card) == ["Q2", "Q3", "Q4", "OT1", "OT2", "OT3", "OT4"]


def test_a_tied_final_dims_neither_side() -> None:
    state = dataclasses.replace(STATES["final"][0], away_score=24)
    final_box = FootballBox(line_score=BySide((7, 3, 7, 7), (0, 14, 0, 10)))
    canvas = RecordingCanvas(128, 64)
    _draw(live_football_card(state, box=final_box, panel=StripPanel.LINE_SCORE), canvas, QUAD, 0.0)
    codes = [op.color for op in canvas.texts() if op.text in ("PIT", "CIN") and op.y >= 41]
    assert len(codes) == 2 and codes[0] == codes[1]


def test_the_team_stats_read_as_a_table() -> None:
    shown = _texts(live_football_card(DRIVE, box=DRIVE_BOX, panel=StripPanel.TEAM_STATS))
    assert ["YDS", "PASS", "RUSH", "1ST", "TO", "PEN"] == [text for text in shown if text in _LABELS]
    assert ["329", "241", "88", "17", "1", "5-45"] == shown[shown.index("PIT", 6) + 1 :][:6]


_LABELS = {"YDS", "PASS", "RUSH", "1ST", "TO", "PEN"}


def test_a_side_with_no_passer_yet_leaves_its_row_empty() -> None:
    lone = FootballBox(passers=BySide(None, BURROW))
    shown = _texts(live_football_card(DRIVE, box=lone, panel=StripPanel.PASSERS), up=None)
    assert "J.Burrow" in shown and "A.Rodgers" not in shown


def test_a_passer_line_rates_him_only_from_his_fifth_attempt() -> None:
    assert passer_stats(ROGERS) == f"18/27 241{THIN}YDS 2{THIN}TD 1{THIN}INT 104.1{THIN}RTG"
    four = dataclasses.replace(ROGERS, completions=3, attempts=4, passing_yards=40, passing_touchdowns=0)
    assert passer_stats(four) == f"3/4 40{THIN}YDS 0{THIN}TD 1{THIN}INT"


@pytest.mark.parametrize(
    ("line", "stats"),
    [
        (ROGERS, f"18/27 241 YDS 2 TD 1 INT 104.1 RTG 2 CAR 6 YDS"),
        (METCALF, "6 REC 88 YDS 1 TD"),
        (PlayerGameLine(name="J.Warren", side=A, carries=14, rushing_yards=62, receptions=2, receiving_yards=11),
         "14 CAR 62 YDS 2 REC 11 YDS"),  # fmt: skip
        (PlayerGameLine(name="K.Wetjen", side=A, returns=2, return_yards=41), "2 RET 41 YDS"),
        (PlayerGameLine(name="T.Watt", side=A, tackles=5, sacks=1.5, recoveries=1), "5 TKL 1.5 SCK 1 FR"),
        (PlayerGameLine(name="J.Warren", side=A, carries=3, rushing_yards=9, fumbles=1), "3 CAR 9 YDS 1 FUM"),
        (BATTLE, "4 TKL 1 INT"),
    ],
)
def test_a_player_s_line_leads_with_what_he_mostly_did(line: PlayerGameLine, stats: str) -> None:
    assert player_stats(line).replace(THIN, " ") == stats


@pytest.mark.parametrize("profile", [PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32])
def test_the_small_boards_have_no_strip_so_draw_no_panel(profile: PanelProfile) -> None:
    for panel in (StripPanel.LINE_SCORE, StripPanel.TEAM_STATS, StripPanel.PASSERS, StripPanel.RECENT):
        bare = live_football_card(DRIVE, win_probability=DRIVE_METER)
        card = live_football_card(DRIVE, win_probability=DRIVE_METER, box=DRIVE_BOX, panel=panel)
        assert _texts(card, profile) == _texts(bare, profile)


def test_a_caption_takes_the_strip_from_a_panel() -> None:
    _, play, meter = STATES["drive"]
    assert play is not None
    with_panel = live_football_card(
        DRIVE, last_play=play, win_probability=meter, box=DRIVE_BOX, panel=StripPanel.PASSERS
    )
    alone = live_football_card(DRIVE, last_play=play, win_probability=meter)
    assert _texts(with_panel) == _texts(alone)


def test_halftime_s_next_panel_is_the_card_s_own_words() -> None:
    nexts = live_football_card(HALF, box=HALF_BOX, panel=StripPanel.NEXT)
    assert _texts(nexts) == _texts(live_football_card(HALF))


def test_a_panel_without_its_numbers_draws_nothing() -> None:
    from omni.renderers.football_strip import draw_strip_panel
    from tests.football_fixtures import nfl_game

    canvas = RecordingCanvas(128, 64)
    context = RenderContext(profile=QUAD, now=T)
    for panel in StripPanel:
        draw_strip_panel(canvas, context, nfl_game(), DRIVE, None, panel)
        draw_strip_panel(canvas, context, nfl_game(), DRIVE, FootballBox(), panel)
    assert canvas.ops == []
