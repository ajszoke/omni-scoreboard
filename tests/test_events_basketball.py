"""Basketball's captions: what each event accepts, its words on the board, and the players it features."""

from __future__ import annotations

from typing import Any

import pytest

from omni.core.enum import HomeAway
from omni.domain.basketball import BySide, CallChange, PlayerCallChange
from omni.domain.football import PlayTone
from omni.events.basketball import (
    BasketballCaption,
    CallReversed,
    CaptionLines,
    CaptionWords,
    ChallengeWon,
    FeaturedPlayer,
    FieldGoalMade,
    FoulOut,
    FreeThrow,
    FreeThrows,
    PersonalFoul,
    PlayerRole,
    ShotValue,
    TechnicalFoul,
    TimeoutTaken,
    Turnover,
    personal_foul,
    points_scored,
    scoring_side,
)

A, H = HomeAway.AWAY, HomeAway.HOME
CODES = BySide("POR", "MIN")


def test_a_made_basket_names_its_team_its_value_and_its_assister() -> None:
    three = FieldGoalMade(side=A, shooter="S.Sharpe", value=ShotValue.THREE, assister="D.Avdija")
    narrow = CaptionLines("POR: 3PT FG GOOD", "S.Sharpe (D.Avdija asst.)")
    assert three.words(CODES) == CaptionWords(
        tone=PlayTone.SCORE,
        headline="POR: 3-POINT FG GOOD",
        detail="S.Sharpe (D.Avdija asst.)",
        narrow=(narrow, narrow),
    )
    two = FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO)
    narrow = CaptionLines("MIN: 2PT FG GOOD", "A.Edwards")
    assert two.words(CODES) == CaptionWords(
        tone=PlayTone.SCORE, headline="MIN: 2-POINT FG GOOD", detail="A.Edwards", narrow=(narrow, narrow)
    )


def test_a_made_basket_features_its_scorer_then_its_assister() -> None:
    assert FieldGoalMade(side=A, shooter="S.Sharpe", value=ShotValue.THREE, assister="D.Avdija").featured == (
        FeaturedPlayer("S.Sharpe", PlayerRole.SCORER),
        FeaturedPlayer("D.Avdija", PlayerRole.ASSISTER),
    )
    assert FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO).featured == (
        FeaturedPlayer("A.Edwards", PlayerRole.SCORER),
    )


@pytest.mark.parametrize("names", [("", None, None), ("A.Edwards", "", None), ("A.Edwards", None, "")])
def test_a_made_basket_names_real_players(names: tuple[str, str | None, str | None]) -> None:
    with pytest.raises(ValueError):
        FieldGoalMade(side=H, shooter=names[0], value=ShotValue.TWO, assister=names[1], fouler=names[2])


@pytest.mark.parametrize("value, points", [(ShotValue.TWO, 2), (ShotValue.THREE, 3)])
def test_an_and_one_drops_good_for_plus_foul_in_the_longest_form_each_lane_fits_whole(
    value: ShotValue, points: int
) -> None:
    # "MIN: 2-POINT FG + FOUL" is 22 characters, one more than the quad's lane: its next form fits it.
    and_one = FieldGoalMade(side=H, shooter="A.Edwards", value=value, assister="J.Randle", fouler="D.Clingan")
    narrow = CaptionLines(f"MIN: {points}PT + FOUL", "A.Edwards (J.Randle asst.)")
    assert and_one.words(CODES) == CaptionWords(
        tone=PlayTone.SCORE,
        headline=f"MIN: {points}PT FG + FOUL",
        detail="A.Edwards (J.Randle asst.)",
        narrow=(narrow, narrow),
    )
    plain = FieldGoalMade(side=H, shooter="A.Edwards", value=value).words(CODES)
    assert plain.headline == f"MIN: {points}-POINT FG GOOD"  # a plain basket keeps its words


def test_an_and_one_features_its_scorer_then_its_fouler_its_assister_named_in_the_detail() -> None:
    and_one = FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO, assister="J.Randle", fouler="D.Clingan")
    assert and_one.featured == (
        FeaturedPlayer("A.Edwards", PlayerRole.SCORER),
        FeaturedPlayer("D.Clingan", PlayerRole.FOULER),
    )


@pytest.mark.parametrize(
    "caption, side",
    [
        (FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO, fouler="D.Clingan"), H),
        (FreeThrows(side=A, shooter="S.Sharpe", made=1, attempted=2, game_made=1, game_attempted=2), A),
        (FreeThrows(side=A, shooter="S.Sharpe", made=0, attempted=2, game_made=0, game_attempted=2), None),
        (FreeThrow(side=H, shooter="A.Edwards", place=1, made=True, game_made=1, game_attempted=1), H),
        (FreeThrow(side=H, shooter="A.Edwards", place=1, made=False, game_made=0, game_attempted=1), None),
        (TechnicalFoul(side=A, shooter="A.Edwards", made=True, game_made=1, game_attempted=1), H),
        (TechnicalFoul(side=A, shooter="A.Edwards", made=False, game_made=0, game_attempted=1), None),
        (PersonalFoul(side=A, player="D.Clingan", count=2), None),
        (FoulOut(side=A, player="D.Clingan"), None),
        (Turnover(side=A, player="D.Clingan"), None),
        (TimeoutTaken(side=H, left=5), None),
    ],
    ids=lambda value: type(value).__name__ if not isinstance(value, HomeAway | type(None)) else str(value),
)
def test_a_caption_scores_for_the_side_whose_points_it_tells(caption: BasketballCaption, side: HomeAway | None) -> None:
    assert scoring_side(caption) is side


@pytest.mark.parametrize(
    "caption, points",
    [
        (FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO, fouler="D.Clingan"), 2),
        (FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.THREE), 3),
        (FreeThrows(side=A, shooter="S.Sharpe", made=2, attempted=3, game_made=2, game_attempted=3), 2),
        (FreeThrow(side=H, shooter="A.Edwards", place=1, made=True, game_made=1, game_attempted=1), 1),
        (FreeThrow(side=H, shooter="A.Edwards", place=1, made=False, game_made=0, game_attempted=1), 0),
        (TechnicalFoul(side=A, shooter="A.Edwards", made=True, game_made=1, game_attempted=1), 1),
        (PersonalFoul(side=A, player="D.Clingan", count=2), 0),
        (FoulOut(side=A, player="D.Clingan"), 0),
    ],
    ids=lambda value: type(value).__name__ if not isinstance(value, int) else str(value),
)
def test_a_caption_puts_its_plays_points_on_the_board(caption: BasketballCaption, points: int) -> None:
    assert points_scored(caption) == points


@pytest.mark.parametrize(
    "made, attempted, headline, narrow, tone",
    [
        (2, 2, "MIN: FREE THROWS GOOD", "MIN: 2 OF 2 FT", PlayTone.SCORE),
        (1, 1, "MIN: FREE THROW GOOD", "MIN: FT GOOD", PlayTone.SCORE),
        (1, 2, "MIN: 1 OF 2 FT", None, PlayTone.SCORE),
        (2, 3, "MIN: 2 OF 3 FT", None, PlayTone.SCORE),
        (0, 2, "MIN: 0 OF 2 FT", None, PlayTone.STANDARD),
        (0, 1, "MIN: FT MISSED", None, PlayTone.STANDARD),
    ],
)
def test_free_throws_say_whose_they_were_and_how_many_went_in(
    made: int, attempted: int, headline: str, narrow: str | None, tone: PlayTone
) -> None:
    trip = FreeThrows(side=H, shooter="A.Edwards", made=made, attempted=attempted, game_made=6, game_attempted=9)
    lines = CaptionLines(narrow, "A.Edwards (6/9 FT)") if narrow is not None else None
    assert trip.words(CODES) == CaptionWords(
        tone=tone, headline=headline, detail="A.Edwards (6/9 FT)", narrow=(lines, lines) if lines else None
    )
    assert trip.featured == (FeaturedPlayer("A.Edwards", PlayerRole.SHOOTER),)


_TRIP: dict[str, Any] = {
    "side": H,
    "shooter": "A.Edwards",
    "made": 2,
    "attempted": 2,
    "game_made": 6,
    "game_attempted": 6,
}


@pytest.mark.parametrize(
    "changes",
    [
        {"shooter": ""},
        {"attempted": 0, "made": 0},
        {"made": 3},
        {"made": -1},
        {"game_made": 1},  # fewer for the game than on the trip
        {"game_made": 7},  # more makes than attempts for the game
        {"made": 0, "game_made": 6},  # two misses on the trip, none for the game
    ],
    ids=str,
)
def test_free_throws_refuse_what_doesnt_add_up(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        FreeThrows(**{**_TRIP, **changes})


@pytest.mark.parametrize(
    "place, made, headline, tone",
    [
        (1, True, "MIN: FT 1 GOOD", PlayTone.SCORE),
        (2, False, "MIN: FT 2 MISSED", PlayTone.STANDARD),
        (3, True, "MIN: FT 3 GOOD", PlayTone.SCORE),
    ],
)
def test_a_free_throw_says_whose_it_was_its_place_and_result_but_never_the_trips_size(
    place: int, made: bool, headline: str, tone: PlayTone
) -> None:
    shot = FreeThrow(side=H, shooter="A.Edwards", place=place, made=made, game_made=6, game_attempted=7)
    assert shot.words(CODES) == CaptionWords(
        tone=tone,
        headline=headline,
        detail="A.Edwards (6/7 FT)",
        narrow=(CaptionLines(headline, "A.Edwards"), CaptionLines(headline, "6/7 FT")),
    )
    assert "OF" not in headline
    assert shot.featured == (FeaturedPlayer("A.Edwards", PlayerRole.SHOOTER),)


_SHOT: dict[str, Any] = {
    "side": H,
    "shooter": "A.Edwards",
    "place": 1,
    "made": True,
    "game_made": 6,
    "game_attempted": 7,
}


@pytest.mark.parametrize(
    "changes",
    [
        {"shooter": ""},
        {"place": 0},
        {"game_attempted": 0, "game_made": 0},
        {"game_made": -1},
        {"game_made": 8},  # more makes than attempts for the game
        {"game_made": 0},  # it went in, so the game has a make
        {"made": False, "game_made": 7},  # it missed, so the game has a miss
    ],
    ids=str,
)
def test_a_free_throw_refuses_a_game_line_that_leaves_it_out(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        FreeThrow(**{**_SHOT, **changes})


@pytest.mark.parametrize("made, result", [(True, "GOOD"), (False, "MISSED")])
def test_a_technical_names_the_side_charged_and_the_shooter_but_no_one_charged(made: bool, result: str) -> None:
    technical = TechnicalFoul(side=A, shooter="A.Edwards", made=made, game_made=5, game_attempted=6)
    assert technical.words(CODES) == CaptionWords(
        tone=PlayTone.ALERT,
        headline="POR: TECHNICAL",
        detail=f"A.Edwards FT {result} (5/6)",
        narrow=(
            CaptionLines("POR: TECHNICAL", "A.Edwards FT"),
            CaptionLines("POR: TECHNICAL", f"{result} 5/6 FT"),
        ),
    )
    assert (
        TechnicalFoul(side=H, shooter="A.George", made=True, game_made=1, game_attempted=1)
        .words(BySide("UTA", "LAL"))
        .headline
        == "LAL: TECHNICAL"
    )
    assert technical.featured == ()  # a ruling keeps its words all turn


@pytest.mark.parametrize(
    "changes",
    [
        {"shooter": ""},
        {"game_attempted": 0, "game_made": 0},
        {"game_made": 7},
        {"game_made": 0},
        {"made": False, "game_made": 6},
    ],
    ids=str,
)
def test_a_technical_refuses_a_game_line_that_leaves_its_free_throw_out(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        TechnicalFoul(
            **{"side": A, "shooter": "A.Edwards", "made": True, "game_made": 5, "game_attempted": 6, **changes}
        )


@pytest.mark.parametrize("count, detail", [(1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (5, "5th")])
def test_a_foul_names_the_foulers_team_and_the_players_count(count: int, detail: str) -> None:
    foul = PersonalFoul(side=A, player="D.Clingan", count=count)
    narrow = CaptionLines("POR: FOUL", f"D.Clingan ({detail} foul)")
    assert foul.words(CODES) == CaptionWords(
        tone=PlayTone.ALERT,
        headline="POR: PERSONAL FOUL",
        detail=f"D.Clingan ({detail} foul)",
        narrow=(narrow, narrow),
    )
    assert foul.featured == (FeaturedPlayer("D.Clingan", PlayerRole.FOULER),)


@pytest.mark.parametrize("changes", [{"count": 0}, {"count": 6}, {"count": 7}, {"player": ""}], ids=str)
def test_a_foul_refuses_an_impossible_count_and_a_sixth_which_fouls_out(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        PersonalFoul(**{"side": A, "player": "D.Clingan", "count": 2, **changes})


def test_a_sixth_foul_fouls_the_player_out_its_headline_whole_on_every_lane_over_the_player_alone_when_narrow() -> None:
    out = FoulOut(side=A, player="D.Clingan")
    narrow = CaptionLines("POR: FOULED OUT", "D.Clingan")
    assert out.words(CODES) == CaptionWords(
        tone=PlayTone.ALERT,
        headline="POR: FOULED OUT",
        detail="D.Clingan (6th foul)",
        narrow=(narrow, narrow),
    )
    assert out.featured == (FeaturedPlayer("D.Clingan", PlayerRole.FOULER),)
    with pytest.raises(ValueError):
        FoulOut(side=A, player="")


@pytest.mark.parametrize(
    "count, told",
    [
        (1, PersonalFoul(side=H, player="A.Edwards", count=1)),
        (5, PersonalFoul(side=H, player="A.Edwards", count=5)),
        (6, FoulOut(side=H, player="A.Edwards")),
    ],
    ids=str,
)
def test_a_players_foul_is_told_by_its_count_the_sixth_as_a_foul_out(count: int, told: BasketballCaption) -> None:
    assert personal_foul(H, "A.Edwards", count) == told


def test_a_turnover_with_a_steal_is_the_stealers_play_and_features_him_then_the_player_who_lost_it() -> None:
    steal = Turnover(side=H, player="D.Clingan", stealer="N.Reid")
    assert steal.words(CODES) == CaptionWords(
        tone=PlayTone.TURNOVER, headline="MIN: STEAL", detail="N.Reid (D.Clingan TO)"
    )
    assert steal.featured == (
        FeaturedPlayer("N.Reid", PlayerRole.STEALER),
        FeaturedPlayer("D.Clingan", PlayerRole.BALL_LOSER),
    )


def test_a_turnover_with_no_steal_is_the_side_that_lost_it_and_features_the_player_who_did() -> None:
    lost = Turnover(side=A, player="D.Clingan")
    assert lost.words(CODES) == CaptionWords(tone=PlayTone.TURNOVER, headline="POR: TURNOVER", detail="D.Clingan")
    assert lost.featured == (FeaturedPlayer("D.Clingan", PlayerRole.BALL_LOSER),)


@pytest.mark.parametrize("names", [("", None), ("D.Clingan", "")])
def test_a_turnover_names_real_players(names: tuple[str, str | None]) -> None:
    with pytest.raises(ValueError):
        Turnover(side=A, player=names[0], stealer=names[1])


def test_a_timeout_names_the_team_and_whats_left_and_features_no_one() -> None:
    assert TimeoutTaken(side=A, left=4).words(CODES) == CaptionWords(
        tone=PlayTone.ALERT, headline="POR: TIMEOUT", detail="4 LEFT"
    )
    assert TimeoutTaken(side=H, left=0).words(CODES).headline == "MIN: TIMEOUT"
    assert TimeoutTaken(side=H, left=0).featured == ()


@pytest.mark.parametrize("left", [-1, 7])
def test_a_timeout_leaves_no_more_than_six(left: int) -> None:
    with pytest.raises(ValueError):
        TimeoutTaken(side=A, left=left)


def test_a_won_challenge_reverses_the_call_and_names_the_change_when_a_line_shows_one() -> None:
    plain = ChallengeWon(side=A).words(CODES)
    first = CaptionLines("POR: CHALLENGE", "CALL REVERSED")
    assert plain == CaptionWords(  # a call changed reads in red
        tone=PlayTone.TURNOVER, headline="POR: CHALLENGE WON", detail="CALL REVERSED", narrow=(first, first)
    )
    block = PlayerCallChange(change=CallChange.FOUL_TO_BLOCK, player="T.Camara")
    assert ChallengeWon(side=A, change=block).words(CODES) == CaptionWords(
        tone=PlayTone.TURNOVER,
        headline="POR: CHALLENGE WON",
        detail="BLOCK, NOT FOUL: T.Camara",
        narrow=(first, CaptionLines("BLOCK, NOT FOUL", "T.Camara")),
    )
    assert ChallengeWon(side=A, change=block).featured == ()  # the player is the one the call was about


@pytest.mark.parametrize(
    "change, detail, words",
    [
        (CallChange.FOUL_OFF, "FOUL OFF J.Randle", "FOUL OFF"),
        (CallChange.FOUL_TO_BLOCK, "BLOCK, NOT FOUL: J.Randle", "BLOCK, NOT FOUL"),
        (CallChange.OFFENSIVE_FOUL_OFF, "OFFENSIVE FOUL OFF: J.Randle", "OFFENSIVE FOUL OFF"),
    ],
)
def test_a_reversal_with_no_challenge_names_no_one_who_asked(change: CallChange, detail: str, words: str) -> None:
    reversal = CallReversed(change=PlayerCallChange(change=change, player="J.Randle"))
    assert reversal.side is None and reversal.featured == ()
    assert reversal.words(CODES) == CaptionWords(
        tone=PlayTone.TURNOVER,
        headline="CALL REVERSED",
        detail=detail,
        narrow=(CaptionLines("CALL REVERSED", words), CaptionLines("CALL REVERSED", "J.Randle")),
    )


@pytest.mark.parametrize("value, points", [(ShotValue.TWO, 2), (ShotValue.THREE, 3)])
def test_a_shot_counts_its_points(value: ShotValue, points: int) -> None:
    assert value.points == points
