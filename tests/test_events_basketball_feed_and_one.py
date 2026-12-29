"""The NBA feed deriver's and-ones: a basket and the other side's foul at its moment, held for the shooter's next
change, told as one caption when their own lone free throw comes, and apart otherwise.

POR (away: Sharpe, Avdija, Grant) at MIN (home: Edwards, Reid, Gobert). In each and-one here Edwards scores and Grant
fouls him; Grant's row comes before Edwards's in the feed, as a fouler's often does.
"""

from __future__ import annotations

import pytest

from omni.domain.basketball import BasketballPhase
from omni.events.basketball import FieldGoalMade, FoulOut, FreeThrow, FreeThrows, PersonalFoul, ShotValue
from omni.events.basketball_feed import FeedUpdate, FoulCall, HeldReason
from tests.basketball_feed_game import A, H, Game, clock, told, told_as

TWO = ShotValue.TWO
EDWARDS, GRANT = 11, 3
_BASKET = FieldGoalMade(side=H, shooter="A.Edwards", value=TWO)
_FOUL = PersonalFoul(side=A, player="J.Grant", count=1)
_AND_ONE = FieldGoalMade(side=H, shooter="A.Edwards", value=TWO, fouler="J.Grant")
_FREE_THROW = FreeThrow(side=H, shooter="A.Edwards", place=1, made=True, game_made=1, game_attempted=1)


def _game(period: int = 1) -> Game:
    game = Game(
        (1, A, "S.Sharpe"),
        (2, A, "D.Avdija"),
        (GRANT, A, "J.Grant"),
        (EDWARDS, H, "A.Edwards"),
        (12, H, "N.Reid"),
        (13, H, "R.Gobert"),
        period=period,
    )
    game.lines()
    return game


def _held(update: FeedUpdate) -> list[HeldReason]:
    return [held.reason for held in update.held]


def _scored_and_fouled(game: Game, **edwards: int) -> FeedUpdate:
    """Edwards's basket and Grant's foul in one lines read, with no assist: tonight's order."""
    game.bump(EDWARDS, fg=1, **edwards)
    game.bump(GRANT, pf=1)
    return game.lines()


# --- one caption ----------------------------------------------------------------------------------------------


def test_a_basket_and_the_other_sides_foul_at_its_moment_wait_for_the_shooters_free_throw_and_go_as_one() -> None:
    game = _game()
    held = _scored_and_fouled(game)
    assert told(held) == [] and _held(held) == [HeldReason.AND_ONE, HeldReason.AND_ONE]
    assert held.fouls == (FoulCall(side=A, period=1),)  # the team's foul counts at once
    game.bump(EDWARDS, fta=1, ftm=1)
    update = game.lines()
    assert told(update) == [_AND_ONE, _FREE_THROW]  # the free throw keeps its own caption, after the and-one's
    joined = update.captions[0]
    assert joined.seen_at == held.at  # seen where the basket was
    assert [line.name for line in joined.players] == ["A.Edwards", "J.Grant"]
    assert update.held == ()


def test_an_and_one_whose_free_throw_lands_in_the_same_read_names_its_assister_too() -> None:
    game = _game()
    game.bump(12, ast=1)
    update = _scored_and_fouled(game, fta=1, ftm=1)
    joined = FieldGoalMade(side=H, shooter="A.Edwards", value=TWO, assister="N.Reid", fouler="J.Grant")
    assert told(update) == [joined, _FREE_THROW]


def test_a_late_assist_joins_an_and_one_held_for_its_free_throw() -> None:
    game = _game()
    _scored_and_fouled(game)
    game.bump(12, ast=1)
    game.bump(EDWARDS, fta=1, ftm=1)
    joined = FieldGoalMade(side=H, shooter="A.Edwards", value=TWO, assister="N.Reid", fouler="J.Grant")
    assert told(game.lines()) == [joined, _FREE_THROW]


def test_a_basket_waiting_for_its_assist_is_held_with_a_foul_the_next_read_shows_at_the_same_clock() -> None:
    game = _game()
    game.bump(EDWARDS, fg=1)
    game.lines()
    game.bump(GRANT, pf=1)
    game.bump(12, ast=1)
    held = game.lines()
    assert told(held) == [] and _held(held) == [HeldReason.AND_ONE, HeldReason.AND_ONE]
    game.bump(EDWARDS, fta=1, ftm=1)
    joined = FieldGoalMade(side=H, shooter="A.Edwards", value=TWO, assister="N.Reid", fouler="J.Grant")
    assert told(game.lines()) == [joined, _FREE_THROW]


def test_a_read_with_no_change_keeps_an_and_one_waiting() -> None:
    game = _game()
    _scored_and_fouled(game)
    assert _held(game.lines()) == [HeldReason.AND_ONE, HeldReason.AND_ONE]
    game.bump(EDWARDS, fta=1, ftm=1)
    assert told(game.lines()) == [_AND_ONE, _FREE_THROW]


# --- never joined -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "others",
    [
        {1: {"pf": 1}},  # a second foul by the fouler's side
        {GRANT: {"tov": 1}},  # an offensive foul
        {12: {"pf": 1}},  # the scorer's own side's foul too
        {1: {"fg": 1}},  # the other side's basket in the read
        {2: {"tov": 1}},  # a turnover in the read
    ],
    ids=["two-fouls", "offensive", "own-side-too", "other-basket", "turnover"],
)
def test_a_foul_elsewhere_in_the_basket_s_read_is_told_as_ever_and_never_joins_it(
    others: dict[int, dict[str, int]],
) -> None:
    game = _game()
    for key, counts in others.items():
        game.bump(key, **counts)
    update = _scored_and_fouled(game)
    assert HeldReason.AND_ONE not in _held(update)
    assert _FOUL in told(update)
    game.bump(EDWARDS, fta=1, ftm=1)
    later = game.lines()
    assert all(basket.fouler is None for basket in told_as(update, FieldGoalMade) + told_as(later, FieldGoalMade))


def test_a_foul_read_after_the_clock_moved_is_no_and_one() -> None:
    game = _game()
    game.bump(EDWARDS, fg=1)
    game.lines()
    game.bump(GRANT, pf=1)
    assert told(game.lines(at_clock=clock(5, 55))) == [_BASKET, _FOUL]


# --- told apart ---------------------------------------------------------------------------------------------------


def test_a_change_that_isn_t_the_shooter_s_free_throw_tells_the_two_apart_the_basket_first() -> None:
    game = _game()
    held = _scored_and_fouled(game)
    game.bump(13, dreb=1)
    update = game.lines()
    assert told(update) == [_BASKET, _FOUL]  # the foul's row comes first, but the basket was the play it came with
    assert [told.seen_at for told in update.captions] == [held.at, held.at]
    assert update.held == ()


def test_two_free_throws_are_no_and_one() -> None:
    game = _game()
    _scored_and_fouled(game)
    game.bump(EDWARDS, fta=2, ftm=2)
    update = game.lines()
    assert told(update) == [_BASKET, _FOUL] and _held(update) == [HeldReason.FREE_THROW_GROUP]


def test_another_basket_by_the_side_tells_the_two_apart_with_no_assist() -> None:
    game = _game()
    _scored_and_fouled(game)
    game.bump(13, fg=1)
    game.bump(12, ast=1)
    assert told(game.lines()) == [
        _BASKET,
        _FOUL,
        FieldGoalMade(side=H, shooter="R.Gobert", value=TWO, assister="N.Reid"),
    ]


def test_the_clock_run_past_the_and_one_s_window_tells_the_two_apart() -> None:
    game = _game()
    _scored_and_fouled(game)
    assert told(game.slate(at_clock=clock(5, 39))) == [_BASKET, _FOUL]


def test_the_final_tells_an_and_one_still_waiting_apart() -> None:
    game = _game(period=4)
    _scored_and_fouled(game)
    game.slate(phase=BasketballPhase.FINAL)
    assert told(game.lines()) == [_BASKET, _FOUL]


def test_a_basket_taken_back_while_held_leaves_its_foul_told_alone() -> None:
    game = _game()
    _scored_and_fouled(game)
    game.bump(EDWARDS, fg=-1)
    game.players[EDWARDS].counts["fg_attempted"] -= 1
    update = game.lines()
    assert told(update) == [_FOUL] and update.held == ()


def test_a_basket_moved_to_a_teammate_while_held_goes_as_the_teammate_s_its_foul_beside_it() -> None:
    game = _game()
    _scored_and_fouled(game)
    game.bump(EDWARDS, fg=-1)
    game.players[EDWARDS].counts["fg_attempted"] -= 1
    game.bump(12, fg=1)
    assert told(game.lines()) == [FieldGoalMade(side=H, shooter="N.Reid", value=TWO), _FOUL]  # a change: told apart


def test_an_and_one_s_free_throws_as_a_trip_are_unchanged_by_the_join() -> None:
    game = _game()
    _scored_and_fouled(game)
    game.bump(EDWARDS, fta=1, ftm=0)
    update = game.lines()
    missed = FreeThrow(side=H, shooter="A.Edwards", place=1, made=False, game_made=0, game_attempted=1)
    assert told(update) == [_AND_ONE, missed]
    assert not told_as(update, FreeThrows)


def test_an_and_one_whose_foul_fouls_its_player_out_is_told_apart_basket_foul_out_then_free_throw() -> None:
    game = _game(period=4)
    game.bump(GRANT, pf=5)
    game.lines()
    held = _scored_and_fouled(game)
    assert told(held) == [] and _held(held) == [HeldReason.AND_ONE, HeldReason.AND_ONE]
    assert held.held[1].caption == FoulOut(side=A, player="J.Grant")
    assert held.fouls == (FoulCall(side=A, period=4),)
    game.bump(EDWARDS, fta=1, ftm=1)
    update = game.lines()
    assert told(update) == [_BASKET, FoulOut(side=A, player="J.Grant"), _FREE_THROW]
    assert [line.fouls for line in update.captions[1].players] == [6]
    assert update.held == ()
