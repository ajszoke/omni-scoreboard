"""The red-zone factor of `omni-board-policy/5`: what a released state qualifies for (`measure`), the factor's
arithmetic, and what the board's policy lets through at each decision (`RedZoneGate`)."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from omni.core.enum import HomeAway, League, SeasonStage
from omni.core.ids import LeagueScopedId, SourceRef
from omni.domain.coverage import CoverageMap, FieldCoverage
from omni.domain.football import FootballField, FootballGameState, FootballInterval, SetPiece, TeamTimeouts
from omni.models.nfl_wp import NflWinProbability, open_nfl_wp
from omni.models.permissions import Capability, ModelId, ModelLifecycle, ModelUse
from omni.models.results import Coverage, Estimate, Reduction, UnavailableReason
from omni.models.states import HalfReceiver, ReceiverBasis, ReleasedFootball
from omni.models.touchdown import ReferenceVersion, StandardTouchdown
from omni.policy.red_zone import (
    RedZoneFactor,
    RedZoneGate,
    RedZoneMask,
    RedZoneOpportunity,
    RedZoneWeights,
    measure,
)
from tests.football_fixtures import nfl_game

GAME = dataclasses.replace(nfl_game(), stage=SeasonStage.REGULAR, neutral_site=False)  # PIT at CIN, 2026
CONTEST = GAME.id
TOSS = HalfReceiver(side=HomeAway.HOME, basis=ReceiverBasis.REPORTED_TOSS)
WEIGHTS = RedZoneWeights()


def _with(capability: Capability) -> NflWinProbability:
    model = open_nfl_wp()
    assert isinstance(model, NflWinProbability)
    loaded = model.loaded
    return NflWinProbability(
        dataclasses.replace(loaded, entry=dataclasses.replace(loaded.entry, permission=capability))
    )


GRANTED = _with(Capability(lifecycle=ModelLifecycle.SHADOW, grants=frozenset({ModelUse.TD_REFERENCE})))
DENIED = _with(Capability(lifecycle=ModelLifecycle.SHADOW, grants=frozenset({ModelUse.BASE_ROTATION})))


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
        "timeouts": TeamTimeouts(away=2, home=2),
    }
    return FootballGameState(**{**fields, **changes})


def _released(
    state: FootballGameState | None = None, *, receiver: HalfReceiver | None = TOSS, generation: int = 3, **game: Any
) -> ReleasedFootball:
    return ReleasedFootball(
        game=dataclasses.replace(GAME, **game) if game else GAME,
        generation=generation,
        state=state if state is not None else _state(),
        receiver=receiver,
    )


def _covered(**coverage: FieldCoverage) -> CoverageMap[FootballField]:
    return CoverageMap.of({FootballField(name): level for name, level in coverage.items()})


# --- the factor's arithmetic ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "gain, factor", [(0.0, 1.0), (-0.05, 1.0), (0.05, 1.10), (0.129, 1.258), (0.2, 1.4), (0.5, 1.4)]
)
def test_the_factor_is_one_plus_twice_the_gain_capped_at_forty_percent(gain: float, factor: float) -> None:
    assert WEIGHTS.factor(gain) == pytest.approx(factor)


def test_a_league_s_mass_counts_a_quarter_of_the_increment() -> None:
    assert WEIGHTS.mass(1.0) == 1.0
    assert WEIGHTS.mass(1.4) == pytest.approx(1.10)  # the cap moves a league's mass by a tenth at most


@pytest.mark.parametrize(
    "changes, said",
    [
        ({"gain": 0.0}, "positive"),
        ({"cap": -0.1}, "positive"),
        ({"mass_share": 1.5}, "positive"),
        ({"nearest": 0}, "span"),
        ({"farthest": 120}, "span"),
        ({"nearest": 21}, "span"),
    ],
)
def test_the_weights_are_checked(changes: dict[str, Any], said: str) -> None:
    with pytest.raises(ValueError, match=said):
        RedZoneWeights(**changes)


# --- measuring a released state -------------------------------------------------------------------------------------


def test_a_red_zone_snap_with_every_input_known_qualifies_with_the_reference_gain() -> None:
    opportunity = measure(_released(), GRANTED)
    assert opportunity.qualifies and opportunity.mask is None and opportunity.detail is None
    assert opportunity.reference is ReferenceVersion.TD_REF_1 and opportunity.model is ModelId.NFL_WP_FASTR_2_1_0
    assert (opportunity.contest, opportunity.generation) == (CONTEST, 3)
    assert opportunity.swing is not None and round(100 * opportunity.swing.value.before, 1) == 66.8
    assert opportunity.signed is not None and round(100 * opportunity.signed, 1) == 12.9
    assert opportunity.gain == opportunity.signed
    assert round(WEIGHTS.factor(opportunity.gain), 2) == 1.26  # the reference table's Q4 5:00 tied row


def test_a_negative_raw_gain_is_kept_signed_and_floored_at_zero() -> None:
    # Q2 5:00, up 32-21, first-and-goal at the 3: the model has already credited the score, and the touchdown gives
    # the ball back to a team that receives the second half's kickoff too.
    ahead = _state(period=2, clock_seconds=300, away_score=32, home_score=21, yards_to_goal=3, distance=3)
    opportunity = measure(_released(ahead), GRANTED)
    assert opportunity.qualifies and opportunity.signed is not None
    assert round(100 * opportunity.signed, 1) == -6.0
    assert opportunity.gain == 0.0 and WEIGHTS.factor(opportunity.gain) == 1.0


@pytest.mark.parametrize(
    "state, mask",
    [
        (
            _state(interval=FootballInterval.FINAL, possession=None, down=None, distance=None, yards_to_goal=None),
            RedZoneMask.INTERVAL,
        ),
        (_state(period=5), RedZoneMask.OVERTIME),
        (_state(set_piece=SetPiece.KICKOFF, down=None, distance=None, yards_to_goal=65), RedZoneMask.SET_PIECE),
        (_state(possession=None, down=None, distance=None, yards_to_goal=None), RedZoneMask.NO_SNAP),
        (_state(coverage=_covered(down_distance=FieldCoverage.DEFAULTED)), RedZoneMask.NO_SNAP),
        (_state(coverage=_covered(spot=FieldCoverage.UNAVAILABLE)), RedZoneMask.NO_SNAP),
        (_state(distance=0), RedZoneMask.DOWN_INVALID),
        (_state(distance=16), RedZoneMask.DOWN_INVALID),
        (_state(yards_to_goal=21), RedZoneMask.OUTSIDE_RED_ZONE),
        (_state(coverage=_covered(clock=FieldCoverage.UNAVAILABLE)), RedZoneMask.CLOCK_UNKNOWN),
        (_state(clock_seconds=30), RedZoneMask.QUARTER_END),
        (_state(period=2, clock_seconds=12), RedZoneMask.QUARTER_END),
        (_state(clock_seconds=120, away_score=13), RedZoneMask.LATE_TRAILING),
    ],
)
def test_a_state_that_isn_t_an_ordinary_red_zone_snap_has_no_factor(
    state: FootballGameState, mask: RedZoneMask
) -> None:
    opportunity = measure(_released(state), GRANTED)
    assert opportunity.mask is mask and opportunity.swing is None and opportunity.gain == 0.0
    assert opportunity.signed is None


@pytest.mark.parametrize(
    "state, behind",
    [
        (_state(clock_seconds=121, away_score=13), False),  # before the last two minutes
        (_state(clock_seconds=120, away_score=14), False),  # a touchdown and the kick tie it
        (_state(period=3, clock_seconds=120, away_score=13), False),  # not the fourth quarter
        (_state(clock_seconds=60, away_score=13, coverage=_covered(score=FieldCoverage.UNAVAILABLE)), False),
    ],
)
def test_only_a_fourth_quarter_offense_still_behind_after_seven_is_late_and_trailing(
    state: FootballGameState, behind: bool
) -> None:
    opportunity = measure(_released(state), GRANTED)
    assert (opportunity.mask is RedZoneMask.LATE_TRAILING) is behind


def test_the_home_offense_s_late_deficit_reads_from_its_own_side() -> None:
    home = _state(clock_seconds=100, possession=HomeAway.HOME, away_score=30, home_score=21)
    assert measure(_released(home), GRANTED).mask is RedZoneMask.LATE_TRAILING
    assert measure(_released(dataclasses.replace(home, home_score=23)), GRANTED).qualifies


@pytest.mark.parametrize(
    "released, detail",
    [
        (_released(stage=SeasonStage.POSTSEASON), UnavailableReason.UNSUPPORTED_STAGE),
        (_released(neutral_site=None), UnavailableReason.VENUE_UNKNOWN),
        (_released(neutral_site=True), UnavailableReason.NEUTRAL_VENUE),
        (_released(_state(timeouts=None)), UnavailableReason.TIMEOUTS_UNKNOWN),
        (_released(_state(period=1), receiver=None), UnavailableReason.RECEIVER_UNKNOWN),
        (_released(_state(clock_seconds=31, period=1, away_score=21)), None),  # qualifies: the branch lands at 0:25
    ],
)
def test_the_model_s_own_refusals_are_named(released: ReleasedFootball, detail: UnavailableReason | None) -> None:
    opportunity = measure(released, GRANTED, model_id=ModelId.NFL_WP_FASTR_2_1_0)
    if detail is None:
        assert opportunity.qualifies
        return
    assert opportunity.mask is RedZoneMask.MODEL_UNAVAILABLE and opportunity.detail is detail
    assert opportunity.model is ModelId.NFL_WP_FASTR_2_1_0 and opportunity.swing is None


def test_a_guessed_receiver_keeps_the_estimate_but_not_the_factor() -> None:
    guessed = HalfReceiver(side=HomeAway.HOME, basis=ReceiverBasis.OPENING_KICKOFF)
    opportunity = measure(_released(_state(period=2), receiver=guessed), GRANTED)
    assert opportunity.mask is RedZoneMask.REDUCED and opportunity.swing is not None
    assert opportunity.swing.coverage is Coverage.REDUCED and opportunity.gain == 0.0
    assert opportunity.signed is not None and opportunity.signed > 0  # the trace keeps what the model said


def test_a_valid_prediction_from_a_model_without_the_grant_has_no_factor() -> None:
    opportunity = measure(_released(), DENIED)
    assert opportunity.mask is RedZoneMask.NOT_GRANTED and opportunity.swing is not None
    assert opportunity.gain == 0.0 and opportunity.signed is not None and opportunity.signed > 0.1


def test_a_custom_reference_and_red_zone_are_read() -> None:
    narrow = RedZoneWeights(farthest=10)
    assert measure(_released(), GRANTED, weights=narrow).mask is RedZoneMask.OUTSIDE_RED_ZONE
    assert measure(_released(), GRANTED, reference=StandardTouchdown()).qualifies


# --- the measurement's contract ---------------------------------------------------------------------------------------


def _swing() -> Estimate[Any]:
    swing = measure(_released(), GRANTED).swing
    assert swing is not None
    return swing


def _opportunity(**changes: Any) -> RedZoneOpportunity:
    fields: dict[str, Any] = {"contest": CONTEST, "generation": 1, "reference": ReferenceVersion.TD_REF_1}
    return RedZoneOpportunity(**{**fields, **changes})


def test_a_measurement_is_coherent() -> None:
    with pytest.raises(ValueError, match="negative"):
        _opportunity(generation=-1, mask=RedZoneMask.NO_SNAP)
    with pytest.raises(ValueError, match="model's reason"):
        _opportunity(mask=RedZoneMask.MODEL_UNAVAILABLE)
    with pytest.raises(ValueError, match="model's reason"):
        _opportunity(mask=RedZoneMask.NO_SNAP, detail=UnavailableReason.OVERTIME)
    with pytest.raises(ValueError, match="complete estimate"):
        _opportunity()
    reduced = dataclasses.replace(
        _swing(), coverage=Coverage.REDUCED, reductions=frozenset({Reduction.GUESSED_RECEIVER})
    )
    with pytest.raises(ValueError, match="complete estimate"):
        _opportunity(model=ModelId.NFL_WP_FASTR_2_1_0, swing=reduced)
    with pytest.raises(ValueError, match="own model"):
        _opportunity(swing=_swing())
    elsewhere = LeagueScopedId(League.NFL, SourceRef("nflmeta"), "1")
    with pytest.raises(ValueError, match="own model"):
        _opportunity(contest=elsewhere, model=ModelId.NFL_WP_FASTR_2_1_0, swing=_swing())


def test_a_factor_is_coherent() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        RedZoneFactor(contest=CONTEST, value=0.9, mask=None)
    with pytest.raises(ValueError, match="exactly 1"):
        RedZoneFactor(contest=CONTEST, value=1.2, mask=RedZoneMask.BREAK)
    other = measure(_released(), GRANTED)
    elsewhere = LeagueScopedId(League.NFL, SourceRef("nflmeta"), "1")
    with pytest.raises(ValueError, match="own game"):
        RedZoneFactor(contest=elsewhere, value=1.0, mask=RedZoneMask.BREAK, opportunity=other)


# --- the gate at each decision ------------------------------------------------------------------------------------


def _measured(generation: int, state: FootballGameState | None = None) -> RedZoneOpportunity:
    return measure(_released(state, generation=generation), GRANTED)


def test_a_fresh_drawable_qualifying_game_out_of_a_break_takes_its_factor() -> None:
    gate = RedZoneGate()
    factor = gate.factor(CONTEST, _measured(1), fresh=True, drawable=True, in_break=False)
    assert factor.mask is None and factor.value == pytest.approx(1.258, abs=1e-3)
    assert factor.opportunity is not None and factor.opportunity.generation == 1
    assert gate.weights == RedZoneWeights()


def test_a_game_with_no_measurement_has_none() -> None:
    factor = RedZoneGate().factor(CONTEST, None, fresh=True, drawable=True, in_break=False)
    assert (factor.value, factor.mask, factor.opportunity) == (1.0, RedZoneMask.NOT_MEASURED, None)


def test_a_state_that_doesn_t_qualify_keeps_its_own_reason() -> None:
    far = _measured(1, _state(yards_to_goal=40))
    assert RedZoneGate().factor(CONTEST, far, fresh=True, drawable=True, in_break=False).mask is (
        RedZoneMask.OUTSIDE_RED_ZONE
    )


def test_a_card_that_can_t_be_drawn_has_none_and_blocks_nothing() -> None:
    gate = RedZoneGate()
    assert gate.factor(CONTEST, _measured(1), fresh=True, drawable=False, in_break=False).mask is (
        RedZoneMask.NOT_DRAWABLE
    )
    assert gate.factor(CONTEST, _measured(1), fresh=True, drawable=True, in_break=False).mask is None


def test_a_break_holds_the_factor_until_new_action_is_released_however_the_lease_ends() -> None:
    gate = RedZoneGate()
    assert gate.factor(CONTEST, _measured(4), fresh=True, drawable=True, in_break=True).mask is RedZoneMask.BREAK
    # The lease ran out (or was revoked) with the same released state: still none.
    held = gate.factor(CONTEST, _measured(4), fresh=True, drawable=True, in_break=False)
    assert (held.mask, held.value) == (RedZoneMask.AWAITING_ACTION, 1.0)
    # A newer released state is new action: the factor is back.
    assert gate.factor(CONTEST, _measured(5), fresh=True, drawable=True, in_break=False).mask is None


def test_a_stale_game_waits_for_a_state_released_after_it_recovers() -> None:
    gate = RedZoneGate()
    assert gate.factor(CONTEST, _measured(2), fresh=False, drawable=True, in_break=False).mask is RedZoneMask.STALE
    assert gate.factor(CONTEST, _measured(2), fresh=True, drawable=True, in_break=False).mask is RedZoneMask.GAP
    assert gate.factor(CONTEST, _measured(3), fresh=True, drawable=True, in_break=False).mask is None


def test_a_gap_in_the_board_holds_every_measured_game_until_its_next_release() -> None:
    gate = RedZoneGate()
    other = LeagueScopedId(League.NFL, SourceRef("nflmeta"), "other")
    gate.factor(CONTEST, _measured(7), fresh=True, drawable=True, in_break=False)
    gate.gap()
    assert gate.factor(CONTEST, _measured(7), fresh=True, drawable=True, in_break=False).mask is RedZoneMask.GAP
    assert gate.factor(CONTEST, _measured(8), fresh=True, drawable=True, in_break=False).mask is None
    unseen = measure(_released(generation=1, id=other), GRANTED)
    assert gate.factor(other, unseen, fresh=True, drawable=True, in_break=False).mask is None  # not seen before it


def test_a_game_forgotten_starts_afresh() -> None:
    gate = RedZoneGate()
    gate.factor(CONTEST, _measured(4), fresh=True, drawable=True, in_break=True)
    gate.forget(())
    assert gate.factor(CONTEST, _measured(4), fresh=True, drawable=True, in_break=False).mask is None
    gate.factor(CONTEST, _measured(4), fresh=True, drawable=True, in_break=True)
    gate.forget((CONTEST,))
    assert gate.factor(CONTEST, _measured(4), fresh=True, drawable=True, in_break=False).mask is (
        RedZoneMask.AWAITING_ACTION
    )
