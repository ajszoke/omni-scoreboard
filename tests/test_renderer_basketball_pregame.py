"""The NBA pregame card's rules: the tip lines, the odds' spread, the standings, the quad's layout, on each board."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from omni.cards.basketball import BasketballPregameCardPayload
from omni.core.colors import RGBColor
from omni.core.enum import GameStatus, HomeAway, League, PanelProfile
from omni.core.ids import LeagueScopedId, SourceRef
from omni.domain.baseball import WinLossRecord
from omni.domain.basketball import BasketballPhase, BySide, FavoriteLine, StandingRanks
from omni.domain.contest import GolfTournament, TeamGame
from omni.domain.teams import BasketballTeam
from omni.panels.geometry import geometry_for
from omni.renderers.basketball_pregame import BasketballPregameRenderer, Tip, TipLines, tip_lines
from omni.renderers.canvas import DrawOp, RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.font import rasterize
from omni.renderers.image import LogoStore
from tests.basketball_fixtures import ZONE, nba_game, pregame_card

PROFILES = sorted(BasketballPregameRenderer.supported_profiles)
QUAD, STACK, SINGLE = PanelProfile.QUAD_128X64, PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32
TIP = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)  # 6:00 PM in Denver
NOON = datetime(2026, 11, 17, 19, 0, tzinfo=timezone.utc)  # 12:00 PM in Denver
_SIX = Tip("6:00 PM", time=True)
_OUT = timedelta(hours=1, minutes=23)  # how long before the tip a card is drawn
_WHITE, _GOLD, _TEAL = RGBColor(255, 255, 255), RGBColor(255, 215, 0), RGBColor(50, 180, 180)


@pytest.mark.parametrize(
    "before, lower",
    [
        (timedelta(hours=1, minutes=23), "1h 23m"),
        (timedelta(hours=2), "2h 0m"),
        (timedelta(minutes=45, seconds=30), "45m"),
        (timedelta(minutes=1), "1m"),
        (timedelta(seconds=59), "SOON"),  # inside a minute
        (-timedelta(minutes=3), "SOON"),  # past the tip, not yet under way
    ],
)
def test_a_tip_later_today_reads_its_time_over_a_countdown(before: timedelta, lower: str) -> None:
    assert tip_lines(TIP - before, TIP, ZONE) == TipLines(_SIX, Tip(lower))


def test_a_tip_on_another_day_reads_its_date_over_its_time() -> None:
    now = datetime(2026, 11, 16, 23, 37, tzinfo=timezone.utc)  # 4:37 PM the day before, in Denver
    assert tip_lines(now, NOON, ZONE) == TipLines(Tip("11/17"), Tip("12:00 PM", time=True))
    assert tip_lines(TIP - timedelta(hours=1), TIP, timezone.utc).upper == Tip("1:00 AM", time=True)  # its own zone


def _payload(**changes: object) -> BasketballPregameCardPayload:
    values: dict[str, object] = {
        "phase": BasketballPhase.SCHEDULED,
        "tip": TIP,
        "records": BySide(WinLossRecord(wins=6, losses=8), WinLossRecord(wins=9, losses=5)),
        "line": FavoriteLine(favorite=HomeAway.HOME, moneyline=-265, spread=-6.5),
    }
    return BasketballPregameCardPayload(**{**values, **changes})  # type: ignore[arg-type]


def _texts(payload: BasketballPregameCardPayload, profile: PanelProfile, *, now: datetime = TIP) -> list[str]:
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    context = RenderContext(profile=profile, now=now - timedelta(hours=1, minutes=23), timezone=ZONE)
    BasketballPregameRenderer().render(pregame_card(payload), context, canvas)
    return [op.text for op in canvas.texts()]


# The words each board shows for the tip and its label, label first; the single's scheduled tip has no label.
_TODAY = {
    QUAD: ["TIP", "6:00", "PM", "1h 23m"],
    STACK: ["TIP", "6:00", "PM", "1h 23m"],
    SINGLE: ["6:00", "PM", "1h 23m"],
}
_NEW_TIP = {
    QUAD: ["PPD", "11/17", "12:00", "PM"],
    STACK: ["PPD", "11/17", "12:00", "PM"],
    SINGLE: ["PPD", "11/17", "12:00", "PM"],
}
_NO_TIP = {QUAD: ["PPD", "TIP TBD"], STACK: ["PPD", "TIP TBD"], SINGLE: ["PPD", "TIP TBD"]}


@pytest.mark.parametrize("profile", PROFILES)
def test_each_board_reads_the_tip_today_and_a_postponed_game_with_and_without_a_new_one(profile: PanelProfile) -> None:
    def shown(texts: list[str], words: list[str]) -> bool:
        return [text for text in texts if text in words] == words

    assert shown(_texts(_payload(), profile), _TODAY[profile])
    day_before = datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)  # 4:37 PM on the 16th, after the shift below
    moved = _payload(phase=BasketballPhase.POSTPONED, tip=NOON, line=None)
    assert shown(_texts(moved, profile, now=day_before), _NEW_TIP[profile])
    assert shown(_texts(_payload(phase=BasketballPhase.POSTPONED, tip=None, line=None), profile), _NO_TIP[profile])


_LONG_LINE = FavoriteLine(favorite=HomeAway.HOME, moneyline=-650, spread=-12.5)


def test_the_quads_odds_keep_their_spread_on_their_own_line_and_drop_it_only_past_the_boards_width() -> None:
    assert "MIN -265 (-6.5)" in _texts(_payload(), QUAD)
    noon = _texts(_payload(tip=NOON, line=_LONG_LINE), QUAD, now=NOON)
    assert "MIN -650 (-12.5)" in noon and "12:00" in noon  # the widest time no longer shares the odds' row
    no_tip = _payload(phase=BasketballPhase.POSTPONED, tip=None, line=_LONG_LINE)
    assert "MIN -650 (-12.5)" in _texts(no_tip, QUAD)
    absurd = FavoriteLine(favorite=HomeAway.HOME, moneyline=-100_000_000_000, spread=-12.5)  # 125 px with its spread
    shown = _texts(_payload(line=absurd), QUAD)
    assert "MIN -100000000000" in shown and not any("(-12.5)" in text for text in shown)


def _ops(payload: BasketballPregameCardPayload, *, now: datetime = TIP - _OUT, **context: object) -> list[DrawOp]:
    canvas = RecordingCanvas(128, 64)
    BasketballPregameRenderer().render(
        pregame_card(payload), RenderContext(profile=QUAD, now=now, timezone=ZONE, **context), canvas  # type: ignore[arg-type]
    )
    return canvas.ops


def _ink(op: DrawOp) -> tuple[int, int, int, int]:
    """A text op's ink on the board: its first and last columns, then its first and last rows."""
    grid = rasterize(op.font, op.text)
    xs = [x for row in grid for x, on in enumerate(row) if on]
    ys = [y for y, row in enumerate(grid) if any(row)]
    return op.x + min(xs), op.x + max(xs), op.y + min(ys), op.y + max(ys)


_RANKED = _payload(
    records=BySide(WinLossRecord(wins=44, losses=27), WinLossRecord(wins=41, losses=30)),
    ranks=BySide(StandingRanks(conference=15, division=5), StandingRanks(conference=15, division=5)),
)


def test_the_quads_clubs_face_each_other_across_the_top_with_the_odds_and_tip_under_them() -> None:
    ops = _ops(_RANKED)
    tiles = [(op.x, op.y, op.w, op.h) for op in ops if op.op == "fill_rect"]
    assert tiles == [(2, 0, 20, 20), (106, 0, 20, 20)]  # no logo store: each tile's square in its club's color
    texts = [op for op in ops if op.op == "text"]
    away, home = texts[:4], texts[4:8]
    assert [op.text for op in away] == ["POR", "44-27", "15th West", "5th NW"]
    assert [op.text for op in home] == ["MIN", "41-30", "15th West", "5th NW"]
    assert [op.font for op in away] == [op.font for op in home] == ["6x10", "5x7", "5x7", "5x7"]
    assert [op.color for op in away] == [op.color for op in home] == [_WHITE, _GOLD, _TEAL, _TEAL]
    assert [_ink(op)[0] for op in away] == [24, 24, 2, 2]  # beside the tile, two blank columns on; under it, flush
    assert [_ink(op)[1] for op in home] == [103, 103, 125, 125]  # and mirrored, from the home tile at x106-125
    assert max(_ink(op)[1] for op in away) <= 61 and min(_ink(op)[0] for op in home) >= 66  # each in its half
    rows = [_ink(op)[2:] for op in away]
    assert rows == [(2, 8), (11, 16), (22, 27), (29, 34)] == [_ink(op)[2:] for op in home]  # the tile ends on row 19
    assert texts[8].text == "VS"  # between the clubs
    lower = texts[9:]
    assert [op.text for op in lower] == ["MIN -265 (-6.5)", "TIP", "6:00", "PM", "1h 23m"]
    odds, *tip = lower
    assert odds.font == "5x7" and _ink(odds)[2:] == (40, 45)  # five blank rows under the standing
    feet = [_ink(op)[3] for op in tip]
    assert feet == [58, 59, 58, 58]  # the tip's parts stand on one row, four blank rows under the odds; a colon's tail
    spans = [_ink(op)[:2] for op in tip]
    assert all(left[1] + 1 < right[0] for left, right in zip(spans, spans[1:]))  # a blank column between parts


def test_the_quads_longest_standings_keep_the_middle_clear() -> None:
    longest = _payload(ranks=BySide(StandingRanks(conference=15, division=2), StandingRanks(conference=15, division=2)))
    pacific = dataclasses.replace(pregame_card(longest), contest=_contest(division="Pacific"))
    canvas = RecordingCanvas(128, 64)
    BasketballPregameRenderer().render(pacific, RenderContext(profile=QUAD, now=TIP - _OUT, timezone=ZONE), canvas)
    standings = [op for op in canvas.texts() if op.color == _TEAL]
    assert [op.text for op in standings] == ["15th West", "2nd Pac.", "15th West", "2nd NW"]
    away, home = standings[:2], standings[2:]
    assert max(_ink(op)[1] for op in away) + 20 < min(_ink(op)[0] for op in home)


def test_a_quad_column_centers_its_code_and_record_on_its_tile() -> None:
    texts = [op for op in _ops(_payload()) if op.op == "text"]
    assert [(op.text, _ink(op)[2:]) for op in texts[:2]] == [("POR", (2, 8)), ("6-8", (11, 16))]  # no standings
    bare = [op for op in _ops(_payload(records=BySide(None, None))) if op.op == "text"]
    assert [(op.text, _ink(op)[2:]) for op in bare[:2]] == [("POR", (6, 12)), ("MIN", (6, 12))]


def test_the_quads_vs_sits_between_the_clubs_on_the_tiles_rows_a_letter_on_each_top_panel() -> None:
    widest = WinLossRecord(wins=41, losses=41)  # the widest record a season reaches
    texts = [op for op in _ops(_payload(records=BySide(widest, widest))) if op.op == "text"]
    (vs,) = [op for op in texts if op.text == "VS"]
    assert (vs.font, vs.color) == ("9x15B", _WHITE)
    assert _ink(vs) == (55, 71, 5, 14)  # centered across the board, and on the tile's rows as the codes and records are
    grid = rasterize(vs.font, vs.text)
    assert not any(row[63 - vs.x] for row in grid)  # V on the left panel, S on the right, a blank column at the seam
    away, home = [_ink(op)[:2] for op in texts if op.text == "41-41"]
    assert (_ink(vs)[0] - away[1] - 1, home[0] - _ink(vs)[1] - 1) == (7, 8)  # blank columns to each record
    postponed = _ops(_payload(phase=BasketballPhase.POSTPONED, tip=None, line=None))
    assert [_ink(op) for op in postponed if op.op == "text" and op.text == "VS"] == [_ink(vs)]  # the same matchup


@pytest.mark.parametrize("profile", [STACK, SINGLE])
def test_only_the_quad_has_room_for_a_vs(profile: PanelProfile) -> None:
    """COMPROMISE: the stack's odds row holds the rows between its clubs, and the single's clubs' rows meet."""
    assert "VS" not in _texts(_payload(), profile)
    assert "VS" not in _texts(_payload(line=None), profile)  # nor in the odds' place, so a card keeps one look


def test_the_quads_tip_stands_alone_under_the_clubs_without_odds_and_fits_at_its_widest() -> None:
    texts = [op for op in _ops(_payload(line=None)) if op.op == "text"]
    assert [_ink(op)[2:] for op in texts[5:]] == [(45, 53), (45, 54), (45, 53), (47, 53)]  # centered on rows 35-63
    late = datetime(2026, 11, 17, 6, 59, tzinfo=timezone.utc)  # 11:59 PM in Denver
    widest = [op for op in _ops(_payload(tip=late), now=late - timedelta(hours=23, minutes=59)) if op.op == "text"]
    tip = [op for op in widest if op.font in ("6x13", "6x10") and op.y > 32]
    assert [op.text for op in tip] == ["TIP", "11:59", "PM", "23h 59m"]
    assert _ink(tip[0])[0] >= 2 and _ink(tip[-1])[1] <= 125


def test_the_quads_tiles_are_the_clubs_own_where_the_store_has_them() -> None:
    images = [op for op in _ops(_payload(), logos=LogoStore()) if op.op == "image"]
    assert [(op.x, op.y, op.w, op.h) for op in images] == [(2, 0, 20, 20), (106, 0, 20, 20)]


def test_the_stacks_odds_drop_their_spread_only_when_the_line_is_wider_than_the_board() -> None:
    assert "MIN -650 (-12.5)" in _texts(_payload(line=_LONG_LINE), STACK)  # 64 px: exactly the board
    huge = FavoriteLine(favorite=HomeAway.HOME, moneyline=-1200, spread=-15.5)
    assert "MIN -1200" in _texts(_payload(line=huge), STACK)


def test_the_single_shows_the_moneyline_alone_and_no_odds_for_a_postponed_game() -> None:
    assert "MIN -265" in _texts(_payload(), SINGLE)
    moved = _texts(_payload(phase=BasketballPhase.POSTPONED, tip=NOON), SINGLE)
    assert not any("MIN -" in text for text in moved)


@pytest.mark.parametrize("profile", PROFILES)
def test_with_no_records_or_standings_the_card_shows_neither(profile: PanelProfile) -> None:
    texts = _texts(_payload(records=BySide(None, None)), profile)
    assert "6-8" not in texts and "9-5" not in texts


def _contest(*, away: BasketballTeam | None = None, division: str | None = None) -> TeamGame:
    """POR at MIN, or ``away`` at MIN, the away club's division as given."""
    game = nba_game()
    club = away if away is not None else game.away
    assert isinstance(club, BasketballTeam)
    if division is not None:
        club = dataclasses.replace(club, division=division)
    return TeamGame(
        id=game.id,
        league=League.NBA,
        status=GameStatus.SCHEDULED,
        scheduled_start=TIP,
        away=club,
        home=game.home,
    )


def _standing(team: BasketballTeam, ranks: StandingRanks) -> list[str]:
    card = dataclasses.replace(pregame_card(_payload(ranks=BySide(ranks, None))), contest=_contest(away=team))
    canvas = RecordingCanvas(128, 64)
    BasketballPregameRenderer().render(card, RenderContext(profile=QUAD, now=TIP, timezone=ZONE), canvas)
    return [op.text for op in canvas.texts() if op.color == _TEAL]


def test_a_standing_names_the_conference_over_the_division_as_far_as_theyre_known() -> None:
    portland = nba_game().away
    assert isinstance(portland, BasketballTeam)
    ranks = StandingRanks(conference=11, division=4)
    assert _standing(portland, ranks) == ["11th West", "4th NW"]
    boston = nba_game("ORL", "BOS").home
    assert isinstance(boston, BasketballTeam)
    assert _standing(boston, StandingRanks(conference=2, division=1)) == ["2nd East", "1st Atl."]  # not Atlanta
    for division, short in (("Central", "Cen."), ("Pacific", "Pac."), ("Southeast", "SE"), ("Southwest", "SW")):
        assert _standing(dataclasses.replace(portland, division=division), ranks) == ["11th West", f"4th {short}"]
    assert _standing(dataclasses.replace(portland, division="Midwest"), ranks) == ["11th West"]
    assert _standing(dataclasses.replace(portland, conference=None, division=None), ranks) == ["11th"]


@pytest.mark.parametrize("profile", PROFILES)
def test_a_non_team_contest_is_refused(profile: PanelProfile) -> None:
    golf = GolfTournament(
        id=LeagueScopedId(League.PGA, SourceRef("x"), "t"),
        league=League.PGA,
        status=GameStatus.SCHEDULED,
        scheduled_start=TIP,
        tournament_name="Open",
    )
    card = dataclasses.replace(pregame_card(_payload()), contest=golf)
    with pytest.raises(TypeError):
        BasketballPregameRenderer().render(card, RenderContext(profile=profile, now=TIP), RecordingCanvas(128, 64))
