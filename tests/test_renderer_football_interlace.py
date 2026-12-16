"""The NFL card's break words and final where the NBA card's are, so the board cuts between the leagues cleanly.

Each test draws an NBA card and an NFL card at the same moment of their games and compares what each draws where the
two share it: the words' every draw call (place, text, face and color), and at the final the scores, each club's code
and record, and the tiles. Equal calls draw equal pixels.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import timedelta

import pytest

from omni.cards.base import ScoreboardCard
from omni.cards.basketball import BasketballGameCardPayload
from omni.core.enum import HomeAway, PanelProfile
from omni.domain.baseball import WinLossRecord
from omni.domain.basketball import BasketballPhase, BySide
from omni.domain.football import FootballGameState, FootballInterval, TeamChallenges, TeamTimeouts
from omni.domain.football_records import FootballRecord
from omni.panels.geometry import geometry_for
from omni.renderers.canvas import DrawOp, RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.image import LogoStore
from omni.renderers.live_basketball import LiveBasketballRenderer
from omni.renderers.live_football import _YELLOW as YELLOW
from omni.renderers.live_football import LiveFootballRenderer
from tests.basketball_fixtures import game_card, live, side
from tests.football_fixtures import ALL_PROFILES, T, live_football_card

QUAD, STACK, SINGLE = PanelProfile.QUAD_128X64, PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32
LOGOS = LogoStore()
_HALF_LEFT = timedelta(seconds=754.7)  # 12:35 on both cards' countdowns, NFL's colon lit

# Where each profile's break words go on NBA's card: right of its scores on the quad and the single, and along its
# clock line on the stack. NBA's records, also gold, sit left of these and above the stack's line.
_WORDS: dict[PanelProfile, Callable[[DrawOp], bool]] = {
    QUAD: lambda op: op.x >= 84 and op.y < 40,
    STACK: lambda op: 40 <= op.y < 50,
    SINGLE: lambda op: op.x >= 44,
}
_SCORE_FONT = {QUAD: "9x18B", STACK: "8x13B", SINGLE: "6x10"}


def _draw(card: ScoreboardCard[object], profile: PanelProfile) -> RecordingCanvas:
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    context = RenderContext(profile=profile, now=T, logos=LOGOS)
    if isinstance(card.payload, BasketballGameCardPayload):
        LiveBasketballRenderer().render(card, context, canvas)  # type: ignore[arg-type]
    else:
        LiveFootballRenderer().render(card, context, canvas)  # type: ignore[arg-type]
    return canvas


def _nba(
    phase: BasketballPhase, period: int, profile: PanelProfile, *, scores: tuple[int, int] = (27, 24), **more: object
) -> RecordingCanvas:
    quarters = tuple(7 for _ in range(period))
    payload = live(
        side(scores[0], None, False, quarters),
        side(scores[1], None, False, quarters),
        period,
        None,
        home_win=None,
        phase=phase,
        **more,  # type: ignore[arg-type]
    )
    return _draw(game_card(payload), profile)  # type: ignore[arg-type]


def _nfl(
    interval: FootballInterval,
    period: int,
    profile: PanelProfile,
    *,
    scores: tuple[int, int] = (27, 24),
    **card: object,
) -> RecordingCanvas:
    state = FootballGameState(
        period=period, clock_seconds=0, away_score=scores[0], home_score=scores[1], interval=interval
    )
    return _draw(live_football_card(state, **card), profile)  # type: ignore[arg-type]


def _words(canvas: RecordingCanvas, profile: PanelProfile) -> list[tuple[int, int, str, str]]:
    return [(op.x, op.y, op.text, op.font) for op in canvas.texts() if op.color == YELLOW and _WORDS[profile](op)]


@pytest.mark.parametrize("profile", ALL_PROFILES)
@pytest.mark.parametrize("period", [4, 5, 6], ids=["regulation", "OT", "2OT"])
def test_the_final_s_words_draw_as_nba_s(profile: PanelProfile, period: int) -> None:
    nba = _words(_nba(BasketballPhase.FINAL, period, profile), profile)
    assert nba and _words(_nfl(FootballInterval.FINAL, period, profile), profile) == nba


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_halftime_countdown_draws_as_nba_s(profile: PanelProfile) -> None:
    # The single's column keeps what's next under its words when the receiver is known; with none, it has NBA's.
    nba = _nba(BasketballPhase.HALFTIME, 2, profile, break_ends_at=T + _HALF_LEFT)
    nfl = _nfl(FootballInterval.HALFTIME, 2, profile, break_ends_at=T + _HALF_LEFT)
    words = _words(nba, profile)
    assert "12:35" in " ".join(text for _, _, text, _ in words) and _words(nfl, profile) == words


@pytest.mark.parametrize("profile", [STACK, SINGLE])
def test_a_halftime_with_no_known_end_draws_as_nba_s(profile: PanelProfile) -> None:
    # The quad's NBA card says HALF alone, midway down; NFL's says HALF over TIME, its HALF where the countdown's is.
    nba = _words(_nba(BasketballPhase.HALFTIME, 2, profile), profile)
    assert nba and _words(_nfl(FootballInterval.HALFTIME, 2, profile), profile) == nba


@pytest.mark.parametrize("profile", ALL_PROFILES)
@pytest.mark.parametrize("period", [1, 3, 5], ids=["1st", "3rd", "OT"])
def test_a_period_s_end_draws_as_nba_s(profile: PanelProfile, period: int) -> None:
    nba = _words(_nba(BasketballPhase.END_OF_PERIOD, period, profile, scores=(27, 20)), profile)
    nfl = _words(_nfl(FootballInterval.END_OF_QUARTER, period, profile, scores=(27, 20)), profile)
    assert nba and nfl == nba


@pytest.mark.parametrize("profile", [QUAD, STACK])
def test_regulation_s_end_takes_nba_s_rows_and_faces_for_the_end_of_its_fourth(profile: PanelProfile) -> None:
    # NBA has no END REG: its tied fourth ends END 4th, and NFL's END REG takes that label's rows and faces. On the
    # single it has what's next under it, so it keeps the column's top two lines.
    nba = _words(_nba(BasketballPhase.END_OF_PERIOD, 4, profile, scores=(20, 20)), profile)
    nfl = _words(_nfl(FootballInterval.END_OF_QUARTER, 4, profile, scores=(20, 20)), profile)
    if profile is QUAD:  # END where NBA's is, and REG on its period's row, in its number's face
        assert [text for *_, text, _ in nfl] == ["END", "REG"] and nfl[0] == nba[0]
        assert (nfl[1][1], nfl[1][3]) == (nba[1][1], nba[1][3])
    else:  # one line along NBA's, in its face, centered on its own width
        assert [(y, text, font) for _, y, text, font in nfl] == [(nba[0][1], "END REG", nba[0][3])]


@pytest.mark.parametrize("profile", ALL_PROFILES)
@pytest.mark.parametrize("scores", [(27, 24), (17, 31)], ids=["away-wins", "home-wins"])
def test_the_final_s_scores_draw_as_nba_s(profile: PanelProfile, scores: tuple[int, int]) -> None:
    def drawn(canvas: RecordingCanvas) -> list[DrawOp]:
        return [op for op in canvas.texts() if op.font == _SCORE_FONT[profile] and op.text.isdigit()]

    nba = drawn(_nba(BasketballPhase.FINAL, 4, profile, scores=scores))
    assert len(nba) == 2 and drawn(_nfl(FootballInterval.FINAL, 4, profile, scores=scores)) == nba


@pytest.mark.parametrize("profile", [QUAD, STACK])
def test_the_final_s_tiles_sit_in_nba_s_rows(profile: PanelProfile) -> None:
    nba = [(op.x, op.y) for op in _nba(BasketballPhase.FINAL, 4, profile).images()]
    assert len(nba) == 2 and [(op.x, op.y) for op in _nfl(FootballInterval.FINAL, 4, profile).images()] == nba


@pytest.mark.parametrize("profile", [QUAD, STACK])
def test_a_break_s_tiles_sit_in_nba_s_rows(profile: PanelProfile) -> None:
    # On the stack the rows rise two pixels from the live card's, so the home tile ends a row above the words' line.
    nba = [(op.x, op.y) for op in _nba(BasketballPhase.HALFTIME, 2, profile).images()]
    assert [(op.x, op.y) for op in _nfl(FootballInterval.HALFTIME, 2, profile).images()] == nba


# Each club's record with the final's result in, the same on both cards: the away club's 10-5, the home club's 9-6.
_RECORDS = ((10, 5), (9, 6))


def _names(canvas: RecordingCanvas) -> list[tuple[int, int, str, str, object]]:
    """A final's codes and records: each code's place, face and color (the clubs differ), and each record's text too.
    Both sit in the team rows left of the score column, and are the only letters or dashes there."""
    return [
        (op.x, op.y, "" if op.text.isalpha() else op.text, op.font, op.color)
        for op in sorted(canvas.texts(), key=lambda op: (op.y, op.x))
        if op.x < 44 and op.y < 40 and (op.text.isalpha() or "-" in op.text)
    ]


@pytest.mark.parametrize("profile", ALL_PROFILES)
@pytest.mark.parametrize("scores", [(27, 24), (17, 31), (101, 99)], ids=["away-wins", "home-wins", "three-digit"])
def test_the_final_names_each_club_over_its_record_as_nba_s(profile: PanelProfile, scores: tuple[int, int]) -> None:
    nba = _names(
        _nba(
            BasketballPhase.FINAL,
            4,
            profile,
            scores=scores,
            records=tuple(WinLossRecord(wins=w, losses=l) for w, l in _RECORDS),
        )
    )
    records = BySide(*(FootballRecord(wins=w, losses=l) for w, l in _RECORDS))
    assert len(nba) == 4 and _names(_nfl(FootballInterval.FINAL, 4, profile, scores=scores, records=records)) == nba


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_final_with_no_record_known_names_each_club_alone_as_nba_s(profile: PanelProfile) -> None:
    nba = _names(_nba(BasketballPhase.FINAL, 4, profile))
    assert len(nba) == 2 and _names(_nfl(FootballInterval.FINAL, 4, profile)) == nba


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_a_final_draws_no_timeouts_challenges_or_ball(profile: PanelProfile) -> None:
    final = FootballGameState(period=4, clock_seconds=0, away_score=27, home_score=24, interval=FootballInterval.FINAL)
    # A feed may leave the game in play's counts and last possession in place; the final draws none of them.
    left_over = dataclasses.replace(
        final,
        possession=HomeAway.HOME,
        timeouts=TeamTimeouts(away=1, home=2),
        challenges=TeamChallenges(away=1, home=0),
    )
    in_play = dataclasses.replace(left_over, interval=None)
    assert _draw(live_football_card(left_over), profile).ops == _draw(live_football_card(final), profile).ops  # type: ignore[arg-type]  # fmt: skip
    assert _draw(live_football_card(in_play), profile).ops != _draw(live_football_card(final), profile).ops  # type: ignore[arg-type]  # fmt: skip
