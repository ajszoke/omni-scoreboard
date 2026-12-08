"""nflfastR's win probability on released NFL states: the feature adapter, the pinned model's answers and their
contracts, and a reference table of win figures before and after a touchdown, computed independently from the
original booster, that the adapter and the compiled model must reproduce."""

from __future__ import annotations

import dataclasses
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from omni.core.enum import HomeAway, League, SeasonStage
from omni.domain.coverage import CoverageMap, FieldCoverage
from omni.domain.football import FootballField, FootballGameState, FootballInterval, SetPiece, TeamTimeouts
from omni.domain.rules import RULES
from omni.models.nfl_wp import FeatureSlice, NflWinProbability, WpFeatures, features, open_nfl_wp
from omni.models.permissions import Capability, ModelId, ModelLifecycle
from omni.models.registry import NFL_WP, LoadedModel, LoadRefused, Refusal, load
from omni.models.results import (
    AbsoluteWinSwing,
    ActionHorizon,
    Coverage,
    DriveHorizon,
    DriveOutcome,
    Estimate,
    GameModel,
    LeverageIndex,
    Perspective,
    Reduction,
    Result,
    ScenarioSwing,
    Subject,
    TouchdownReference,
    Unavailable,
    UnavailableReason,
    WeightedDriveOutcome,
    WeightedNextState,
    WinMeasure,
    WinSemantics,
)
from omni.core.ids import SourceRef
from omni.models.states import (
    HalfReceiver,
    HypotheticalFootball,
    ReceiverBasis,
    ReleasedFootball,
    Scenario,
    Venue,
    VenueFact,
)
from tests.football_fixtures import nfl_game

GAME = dataclasses.replace(nfl_game(), stage=SeasonStage.REGULAR, neutral_site=False)  # PIT at CIN, 2026
HOME_RECEIVES = HalfReceiver(side=HomeAway.HOME, basis=ReceiverBasis.REPORTED_TOSS)
TWO_EACH = TeamTimeouts(away=2, home=2)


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
    state: FootballGameState | None = None,
    *,
    receiver: HalfReceiver | None = HOME_RECEIVES,
    generation: int = 7,
    venue: VenueFact | None = None,
    **game: Any,
) -> ReleasedFootball:
    return ReleasedFootball(
        game=dataclasses.replace(GAME, **game) if game else GAME,
        generation=generation,
        state=state if state is not None else _state(),
        receiver=receiver,
        venue=venue,
    )


def _venue(venue: Venue) -> VenueFact:
    return VenueFact(venue=venue, source=SourceRef("nflverse"), revision="1a71", scheduled="2026_11_PIT_CIN")


def _covered(**coverage: FieldCoverage) -> CoverageMap[FootballField]:
    return CoverageMap.of({FootballField(name): level for name, level in coverage.items()})


def _estimate(result: Result[WinMeasure]) -> Estimate[WinMeasure]:
    assert isinstance(result, Estimate), result
    return result


# --- the reference table ------------------------------------------------------------------------------------------


class _ReferenceBranch:
    """The touchdown reference branch, built only as far as the table needs: the possession team scores on this
    snap and makes the kick, and the other team starts first-and-10 at its own 35, six seconds later."""

    def evaluate(self, state: ReleasedFootball, model: GameModel) -> Result[ScenarioSwing]:
        now, offense = state.state, state.state.possession
        assert offense is not None
        scored = {HomeAway.AWAY: now.away_score, HomeAway.HOME: now.home_score}
        scored[offense] += 7
        restart = dataclasses.replace(
            now,
            clock_seconds=now.clock_seconds - 6,
            away_score=scored[HomeAway.AWAY],
            home_score=scored[HomeAway.HOME],
            possession=HomeAway.HOME if offense is HomeAway.AWAY else HomeAway.AWAY,
            down=1,
            distance=10,
            yards_to_goal=65,
        )
        branch = HypotheticalFootball(anchor=state, scenario=Scenario.TOUCHDOWN_REFERENCE, state=restart)
        before, after = model.win(state), model.win(branch)
        if isinstance(before, Unavailable):
            return before
        if isinstance(after, Unavailable):
            return after
        assert after.subject.hypothetical and not before.subject.hypothetical
        return Estimate(
            value=ScenarioSwing(
                scenario=Scenario.TOUCHDOWN_REFERENCE,
                side=offense,
                before=before.value.of(offense),
                after=after.value.of(offense),
            ),
            subject=after.subject,
            model=after.model,
            artifact=after.artifact,
            rules=after.rules,
            coverage=after.coverage,
            reductions=after.reductions,
            capability=after.capability,
        )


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
def test_the_reference_table_reproduces_from_the_adapter_and_the_compiled_model(
    period: int, clock: int, margin: int, now: float, after: float, gain: float
) -> None:
    # An away offense at the opponent's 15, first-and-10, two timeouts each; in the first half the defense (home)
    # receives the second half's kickoff. "Model now" and "Reference after TD", from the offense's view.
    state = _state(period=period, clock_seconds=clock, away_score=21 + margin, home_score=21)
    reference: TouchdownReference = _ReferenceBranch()
    swing = reference.evaluate(_released(state), MODEL)
    assert isinstance(swing, Estimate)
    assert (round(100 * swing.value.before, 1), round(100 * swing.value.after, 1)) == (now, after)
    assert round(100 * swing.value.signed, 1) == gain
    assert swing.subject.scenario is Scenario.TOUCHDOWN_REFERENCE and swing.value.side is HomeAway.AWAY


def test_the_reference_branch_passes_on_a_state_the_model_can_t_score() -> None:
    reference = _ReferenceBranch()
    assert isinstance(reference.evaluate(_released(receiver=None), MODEL), Estimate)  # the second half needs none
    first_half = _released(_state(period=1), receiver=None)
    assert reference.evaluate(first_half, MODEL) == Unavailable(UnavailableReason.RECEIVER_UNKNOWN)
    at_the_end = _released(_state(clock_seconds=6))  # the branch would land on 0:00, a period's boundary
    assert reference.evaluate(at_the_end, MODEL) == Unavailable(UnavailableReason.CLOCK_BOUNDARY)


# --- the venue ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "venue, neutral_site, reason",
    [
        (Venue.HOME_SITE, None, None),  # NFLMeta never says: the schedule release's fact does
        (Venue.NEUTRAL_SITE, None, UnavailableReason.NEUTRAL_VENUE),
        (Venue.HOME_SITE, True, UnavailableReason.NEUTRAL_VENUE),  # either saying neutral keeps it out
        (Venue.NEUTRAL_SITE, False, UnavailableReason.NEUTRAL_VENUE),
        (None, None, UnavailableReason.VENUE_UNKNOWN),
        (None, False, None),
    ],
)
def test_the_site_is_the_released_venue_fact_s_or_the_game_s_own_neutral_if_either_says_so(
    venue: Venue | None, neutral_site: bool | None, reason: UnavailableReason | None
) -> None:
    fact = _venue(venue) if venue is not None else None
    result = MODEL.win(_released(venue=fact, neutral_site=neutral_site))
    assert (result == Unavailable(reason)) if reason is not None else isinstance(result, Estimate)


def test_a_branch_reads_its_anchor_s_venue() -> None:
    anchor = _released(venue=_venue(Venue.HOME_SITE), neutral_site=None)
    branch = HypotheticalFootball(anchor=anchor, scenario=Scenario.TOUCHDOWN_REFERENCE, state=_state(clock_seconds=290))
    assert branch.venue == anchor.venue and isinstance(MODEL.win(branch), Estimate)


# --- the adapter ------------------------------------------------------------------------------------------------------


def test_the_adapter_maps_a_state_onto_the_eleven_inputs_in_upstream_s_order_and_transforms() -> None:
    # Q2 2:00, the home team up 24-21 on third-and-4 at the opponent's 42, one timeout left to the away team's three,
    # and receiving the second half's kickoff.
    state = _state(
        period=2,
        clock_seconds=120,
        away_score=21,
        home_score=24,
        possession=HomeAway.HOME,
        down=3,
        distance=4,
        yards_to_goal=42,
        timeouts=TeamTimeouts(away=3, home=1),
    )
    sliced = features(_released(state))
    assert isinstance(sliced, FeatureSlice) and sliced.possession is HomeAway.HOME and not sliced.reductions
    assert sliced.features == WpFeatures(
        receives_second_half=True,
        home=True,
        half_seconds=120,
        game_seconds=1920,
        score_differential=3,
        down=3,
        distance=4,
        yards_to_goal=42,
        offense_timeouts=1,
        defense_timeouts=3,
    )
    ratio = 3 / math.exp(-4 * (1680 / 3600))  # upstream's form of d * exp(4 * elapsed share), exactly
    assert sliced.features.diff_time_ratio == ratio == pytest.approx(3 * math.exp(4 * 1680 / 3600))
    assert sliced.features.vector() == (1.0, 1.0, 120.0, 1920.0, ratio, 3.0, 3.0, 4.0, 42.0, 1.0, 3.0)
    assert _estimate(MODEL.win(_released(state))).value.home == pytest.approx(0.7449764, abs=1e-6)  # the booster's


@pytest.mark.parametrize(
    "period, clock, half, game",
    [(1, 900, 1800, 3600), (1, 1, 901, 2701), (2, 900, 900, 2700), (2, 1, 1, 1801), (3, 900, 1800, 1800), (4, 1, 1, 1)],
)
def test_the_clock_reads_as_seconds_left_in_the_half_and_the_game(
    period: int, clock: int, half: int, game: int
) -> None:
    sliced = features(_released(_state(period=period, clock_seconds=clock)))
    assert isinstance(sliced, FeatureSlice)
    assert (sliced.features.half_seconds, sliced.features.game_seconds) == (half, game)


def test_after_halftime_the_receiver_input_is_zero_whatever_is_known() -> None:
    sliced = features(_released(_state(period=3), receiver=None))
    assert isinstance(sliced, FeatureSlice) and not sliced.features.receives_second_half


def test_a_receiver_guessed_from_the_opening_kickoff_marks_the_estimate_reduced_in_the_first_half_only() -> None:
    guessed = HalfReceiver(side=HomeAway.AWAY, basis=ReceiverBasis.OPENING_KICKOFF)
    first = _estimate(MODEL.win(_released(_state(period=1), receiver=guessed)))
    assert first.coverage is Coverage.REDUCED and first.reductions == {Reduction.GUESSED_RECEIVER}
    sliced = features(_released(_state(period=1), receiver=guessed))
    assert isinstance(sliced, FeatureSlice) and sliced.features.receives_second_half  # the away offense receives
    second = _estimate(MODEL.win(_released(_state(period=3), receiver=guessed)))
    assert second.coverage is Coverage.COMPLETE and not second.reductions


def test_zero_timeouts_are_a_known_zero_and_inferred_counts_are_known() -> None:
    none_left = _state(timeouts=TeamTimeouts(away=0, home=0), coverage=_covered(timeouts=FieldCoverage.INFERRED))
    sliced = features(_released(none_left))
    assert isinstance(sliced, FeatureSlice)
    assert (sliced.features.offense_timeouts, sliced.features.defense_timeouts) == (0, 0)


_UNKNOWN = FieldCoverage.UNAVAILABLE
_NONE = FieldCoverage.NOT_APPLICABLE


@pytest.mark.parametrize(
    "state, game, receiver, reason",
    [
        (_state(), {"stage": SeasonStage.POSTSEASON}, HOME_RECEIVES, UnavailableReason.UNSUPPORTED_STAGE),
        (_state(), {"stage": SeasonStage.UNKNOWN}, HOME_RECEIVES, UnavailableReason.UNSUPPORTED_STAGE),
        (
            _state(),
            {"scheduled_start": datetime(2024, 11, 10, 18, tzinfo=timezone.utc)},
            HOME_RECEIVES,
            UnavailableReason.UNSUPPORTED_SEASON,
        ),
        (_state(), {"neutral_site": None}, HOME_RECEIVES, UnavailableReason.VENUE_UNKNOWN),
        (_state(), {"neutral_site": True}, HOME_RECEIVES, UnavailableReason.NEUTRAL_VENUE),
        (_state(coverage=_covered(score=_UNKNOWN)), {}, HOME_RECEIVES, UnavailableReason.SCORE_UNKNOWN),
        (_state(coverage=_covered(period=_UNKNOWN)), {}, HOME_RECEIVES, UnavailableReason.PERIOD_UNKNOWN),
        (_state(interval=FootballInterval.END_OF_QUARTER), {}, HOME_RECEIVES, UnavailableReason.INTERVAL),
        (_state(period=2, interval=FootballInterval.HALFTIME, possession=None), {}, None, UnavailableReason.INTERVAL),
        (_state(period=5), {}, HOME_RECEIVES, UnavailableReason.OVERTIME),
        (_state(coverage=_covered(clock=_UNKNOWN)), {}, HOME_RECEIVES, UnavailableReason.CLOCK_UNKNOWN),
        (_state(clock_seconds=0), {}, HOME_RECEIVES, UnavailableReason.CLOCK_BOUNDARY),
        (_state(clock_seconds=901), {}, HOME_RECEIVES, UnavailableReason.CLOCK_BOUNDARY),
        (
            _state(set_piece=SetPiece.KICKOFF, down=None, distance=None, yards_to_goal=65),
            {},
            HOME_RECEIVES,
            UnavailableReason.SET_PIECE,
        ),
        (  # a try after a score: nothing describes a next snap
            _state(possession=None, down=None, distance=None, yards_to_goal=None),
            {},
            HOME_RECEIVES,
            UnavailableReason.NO_SNAP,
        ),
        (
            _state(possession=None, coverage=_covered(possession=_NONE)),
            {},
            HOME_RECEIVES,
            UnavailableReason.NO_SNAP,
        ),
        (
            _state(possession=None, coverage=_covered(possession=_UNKNOWN)),
            {},
            HOME_RECEIVES,
            UnavailableReason.POSSESSION_UNKNOWN,
        ),
        (
            _state(coverage=_covered(possession=FieldCoverage.DEFAULTED)),
            {},
            HOME_RECEIVES,
            UnavailableReason.POSSESSION_UNKNOWN,
        ),
        (
            _state(down=None, distance=None, coverage=_covered(down_distance=_UNKNOWN)),
            {},
            HOME_RECEIVES,
            UnavailableReason.DOWN_UNKNOWN,
        ),
        (
            _state(distance=None, coverage=_covered(down_distance=_UNKNOWN)),
            {},
            HOME_RECEIVES,
            UnavailableReason.DOWN_UNKNOWN,
        ),
        (
            _state(down=None, distance=None, coverage=_covered(down_distance=_NONE)),
            {},
            HOME_RECEIVES,
            UnavailableReason.NO_SNAP,
        ),
        (
            _state(yards_to_goal=None, coverage=_covered(spot=_UNKNOWN)),
            {},
            HOME_RECEIVES,
            UnavailableReason.SPOT_UNKNOWN,
        ),
        (_state(distance=0), {}, HOME_RECEIVES, UnavailableReason.DOWN_INCONSISTENT),
        (_state(distance=16), {}, HOME_RECEIVES, UnavailableReason.DOWN_INCONSISTENT),  # past the goal line
        (_state(timeouts=None), {}, HOME_RECEIVES, UnavailableReason.TIMEOUTS_UNKNOWN),
        (  # counted from a play log not yet read through
            _state(coverage=_covered(timeouts=_UNKNOWN)),
            {},
            HOME_RECEIVES,
            UnavailableReason.TIMEOUTS_UNKNOWN,
        ),
        (_state(period=1), {}, None, UnavailableReason.RECEIVER_UNKNOWN),
    ],
)
def test_a_state_outside_the_model_s_support_is_unavailable_with_its_reason_never_filled_in(
    state: FootballGameState, game: dict[str, Any], receiver: HalfReceiver | None, reason: UnavailableReason
) -> None:
    released = _released(state, receiver=receiver, **game)
    assert features(released) == Unavailable(reason)
    assert _model().win(released) == Unavailable(reason)
    assert reason in NFL_WP.evidence.exclusions or reason.value.endswith("_unknown")


# --- the model's answers ------------------------------------------------------------------------------------------


def test_a_win_figure_is_the_home_team_s_given_a_winner_with_its_provenance() -> None:
    estimate = _estimate(MODEL.win(_released()))
    raw = MODEL.loaded.forest.predict((0.0, 0.0, 300.0, 300.0, 0.0, 0.0, 1.0, 10.0, 15.0, 2.0, 2.0))
    assert estimate.value == WinMeasure(home=1.0 - raw, semantics=WinSemantics.IF_DECISIVE)  # away has the ball
    assert estimate.value.of(HomeAway.AWAY) == pytest.approx(0.6678658, abs=1e-6)
    assert estimate.value.perspective is Perspective.HOME and not estimate.value.tie
    assert estimate.subject == Subject(contest=GAME.id, generation=7)
    assert estimate.model is ModelId.NFL_WP_FASTR_2_1_0 and estimate.artifact == NFL_WP.artifact.sha256
    assert estimate.rules is RULES and estimate.coverage is Coverage.COMPLETE
    assert estimate.capability == Capability(lifecycle=ModelLifecycle.CANDIDATE)  # no use granted


def test_swapping_the_ball_reads_the_raw_figure_from_the_new_offense_s_side() -> None:
    mirrored = _state(possession=HomeAway.HOME)
    raw = MODEL.loaded.forest.predict((0.0, 1.0, 300.0, 300.0, 0.0, 0.0, 1.0, 10.0, 15.0, 2.0, 2.0))
    assert _estimate(MODEL.win(_released(mirrored))).value.home == raw  # home has the ball: no complement


@pytest.mark.parametrize("away, home, figure", [(17, 24, 1.0), (24, 17, 0.0), (20, 20, 0.5)])
def test_a_final_is_its_result_and_a_tie_is_a_named_neutral_equity(away: int, home: int, figure: float) -> None:
    final = _state(interval=FootballInterval.FINAL, away_score=away, home_score=home, possession=None, down=None)
    measure = _estimate(MODEL.win(_released(final, neutral_site=None))).value  # the result needs no support
    assert measure == WinMeasure(home=figure, semantics=WinSemantics.TERMINAL)
    assert measure.tie is (figure == 0.5)


def test_a_final_without_a_known_score_is_unavailable() -> None:
    final = _state(interval=FootballInterval.FINAL, coverage=_covered(score=_UNKNOWN))
    assert MODEL.win(_released(final)) == Unavailable(UnavailableReason.SCORE_UNKNOWN)


@pytest.mark.parametrize("score", [10**37, 10**400])
def test_a_score_past_what_the_evaluator_can_hold_is_unavailable_not_a_figure(score: int) -> None:
    assert MODEL.win(_released(_state(away_score=score))) == Unavailable(UnavailableReason.NON_FINITE)


def test_what_isn_t_built_yet_is_unavailable_never_made_up() -> None:
    released = _released()
    assert MODEL.next_outcomes(released, ActionHorizon.NEXT_ACTION) == Unavailable(UnavailableReason.NOT_IMPLEMENTED)
    assert MODEL.drive_outcomes(released, DriveHorizon.CURRENT_DRIVE) == Unavailable(UnavailableReason.NOT_IMPLEMENTED)
    swing = Unavailable(UnavailableReason.NO_SWING_ESTIMATOR)
    assert MODEL.expected_swing(released, ActionHorizon.NEXT_ACTION) == swing
    assert MODEL.leverage(released, ActionHorizon.NEXT_ACTION) == swing


# --- the cache ----------------------------------------------------------------------------------------------------


def _counted(model: NflWinProbability) -> list[ReleasedFootball | HypotheticalFootball]:
    asked: list[ReleasedFootball | HypotheticalFootball] = []
    original = model._win

    def counting(decision: ReleasedFootball | HypotheticalFootball) -> Result[WinMeasure]:
        asked.append(decision)
        return original(decision)

    model._win = counting  # type: ignore[method-assign]
    return asked


def test_a_repeated_poll_of_the_same_released_state_is_answered_from_the_cache_unchanged() -> None:
    model = _model()
    asked = _counted(model)
    first = model.win(_released())
    assert model.win(_released()) is first and len(asked) == 1


def test_a_new_generation_a_correction_or_another_game_is_asked_anew_never_carried_over() -> None:
    model = _model()
    asked = _counted(model)
    first = _estimate(model.win(_released()))
    newer = _estimate(model.win(_released(generation=8)))
    assert newer.subject.generation == 8 and newer.value == first.value and len(asked) == 2
    corrected = _estimate(model.win(_released(_state(away_score=24), generation=8)))
    assert corrected.value != first.value and len(asked) == 3
    other = dataclasses.replace(GAME, id=dataclasses.replace(GAME.id, raw="22921"))
    elsewhere = _estimate(model.win(ReleasedFootball(game=other, generation=8, state=_state(away_score=24))))
    assert elsewhere.subject.contest == other.id and len(asked) == 4
    assert model.win(_released(_state(away_score=24), generation=8)) is corrected  # each game keeps its own


def test_a_branch_is_cached_apart_from_its_anchor() -> None:
    model = _model()
    asked = _counted(model)
    anchor = _released()
    branch = HypotheticalFootball(anchor=anchor, scenario=Scenario.TOUCHDOWN_REFERENCE, state=_state(possession=None))
    model.win(anchor), model.win(branch), model.win(anchor), model.win(branch)
    assert len(asked) == 2
    assert branch.game is GAME and branch.generation == 7 and branch.receiver is HOME_RECEIVES
    assert branch.contest == GAME.id


def test_the_cache_holds_the_latest_answers_for_a_bounded_number_of_contests() -> None:
    model = NflWinProbability(MODEL.loaded, cache_size=1)
    asked = _counted(model)
    other = dataclasses.replace(GAME, id=dataclasses.replace(GAME.id, raw="22921"))
    model.win(_released()), model.win(ReleasedFootball(game=other, generation=7, state=_state()))
    model.win(_released())  # the oldest was dropped, so it's asked again
    assert len(asked) == 3


def test_the_model_refuses_a_cache_of_nothing_or_another_league_s_entry() -> None:
    with pytest.raises(ValueError, match="at least one answer"):
        NflWinProbability(MODEL.loaded, cache_size=0)
    mlb = dataclasses.replace(NFL_WP, identity=dataclasses.replace(NFL_WP.identity, league=League.MLB))
    with pytest.raises(ValueError, match="isn't an NFL model"):
        NflWinProbability(
            LoadedModel(entry=mlb, forest=MODEL.loaded.forest, manifest_sha256=MODEL.loaded.manifest_sha256)
        )


def test_opening_the_model_says_why_when_its_assets_aren_t_there(tmp_path: Path) -> None:
    refused = open_nfl_wp(assets=tmp_path)
    assert isinstance(refused, LoadRefused) and refused.reason is Refusal.MISSING
    assert isinstance(load(ModelId.NFL_WP_FASTR_2_1_0), LoadedModel)


# --- the result types' contracts ------------------------------------------------------------------------------


@pytest.mark.parametrize("figure", [math.nan, math.inf, -0.01, 1.01])
def test_a_win_figure_is_finite_and_within_zero_and_one(figure: float) -> None:
    with pytest.raises(ValueError, match="finite value within 0..1"):
        WinMeasure(home=figure, semantics=WinSemantics.IF_DECISIVE)


def test_a_final_s_equity_is_one_zero_or_one_half() -> None:
    with pytest.raises(ValueError, match="1 or 0 for the winner, or 0.5 for a tie"):
        WinMeasure(home=0.7, semantics=WinSemantics.TERMINAL)
    assert WinMeasure(home=0.25, semantics=WinSemantics.IF_DECISIVE).of(HomeAway.AWAY) == 0.75


def test_an_estimate_is_reduced_exactly_when_it_names_what_reduced_it() -> None:
    fields: dict[str, Any] = {
        "value": WinMeasure(home=0.5, semantics=WinSemantics.IF_DECISIVE),
        "subject": Subject(contest=GAME.id, generation=0),
        "model": ModelId.NFL_WP_FASTR_2_1_0,
        "artifact": NFL_WP.artifact.sha256,
        "rules": RULES,
        "capability": NFL_WP.permission,
    }
    with pytest.raises(ValueError, match="names what reduced it"):
        Estimate(coverage=Coverage.REDUCED, **fields)
    with pytest.raises(ValueError, match="names what reduced it"):
        Estimate(coverage=Coverage.COMPLETE, reductions=frozenset({Reduction.GUESSED_RECEIVER}), **fields)


@pytest.mark.parametrize(
    "build, message",
    [
        (lambda: WeightedNextState(probability=1.5, state=_state()), "next state's chance"),
        (lambda: WeightedDriveOutcome(probability=-0.1, outcome=DriveOutcome.PUNT), "drive outcome's chance"),
        (lambda: AbsoluteWinSwing(math.nan), "expected swing"),
        (lambda: LeverageIndex(value=-1.0, normalizer=0.05), "finite and non-negative"),
        (lambda: LeverageIndex(value=math.inf, normalizer=0.05), "finite and non-negative"),
        (lambda: LeverageIndex(value=1.0, normalizer=0.0), "finite and positive"),
        (lambda: LeverageIndex(value=1.0, normalizer=math.nan), "finite and positive"),
        (
            lambda: ScenarioSwing(scenario=Scenario.TOUCHDOWN_REFERENCE, side=HomeAway.AWAY, before=0.5, after=1.2),
            "win figure",
        ),
        (lambda: ReleasedFootball(game=GAME, generation=-1, state=_state()), "can't be negative"),
        (
            lambda: ReleasedFootball(
                game=dataclasses.replace(GAME, league=League.MLB, id=dataclasses.replace(GAME.id, league=League.MLB)),
                generation=0,
                state=_state(),
            ),
            "isn't an NFL game",
        ),
    ],
)
def test_the_result_and_state_types_refuse_what_can_t_be(build: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        build()


def test_the_well_formed_result_types_hold_their_values() -> None:
    assert WeightedNextState(probability=1.0, state=_state()).probability == 1.0
    assert WeightedDriveOutcome(probability=0.2, outcome=DriveOutcome.TOUCHDOWN).outcome is DriveOutcome.TOUCHDOWN
    assert AbsoluteWinSwing(0.04).value == 0.04
    assert LeverageIndex(value=1.0, normalizer=0.04).value == 1.0
    swing = ScenarioSwing(scenario=Scenario.TOUCHDOWN_REFERENCE, side=HomeAway.HOME, before=0.6, after=0.55)
    assert swing.signed == pytest.approx(-0.05)  # the raw sign is kept; any floor is the policy's
    assert _released().contest == GAME.id
