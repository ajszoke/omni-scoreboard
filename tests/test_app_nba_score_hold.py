"""NBA's score hold: a side's score green from the pass its shown score rises, the play up that the rise makes stale,
the green held through the side's scoring caption, ended early by a play after it or the other side scoring, and
bounded when no scoring caption comes."""

from __future__ import annotations

from datetime import timedelta

import pytest

from omni.app.nba_panel import PanelPolicy, PanelView, QueuedCaption
from omni.app.nba_score_hold import ScoreHold, ScoreHoldPolicy, ScoreRise
from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway
from omni.domain.basketball import BasketballGameState, BasketballPhase, BasketballSide, BySide, PlayerLine
from omni.events.basketball import BasketballCaption, FieldGoalMade, FreeThrow, PersonalFoul, ShotValue, Turnover

A, H = HomeAway.AWAY, HomeAway.HOME
S = timedelta(seconds=1)
T0 = MonotonicTime(1000.0)
_LINES: BySide[tuple[PlayerLine, ...]] = BySide((), ())
PLAY = PanelView(live=True, timeout=False, lines=_LINES, shown=T0)
SLATE_ONLY = PanelView(live=True, timeout=False, lines=None, shown=T0)
BREAK = PanelView(live=False, timeout=False, lines=_LINES, shown=T0)
NEITHER, AWAY, HOME, BOTH = BySide(False, False), BySide(True, False), BySide(False, True), BySide(True, True)

_FOUL = PersonalFoul(side=A, player="J.Grant", count=1)
_BASKET = FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO)
_AWAY_BASKET = FieldGoalMade(side=A, shooter="S.Sharpe", value=ShotValue.TWO)


def _state(away: int, home: int) -> BasketballGameState:
    return BasketballGameState(
        phase=BasketballPhase.LIVE, period=3, away=BasketballSide(score=away), home=BasketballSide(score=home)
    )


def _up(caption: BasketballCaption, seen: float, order: int = 1) -> QueuedCaption:
    start, end = PanelPolicy().bounds(caption)
    release = T0 + seen * S
    return QueuedCaption(
        order=order,
        caption=caption,
        seen=release,
        release=release,
        latest_start=release + start,
        hard_end=release + end,
    )


def _risen(hold: ScoreHold | None = None) -> ScoreHold:
    """A hold that saw 58-68, then MIN's 70 on a read that arrived at 10 s, shown at 10 s."""
    hold = hold if hold is not None else ScoreHold()
    hold.shown(_state(58, 68), T0, T0)
    assert hold.shown(_state(58, 70), T0 + 10 * S, T0 + 10 * S) == ScoreRise(frozenset({H}), T0 + 10 * S)
    return hold


# --- green on a rise --------------------------------------------------------------------------------------------


def test_a_rise_greens_its_side_at_once_with_no_caption_up() -> None:
    hold = ScoreHold()
    assert hold.shown(_state(58, 68), T0, T0) is None  # the first state: nothing to rise from
    assert hold.greens(T0, None, PLAY) == NEITHER
    assert hold.shown(_state(58, 70), T0 + 10 * S, T0 + 10 * S) is not None
    assert hold.greens(T0 + 10 * S, None, PLAY) == HOME


def test_the_same_read_again_or_an_older_one_is_no_rise() -> None:
    hold = _risen()
    assert hold.shown(_state(58, 72), T0 + 10 * S, T0 + 11 * S) is None
    assert hold.shown(_state(58, 72), T0 + 9 * S, T0 + 11 * S) is None
    assert hold.shown(_state(58, 70), T0 + 12 * S, T0 + 12 * S) is None  # newer, the same score


def test_both_sides_rising_in_one_read_green_both() -> None:
    hold = ScoreHold()
    hold.shown(_state(58, 68), T0, T0)
    assert hold.shown(_state(60, 70), T0 + 5 * S, T0 + 5 * S) == ScoreRise(frozenset({A, H}), T0 + 5 * S)
    assert hold.greens(T0 + 5 * S, None, PLAY) == BOTH


# --- a stale play ---------------------------------------------------------------------------------------------------


def test_a_play_seen_by_the_rise_that_scores_nothing_for_the_side_is_stale() -> None:
    rise = ScoreRise(frozenset({H}), T0 + 10 * S)
    policy = ScoreHoldPolicy()
    assert policy.stale(_up(_FOUL, 4), rise)
    assert policy.stale(_up(_AWAY_BASKET, 10), rise)  # the other side's, seen with the read that rose
    assert not policy.stale(_up(_FOUL, 11), rise)  # seen after the rise: a play that follows it
    assert not policy.stale(_up(_BASKET, 4), rise)  # the side's own scoring play: what the rise is
    made = FreeThrow(side=H, shooter="A.Edwards", place=1, made=True, game_made=1, game_attempted=1)
    assert not policy.stale(_up(made, 4), rise)


# --- held through the scoring caption --------------------------------------------------------------------------------


def test_the_green_holds_through_the_scoring_caption_and_ends_as_it_comes_down() -> None:
    hold = _risen()
    basket = _up(_BASKET, 14, order=5)
    assert hold.greens(T0 + 12 * S, None, PLAY) == HOME
    assert hold.greens(T0 + 14 * S, basket, PLAY) == HOME
    assert hold.next_change(PLAY) is None  # carried: the caption's own end is the panel's
    assert hold.greens(T0 + 100 * S, basket, PLAY) == HOME  # past the bound, while it is up
    assert hold.greens(T0 + 101 * S, _up(_FOUL, 20, order=6), PLAY) == NEITHER  # the next play up


def test_a_blank_after_the_scoring_caption_ends_the_green() -> None:
    hold = _risen()
    hold.greens(T0 + 14 * S, _up(_BASKET, 14, order=5), PLAY)
    assert hold.greens(T0 + 26 * S, None, PLAY) == NEITHER


# --- ended early -------------------------------------------------------------------------------------------------


def test_a_play_after_the_rise_that_isnt_the_scoring_play_ends_the_green() -> None:
    hold = _risen()
    assert hold.greens(T0 + 11 * S, _up(_FOUL, 4), PLAY) == HOME  # seen before the rise: no play after it
    assert hold.greens(T0 + 12 * S, _up(Turnover(side=H, player="A.Edwards"), 12, order=2), PLAY) == NEITHER


def test_the_other_side_scoring_ends_the_green_and_greens_its_own() -> None:
    hold = _risen()
    assert hold.shown(_state(61, 70), T0 + 15 * S, T0 + 15 * S) == ScoreRise(frozenset({A}), T0 + 15 * S)
    assert hold.greens(T0 + 15 * S, None, PLAY) == AWAY


# --- the bound ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "view, bound", [(PLAY, 60), (SLATE_ONLY, 12), (BREAK, 12)], ids=["play", "slate-only", "break"]
)
def test_with_no_scoring_caption_the_green_ends_at_the_bound(view: PanelView, bound: int) -> None:
    hold = _risen()
    assert hold.next_change(view) == T0 + (10 + bound) * S
    assert hold.greens(T0 + (9 + bound) * S, None, view) == HOME
    assert hold.greens(T0 + (10 + bound) * S, None, view) == NEITHER
    assert hold.next_change(view) is None


def test_a_policy_sets_its_own_bounds() -> None:
    hold = _risen(ScoreHold(ScoreHoldPolicy(with_captions=20 * S, without_captions=5 * S)))
    assert hold.policy.bound(PLAY) == 20 * S and hold.next_change(SLATE_ONLY) == T0 + 15 * S


def test_a_gap_forgets_the_scores_and_the_holds() -> None:
    hold = _risen()
    hold.reset()
    assert hold.greens(T0 + 11 * S, None, PLAY) == NEITHER
    assert hold.shown(_state(58, 74), T0 + 5 * S, T0 + 20 * S) is None  # a baseline again, whatever its arrival
