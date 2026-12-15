"""The NBA logo palette: complete, matches the committed tiles, and keeps every matchup apart."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from itertools import permutations
from pathlib import Path

import pytest

from omni.core.colors import RGBColor
from omni.core.enum import PanelProfile
from omni.domain.logos import LogoSource, LogoSurface, LogoVariant
from omni.domain.teams import Team
from omni.providers.nba_palette import FREED_BASE_METER_COLOR, LOGO_ALT_COLOR, LOGO_BASE_COLOR
from omni.providers.nba_teams import NBA_TEAMS, NbaTeamRegistry
from omni.renderers.image import LogoImage, LogoStore
from omni.renderers.logo_clash import MatchupLogoVariants, clash_metric, logo_background, resolve_logo_variants
from omni.renderers.visual_treatment import (
    DEFAULT_CONTRAST_POLICY,
    MarkTreatment,
    resolve_bar_colors,
    resolve_matchup_treatment,
)

_FLOOR = 25.0  # delta_e below which two backgrounds blur together on a small panel
_FLOOR_DE2000 = 20.0  # delta_e_2000 below which two backgrounds blur together, whatever CIE76 says
_CLUBS = sorted(NBA_TEAMS)
_REGISTRY = NbaTeamRegistry.default()
_BLACK = RGBColor(0, 0, 0)
_WHITE = RGBColor(255, 255, 255)
_RAW = Path(__file__).resolve().parents[1] / "assets" / "raw" / "nba"


def _tile(abbreviation: str, suffix: str = "") -> LogoImage:
    key = abbreviation.lower()
    return LogoImage.from_png(f"assets/logos/nba/{key}{suffix}.png", key=f"nba/{key}{suffix}")


def test_both_palettes_cover_every_club() -> None:
    assert set(LOGO_BASE_COLOR) == set(NBA_TEAMS)
    assert set(LOGO_ALT_COLOR) == set(NBA_TEAMS)
    assert set(FREED_BASE_METER_COLOR) <= set(NBA_TEAMS)


@pytest.mark.parametrize("abbreviation", _CLUBS)
def test_palette_matches_the_committed_tiles(abbreviation: str) -> None:
    # The color a club's tile actually renders on must equal its palette entry: the guard that
    # keeps the runtime maps and the committed art from drifting apart.
    assert _tile(abbreviation).pixel(0, 0).delta_e(LOGO_BASE_COLOR[abbreviation]) < 5
    assert _tile(abbreviation, "-alt").pixel(0, 0).delta_e(LOGO_ALT_COLOR[abbreviation]) < 5


@pytest.mark.parametrize("abbreviation", _CLUBS)
def test_base_and_alt_are_distinct(abbreviation: str) -> None:
    base, alt = LOGO_BASE_COLOR[abbreviation], LOGO_ALT_COLOR[abbreviation]
    assert base.delta_e(alt) >= _FLOOR, f"{abbreviation}: base/alt only {base.delta_e(alt):.0f} apart"
    assert base.delta_e_2000(alt) >= _FLOOR_DE2000, f"{abbreviation}: base/alt only {base.delta_e_2000(alt):.0f} apart"


@pytest.mark.parametrize("abbreviation", _CLUBS)
def test_every_club_has_20x20_base_and_alt_tiles(abbreviation: str) -> None:
    for suffix in ("", "-alt"):
        tile = _tile(abbreviation, suffix)
        assert (tile.width, tile.height) == (20, 20)


def test_every_meter_color_value_lifts_to_legibility_on_black() -> None:
    floor = DEFAULT_CONTRAST_POLICY.min_contrast
    for palette in (LOGO_BASE_COLOR, LOGO_ALT_COLOR, FREED_BASE_METER_COLOR):
        for abbreviation, color in palette.items():
            if color == _BLACK:
                continue  # a black background is never spent on a meter; the meter goes white instead
            lifted = DEFAULT_CONTRAST_POLICY.lift(color)
            assert lifted.contrast_ratio(_BLACK) >= floor, f"{abbreviation} {color} did not lift"


def _count(tile: LogoImage, wanted: Callable[[RGBColor], bool]) -> int:
    return sum(1 for p in tile.pixels if wanted(p))


def _light(p: RGBColor) -> bool:
    return min(p.r, p.g, p.b) > 120


@pytest.mark.parametrize("abbreviation", ["HOU", "MIL", "TOR"])
def test_a_mark_drawn_in_its_own_background_color_was_recolored_to_show(abbreviation: str) -> None:
    # The Rockets' red R, the Bucks' green buck and the Raptors' red claws would each vanish into the
    # base tile they sit on; each is recolored light.
    assert _count(_tile(abbreviation), _light) >= 40


def _silver(p: RGBColor) -> bool:
    return 130 < p.r < 200 and abs(p.r - p.g) < 15 and abs(p.g - p.b) < 15


def _gold(p: RGBColor) -> bool:
    return p.r > 200 and p.g > 150 and p.b < 100


def test_the_pacers_base_strokes_its_navy_p_silver_around_the_gold_ball() -> None:
    # The P is drawn in the base's own navy, so a silver stroke outlines it there. Nothing on the tile
    # is white: the gold ball sits on the navy P, never on a white one.
    tile = _tile("IND")
    assert _count(tile, _silver) >= 35
    assert _count(tile, _gold) >= 18
    assert _count(tile, lambda p: min(p.r, p.g, p.b) > 200) == 0


def test_the_pacers_alt_shows_the_same_stroked_p_and_gold_ball_on_white() -> None:
    tile = _tile("IND", "-alt")
    assert tile.pixel(0, 0) == _WHITE
    assert _count(tile, lambda p: p.delta_e(LOGO_BASE_COLOR["IND"]) < 12) >= 30  # the navy P
    assert _count(tile, _silver) >= 35  # its silver stroke
    assert _count(tile, _gold) >= 18  # the ball


@pytest.mark.parametrize("suffix", ["", "-alt"])
def test_the_grizzly_sits_a_pixel_low_with_field_still_below_it(suffix: str) -> None:
    tile = _tile("MEM", suffix)
    field = tile.pixel(0, 0)
    clear = [all(tile.pixel(x, y) == field for x in range(tile.width)) for y in range(tile.height)]
    assert clear[:3] == [True, True, False]  # two rows of field above, then the mark
    assert clear[-1]  # and a row of field still below it: nothing clipped


@pytest.mark.parametrize("abbreviation", ["PHI", "UTA"])
def test_a_dark_base_shows_the_mark_drawn_for_dark_backgrounds(abbreviation: str) -> None:
    # The 76ers' blue 6 and the Jazz's purple note vanish on their base; the dark-surface mark draws
    # them white.
    assert _count(_tile(abbreviation), _light) >= 40


def test_a_mark_drawn_in_its_alt_color_was_recolored_to_show() -> None:
    # The 76ers' red 7 goes white on the red alt, beside the white 6.
    assert _count(_tile("PHI", "-alt"), _light) >= 90
    # The Jazz keep their purple note on sky blue, where the white one would blur.
    assert _count(_tile("UTA", "-alt"), lambda p: p.b > p.g + 30 and p.r < 90 and p.b < 160) >= 30


def test_the_suns_alt_strokes_the_sun_ball_in_purple_on_white() -> None:
    tile = _tile("PHX", "-alt")
    assert _count(tile, lambda p: p.r > 200 and 60 < p.g < 160 and p.b < 80) >= 25  # the orange ball, as drawn
    assert _count(tile, lambda p: p.b > p.g + 20 and p.r < 170 and p.g < 150) >= 40  # the purple stroke


def test_the_bulls_base_strokes_the_bull_black() -> None:
    # The bull's red melts into the red tile; a black stroke keeps its silhouette.
    assert _count(_tile("CHI"), lambda p: max(p.r, p.g, p.b) < 50) >= 25


def test_the_cavaliers_alt_shows_the_bases_c_on_white() -> None:
    tile = _tile("CLE", "-alt")
    assert _count(tile, lambda p: 90 < p.r < 180 and p.g < 60 and p.b < 90) >= 35  # the maroon C
    assert _count(tile, lambda p: p.r > 150 and 110 < p.g < 190 and p.b < 130) >= 25  # its gold bevel


def test_the_magic_ball_shows_on_its_blue_base() -> None:
    # Its blue ball, the base's own blue, takes the mark's navy instead.
    assert _count(_tile("ORL"), lambda p: max(p.r, p.g, p.b) < 60) >= 12


def test_the_heat_ball_shows_on_its_alt() -> None:
    # The red ball would melt into the table's red; the alt is the club's yellow instead.
    assert _count(_tile("MIA", "-alt"), lambda p: p.r > 100 and p.g < 60) >= 40


def test_the_hornet_shows_teal_on_its_purple_base_and_purple_on_its_teal_alt() -> None:
    # On the base the mark's purple and teal trade places, so the hornet reads teal on the purple tile
    # (drawn as is, about a dozen of its pixels are teal); on the teal alt it keeps the purple it is drawn in.
    purple, teal = LOGO_BASE_COLOR["CHA"], LOGO_ALT_COLOR["CHA"]
    assert (purple, teal) == (RGBColor(29, 17, 96), RGBColor(0, 120, 140))
    assert _count(_tile("CHA"), lambda p: p.r < 60 and p.g > 80 and p.b > 100) >= 40
    assert _count(_tile("CHA", "-alt"), lambda p: max(p.r, p.g, p.b) < 110 and p.delta_e(teal) >= _FLOOR) >= 30


_HAND_PICKED = {"CHA"}
_EXPECTED_SOURCE = {"BOS": LogoSource.ESPN, "CHA": LogoSource.CURATED}


def test_every_clubs_cached_marks_are_recorded_with_their_source() -> None:
    manifest = json.loads(_RAW.joinpath("manifest.json").read_text())
    table = manifest["_color_table"]
    assert "Module:Sports_color/basketball&oldid=" in table["url"] and table["license"].startswith("CC BY-SA 4.0")
    for abbreviation in _CLUBS:
        sources = manifest[abbreviation]["sources"]
        if abbreviation in _HAND_PICKED:
            # One alternate mark for both tiles, cached as a PNG whatever format it was fetched in.
            assert set(sources) == {"alternate.png"}, abbreviation
            assert _RAW.joinpath(abbreviation.lower(), "alternate.png").read_bytes().startswith(b"\x89PNG")
        else:
            stems = {name.rsplit(".", 1)[0] for name in sources}
            assert stems == {f"primary_{surface.value}" for surface in LogoSurface}, abbreviation
        for name, entry in sources.items():
            data = _RAW.joinpath(abbreviation.lower(), name).read_bytes()
            assert hashlib.sha256(data).hexdigest() == entry["sha256"], (abbreviation, name)
            assert LogoSource(entry["source"]) is _EXPECTED_SOURCE.get(abbreviation, LogoSource.NBA_CDN), abbreviation


def test_identical_bases_switch_the_away_side_and_leave_home_on_its_primary() -> None:
    # The 76ers and the Pistons share a royal blue: the visitor shows its red alt either way round.
    phi, det = _REGISTRY.resolve("PHI"), _REGISTRY.resolve("DET")
    assert resolve_logo_variants(phi, det) == MatchupLogoVariants(LogoVariant.ALT, LogoVariant.BASE)
    assert resolve_logo_variants(det, phi) == MatchupLogoVariants(LogoVariant.ALT, LogoVariant.BASE)
    # Two black bases clash the same way.
    mia, por = _REGISTRY.resolve("MIA"), _REGISTRY.resolve("POR")
    assert resolve_logo_variants(mia, por) == MatchupLogoVariants(LogoVariant.ALT, LogoVariant.BASE)


def test_distinct_bases_both_stay_on_base() -> None:
    lal, bos = _REGISTRY.resolve("LAL"), _REGISTRY.resolve("BOS")
    assert resolve_logo_variants(lal, bos) == MatchupLogoVariants(LogoVariant.BASE, LogoVariant.BASE)


_TEAMS = [_REGISTRY.resolve(abbreviation) for abbreviation in _CLUBS]
_LOGOS = LogoStore()
_SWEEP = [
    (PanelProfile.QUAD_128X64, 20),
    (PanelProfile.STACK_64X64, 22),
    (PanelProfile.SINGLE_64X32, 16),
]
# Beside its silver the Spurs meter in white, however close the two read: the club's only spare is black.
_METER_LAST_RESORT = {"SAS"}


def _shown_color(team: Team, side: MarkTreatment) -> RGBColor:
    shown = logo_background(team, side.variant) if side.is_tile else side.bar_color
    assert shown is not None
    return shown


@pytest.mark.parametrize("profile, home_top", _SWEEP)
def test_every_matchup_keeps_its_marks_and_meters_apart(profile: PanelProfile, home_top: int) -> None:
    for away, home in permutations(_TEAMS, 2):
        treatment = resolve_matchup_treatment(
            away, home, profile=profile, logos=_LOGOS, policy=DEFAULT_CONTRAST_POLICY, away_top=0, home_top=home_top
        )
        pair = (away.abbreviation, home.abbreviation)
        assert _shown_color(away, treatment.away).delta_e(_shown_color(home, treatment.home)) >= _FLOOR, pair
        assert treatment.home.variant is LogoVariant.BASE, pair  # home always keeps its primary
        for team, side in ((away, treatment.away), (home, treatment.home)):
            assert side.meter_color.contrast_ratio(_BLACK) >= DEFAULT_CONTRAST_POLICY.min_contrast, team.abbreviation
            if team.abbreviation not in _METER_LAST_RESORT:
                assert side.meter_color.delta_e(_shown_color(team, side)) >= _FLOOR, team.abbreviation


def _quad(away: str, home: str) -> tuple[MarkTreatment, MarkTreatment]:
    treatment = resolve_matchup_treatment(
        _REGISTRY.resolve(away),
        _REGISTRY.resolve(home),
        profile=PanelProfile.QUAD_128X64,
        logos=_LOGOS,
        policy=DEFAULT_CONTRAST_POLICY,
        away_top=0,
        home_top=20,
    )
    return treatment.away, treatment.home


_PACERS_GOLD = RGBColor(255, 213, 32)


def test_a_navy_club_meters_white_when_it_switches_to_its_alt() -> None:
    # The Pelicans and the Pacers share a navy, which lifts to a royal blue neither wears.
    nop, ind = _quad("NOP", "IND")
    assert nop.variant is LogoVariant.ALT and nop.meter_color == _WHITE
    # The Pacers at home keep their navy base and spend their white alt on the meter.
    assert ind.variant is LogoVariant.BASE and ind.meter_color == _WHITE


def test_the_pacers_meter_gold_beside_their_white_alt() -> None:
    # White would vanish beside the white alt, so the visiting Pacers spend the gold of their ball.
    ind, nop = _quad("IND", "NOP")
    assert ind.variant is LogoVariant.ALT and ind.meter_color == _PACERS_GOLD
    assert nop.variant is LogoVariant.BASE
    assert nop.meter_color == DEFAULT_CONTRAST_POLICY.lift(LOGO_ALT_COLOR["NOP"])
    # As bars, the visitor paints white beside the same gold meter.
    single = resolve_matchup_treatment(
        _REGISTRY.resolve("IND"),
        _REGISTRY.resolve("NOP"),
        profile=PanelProfile.SINGLE_64X32,
        logos=_LOGOS,
        policy=DEFAULT_CONTRAST_POLICY,
        away_top=0,
        home_top=16,
    )
    assert not single.away.is_tile
    assert (single.away.bar_color, single.away.meter_color) == (_WHITE, _PACERS_GOLD)


def test_charlotte_meters_teal_beside_its_purple_base() -> None:
    for away, home in (("CHA", "BOS"), ("BOS", "CHA")):
        cha = dict(zip((away, home), _quad(away, home)))["CHA"]
        assert cha.is_tile and cha.variant is LogoVariant.BASE
        assert cha.meter_color == DEFAULT_CONTRAST_POLICY.lift(LOGO_ALT_COLOR["CHA"])
        meter = cha.meter_color
        assert meter.g > meter.r + 80 and meter.b > meter.r + 80, meter  # teal: green and blue, next to no red


def test_charlotte_and_phoenix_share_a_purple_so_the_visitor_shows_its_alt() -> None:
    cha, phx = _REGISTRY.resolve("CHA"), _REGISTRY.resolve("PHX")
    assert LOGO_BASE_COLOR["CHA"] == LOGO_BASE_COLOR["PHX"]
    assert resolve_logo_variants(cha, phx) == MatchupLogoVariants(LogoVariant.ALT, LogoVariant.BASE)
    assert resolve_logo_variants(phx, cha) == MatchupLogoVariants(LogoVariant.ALT, LogoVariant.BASE)
    # The visiting Hornets show the hornet on teal and meter in their purple; the Suns keep theirs, metering white.
    away, home = _quad("CHA", "PHX")
    assert (away.variant, away.meter_color) == (LogoVariant.ALT, DEFAULT_CONTRAST_POLICY.lift(LOGO_BASE_COLOR["CHA"]))
    assert (home.variant, home.meter_color) == (LogoVariant.BASE, _WHITE)
    # As bars, which paint the lifted purple both clubs share, the visitor switches the same way.
    assert resolve_bar_colors(cha, phx, policy=DEFAULT_CONTRAST_POLICY) == (
        DEFAULT_CONTRAST_POLICY.lift(LOGO_ALT_COLOR["CHA"]),
        DEFAULT_CONTRAST_POLICY.lift(LOGO_BASE_COLOR["PHX"]),
    )


@pytest.mark.parametrize("rival", ["LAL", "UTA"])
def test_charlotte_and_a_club_in_a_near_purple_send_the_visitor_to_its_alt(rival: str) -> None:
    cha, other = _REGISTRY.resolve("CHA"), _REGISTRY.resolve(rival)
    assert resolve_logo_variants(cha, other) == MatchupLogoVariants(LogoVariant.ALT, LogoVariant.BASE)
    assert resolve_logo_variants(other, cha) == MatchupLogoVariants(LogoVariant.ALT, LogoVariant.BASE)


def test_charlottes_teal_alt_reads_apart_from_every_purple_near_its_base() -> None:
    purples = (LOGO_BASE_COLOR["PHX"], LOGO_BASE_COLOR["LAL"], LOGO_BASE_COLOR["UTA"], LOGO_ALT_COLOR["SAC"])
    for purple in purples:
        assert clash_metric(LOGO_BASE_COLOR["CHA"], purple) is not None, purple
        assert clash_metric(LOGO_ALT_COLOR["CHA"], purple) is None, purple


def test_minnesota_meters_white_beside_its_green_alt() -> None:
    # The Timberwolves share their navy with the Pistons, so the visitors show the green alt; the navy would lift
    # to a blue that's hard to read beside the green, so the meter takes the wolf's white.
    min_, det = _quad("MIN", "DET")
    assert min_.variant is LogoVariant.ALT and min_.meter_color == _WHITE
    assert det.variant is LogoVariant.BASE
    # At home the Timberwolves keep their navy base and spend their green on the meter, as before.
    det, min_ = _quad("DET", "MIN")
    assert min_.variant is LogoVariant.BASE
    assert min_.meter_color == DEFAULT_CONTRAST_POLICY.lift(LOGO_ALT_COLOR["MIN"])
    # As bars, the visitors paint their green beside the same white meter.
    single = resolve_matchup_treatment(
        _REGISTRY.resolve("MIN"),
        _REGISTRY.resolve("DET"),
        profile=PanelProfile.SINGLE_64X32,
        logos=_LOGOS,
        policy=DEFAULT_CONTRAST_POLICY,
        away_top=0,
        home_top=16,
    )
    assert not single.away.is_tile
    assert single.away.bar_color == DEFAULT_CONTRAST_POLICY.lift(LOGO_ALT_COLOR["MIN"])
    assert single.away.meter_color == _WHITE
