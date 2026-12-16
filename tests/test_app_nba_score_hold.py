"""NBA's score hold: a side's score green from the pass its shown score rises, the play up that the rise makes stale,
the green held through the side's scoring caption, ended early by a play after it or the other side scoring, and
bounded when no scoring caption comes; and the score stepping up with its scoring captions while it's held."""

from __future__ import annotations

from datetime import timedelta

import pytest

from omni.app.nba_panel import PanelPolicy, PanelView, QueuedCaption
from omni.app.nba_score_hold import ScoreHold, ScoreHoldPolicy, ScoreRise, ShownScore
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


def _state(away: int, home: int, home_period: int | None = None) -> BasketballGameState:
    """A third quarter's state; the home side's points by period when ``home_period`` gives the third's."""
    periods = () if home_period is None else (home - home_period - 20, 20, home_period)
    return BasketballGameState(
        phase=BasketballPhase.LIVE,
        period=3,
        away=BasketballSide(score=away),
        home=BasketballSide(score=home, periods=periods),
    )


def _show(
    hold: ScoreHold,
    at: float,
    up: QueuedCaption | None = None,
    view: PanelView = PLAY,
    state: BasketballGameState | None = None,
    behind: tuple[QueuedCaption, ...] = (),
) -> ShownScore:
    """The hold's score at ``at`` seconds, beside the newest state it saw (58-70 unless given)."""
    return hold.show(T0 + at * S, state if state is not None else _state(58, 70), up, behind, view)


def _green(hold: ScoreHold, at: float, up: QueuedCaption | None = None, view: PanelView = PLAY) -> BySide[bool]:
    return _show(hold, at, up, view).green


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
    assert _green(hold, 0, None, PLAY) == NEITHER
    assert hold.shown(_state(58, 70), T0 + 10 * S, T0 + 10 * S) is not None
    assert _green(hold, 10, None, PLAY) == HOME


def test_the_same_read_again_or_an_older_one_is_no_rise() -> None:
    hold = _risen()
    assert hold.shown(_state(58, 72), T0 + 10 * S, T0 + 11 * S) is None
    assert hold.shown(_state(58, 72), T0 + 9 * S, T0 + 11 * S) is None
    assert hold.shown(_state(58, 70), T0 + 12 * S, T0 + 12 * S) is None  # newer, the same score


def test_both_sides_rising_in_one_read_green_both() -> None:
    hold = ScoreHold()
    hold.shown(_state(58, 68), T0, T0)
    assert hold.shown(_state(60, 70), T0 + 5 * S, T0 + 5 * S) == ScoreRise(frozenset({A, H}), T0 + 5 * S)
    assert _green(hold, 5, None, PLAY) == BOTH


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
    assert _green(hold, 12, None, PLAY) == HOME
    assert _green(hold, 14, basket, PLAY) == HOME
    assert hold.next_change(PLAY) is None  # carried: the caption's own end is the panel's
    assert _green(hold, 100, basket, PLAY) == HOME  # past the bound, while it is up
    assert _green(hold, 101, _up(_FOUL, 20, order=6), PLAY) == NEITHER  # the next play up


def test_a_blank_after_the_scoring_caption_ends_the_green() -> None:
    hold = _risen()
    _green(hold, 14, _up(_BASKET, 14, order=5), PLAY)
    assert _green(hold, 26, None, PLAY) == NEITHER


# --- ended early -------------------------------------------------------------------------------------------------


def test_a_play_after_the_rise_that_isnt_the_scoring_play_ends_the_green() -> None:
    hold = _risen()
    assert _green(hold, 11, _up(_FOUL, 4), PLAY) == HOME  # seen before the rise: no play after it
    assert _green(hold, 12, _up(Turnover(side=H, player="A.Edwards"), 12, order=2), PLAY) == NEITHER


def test_the_other_side_scoring_ends_the_green_and_greens_its_own() -> None:
    hold = _risen()
    assert hold.shown(_state(61, 70), T0 + 15 * S, T0 + 15 * S) == ScoreRise(frozenset({A}), T0 + 15 * S)
    assert _green(hold, 15, None, PLAY) == AWAY


# --- the bound ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "view, bound", [(PLAY, 60), (SLATE_ONLY, 12), (BREAK, 12)], ids=["play", "slate-only", "break"]
)
def test_with_no_scoring_caption_the_green_ends_at_the_bound(view: PanelView, bound: int) -> None:
    hold = _risen()
    assert hold.next_change(view) == T0 + (10 + bound) * S
    assert _green(hold, 9 + bound, None, view) == HOME
    assert _green(hold, 10 + bound, None, view) == NEITHER
    assert hold.next_change(view) is None


def test_a_policy_sets_its_own_bounds() -> None:
    hold = _risen(ScoreHold(ScoreHoldPolicy(with_captions=20 * S, without_captions=5 * S)))
    assert hold.policy.bound(PLAY) == 20 * S and hold.next_change(SLATE_ONLY) == T0 + 15 * S


def test_a_gap_forgets_the_scores_and_the_holds() -> None:
    hold = _risen()
    hold.reset()
    assert _green(hold, 11, None, PLAY) == NEITHER
    assert hold.shown(_state(58, 74), T0 + 5 * S, T0 + 20 * S) is None  # a baseline again, whatever its arrival


# --- the score steps with its captions --------------------------------------------------------------------------

_AND_ONE = FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.TWO, fouler="J.Grant")
_FREE_THROW = FreeThrow(side=H, shooter="A.Edwards", place=1, made=True, game_made=1, game_attempted=1)


def _scores(shown: ShownScore) -> tuple[int, int]:
    return shown.scores.away, shown.scores.home


def test_an_and_one_and_its_free_throw_waiting_keep_their_points_back_then_step_the_score_up_as_each_goes_up() -> None:
    hold = ScoreHold()
    hold.shown(_state(58, 68), T0, T0)
    assert _scores(_show(hold, 5, state=_state(58, 68))) == (58, 68)
    hold.shown(_state(58, 71), T0 + 10 * S, T0 + 10 * S)
    and_one, free_throw = _up(_AND_ONE, 10, order=5), _up(_FREE_THROW, 10, order=6)
    state = _state(58, 71)
    waiting = _show(hold, 10, None, state=state, behind=(and_one, free_throw))
    assert _scores(waiting) == (58, 68) and waiting.green == HOME and waiting.held == (and_one, free_throw)
    beside = _show(hold, 13, and_one, state=state, behind=(free_throw,))
    assert _scores(beside) == (58, 70) and beside.held == (free_throw,)
    assert _scores(_show(hold, 19, free_throw, state=state)) == (58, 71)


def test_points_the_card_showed_before_their_caption_came_stay_on_it() -> None:
    hold = _risen()  # 70 shown at 10 s, its play not yet told
    assert _scores(_show(hold, 10)) == (58, 70)
    hold.shown(_state(58, 71), T0 + 20 * S, T0 + 20 * S)  # the and-one and its free throw told, the free throw's point
    and_one, free_throw = _up(_AND_ONE, 10, order=5), _up(_FREE_THROW, 20, order=6)
    state = _state(58, 71)
    assert _scores(_show(hold, 20, None, state=state, behind=(and_one, free_throw))) == (58, 70)  # never below 70
    assert _scores(_show(hold, 23, and_one, state=state, behind=(free_throw,))) == (58, 70)
    assert _scores(_show(hold, 29, free_throw, state=state)) == (58, 71)


def test_the_held_back_points_show_once_the_hold_ends_their_captions_still_waiting() -> None:
    late = _up(_BASKET, 10, order=5)
    for end, state, view in (
        (70, _state(58, 70), PLAY),  # the bound
        (11, _state(61, 70), PLAY),  # the other side scoring
    ):
        hold = ScoreHold()
        hold.shown(_state(58, 68), T0, T0)
        _show(hold, 0, state=_state(58, 68))
        hold.shown(_state(58, 70), T0 + 10 * S, T0 + 10 * S)
        assert _scores(_show(hold, 10, behind=(late,))) == (58, 68)
        hold.shown(state, T0 + end * S, T0 + end * S)
        assert _scores(_show(hold, end, None, view, state, behind=(late,))) == (state.away.score, 70)
    superseded = ScoreHold()
    superseded.shown(_state(58, 68), T0, T0)
    _show(superseded, 0, state=_state(58, 68))
    superseded.shown(_state(58, 70), T0 + 10 * S, T0 + 10 * S)
    after = _up(Turnover(side=A, player="S.Sharpe"), 12, order=4)  # a play after the rise ends it
    assert _scores(_show(superseded, 12, after, behind=(late,))) == (58, 70)


def test_a_side_never_keeps_back_more_than_its_period_has_or_a_play_for_the_other_side() -> None:
    hold = ScoreHold()
    hold.shown(_state(58, 68, home_period=1), T0, T0)
    _show(hold, 0, state=_state(58, 68, home_period=1))
    state = _state(58, 71, home_period=4)  # three points to show, four in the period: the 3 fits whole
    hold.shown(state, T0 + 10 * S, T0 + 10 * S)
    three = _up(FieldGoalMade(side=H, shooter="A.Edwards", value=ShotValue.THREE), 10, order=5)
    other = _up(_AWAY_BASKET, 10, order=6)
    assert _scores(_show(hold, 10, None, state=state, behind=(three, other))) == (58, 68)
    tight = ScoreHold()
    tight.shown(_state(58, 68, home_period=0), T0, T0)
    _show(tight, 0, state=_state(58, 68, home_period=0))
    early = _state(58, 71, home_period=2)  # a period begun with two: the 3 doesn't fit in it, so it shows
    tight.shown(early, T0 + 10 * S, T0 + 10 * S)
    assert _scores(_show(tight, 10, None, state=early, behind=(three,))) == (58, 71)


def test_a_score_the_feed_takes_back_shows_as_the_feed_has_it() -> None:
    hold = _risen()
    _show(hold, 10)
    assert _scores(_show(hold, 11, state=_state(58, 68))) == (58, 68)  # no hold keeps a score the feed corrected
