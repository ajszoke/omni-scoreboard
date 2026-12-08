"""The red-zone touchdown reference: its branch from a released state, and the reference table of win figures before
and after a touchdown, computed independently from the original booster, that the branch and the compiled model must
reproduce."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from omni.core.enum import HomeAway, SeasonStage
from omni.domain.coverage import CoverageMap, FieldCoverage
from omni.domain.football import FootballField, FootballGameState, FootballInterval, SetPiece, TeamTimeouts
from omni.models.nfl_wp import NflWinProbability, open_nfl_wp
from omni.models.results import (
    AbsoluteWinSwing,
    ActionHorizon,
    Coverage,
    DriveHorizon,
    Estimate,
    LeverageIndex,
    Reduction,
    Result,
    TouchdownReference,
    Unavailable,
    UnavailableReason,
    WeightedDriveOutcome,
    WeightedNextState,
    WinMeasure,
)
from omni.models.states import (
    DecisionState,
    HalfReceiver,
    HypotheticalFootball,
    ReceiverBasis,
    ReleasedFootball,
    Scenario,
)
from omni.models.touchdown import ReferenceVersion, StandardTouchdown, TouchdownScenario
from tests.football_fixtures import nfl_game

GAME = dataclasses.replace(nfl_game(), stage=SeasonStage.REGULAR, neutral_site=False)  # PIT at CIN, 2026
HOME_RECEIVES = HalfReceiver(side=HomeAway.HOME, basis=ReceiverBasis.REPORTED_TOSS)
TWO_EACH = TeamTimeouts(away=2, home=2)
REFERENCE = StandardTouchdown()


def _model() -> NflWinProbability:
    model = open_nfl_wp()
    assert isinstance(model, NflWinProbability)
    return model


MODEL = _model()


def _state(**changes: Any) -> FootballGameState:
    """Q4 5:00, tied 21-21, the away team first-and-10 at the opponent's 15, two timeouts each."""
    fields: dict[str, Any] = {
        "period": 4,
        "clock_seconds": 300,
        "away_score": 21,
        "home_score": 21,
        "possession": HomeAway.AWAY,
        "down": 1,
        "distance": 10,
        "yards_to_goal": 15,
        "timeouts": TWO_EACH,
    }
    return FootballGameState(**{**fields, **changes})


def _released(
    state: FootballGameState | None = None, *, receiver: HalfReceiver | None = HOME_RECEIVES
) -> ReleasedFootball:
    return ReleasedFootball(game=GAME, generation=7, state=state if state is not None else _state(), receiver=receiver)


def _covered(**coverage: FieldCoverage) -> CoverageMap[FootballField]:
    return CoverageMap.of({FootballField(name): level for name, level in coverage.items()})


# --- the reference table ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "period, clock, margin, now, after, gain",
    [
        (1, 720, 0, 54.6, 59.6, 5.0),
        (2, 120, -3, 46.8, 55.1, 8.3),
        (3, 480, -7, 33.8, 42.3, 8.5),
        (4, 300, 0, 66.8, 79.7, 12.9),
        (4, 300, -4, 53.3, 58.5, 5.2),
        (4, 300, 3, 86.2, 92.4, 6.2),
        (4, 120, -6, 36.9, 46.3, 9.4),
        (4, 300, -14, 7.3, 7.8, 0.5),
    ],
)
def test_the_reference_table_reproduces_from_the_branch_and_the_compiled_model(
    period: int, clock: int, margin: int, now: float, after: float, gain: float
) -> None:
    # An away offense at the opponent's 15, first-and-10, two timeouts each; in the first half the defense (home)
    # receives the second half's kickoff. "Model now" and "Reference after TD", from the offense's view.
    state = _state(period=period, clock_seconds=clock, away_score=21 + margin, home_score=21)
    reference: TouchdownReference = REFERENCE
    swing = reference.evaluate(_released(state), MODEL)
    assert isinstance(swing, Estimate) and swing.coverage is Coverage.COMPLETE
    assert (round(100 * swing.value.before, 1), round(100 * swing.value.after, 1)) == (now, after)
    assert round(100 * swing.value.signed, 1) == gain
    assert swing.subject.scenario is Scenario.TOUCHDOWN_REFERENCE and swing.value.side is HomeAway.AWAY
    released = MODEL.win(_released(state))
    assert swing.subject.hypothetical and isinstance(released, Estimate) and not released.subject.hypothetical
    assert swing.model is MODEL.loaded.model and swing.capability == MODEL.loaded.entry.permission


def test_a_home_offense_s_gain_is_its_own_view_of_the_same_branch() -> None:
    home = _state(possession=HomeAway.HOME, away_score=24, home_score=17)  # the home team down 7 at the 15
    swing = REFERENCE.evaluate(_released(home), MODEL)
    assert isinstance(swing, Estimate) and swing.value.side is HomeAway.HOME
    now = MODEL.win(_released(home))
    assert isinstance(now, Estimate)
    assert swing.value.before == now.value.of(HomeAway.HOME) == now.value.home  # the home team's own view
    assert swing.value.after > swing.value.before  # tying the game late is worth a lot to it


# --- the branch -----------------------------------------------------------------------------------------------------


def test_the_branch_scores_seven_and_gives_the_other_team_first_and_ten_at_its_own_35_six_seconds_later() -> None:
    anchor = _released(_state(timeouts=TeamTimeouts(away=1, home=3)))
    branch = REFERENCE.branch(anchor)
    assert isinstance(branch, HypotheticalFootball)
    assert branch.anchor is anchor and branch.scenario is Scenario.TOUCHDOWN_REFERENCE
    after = branch.state
    assert (after.period, after.clock_seconds, after.away_score, after.home_score) == (4, 294, 28, 21)
    assert (after.possession, after.down, after.distance, after.yards_to_goal) == (HomeAway.HOME, 1, 10, 65)
    assert after.timeouts == TeamTimeouts(away=1, home=3)  # the timeouts each had before the snap
    assert after.set_piece is None and after.interval is None
    assert branch.receiver == anchor.receiver and branch.generation == anchor.generation


def test_the_branch_says_its_next_snap_rests_on_the_scenario_and_keeps_every_other_gap() -> None:
    anchor = _released(_state(coverage=_covered(spot=FieldCoverage.INFERRED, timeouts=FieldCoverage.INFERRED)))
    branch = REFERENCE.branch(anchor)
    assert isinstance(branch, HypotheticalFootball)
    assert branch.state.coverage[FootballField.SPOT] is FieldCoverage.REPORTED
    assert branch.state.coverage[FootballField.TIMEOUTS] is FieldCoverage.INFERRED


@pytest.mark.parametrize(
    "state, reason",
    [
        (_state(interval=FootballInterval.END_OF_QUARTER), UnavailableReason.INTERVAL),
        (_state(set_piece=SetPiece.KICKOFF, down=None, distance=None), UnavailableReason.SET_PIECE),
        (_state(possession=None, down=None, distance=None, yards_to_goal=None), UnavailableReason.POSSESSION_UNKNOWN),
        (_state(coverage=_covered(possession=FieldCoverage.DEFAULTED)), UnavailableReason.POSSESSION_UNKNOWN),
        (_state(coverage=_covered(period=FieldCoverage.UNAVAILABLE)), UnavailableReason.PERIOD_UNKNOWN),
        (_state(period=5), UnavailableReason.OVERTIME),
        (_state(coverage=_covered(score=FieldCoverage.UNAVAILABLE)), UnavailableReason.SCORE_UNKNOWN),
        (_state(coverage=_covered(clock=FieldCoverage.UNAVAILABLE)), UnavailableReason.CLOCK_UNKNOWN),
        (_state(clock_seconds=6), UnavailableReason.CLOCK_BOUNDARY),
    ],
)
def test_a_state_with_no_snap_to_score_on_or_no_room_for_the_restart_has_no_branch(
    state: FootballGameState, reason: UnavailableReason
) -> None:
    assert REFERENCE.branch(_released(state)) == Unavailable(reason)


def test_the_scenario_is_versioned_and_checked() -> None:
    assert REFERENCE.version is ReferenceVersion.TD_REF_1
    with pytest.raises(ValueError, match="scores"):
        TouchdownScenario(points=0)
    with pytest.raises(ValueError, match="scores"):
        TouchdownScenario(elapsed=0)
    with pytest.raises(ValueError, match="legal snap"):
        TouchdownScenario(restart_distance=70)
    with pytest.raises(ValueError, match="legal snap"):
        TouchdownScenario(restart_down=5)


# --- evaluating it ---------------------------------------------------------------------------------------------------


def test_a_state_the_model_can_t_score_passes_its_reason_on() -> None:
    assert isinstance(REFERENCE.evaluate(_released(receiver=None), MODEL), Estimate)  # the second half needs none
    first_half = _released(_state(period=1), receiver=None)
    assert REFERENCE.evaluate(first_half, MODEL) == Unavailable(UnavailableReason.RECEIVER_UNKNOWN)
    at_the_end = _released(_state(clock_seconds=6))  # the branch would land on 0:00, a period's boundary
    assert REFERENCE.evaluate(at_the_end, MODEL) == Unavailable(UnavailableReason.CLOCK_BOUNDARY)


def test_a_guessed_receiver_reduces_the_swing() -> None:
    guessed = HalfReceiver(side=HomeAway.HOME, basis=ReceiverBasis.OPENING_KICKOFF)
    swing = REFERENCE.evaluate(_released(_state(period=2), receiver=guessed), MODEL)
    assert isinstance(swing, Estimate)
    assert swing.coverage is Coverage.REDUCED and swing.reductions == {Reduction.GUESSED_RECEIVER}


class _RefusesBranches:
    """A model that scores a released state but no hypothetical branch."""

    def win(self, state: DecisionState) -> Result[WinMeasure]:
        if isinstance(state, HypotheticalFootball):
            return Unavailable(UnavailableReason.NON_FINITE)
        return MODEL.win(state)

    def next_outcomes(self, state: DecisionState, horizon: ActionHorizon) -> Result[tuple[WeightedNextState, ...]]:
        raise AssertionError("not read")

    def drive_outcomes(
        self, state: ReleasedFootball, horizon: DriveHorizon
    ) -> Result[tuple[WeightedDriveOutcome, ...]]:
        raise AssertionError("not read")

    def expected_swing(self, state: DecisionState, horizon: ActionHorizon) -> Result[AbsoluteWinSwing]:
        raise AssertionError("not read")

    def leverage(self, state: DecisionState, horizon: ActionHorizon) -> Result[LeverageIndex]:
        raise AssertionError("not read")


def test_a_branch_the_model_can_t_score_passes_its_reason_on() -> None:
    assert REFERENCE.evaluate(_released(), _RefusesBranches()) == Unavailable(UnavailableReason.NON_FINITE)
