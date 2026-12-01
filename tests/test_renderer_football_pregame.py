"""The NFL pregame card: goldens on each profile, and its rules for the kickoff's time, the countdown and the records."""

from __future__ import annotations

import dataclasses
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from omni.app.nfl_pipeline import PREGAME_LAYOUT
from omni.cards.base import CardId, CardKind, CardPriority, DedupeKey, DisplayTiming, ScoreboardCard
from omni.cards.football import FootballPregamePayload, ScheduledKickoff
from omni.core.colors import RGBColor
from omni.core.enum import DisplayPriority, GameStatus, League, PanelProfile, SeasonStage, Sport
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.time import DurationSeconds
from omni.domain.contest import GolfTournament, TeamGame
from omni.domain.football_records import FootballRecord, RegularSeasonRecords
from omni.panels.geometry import geometry_for
from omni.renderers.basketball_pregame import tip_lines
from omni.renderers.canvas import RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.football_pregame import FootballPregameRenderer, kickoff_countdown, kickoff_time
from omni.renderers.image import LogoStore
from omni.renderers.logo_clash import resolve_logo_variants
from omni.domain.logos import LogoVariant
from omni.renderers.pillow_canvas import PillowCanvas
from omni.renderers.registry import default_registry
from tests.football_fixtures import ALL_PROFILES, SOURCE, nfl_team

GOLDEN_DIR = Path(__file__).parent / "golden"
LOGOS = LogoStore()
DENVER = ZoneInfo("America/Denver")
QUAD, STACK, SINGLE = PanelProfile.QUAD_128X64, PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32
KICK = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)  # 1:00 PM Eastern, 11:00 AM in Denver
NOON = datetime(2026, 12, 6, 19, 0, tzinfo=timezone.utc)  # 12:00 PM in Denver
TEAL = RGBColor(50, 180, 180)
GRAY = RGBColor(120, 120, 120)
R = FootballRecord


def _game(away: str, home: str, kickoff: datetime) -> TeamGame:
    return TeamGame(
        id=LeagueScopedId(League.NFL, SOURCE, "401"),
        league=League.NFL,
        status=GameStatus.PREGAME,
        scheduled_start=kickoff,
        away=nfl_team(away),
        home=nfl_team(home),
        stage=SeasonStage.REGULAR,
    )


def _records(away: FootballRecord | None, home: FootballRecord | None, *, week: int = 12) -> RegularSeasonRecords:
    return RegularSeasonRecords(away=away, home=home, season=2026, through_week=week, snapshot="1a719294365b")


def pregame_card(
    away: str = "PIT", home: str = "CIN", *, kickoff: datetime = KICK, records: RegularSeasonRecords | None = None
) -> ScoreboardCard[FootballPregamePayload]:
    key = "nfl:nflmeta:401:pregame"
    return ScoreboardCard(
        id=CardId(key),
        kind=CardKind.PREGAME,
        contest=_game(away, home, kickoff),
        timing=DisplayTiming(
            available_at=kickoff - timedelta(minutes=90),
            min_display=DurationSeconds(8),
            max_display=DurationSeconds(8),
            expires_at=kickoff,
        ),
        priority=CardPriority(band=DisplayPriority.NORMAL, score=0.0),
        layout_support=PREGAME_LAYOUT,
        dedupe_key=DedupeKey(key),
        payload=FootballPregamePayload(kickoff=ScheduledKickoff(kickoff, SOURCE), records=records),
    )


# Each case: its card, how long before kickoff it's drawn, and whether the tiles resolve.
CASES: dict[str, tuple[ScoreboardCard[FootballPregamePayload], timedelta, bool]] = {
    "records": (
        pregame_card(records=_records(R(wins=10, losses=6, ties=1), R(wins=9, losses=8))),
        timedelta(minutes=23),
        True,
    ),
    "unknown": (pregame_card("JAX", "LAR"), timedelta(minutes=45), True),
    "noon": (
        pregame_card("CAR", "TB", kickoff=NOON, records=_records(R(wins=6, losses=5), None)),
        timedelta(hours=1, minutes=29, seconds=30),
        True,
    ),
    "two_minutes": (
        pregame_card("KC", "LV", records=_records(R(wins=11, losses=1), R(wins=2, losses=10))),
        timedelta(minutes=2),
        True,
    ),
    "clash": (
        pregame_card("DAL", "NE", records=_records(R(wins=7, losses=5), R(wins=8, losses=4))),
        timedelta(minutes=10),
        True,
    ),
    "no_tiles": (
        pregame_card("NYG", "WAS", records=_records(R(wins=3, losses=9), R(wins=7, losses=5))),
        timedelta(minutes=10),
        False,
    ),
}


def _assert_matches_golden(image: Image.Image, name: str) -> None:
    path = GOLDEN_DIR / name
    if os.environ.get("OMNI_REGEN_GOLDEN"):
        image.save(path)
        return
    assert path.exists(), f"missing golden {name}; regenerate with OMNI_REGEN_GOLDEN=1"
    expected = Image.open(path).convert("RGB")
    assert image.convert("RGB").tobytes() == expected.tobytes(), f"render differs from golden {name}"


def _context(profile: PanelProfile, now: datetime, *, logos: bool = True) -> RenderContext:
    return RenderContext(profile=profile, now=now, timezone=DENVER, logos=LOGOS if logos else None)


@pytest.mark.parametrize("case", list(CASES))
@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_golden_image_per_case_and_profile(case: str, profile: PanelProfile) -> None:
    card, before, tiles = CASES[case]
    width, height = geometry_for(profile).size
    canvas = PillowCanvas(width, height)
    FootballPregameRenderer().render(card, _context(profile, card.payload.kickoff.at - before, logos=tiles), canvas)
    _assert_matches_golden(canvas.image(), f"football_pregame_{case}_{profile.to_json_value()}.png")


def _ops(card: ScoreboardCard[FootballPregamePayload], profile: PanelProfile, now: datetime) -> RecordingCanvas:
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    FootballPregameRenderer().render(card, _context(profile, now), canvas)
    return canvas


def _texts(card: ScoreboardCard[FootballPregamePayload], profile: PanelProfile, now: datetime) -> list[str]:
    return [op.text for op in _ops(card, profile, now).texts()]


# --- the kickoff ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "before, countdown",
    [
        (timedelta(hours=1, minutes=30), "1h 30m"),
        (timedelta(hours=1, minutes=29, seconds=59), "1h 29m"),
        (timedelta(hours=1), "1h 0m"),
        (timedelta(minutes=59, seconds=59), "59m"),
        (timedelta(minutes=23), "23m"),
        (timedelta(minutes=2), "2m"),
        (timedelta(minutes=1), "1m"),
        (timedelta(seconds=59), "SOON"),  # inside a minute
        (timedelta(seconds=8), "SOON"),  # its last turn's start
    ],
)
def test_the_countdown_counts_whole_minutes_to_kickoff_as_nba_s_tip_does(before: timedelta, countdown: str) -> None:
    assert kickoff_countdown(KICK - before, KICK) == countdown
    assert tip_lines(KICK - before, KICK, DENVER).lower.text == countdown  # the family's one format


@pytest.mark.parametrize(
    "kickoff, zone, full, compact",
    [
        (datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc), DENVER, "11:00 AM", "11:00A"),
        (datetime(2026, 12, 6, 19, 0, tzinfo=timezone.utc), DENVER, "12:00 PM", "12:00P"),  # noon
        (datetime(2026, 12, 8, 7, 15, tzinfo=timezone.utc), DENVER, "12:15 AM", "12:15A"),  # just past midnight
        (datetime(2026, 12, 7, 1, 20, tzinfo=timezone.utc), ZoneInfo("America/New_York"), "8:20 PM", "8:20P"),
        (datetime(2026, 12, 7, 1, 20, tzinfo=timezone.utc), ZoneInfo("America/Los_Angeles"), "5:20 PM", "5:20P"),
        (datetime(2026, 10, 25, 17, 0, tzinfo=timezone.utc), DENVER, "11:00 AM", "11:00A"),  # 1 PM EDT: daylight time
        (datetime(2026, 11, 8, 18, 0, tzinfo=timezone.utc), DENVER, "11:00 AM", "11:00A"),  # 1 PM EST: standard time
        (datetime(2026, 11, 8, 18, 0, tzinfo=timezone.utc), ZoneInfo("America/Phoenix"), "11:00 AM", "11:00A"),
        (datetime(2026, 10, 25, 17, 0, tzinfo=timezone.utc), ZoneInfo("America/Phoenix"), "10:00 AM", "10:00A"),
    ],
)
def test_the_kickoff_reads_in_the_viewer_s_zone_across_daylight_time(
    kickoff: datetime, zone: ZoneInfo, full: str, compact: str
) -> None:
    assert kickoff_time(kickoff, zone) == full
    assert kickoff_time(kickoff, zone, compact=True) == compact


_LABELS = {
    QUAD: ["KICKOFF", "11:00", "AM", "23m"],
    STACK: ["KICK", "11:00", "AM", "23m"],
    SINGLE: ["KICK", "11:00A", "23m"],
}


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_each_board_labels_the_kickoff_then_its_time_and_the_countdown(profile: PanelProfile) -> None:
    texts = _texts(pregame_card(), profile, KICK - timedelta(minutes=23))
    assert [text for text in texts if text in _LABELS[profile]] == _LABELS[profile]


def test_the_stack_takes_a_narrow_space_after_kick_for_a_two_digit_hour_so_it_fits() -> None:
    def label_gap(kickoff: datetime) -> int:
        ops = {op.text: op for op in _ops(pregame_card(kickoff=kickoff), STACK, kickoff - timedelta(minutes=5)).texts()}
        clock = next(op for text, op in ops.items() if ":" in text)
        return clock.x - (ops["KICK"].x + 20)

    one_digit = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)  # 9:00 AM in Denver
    assert (label_gap(one_digit), label_gap(NOON)) == (5, 3)
    for kickoff in (one_digit, NOON):
        ops = _ops(pregame_card(kickoff=kickoff), STACK, kickoff - timedelta(minutes=5)).texts()
        assert (
            min(op.x for op in ops if op.y == 45) >= 1 and max(op.x + 10 for op in ops if op.text in ("AM", "PM")) <= 63
        )


# --- the records ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_records_show_in_teal_and_an_unverified_one_as_a_gray_dash_never_0_0(profile: PanelProfile) -> None:
    card = pregame_card(records=_records(R(wins=10, losses=6, ties=1), None))
    ops = _ops(card, profile, KICK - timedelta(minutes=23)).texts()
    shown = {op.text: op.color for op in ops}
    assert shown["10-6-1"] == TEAL and shown["--"] == GRAY
    unknown = [op.text for op in _ops(pregame_card(), profile, KICK - timedelta(minutes=23)).texts()]
    assert unknown.count("--") == 2 and not any(text.startswith("0-0") for text in unknown)
    assert shown["PIT"] == shown["CIN"] == RGBColor(255, 255, 255)  # a club's code is white; a score never teal


def test_only_the_quad_names_the_week_the_records_run_through() -> None:
    card = pregame_card(records=_records(R(wins=9, losses=8), R(wins=8, losses=9), week=12))
    assert "THRU W12" in _texts(card, QUAD, KICK - timedelta(minutes=5))
    assert all("THRU" not in text for profile in (STACK, SINGLE) for text in _texts(card, profile, KICK))
    assert "THRU W12" not in _texts(pregame_card(), QUAD, KICK)  # no records, no week


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_the_widest_codes_and_records_keep_their_lanes(profile: PanelProfile) -> None:
    """Three-letter codes and six-character records stay left of the kickoff: before x=64 on the quad's lane, x=32
    on the single, and on the board on the stack."""
    card = pregame_card(
        "JAX", "WAS", kickoff=NOON, records=_records(R(wins=10, losses=6, ties=1), R(wins=11, losses=5, ties=1))
    )
    ops = _ops(card, profile, NOON - timedelta(hours=1, minutes=29)).texts()
    left = {QUAD: 64, STACK: 64, SINGLE: 32}[profile]
    cell = {QUAD: 6, STACK: 6, SINGLE: 4}[profile]
    records = [op for op in ops if op.text in ("10-6-1", "11-5-1")]
    assert len(records) == 2 and all(op.x + cell * len(op.text) <= left for op in records)
    codes = [op for op in ops if op.text in ("JAX", "WAS")]
    assert all(op.x + 6 * len(op.text) <= left for op in codes)


# --- the marks -----------------------------------------------------------------------------------------------------


def test_a_clash_keeps_home_on_its_primary_and_switches_away() -> None:
    dallas, patriots = nfl_team("DAL"), nfl_team("NE")
    assert resolve_logo_variants(dallas, patriots).away is LogoVariant.ALT
    assert resolve_logo_variants(dallas, patriots).home is LogoVariant.BASE
    images = _ops(pregame_card("DAL", "NE"), QUAD, KICK).images()
    assert len(images) == 2


def test_tiles_draw_on_the_quad_and_the_stack_but_never_on_the_single() -> None:
    now = KICK - timedelta(minutes=5)
    assert len(_ops(pregame_card(), QUAD, now).images()) == len(_ops(pregame_card(), STACK, now).images()) == 2
    single = _ops(pregame_card(), SINGLE, now)
    assert single.images() == [] and len(single.rects()) == 2  # two 2 px color bars


def test_without_tiles_each_club_is_a_color_bar_beside_its_code() -> None:
    width, height = geometry_for(QUAD).size
    canvas = RecordingCanvas(width, height)
    FootballPregameRenderer().render(pregame_card(), _context(QUAD, KICK, logos=False), canvas)
    assert canvas.images() == [] and len(canvas.rects()) == 2
    assert {"PIT", "CIN"} <= {op.text for op in canvas.texts()}


# --- the contract --------------------------------------------------------------------------------------------------


def test_the_registry_draws_football_s_pregame_with_this_renderer_on_every_profile() -> None:
    card = pregame_card()
    assert isinstance(default_registry().renderer_for(card), FootballPregameRenderer)
    assert card.league.sport is Sport.FOOTBALL
    assert PREGAME_LAYOUT.profiles == frozenset(ALL_PROFILES) == FootballPregameRenderer.supported_profiles
    for profile in ALL_PROFILES:
        width, height = geometry_for(profile).size
        default_registry().render(card, _context(profile, KICK), PillowCanvas(width, height))


def test_the_payload_carries_the_kickoff_and_records_and_nothing_a_bet_or_a_table_would() -> None:
    fields = {field.name for field in dataclasses.fields(FootballPregamePayload)}
    assert fields == {"kickoff", "records"}  # no spread, moneyline, standing, broadcast or period
    with pytest.raises(ValueError, match="timezone-aware"):
        ScheduledKickoff(KICK.replace(tzinfo=None), SourceRef("nflmeta"))


def test_a_pregame_card_needs_a_team_game() -> None:
    tournament = GolfTournament(
        id=LeagueScopedId(League.PGA, SourceRef("datagolf"), "t"),
        league=League.PGA,
        status=GameStatus.SCHEDULED,
        scheduled_start=KICK,
        tournament_name="Open",
    )
    card = dataclasses.replace(pregame_card(), contest=tournament)
    with pytest.raises(TypeError, match="TeamGame"):
        FootballPregameRenderer().render(card, _context(QUAD, KICK), RecordingCanvas(128, 64))
