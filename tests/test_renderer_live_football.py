"""The live football card: goldens for each profile across the states a game passes through."""

from __future__ import annotations

import dataclasses
import os
from datetime import timedelta
from pathlib import Path

import pytest
from PIL import Image

from omni.core.clock import MonotonicTime
from omni.core.colors import RGBColor
from omni.core.enum import GameStatus, HomeAway, League, PanelProfile
from omni.core.ids import LeagueScopedId, SourceRef
from omni.domain.contest import GolfTournament
from omni.domain.baseball import WinProbability
from omni.domain.basketball import BySide
from omni.domain.football import (
    FootballGameState,
    FootballInterval,
    PlaySummary,
    PlayTone,
    SetPiece,
    TeamChallenges,
    TeamTimeouts,
)
from omni.domain.football_records import FootballRecord
from omni.panels.geometry import geometry_for
from omni.providers.nfl_teams import NFL_TEAMS
from omni.renderers.canvas import DrawOp, RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.font import rasterize
from omni.renderers.image import LogoStore
from omni.renderers.live_football import _BALL as BALL
from omni.renderers.live_football import _DIM_YELLOW as DIM_YELLOW
from omni.renderers.live_football import _LOSER as LOSER
from omni.renderers.live_football import _RED as RED
from omni.renderers.live_football import _WHITE as WHITE
from omni.renderers.live_football import _YELLOW as YELLOW
from omni.renderers.live_football import LiveFootballRenderer, clock_text, next_words, period_parts
from omni.renderers.pillow_canvas import PillowCanvas
from omni.renderers.text_lane import LaneClock, LaneFrame, Marquee
from tests.football_fixtures import ALL_PROFILES, T, live_football_card, nfl_game

GOLDEN_DIR = Path(__file__).parent / "golden"
LOGOS = LogoStore()  # resolves the committed NFL tiles
A, H = HomeAway.AWAY, HomeAway.HOME

STATES = {
    "drive": (
        FootballGameState(
            period=3,
            clock_seconds=754,
            away_score=17,
            home_score=14,
            possession=A,
            down=3,
            distance=7,
            yards_to_goal=38,
            timeouts=TeamTimeouts(away=2, home=3),
            challenges=TeamChallenges(away=2, home=1),
        ),
        PlaySummary(tone=PlayTone.STANDARD, headline="12 yd pass", detail="A.Rodgers to D.Metcalf"),
        WinProbability(home=42.0, away=58.0),
    ),
    "red_zone": (
        FootballGameState(
            period=4,
            clock_seconds=161,
            away_score=24,
            home_score=21,
            possession=H,
            down=1,
            distance=8,
            yards_to_goal=8,
            timeouts=TeamTimeouts(away=1, home=2),
            challenges=TeamChallenges(away=0, home=1),
        ),
        PlaySummary(
            tone=PlayTone.ALERT, headline="PIT: PASS INTERFERENCE", detail="J.Porter Jr., Pass Interference (22 yds)"
        ),
        WinProbability(home=55.0, away=45.0),
    ),
    "turnover": (
        FootballGameState(
            period=2,
            clock_seconds=48,
            away_score=10,
            home_score=7,
            possession=A,
            down=1,
            distance=10,
            yards_to_goal=31,
            timeouts=TeamTimeouts(away=3, home=1),
            challenges=TeamChallenges(away=2, home=2),
        ),
        PlaySummary(tone=PlayTone.TURNOVER, headline="INTERCEPTION", detail="J.Burrow, by J.Porter Jr. to CIN 31"),
        WinProbability(home=36.0, away=64.0),
    ),
    "halftime": (
        FootballGameState(
            period=2,
            clock_seconds=0,
            away_score=13,
            home_score=7,
            interval=FootballInterval.HALFTIME,
            timeouts=TeamTimeouts(away=3, home=3),
            challenges=TeamChallenges(away=2, home=1),
        ),
        PlaySummary(tone=PlayTone.SCORE, headline="FG GOOD", detail="C.Boswell (52 yds)"),
        WinProbability(home=31.0, away=69.0),
    ),
    "kickoff": (
        FootballGameState(
            period=3,
            clock_seconds=900,
            away_score=3,
            home_score=24,
            possession=H,  # the kicking side, from its own 35
            yards_to_goal=65,
            set_piece=SetPiece.KICKOFF,
            timeouts=TeamTimeouts(away=3, home=3),
            challenges=TeamChallenges(away=2, home=0),
        ),
        None,  # a fresh half: nothing on the strip yet
        WinProbability(home=97.0, away=3.0),
    ),
    "try_extra_point": (
        FootballGameState(
            period=2,
            clock_seconds=412,
            away_score=7,
            home_score=13,
            possession=H,  # the side that scored, from the 15
            yards_to_goal=15,
            set_piece=SetPiece.EXTRA_POINT,
            timeouts=TeamTimeouts(away=3, home=2),
            challenges=TeamChallenges(away=2, home=2),
        ),
        PlaySummary(tone=PlayTone.SCORE, headline="TOUCHDOWN CIN", detail="B.Back up the middle for 3 yards"),
        WinProbability(home=74.0, away=26.0),
    ),
    "try_two_point": (
        FootballGameState(
            period=4,
            clock_seconds=88,
            away_score=21,
            home_score=19,
            possession=H,  # from the 2
            yards_to_goal=2,
            set_piece=SetPiece.TWO_POINT,
            timeouts=TeamTimeouts(away=1, home=0),
            challenges=TeamChallenges(away=1, home=0),
        ),
        PlaySummary(tone=PlayTone.SCORE, headline="TOUCHDOWN CIN", detail="A.Passer to C.Catcher for 18 yards"),
        WinProbability(home=41.0, away=59.0),
    ),
    "try_unknown": (
        FootballGameState(
            period=3,
            clock_seconds=300,
            away_score=14,
            home_score=10,
            possession=A,  # its kind and spot not yet told
            set_piece=SetPiece.TRY,
            timeouts=TeamTimeouts(away=3, home=3),
            challenges=TeamChallenges(away=2, home=1),
        ),
        PlaySummary(tone=PlayTone.SCORE, headline="TOUCHDOWN PIT", detail="D.Runner left end for 9 yards"),
        WinProbability(home=38.0, away=62.0),
    ),
    "final": (
        FootballGameState(period=4, clock_seconds=0, away_score=27, home_score=24, interval=FootballInterval.FINAL),
        None,
        None,
    ),
    "overtime": (
        FootballGameState(
            period=5,
            clock_seconds=432,
            away_score=20,
            home_score=20,
            possession=A,
            down=2,
            distance=3,
            yards_to_goal=50,
            timeouts=TeamTimeouts(away=2, home=2),
            challenges=TeamChallenges(away=1, home=1),
        ),
        PlaySummary(tone=PlayTone.STANDARD, headline="4 yd rush", detail="J.Warren"),
        WinProbability(home=48.0, away=52.0),
    ),
}


# The final's clubs' records with its result in: PIT's win over CIN, 27-24.
FINAL_RECORDS: BySide[FootballRecord | None] = BySide(
    FootballRecord(wins=10, losses=5), FootballRecord(wins=9, losses=6)
)


def _assert_matches_golden(image: Image.Image, name: str) -> None:
    path = GOLDEN_DIR / name
    if os.environ.get("OMNI_REGEN_GOLDEN"):
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path)
        return
    assert path.exists(), f"missing golden {name}; regenerate with OMNI_REGEN_GOLDEN=1"
    expected = Image.open(path).convert("RGB")
    assert image.convert("RGB").tobytes() == expected.tobytes(), f"render differs from golden {name}"


@pytest.mark.parametrize("state_name", list(STATES))
@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_golden_image_per_state_and_profile(state_name: str, profile: PanelProfile) -> None:
    state, play, win = STATES[state_name]
    width, height = geometry_for(profile).size
    canvas = PillowCanvas(width, height)
    records = FINAL_RECORDS if state.interval is FootballInterval.FINAL else None
    card = live_football_card(state, last_play=play, win_probability=win, records=records)
    LiveFootballRenderer().render(card, RenderContext(profile=profile, now=T, logos=LOGOS), canvas)
    _assert_matches_golden(canvas.image(), f"live_football_{state_name}_{profile.to_json_value()}.png")


# --- behavior ------------------------------------------------------------------------------------


def _texts(state: FootballGameState, profile: PanelProfile, **card: object) -> list[str]:
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    LiveFootballRenderer().render(live_football_card(state, **card), RenderContext(profile=profile, now=T), canvas)  # type: ignore[arg-type]
    return [op.text for op in canvas.texts() if op.text]


def _rects(state: FootballGameState, profile: PanelProfile) -> int:
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    LiveFootballRenderer().render(live_football_card(state), RenderContext(profile=profile, now=T), canvas)
    return len(canvas.rects())


@pytest.mark.parametrize(
    "period, parts",
    [(1, ("1", "st")), (2, ("2", "nd")), (3, ("3", "rd")), (4, ("4", "th")), (5, ("OT", "")), (6, ("2OT", ""))],
)
def test_periods_read_the_way_a_broadcast_writes_them(period: int, parts: tuple[str, str]) -> None:
    assert period_parts(period) == parts


@pytest.mark.parametrize("seconds, text", [(754, "12:34"), (245, "4:05"), (7, "0:07"), (0, "0:00")])
def test_the_clock_reads_the_way_a_broadcast_writes_it(seconds: int, text: str) -> None:
    assert clock_text(seconds) == text


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_an_end_of_quarter_shows_which_quarter_and_no_clock_or_down(profile: PanelProfile) -> None:
    state = FootballGameState(
        period=1, clock_seconds=0, away_score=7, home_score=0, interval=FootballInterval.END_OF_QUARTER
    )
    texts = _texts(state, profile)
    assert "END" in " ".join(texts) and "1st" in "".join(texts)  # the suffix drawn raised, apart from its number
    assert "0:00" not in texts and "&" not in texts


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_with_no_next_snap_there_is_no_down_or_spot(profile: PanelProfile) -> None:
    kickoff = FootballGameState(period=1, clock_seconds=900, away_score=0, home_score=0)
    texts = _texts(kickoff, profile)
    assert "&" not in texts and "15:00" in texts


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_try_after_a_score_shows_the_spot_but_no_down(profile: PanelProfile) -> None:
    extra_point = FootballGameState(
        period=2, clock_seconds=300, away_score=6, home_score=0, possession=HomeAway.AWAY, yards_to_goal=15
    )
    texts = _texts(extra_point, profile)
    assert "&" not in texts and "15" in texts


def test_a_long_overtime_label_drops_the_clock_a_size_to_fit_the_quad() -> None:
    double_overtime = FootballGameState(period=6, clock_seconds=600, away_score=20, home_score=20)
    width, height = geometry_for(PanelProfile.QUAD_128X64).size
    canvas = RecordingCanvas(width, height)
    card = live_football_card(double_overtime)
    LiveFootballRenderer().render(card, RenderContext(profile=PanelProfile.QUAD_128X64, now=T), canvas)
    clock = next(op for op in canvas.texts() if op.text == "10:00")
    assert clock.font == "6x10"


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_unknown_allowances_draw_no_pips(profile: PanelProfile) -> None:
    bare = FootballGameState(period=2, clock_seconds=300, away_score=7, home_score=3)
    known = FootballGameState(
        period=2,
        clock_seconds=300,
        away_score=7,
        home_score=3,
        timeouts=TeamTimeouts(away=3, home=3),
        challenges=TeamChallenges(away=2, home=2),
    )
    assert _rects(known, profile) > _rects(bare, profile)


def test_a_play_with_no_detail_draws_only_its_headline() -> None:
    state, _, _ = STATES["drive"]
    texts = _texts(
        state, PanelProfile.QUAD_128X64, last_play=PlaySummary(tone=PlayTone.ALERT, headline="TIMEOUT", detail=None)
    )
    assert "TIMEOUT" in texts


@pytest.mark.parametrize(
    "headline, drawn",
    [
        # 22 letters of 6x10 overflow the 128 px strip by one, so the yardage reads short and nothing scrolls.
        ("24 YARD PASS, 1ST DOWN", "24 YD PASS, 1ST DOWN"),
        # 21 letters fit as they are.
        ("11 YARD RUN, 1ST DOWN", "11 YARD RUN, 1ST DOWN"),
    ],
)
def test_a_headline_too_long_for_the_quads_strip_says_its_yardage_short(headline: str, drawn: str) -> None:
    state, _, _ = STATES["drive"]
    play = PlaySummary(tone=PlayTone.STANDARD, headline=headline, detail="A.Richardson to M.Pittman")
    assert drawn in _texts(state, PanelProfile.QUAD_128X64, last_play=play)


def test_the_strip_is_empty_with_no_last_play() -> None:
    state, _, _ = STATES["drive"]
    assert not any("pass" in text for text in _texts(state, PanelProfile.QUAD_128X64))


def test_a_card_whose_contest_isnt_a_team_game_is_refused() -> None:
    golf = GolfTournament(
        id=LeagueScopedId(League.PGA, SourceRef("x"), "t"),
        league=League.PGA,
        status=GameStatus.LIVE,
        scheduled_start=T,
        tournament_name="Open",
    )
    card = live_football_card(STATES["drive"][0], game=nfl_game())
    card = type(card)(**{**{f: getattr(card, f) for f in card.__dataclass_fields__}, "contest": golf})
    with pytest.raises(TypeError):
        LiveFootballRenderer().render(
            card, RenderContext(profile=PanelProfile.QUAD_128X64, now=T), RecordingCanvas(128, 64)
        )


@pytest.mark.parametrize("profile", [PanelProfile.QUAD_128X64, PanelProfile.STACK_64X64])
def test_a_club_whose_tile_is_missing_falls_back_to_a_color_bar_and_its_abbreviation(profile: PanelProfile) -> None:
    state, play, win = STATES["drive"]
    width, height = geometry_for(profile).size
    with_tiles, without = RecordingCanvas(width, height), RecordingCanvas(width, height)
    card = live_football_card(state, last_play=play, win_probability=win)
    LiveFootballRenderer().render(card, RenderContext(profile=profile, now=T, logos=LOGOS), with_tiles)
    LiveFootballRenderer().render(card, RenderContext(profile=profile, now=T), without)
    assert len(with_tiles.images()) == 2 and not without.images()

    def row_labels(canvas: RecordingCanvas) -> set[str | None]:
        # The team rows: left of the pips and above the play strip. The spot ("CIN 38") also names a club.
        return {op.text for op in canvas.texts() if op.x is not None and op.y is not None and op.x < 20 and op.y < 40}

    assert row_labels(without) == {"PIT", "CIN"}
    assert not row_labels(with_tiles)  # the logo names the club


# How each board names a kickoff, a size smaller than its down line: the single's 23px column can't
# take KICKOFF even then, so it says KICK.
_KICKOFF_WITH_SPOT = {
    PanelProfile.QUAD_128X64: "KICKOFF",
    PanelProfile.STACK_64X64: "KICKOFF",
    PanelProfile.SINGLE_64X32: "KICK",
}
_KICKOFF_ALONE = _KICKOFF_WITH_SPOT


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_kickoff_names_itself_in_the_downs_place_with_the_spot_its_kicked_from(profile: PanelProfile) -> None:
    state, _, _ = STATES["kickoff"]
    texts = _texts(state, profile)
    assert _KICKOFF_WITH_SPOT[profile] in texts and "35" in texts
    assert "&" not in texts


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_kickoff_whose_kicker_is_unknown_still_names_itself(profile: PanelProfile) -> None:
    toss = FootballGameState(period=5, clock_seconds=600, away_score=20, home_score=20, set_piece=SetPiece.KICKOFF)
    texts = _texts(toss, profile)
    assert _KICKOFF_ALONE[profile] in texts and "35" not in texts


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_the_final_says_so_and_names_overtime(profile: PanelProfile) -> None:
    final = "F" if profile is PanelProfile.SINGLE_64X32 else "FINAL"  # the single's, as NBA's, a big F
    state, _, _ = STATES["final"]
    assert final in _texts(state, profile)
    overtime = FootballGameState(
        period=5, clock_seconds=0, away_score=23, home_score=20, interval=FootballInterval.FINAL
    )
    named = ["FINAL/OT"] if profile is PanelProfile.STACK_64X64 else [final, "OT"]  # the stack's on one line
    assert _texts(overtime, profile)[-len(named) :] == named


_HALF = FootballGameState(
    period=2,
    clock_seconds=0,
    away_score=3,
    home_score=24,
    interval=FootballInterval.HALFTIME,
    receiving=HomeAway.AWAY,  # the second half's receiver
    challenges=TeamChallenges(away=2, home=1),  # they last the game; the timeouts start over, so none show
)
_HALF_METER = WinProbability(home=97.0, away=3.0)


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_halftime_hold_counts_down_with_a_blinking_colon(profile: PanelProfile) -> None:
    lit = " ".join(_texts(_HALF, profile, break_ends_at=T + timedelta(seconds=754.7)))
    dark = " ".join(_texts(_HALF, profile, break_ends_at=T + timedelta(seconds=754.3)))
    assert "HALF" in lit and "12:35" in lit  # the colon lit for the first half of each second
    assert "12 35" in dark and "12:35" not in dark  # and dark for the second, the digits held still
    done = " ".join(_texts(_HALF, profile, break_ends_at=T - timedelta(seconds=1)))
    assert "TIME" in done  # past its end: plain halftime again


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_golden_halftime_countdown(profile: PanelProfile) -> None:
    width, height = geometry_for(profile).size
    canvas = PillowCanvas(width, height)
    card = live_football_card(_HALF, break_ends_at=T + timedelta(seconds=754.7), win_probability=_HALF_METER)
    LiveFootballRenderer().render(card, RenderContext(profile=profile, now=T, logos=LOGOS), canvas)
    _assert_matches_golden(canvas.image(), f"live_football_halftime_countdown_{profile.to_json_value()}.png")


def _lanes(up: float) -> LaneFrame:
    """A frame of a card that has been on the board ``up`` seconds, by the board's lane clock."""
    clock = LaneClock()
    clock.frame("card", MonotonicTime(0.0)).commit()
    return clock.frame("card", MonotonicTime(up))


def _context(profile: PanelProfile, up: float | None = None, *, logos: LogoStore | None = None) -> RenderContext:
    """The render context, its lane clock ``up`` seconds into the card's time, or none (the render clock's turn)."""
    marquee = Marquee(clock=_lanes(up)) if up is not None else Marquee()
    return RenderContext(profile=profile, now=T, logos=logos, marquee=marquee)


def _ops(
    state: FootballGameState, profile: PanelProfile, *, up: float | None = None, **card: object
) -> RecordingCanvas:
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    built = live_football_card(state, **card)  # type: ignore[arg-type]
    LiveFootballRenderer().render(built, _context(profile, up), canvas)
    return canvas


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_halftime_keeps_the_challenges_and_the_meter_but_not_the_timeouts(profile: PanelProfile) -> None:
    fills = {op.color for op in _ops(_HALF, profile, win_probability=_HALF_METER).rects()}
    bare = {op.color for op in _ops(dataclasses.replace(_HALF, challenges=None), profile).rects()}
    assert RED in fills - bare  # the challenge pips
    assert YELLOW not in fills  # no timeouts over the break (and no red zone)


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_final_fills_the_winners_meter_and_dims_the_loser(profile: PanelProfile) -> None:
    state, _, _ = STATES["final"]  # PIT 27, CIN 24
    canvas = _ops(state, profile, win_probability=WinProbability(home=80.0, away=20.0))  # the market is moot now
    scores = {op.text: op.color for op in canvas.texts() if op.text in ("27", "24")}
    assert scores == {"27": WHITE, "24": LOSER}
    settled = _ops(state, profile, win_probability=WinProbability(home=0.0, away=100.0))
    assert canvas.rects() == settled.rects()  # the meter reads the result, not the market


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_final_names_each_club_over_its_record_the_loser_dimmed(profile: PanelProfile) -> None:
    state, _, _ = STATES["final"]  # PIT 27, CIN 24
    drawn = {op.text: op for op in _ops(state, profile, records=FINAL_RECORDS).texts()}
    codes, records = (drawn["PIT"], drawn["CIN"]), (drawn["10-5"], drawn["9-6"])
    assert [op.color for op in codes] == [WHITE, LOSER] and [op.color for op in records] == [YELLOW, DIM_YELLOW]
    for code, record in zip(codes, records):  # the record under its club's code, flush with it
        assert record.x == code.x and record.y > code.y


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_final_whose_record_isn_t_known_names_its_club_alone_in_the_same_place(profile: PanelProfile) -> None:
    state, _, _ = STATES["final"]
    known = _ops(state, profile, records=FINAL_RECORDS).texts()
    half = _ops(state, profile, records=BySide(FINAL_RECORDS.away, None)).texts()
    none = _ops(state, profile).texts()
    assert [op for op in half if op.text != "10-5"] == [op for op in none] == [op for op in known if "-" not in op.text]
    assert "10-5" in {op.text for op in half}


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_final_s_bar_names_its_club_where_a_tile_s_does(profile: PanelProfile) -> None:
    state, _, _ = STATES["final"]
    width, height = geometry_for(profile).size
    places, images = [], []
    for logos in (LOGOS, None):  # tiles, then the bare color bars no tile store leaves
        canvas = RecordingCanvas(width, height)
        card = live_football_card(state, records=FINAL_RECORDS)
        LiveFootballRenderer().render(card, RenderContext(profile=profile, now=T, logos=logos), canvas)
        places.append([(op.x, op.y, op.text) for op in canvas.texts() if op.text in ("PIT", "CIN", "10-5", "9-6")])
        images.append(len(canvas.images()))
    assert len(places[0]) == 4 and places[0] == places[1]  # and no second code where a live card's bar puts one
    assert images[1] == 0  # the bars


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_tie_dims_neither_side_and_splits_the_meter(profile: PanelProfile) -> None:
    tie = FootballGameState(period=5, clock_seconds=0, away_score=20, home_score=20, interval=FootballInterval.FINAL)
    canvas = _ops(tie, profile, records=BySide(FootballRecord(wins=9, losses=5, ties=1), FINAL_RECORDS.home))
    assert {op.color for op in canvas.texts() if op.text in ("20", "PIT", "CIN")} == {WHITE}
    assert {op.color for op in canvas.texts() if "-" in op.text} == {YELLOW}
    assert canvas.rects() == _ops(tie, profile, win_probability=WinProbability(home=50.0, away=50.0)).rects()


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_kickoff_label_is_a_size_down_on_the_down_lines_bottom_row(profile: PanelProfile) -> None:
    state, _, _ = STATES["kickoff"]
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    LiveFootballRenderer().render(live_football_card(state), RenderContext(profile=profile, now=T), canvas)
    label = next(op for op in canvas.texts() if op.text in ("KICKOFF", "KICK"))
    down_face = {PanelProfile.QUAD_128X64: "8x13", PanelProfile.STACK_64X64: "5x7", PanelProfile.SINGLE_64X32: "4x6"}
    smaller = {"8x13": "6x10", "5x7": "4x6", "4x6": "tom-thumb"}[down_face[profile]]
    assert label.font == smaller


_SIZE_DOWN_FACE = {
    PanelProfile.QUAD_128X64: "6x10",
    PanelProfile.STACK_64X64: "4x6",
    PanelProfile.SINGLE_64X32: "tom-thumb",
}
_TRIES = {"try_extra_point": "PAT", "try_two_point": "2PT", "try_unknown": "TRY"}


@pytest.mark.parametrize("profile", ALL_PROFILES)
@pytest.mark.parametrize(("name", "label"), list(_TRIES.items()))
def test_a_try_names_its_kind_in_the_downs_place_a_size_down(profile: PanelProfile, name: str, label: str) -> None:
    state, _, _ = STATES[name]
    canvas = _ops(state, profile)
    texts = [op.text for op in canvas.texts() if op.text]
    assert label in texts and "&" not in texts
    if state.yards_to_goal is not None:
        assert str(state.yards_to_goal) in texts
    assert next(op for op in canvas.texts() if op.text == label).font == _SIZE_DOWN_FACE[profile]


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_trys_ball_sits_with_the_side_that_scored(profile: PanelProfile) -> None:
    home = STATES["try_extra_point"][0]

    def rows(state: FootballGameState) -> list[int]:
        return [op.y for op in _ops(state, profile).ops if op.op == "set_pixel" and op.color == BALL]

    away = rows(dataclasses.replace(home, possession=A))
    assert away and rows(home) and min(rows(home)) > max(away)  # the away row is the upper one


# --- what's next at a break that a kickoff ends --------------------------------------------------------------

_SUFFIXES = {"st", "nd", "rd", "th"}
_REGULATION_END = FootballGameState(
    period=4, clock_seconds=0, away_score=20, home_score=20, interval=FootballInterval.END_OF_QUARTER
)
# What each board says under its label in each of the board's 3 s turns, PIT receiving the second half: the quad's
# strip takes two lines, and the single's column two short ones; the stack's band has room for one, which its words
# take by turns.
_RECEIVER = {
    PanelProfile.QUAD_128X64: (("PIT RECEIVES", "SECOND HALF KICK"),) * 2,
    PanelProfile.STACK_64X64: (("PIT RECEIVES",), ("2ND HALF KICK",)),
    PanelProfile.SINGLE_64X32: (("PIT", "RECV"),) * 2,
}
# And with overtime next: the stack's line holds it whole, so it doesn't turn.
_TOSS = {
    PanelProfile.QUAD_128X64: ("OVERTIME", "COIN TOSS"),
    PanelProfile.STACK_64X64: ("OT COIN TOSS",),
    PanelProfile.SINGLE_64X32: ("OT", "NEXT"),
}
_TURNS = (0.0, 3.0)  # a moment in each of the board's two 3 s turns
# Where what's next may sit, left, right and top: below the team block on the quad (its strip) and the stack (its
# band), and in the single's right-hand column.
_NEXT_LANE = {
    PanelProfile.QUAD_128X64: (0, 128, 40),
    PanelProfile.STACK_64X64: (0, 64, 42),
    PanelProfile.SINGLE_64X32: (41, 64, 0),
}


def _next_ops(canvas: RecordingCanvas, profile: PanelProfile) -> list[DrawOp]:
    left, _, top = _NEXT_LANE[profile]
    return [op for op in canvas.texts() if op.color == WHITE and op.x >= left and op.y >= top]


def _white_lines(canvas: RecordingCanvas, profile: PanelProfile) -> list[str]:
    return [op.text for op in _next_ops(canvas, profile)]


def _balls(canvas: RecordingCanvas) -> int:
    return sum(op.color == BALL for op in canvas.ops if op.op == "set_pixel")


def _ink(op: DrawOp) -> tuple[int, int, int]:
    """The first and last columns a text op's ink reaches, and the row past its cell's last."""
    rows = rasterize(op.font, op.text)
    inked = [column for column in range(len(rows[0])) if any(row[column] for row in rows)]
    return op.x + inked[0], op.x + inked[-1], op.y + len(rows)


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_halftime_names_the_second_halfs_receiver_instead_of_drawing_a_ball(profile: PanelProfile) -> None:
    for up, received in zip(_TURNS, _RECEIVER[profile]):
        canvas = _ops(_HALF, profile, up=up)
        assert _white_lines(canvas, profile) == list(received)
        assert _balls(canvas) == 0
        assert len({op.font for op in _next_ops(canvas, profile)}) == 1  # one face for the whole of it
    assert "HALF" in " ".join(_texts(_HALF, profile))  # the label stays
    assert _balls(_ops(STATES["drive"][0], profile)) > 0  # in play, the ball still shows


@pytest.mark.parametrize(
    ("up", "line"),
    [
        (0.0, "PIT RECEIVES"),
        (2.9, "PIT RECEIVES"),
        (3.0, "2ND HALF KICK"),
        (5.9, "2ND HALF KICK"),
        (6.0, "PIT RECEIVES"),
    ],
)
def test_the_stacks_line_takes_turns_every_3_s_of_the_cards_time_on_the_board(up: float, line: str) -> None:
    stack = PanelProfile.STACK_64X64
    assert _white_lines(_ops(_HALF, stack, up=up), stack) == [line]
    assert _white_lines(_ops(_REGULATION_END, stack, up=up), stack) == ["OT COIN TOSS"]  # whole in one line


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_the_end_of_a_tied_regulation_says_overtimes_coin_toss_comes_next(profile: PanelProfile) -> None:
    for up in _TURNS:
        assert _white_lines(_ops(_REGULATION_END, profile, up=up), profile) == list(_TOSS[profile])
    assert "END" in " ".join(_texts(_REGULATION_END, profile))
    decided = dataclasses.replace(_REGULATION_END, home_score=23)  # the final comes next, not overtime
    assert _white_lines(_ops(decided, profile), profile) == []


def _end_label(ended: str) -> str:
    """An end-of label's words, run together: the stack sets them side by side, the others stacked, and a period's
    suffix is drawn apart from its number (where each goes: `tests.test_renderer_football_interlace`)."""
    return f"END{ended}"


def _label(state: FootballGameState, profile: PanelProfile) -> str:
    return "".join(op.text for op in _ops(state, profile).texts() if op.color == YELLOW).replace(" ", "")


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_the_end_of_a_tied_regulation_is_labeled_regulations_end(profile: PanelProfile) -> None:
    assert _label(_REGULATION_END, profile) == _end_label("REG")
    decided = dataclasses.replace(_REGULATION_END, home_score=23)  # not overtime's lead-in: the quarter's end
    assert _label(decided, profile) == _end_label("4th")


@pytest.mark.parametrize("profile", ALL_PROFILES)
@pytest.mark.parametrize(("period", "named"), [(5, "OT"), (6, "2OT")])
def test_a_tied_overtime_periods_end_still_names_its_overtime(profile: PanelProfile, period: int, named: str) -> None:
    tied = dataclasses.replace(_REGULATION_END, period=period)
    assert _label(tied, profile) == _end_label(named)
    assert _white_lines(_ops(tied, profile), profile) == []  # the next overtime carries on: no toss


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_halftime_whose_receiver_isnt_known_shows_its_label_alone_as_before(profile: PanelProfile) -> None:
    unknown = dataclasses.replace(_HALF, receiving=None)
    assert _white_lines(_ops(unknown, profile), profile) == []
    quarter = FootballGameState(
        period=1, clock_seconds=0, away_score=7, home_score=0, interval=FootballInterval.END_OF_QUARTER
    )

    def label_rows(state: FootballGameState) -> set[int]:  # each line's row; a raised suffix sits off its line's
        return {op.y for op in _ops(state, profile).texts() if op.color == YELLOW and op.text not in _SUFFIXES}

    assert label_rows(unknown) == label_rows(quarter)  # where a break's label stands with nothing under it


def test_a_caption_at_halftime_keeps_the_quads_strip() -> None:
    play = PlaySummary(tone=PlayTone.SCORE, headline="FIELD GOAL GOOD", detail="C.Boswell 48 yard field goal")
    texts = _texts(_HALF, PanelProfile.QUAD_128X64, last_play=play)
    assert "FIELD GOAL GOOD" in texts and "PIT RECEIVES" not in texts


def test_whats_next_names_the_home_side_when_it_receives() -> None:
    home = dataclasses.replace(_HALF, receiving=HomeAway.HOME)
    assert next_words(nfl_game(), home, PanelProfile.QUAD_128X64) == ("CIN RECEIVES", "SECOND HALF KICK")
    assert next_words(nfl_game(), STATES["drive"][0], PanelProfile.QUAD_128X64) == ()


@pytest.mark.parametrize("profile", ALL_PROFILES)
@pytest.mark.parametrize("club", sorted(NFL_TEAMS))
def test_whats_next_fits_its_lane_for_every_club_in_pixels(profile: PanelProfile, club: str) -> None:
    """Every line's ink, in each turn, inside its lane and on the panel: ``2ND HALF KICK`` is the stack's whole 64 px
    of ink, its last letter's blank column past the edge."""
    game = nfl_game(away=club, home="CIN" if club != "CIN" else "PIT")
    left, right, _ = _NEXT_LANE[profile]
    width, height = geometry_for(profile).size
    for state in (_HALF, _REGULATION_END):
        drawn: set[str] = set()
        for up in _TURNS:
            canvas = RecordingCanvas(width, height)
            LiveFootballRenderer().render(live_football_card(state, game=game), _context(profile, up), canvas)
            for op in _next_ops(canvas, profile):
                first, last, below = _ink(op)
                assert left <= first and last < right and below <= height, op
                drawn.add(op.text)
        assert drawn == set(next_words(game, state, profile))  # every line shows, in one turn or the other


@pytest.mark.parametrize(
    "name, state, up, profiles",
    [
        ("halftime_receiver", _HALF, 0.0, ALL_PROFILES),
        ("halftime_receiver_turn2", _HALF, 3.0, (PanelProfile.STACK_64X64,)),  # the stack's line, its second turn
        ("halftime_unknown", dataclasses.replace(_HALF, receiving=None), 0.0, ALL_PROFILES),
        ("regulation_end", _REGULATION_END, 0.0, ALL_PROFILES),
    ],
)
def test_golden_whats_next_at_a_break(
    name: str, state: FootballGameState, up: float, profiles: tuple[PanelProfile, ...]
) -> None:
    meter = WinProbability(home=50.0, away=50.0) if name == "regulation_end" else _HALF_METER
    card = live_football_card(state, win_probability=meter)
    for profile in profiles:
        width, height = geometry_for(profile).size
        canvas = PillowCanvas(width, height)
        LiveFootballRenderer().render(card, _context(profile, up, logos=LOGOS), canvas)
        _assert_matches_golden(canvas.image(), f"live_football_{name}_{profile.to_json_value()}.png")


# --- allowances with no timeouts shown -----------------------------------------------------------------------

_FULL = TeamTimeouts(away=3, home=3), TeamChallenges(away=2, home=2)


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_with_no_timeouts_shown_the_challenges_take_their_place(profile: PanelProfile) -> None:
    timeouts, challenges = _FULL
    in_play = dataclasses.replace(STATES["drive"][0], timeouts=timeouts, challenges=challenges)
    half = dataclasses.replace(_HALF, challenges=challenges)  # over halftime the timeouts start over: none show

    across = profile is not PanelProfile.SINGLE_64X32  # a side's allowances lie across its row; the single's, down

    def lead(state: FootballGameState, color: RGBColor) -> int:
        """Where a kind of pip starts along the side's lane."""
        return min(op.x if across else op.y for op in _ops(state, profile).rects() if op.color == color)

    assert lead(half, RED) == lead(in_play, YELLOW) < lead(in_play, RED)


# --- an injury's caption -------------------------------------------------------------------------------------------


def _injury(headline: str, status: str) -> PlaySummary:
    """An injury's caption in the provider's shape: the headline over the player, what's hurt, and the status."""
    return PlaySummary(tone=PlayTone.ALERT, headline=headline, detail=f"Dalton Risner (Knee), {status}")


_INJURIES = {
    "injury": _injury("INJURY CIN", "questionable to return"),
    "injury_off": _injury("INJURY OFF CIN", "returned"),  # a player back in the game
}


@pytest.mark.parametrize("name", list(_INJURIES))
def test_golden_injury_caption(name: str) -> None:
    """The quad is the one board with a strip to caption an injury in."""
    state, _, win = STATES["drive"]
    canvas = PillowCanvas(128, 64)
    card = live_football_card(state, last_play=_INJURIES[name], win_probability=win)
    LiveFootballRenderer().render(card, _context(PanelProfile.QUAD_128X64, 0.0, logos=LOGOS), canvas)
    _assert_matches_golden(canvas.image(), f"live_football_{name}_quad_128x64.png")


@pytest.mark.parametrize("club", sorted(NFL_TEAMS))
def test_a_return_from_injury_fits_the_quads_strip_whole_for_every_club(club: str) -> None:
    headline = f"INJURY OFF {club}"
    canvas = _ops(STATES["drive"][0], PanelProfile.QUAD_128X64, last_play=_injury(headline, "returned"))
    (drawn,) = [op for op in canvas.texts() if op.text == headline]
    assert drawn.x == 0 and _ink(drawn)[1] < 128  # at the strip's left edge, whole: not scrolling


@pytest.mark.parametrize("profile", [PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32])
def test_the_small_boards_draw_no_injury_caption(profile: PanelProfile) -> None:
    for play in _INJURIES.values():
        assert not any("INJURY" in text for text in _texts(STATES["drive"][0], profile, last_play=play))
