"""The quad's NFL play strip with no caption up, and a caption's players: goldens and behavior.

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
from omni.domain.football import FootballGameState, FootballInterval, PlaySummary, PlayTone
from omni.domain.football_box import (
    FootballBox,
    MatchupLine,
    PlayerGameLine,
    PlayMatchup,
    PlayRole,
    TeamGameStats,
)
from omni.panels.geometry import geometry_for
from omni.renderers import basketball_pregame, live_basketball
from omni.renderers.canvas import RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.football_strip import matchup_up, passer_stats, player_stats, role_stats
from omni.renderers.live_football import LiveFootballRenderer
from omni.renderers.pillow_canvas import PillowCanvas
from omni.renderers.player_lines import STATS_TEAL
from omni.renderers.text_lane import LaneClock, Marquee
from tests.football_fixtures import ALL_PROFILES, T, live_football_card
from tests.test_renderer_live_football import FINAL_RECORDS, LOGOS, STATES, _assert_matches_golden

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


_PANELS = (StripPanel.LINE_SCORE, StripPanel.TEAM_STATS, StripPanel.PASSERS, StripPanel.RECENT)
_REGULATION_END = FootballGameState(
    period=4, clock_seconds=0, away_score=20, home_score=20, interval=FootballInterval.END_OF_QUARTER
)
_EVEN = WinProbability(home=50.0, away=50.0)
# Each break the strip turns through the panels at, beside its field: a final 27-24, and regulation's end 20-20.
_BREAKS = {
    "final": (STATES["final"][0], box(BySide((7, 3, 7, 10), (0, 14, 0, 10))), None),
    "regulation_end": (_REGULATION_END, box(BySide((7, 3, 7, 3), (0, 14, 0, 6))), _EVEN),
}


@pytest.mark.parametrize("panel", _PANELS)
@pytest.mark.parametrize("moment", list(_BREAKS))
def test_golden_the_final_and_regulation_s_end_turn_through_the_same_panels(moment: str, panel: StripPanel) -> None:
    """The final keeps its score, its clubs' records and its loser dimmed above; its line score dims the loser's row
    too."""
    state, numbers, meter = _BREAKS[moment]
    records = FINAL_RECORDS if state.interval is FootballInterval.FINAL else None
    card = live_football_card(state, win_probability=meter, box=numbers, panel=panel, records=records)
    _assert_matches_golden(_render(card), f"live_football_{moment}_{panel.value}_quad_128x64.png")


@pytest.mark.parametrize(
    ("name", "state", "line_score"),
    [
        ("end_q1", dataclasses.replace(_REGULATION_END, period=1, away_score=7, home_score=0), BySide((7,), (0,))),
        (
            "overtime_break",
            dataclasses.replace(_REGULATION_END, period=5, away_score=23, home_score=23),
            BySide((7, 3, 7, 3, 3), (0, 14, 0, 6, 3)),
        ),
    ],
)
def test_golden_a_quarter_s_end_lights_the_quarter_just_ended(
    name: str, state: FootballGameState, line_score: BySide[tuple[int, ...]]
) -> None:
    card = live_football_card(state, win_probability=_EVEN, box=box(line_score), panel=StripPanel.LINE_SCORE)
    _assert_matches_golden(_render(card), f"live_football_{name}_line_score_quad_128x64.png")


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


@pytest.mark.parametrize("panel", [StripPanel.PASSERS, StripPanel.RECENT])
def test_a_player_s_stats_draw_in_the_teal_every_card_s_stats_share(panel: StripPanel) -> None:
    canvas = RecordingCanvas(128, 64)
    _draw(live_football_card(DRIVE, box=DRIVE_BOX, panel=panel), canvas, QUAD, None)
    stats = [op for op in canvas.texts() if op.y >= 41 and any(ch.isdigit() for ch in op.text)]
    assert len(stats) == 2 and {op.color for op in stats} == {STATS_TEAL}


def test_nba_s_own_copies_of_the_stats_teal_match_the_shared_one() -> None:
    # NBA's renderers keep a private copy each; the board's stats read as one color only while they agree.
    assert live_basketball._STATS_TEAL == STATS_TEAL
    assert basketball_pregame._STATS_TEAL == STATS_TEAL


def test_a_passer_line_rates_him_only_from_his_fifth_attempt() -> None:
    assert passer_stats(ROGERS) == f"18/27 241{THIN}YDS 2{THIN}TD 1{THIN}INT 104.1{THIN}RTG"
    four = dataclasses.replace(ROGERS, completions=3, attempts=4, passing_yards=40, passing_touchdowns=0)
    assert passer_stats(four) == f"3/4 40{THIN}YDS 0{THIN}TD 1{THIN}INT"


@pytest.mark.parametrize(
    ("line", "stats"),
    [
        (BURROW, "22/31 268 YDS 1 TD 108.0 RTG"),
        (dataclasses.replace(BURROW, completions=3, attempts=4, passing_yards=40), "3/4 40 YDS 1 TD"),
        (dataclasses.replace(BURROW, interceptions_thrown=1), "22/31 268 YDS 1 TD 1 INT 94.6 RTG"),
        (dataclasses.replace(BURROW, interceptions_thrown=2), "22/31 268 YDS 1 TD 2 INT 81.1 RTG"),
    ],
)
def test_a_passer_line_counts_his_interceptions_only_from_his_first(line: PlayerGameLine, stats: str) -> None:
    assert passer_stats(line).replace(THIN, " ") == stats
    assert player_stats(line).replace(THIN, " ") == stats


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


# --- a caption's players ---------------------------------------------------------------------------------------


def _summary(headline: str, detail: str, tone: PlayTone, first: MatchupLine, second: MatchupLine) -> PlaySummary:
    return PlaySummary(tone=tone, headline=headline, detail=detail, matchup=PlayMatchup(first=first, second=second))


MATCHUPS = {
    "interception": _summary(
        "INTERCEPTION",
        "A.Rodgers pass deep left intended for D.Metcalf INTERCEPTED by J.Battle at CIN 10.",
        PlayTone.TURNOVER,
        MatchupLine(won=False, role=PlayRole.PASSER, line=dataclasses.replace(ROGERS, completions=14, attempts=22)),
        MatchupLine(won=True, role=PlayRole.INTERCEPTOR, line=BATTLE),
    ),
    "sack": _summary(
        "6 YARD SACK",
        "J.Burrow sacked at CIN 30 for -6 yards (T.Watt).",
        PlayTone.STANDARD,
        MatchupLine(won=False, role=PlayRole.SACKED, line=dataclasses.replace(BURROW, completions=17, attempts=25)),
        MatchupLine(won=True, role=PlayRole.SACKER, line=PlayerGameLine(name="T.Watt", side=A, tackles=4, sacks=1.5)),
    ),
    "fumble_lost": _summary(
        "FUMBLE LOST",
        "J.Warren right tackle to CIN 20 for 3 yards (L.Wilson). J.Warren FUMBLES (L.Wilson), RECOVERED by"
        " CIN-T.Hendrickson at CIN 20.",
        PlayTone.TURNOVER,
        MatchupLine(
            won=False,
            role=PlayRole.FUMBLER,
            line=PlayerGameLine(name="J.Warren", side=A, carries=11, rushing_yards=54, fumbles=1),
        ),
        MatchupLine(
            won=True,
            role=PlayRole.RECOVERER,
            line=PlayerGameLine(name="T.Hendrickson", side=H, tackles=6, recoveries=1),
        ),
    ),
    "touchdown_pass": _summary(
        "TOUCHDOWN PIT",
        "A.Rodgers pass short right to D.Metcalf for 18 yards, TOUCHDOWN.",
        PlayTone.SCORE,
        MatchupLine(won=True, role=PlayRole.PASSER, line=ROGERS),
        MatchupLine(won=True, role=PlayRole.RECEIVER, line=METCALF),
    ),
}


@pytest.mark.parametrize("name", list(MATCHUPS))
def test_golden_a_play_s_players_take_the_strip_s_second_6_s(name: str) -> None:
    card = live_football_card(DRIVE, last_play=MATCHUPS[name], win_probability=DRIVE_METER, box=DRIVE_BOX)
    _assert_matches_golden(_render(card, up=6.0), f"live_football_matchup_{name}_quad_128x64.png")


def test_a_play_s_words_hold_its_first_6_s_and_its_players_the_next() -> None:
    play = MATCHUPS["interception"]
    card = live_football_card(DRIVE, last_play=play)
    words, players = _texts(card, up=5.9), _texts(card, up=6.0)
    assert "INTERCEPTION" in words and "J.Battle" not in words
    assert "INTERCEPTION" not in players and ["A.Rodgers", "J.Battle"] == [t for t in players if t[1:2] == "."]
    assert "INTERCEPTION" in _texts(card, up=12.0)  # and so on, by turns


def test_without_a_lane_clock_the_render_clock_takes_turns() -> None:
    play = MATCHUPS["sack"]
    context = RenderContext(profile=QUAD, now=T)  # its 6 s turn is the words'
    assert not matchup_up(context, play)
    later = RenderContext(profile=QUAD, now=T.replace(second=6))
    assert matchup_up(later, play)
    assert not matchup_up(later, dataclasses.replace(play, matchup=None))


@pytest.mark.parametrize("profile", [PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32])
def test_the_small_boards_show_no_matchup(profile: PanelProfile) -> None:
    play = MATCHUPS["touchdown_pass"]
    shown = _texts(live_football_card(DRIVE, last_play=play), profile, up=6.0)
    assert "A.Rodgers" not in shown and "D.Metcalf" not in shown


def test_a_name_too_long_for_its_row_scrolls_before_the_stats_held_still() -> None:
    long_name = PlayerGameLine(name="J.Smith-Njigbaghenson", side=H, tackles=6, recoveries=1)
    play = dataclasses.replace(
        MATCHUPS["fumble_lost"],
        matchup=PlayMatchup(
            first=MATCHUPS["fumble_lost"].matchup.first,  # type: ignore[union-attr]
            second=MatchupLine(won=True, role=PlayRole.RECOVERER, line=long_name),
        ),
    )
    card = live_football_card(DRIVE, last_play=play)
    canvas = RecordingCanvas(128, 64)
    _draw(card, canvas, QUAD, 6.0)
    stats = [op for op in canvas.texts() if op.text.replace(THIN, " ") == "1 FR 6 TKL"]
    assert len(stats) == 1 and stats[0].x > 60
    (name,) = [op.text for op in canvas.texts() if op.x == 18 and op.y == 55]
    assert name != long_name.name and name in long_name.name  # the lane's view of it, clipped to the room


@pytest.mark.parametrize(
    ("name", "still", "stats_x"),
    [
        ("T.Bridgewater", True, 18 + 65 + 5),  # beside ``3 SKD 22/31`` it scrolled; beside ``3 SKD`` it fits
        ("T.Bridgewater-Jr", True, 18 + 80 + 5),  # the longest that fits, 16 letters
        ("D.Thompson-Robins", False, 128 - 22),  # one letter more scrolls, the stats held at the right edge
    ],
)
def test_a_sacked_passer_s_short_stats_leave_his_name_the_room_they_give_up(
    name: str, still: bool, stats_x: int
) -> None:
    sack = MATCHUPS["sack"]
    assert sack.matchup is not None
    sacked = dataclasses.replace(sack.matchup.first, line=dataclasses.replace(sack.matchup.first.line, name=name))
    matchup = dataclasses.replace(sack.matchup, first=sacked)
    card = live_football_card(DRIVE, last_play=dataclasses.replace(sack, matchup=matchup))
    canvas = RecordingCanvas(128, 64)
    _draw(card, canvas, QUAD, 6.0)
    (stats,) = [op for op in canvas.texts() if op.text.replace(THIN, " ") == "3 SKD"]
    (shown,) = [op.text for op in canvas.texts() if op.x == 18 and op.y == 44]
    assert stats.x == stats_x and stats.y == 44
    assert (shown == name) is still and shown in name


@pytest.mark.parametrize(
    ("won", "role", "line", "stats"),
    [
        (False, PlayRole.PASSER, ROGERS, "1 INT 18/27"),
        (True, PlayRole.PASSER, ROGERS, "2 TD 241 YDS"),
        (True, PlayRole.RECEIVER, METCALF, "1 TD 88 YDS"),
        (True, PlayRole.INTERCEPTOR, BATTLE, "1 INT 4 TKL"),
        (True, PlayRole.INTERCEPTOR, dataclasses.replace(BATTLE, tackles=0), "1 INT"),
        (False, PlayRole.PASSER, BURROW, "22/31"),  # beaten on a play without a pick: no ``0 INT``
        (False, PlayRole.SACKED, BURROW, "3 SKD"),
        (False, PlayRole.SACKED, dataclasses.replace(BURROW, fumbles=1), "3 SKD 1 FUM"),
        (False, PlayRole.SACKED, dataclasses.replace(BURROW, fumbles=2, interceptions_thrown=1), "3 SKD 2 FUM"),
        (True, PlayRole.SACKER, PlayerGameLine(name="T.Watt", side=A, sacks=0.5), "0.5 SCK"),
        (False, PlayRole.FUMBLER, dataclasses.replace(BURROW, fumbles=1), "1 FUM 22/31"),
        (False, PlayRole.FUMBLER, PlayerGameLine(name="J.Warren", side=A, rushing_yards=54, fumbles=1), "1 FUM 54 YDS"),
        (True, PlayRole.RECOVERER, PlayerGameLine(name="T.Hendrickson", side=H, recoveries=1), "1 FR"),
    ],
)
def test_a_player_s_part_in_a_play_leads_with_its_telling_stat(
    won: bool, role: PlayRole, line: PlayerGameLine, stats: str
) -> None:
    assert role_stats(MatchupLine(won=won, role=role, line=line)).replace(THIN, " ") == stats


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_play_without_a_matchup_keeps_its_words(profile: PanelProfile) -> None:
    play = dataclasses.replace(MATCHUPS["interception"], matchup=None)
    shown = _texts(live_football_card(DRIVE, last_play=play), profile, up=6.0)
    assert "J.Battle" not in shown and ("INTERCEPTION" in shown) is (profile is QUAD)
