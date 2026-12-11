"""nflfastR's win probability on Omni's released NFL states: the feature adapter, and the pinned model behind it.

**The adapter** turns a released (or hypothetical) state into the model's 11 inputs, in upstream's order and with
its transforms, from the possession team's view:

| Input | From |
|---|---|
| ``receive_2h_ko`` | in periods 1 and 2, whether the possession team receives the second half's kickoff; 0 after |
| ``home`` | whether the possession team is the designated home team |
| ``half_seconds_remaining`` | ``(Q mod 2) * 900 + c``, for period ``Q`` and clock ``c`` |
| ``game_seconds_remaining`` | ``(4 - Q) * 900 + c`` |
| ``Diff_Time_Ratio`` | ``d / exp(-4 * (3600 - game) / 3600)``, upstream's own form of ``d * exp(4 * elapsed share)`` |
| ``score_differential`` | ``d``: the possession team's score minus the defense's |
| ``down``, ``ydstogo``, ``yardline_100`` | the next snap's down, distance and yards to goal |
| the two timeouts | each side's timeouts left in the half, in possession order |

It scores only a regular-season regulation scrimmage snap at the home team's site, in the seasons and rules the
model was checked for, with every input known. The site is the released venue fact's (the schedule release's word,
`omni.models.states.VenueFact`) or the game's own schedule entry's; neutral if either says so. Anything else is `Unavailable` with its reason: a set piece, a try,
a break between periods, overtime, a neutral or unknown site, an unknown or partly counted value, a clock at a
period's boundary, or, in the first half, no word on who receives the second half's kickoff. It never fills a gap
with a stand-in: no first-and-ten, no midfield, no three timeouts. A receiver inferred from the opening kickoff is
used but marks the estimate reduced, since the toss's choice can make it wrong.

**The model** (`NflWinProbability`) answers `win` with the home team's chance to win given that the game has a
winner: the raw output when home has the ball, its complement when away does. A final is the result itself: 1 or 0,
or 0.5 for a tie. Its other answers wait on models not built yet. Each answer is cached per contest (and branch)
for as long as the same state is asked about again.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from omni.core.enum import HomeAway, League
from omni.core.ids import LeagueScopedId
from omni.domain.coverage import FieldCoverage
from omni.domain.football import FootballField, FootballGameState, FootballInterval, other_side
from omni.domain.rules import RULES, RulesVersion, season_of
from omni.models.flat_forest import NonFinite
from omni.models.permissions import ModelId
from omni.models.registry import ASSETS, NFL_WP, EstimatorSchema, LoadedModel, LoadRefused, ModelIdentity, load
from omni.models.results import (
    AbsoluteWinSwing,
    ActionHorizon,
    Coverage,
    DriveHorizon,
    Estimate,
    LeverageIndex,
    Reduction,
    Result,
    Subject,
    Unavailable,
    UnavailableReason,
    WeightedDriveOutcome,
    WeightedNextState,
    WinMeasure,
    WinSemantics,
)
from omni.models.states import DecisionState, HypotheticalFootball, ReceiverBasis, ReleasedFootball, Scenario, Venue

__all__ = ["FeatureSlice", "NflWinProbability", "WpFeatures", "features", "open_nfl_wp"]

_QUARTER = 900
_GAME = 3600
_REGULATION_PERIODS = 4


@dataclass(frozen=True, slots=True, kw_only=True)
class WpFeatures:
    """The model's inputs for one state, from the possession team's view."""

    receives_second_half: bool
    home: bool
    half_seconds: int
    game_seconds: int
    score_differential: int
    down: int
    distance: int
    yards_to_goal: int
    offense_timeouts: int
    defense_timeouts: int

    @property
    def diff_time_ratio(self) -> float:
        """The score difference scaled up as the game runs out, as upstream computes it."""
        elapsed = (_GAME - self.game_seconds) / _GAME
        return self.score_differential / math.exp(-4 * elapsed)

    def vector(self) -> tuple[float, ...]:
        """The inputs in the model's pinned order."""
        return (
            float(self.receives_second_half),
            float(self.home),
            float(self.half_seconds),
            float(self.game_seconds),
            self.diff_time_ratio,
            float(self.score_differential),
            float(self.down),
            float(self.distance),
            float(self.yards_to_goal),
            float(self.offense_timeouts),
            float(self.defense_timeouts),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FeatureSlice:
    """One state's inputs, the side that has the ball, and what reduced them."""

    features: WpFeatures
    possession: HomeAway
    reductions: frozenset[Reduction] = frozenset()


def _unavailable(reason: UnavailableReason) -> Unavailable:
    return Unavailable(reason)


def _snap_gap(value: object, coverage: FieldCoverage, unknown: UnavailableReason) -> Unavailable | None:
    """Why a next-snap value can't be read, or None when it can: nothing to describe is no snap; a value the feed
    didn't give, or gave as a stand-in, is unknown."""
    if value is None:
        no_snap = coverage is FieldCoverage.NOT_APPLICABLE or coverage.known
        return _unavailable(UnavailableReason.NO_SNAP if no_snap else unknown)
    return None if coverage.known else _unavailable(unknown)


def _support_gap(decision: DecisionState, identity: ModelIdentity) -> Unavailable | None:
    """Why the contest itself is outside the model's support, or None."""
    game = decision.game
    if game.stage not in identity.stages:
        return _unavailable(UnavailableReason.UNSUPPORTED_STAGE)
    first, last = identity.seasons
    if not first <= season_of(game) <= last:
        return _unavailable(UnavailableReason.UNSUPPORTED_SEASON)
    neutral = _neutral(decision)
    if neutral is None:
        return _unavailable(UnavailableReason.VENUE_UNKNOWN)
    if neutral:
        return _unavailable(UnavailableReason.NEUTRAL_VENUE)
    return None


def _neutral(decision: DecisionState) -> bool | None:
    """Whether the game is at a neutral site: neutral if its released venue fact or its own schedule entry says so,
    the home team's site if one of them says that and neither says neutral, and None while neither says."""
    said = [] if decision.venue is None else [decision.venue.venue is Venue.NEUTRAL_SITE]
    if decision.game.neutral_site is not None:
        said.append(decision.game.neutral_site)
    return any(said) if said else None


def _clock_gap(state: FootballGameState) -> Unavailable | None:
    """Why the period and clock don't place a regulation snap, or None."""
    if not state.known(FootballField.SCORE):
        return _unavailable(UnavailableReason.SCORE_UNKNOWN)
    if not state.known(FootballField.PERIOD):
        return _unavailable(UnavailableReason.PERIOD_UNKNOWN)
    if state.interval is not None:
        return _unavailable(UnavailableReason.INTERVAL)
    if state.period > _REGULATION_PERIODS:
        return _unavailable(UnavailableReason.OVERTIME)
    if not state.known(FootballField.CLOCK):
        return _unavailable(UnavailableReason.CLOCK_UNKNOWN)
    if not 0 < state.clock_seconds <= _QUARTER:
        return _unavailable(UnavailableReason.CLOCK_BOUNDARY)
    return None


def features(decision: DecisionState, *, identity: ModelIdentity = NFL_WP.identity) -> FeatureSlice | Unavailable:
    """The model's inputs for ``decision``, or why it has none."""
    state = decision.state
    gap = _support_gap(decision, identity) or _clock_gap(state)
    if gap is not None:
        return gap
    if state.set_piece is not None:
        return _unavailable(UnavailableReason.SET_PIECE)
    coverage = state.coverage
    possession, down, distance, to_goal = state.possession, state.down, state.distance, state.yards_to_goal
    gap = (
        _snap_gap(possession, coverage[FootballField.POSSESSION], UnavailableReason.POSSESSION_UNKNOWN)
        or _snap_gap(
            down if distance is not None else None,
            coverage[FootballField.DOWN_DISTANCE],
            UnavailableReason.DOWN_UNKNOWN,
        )
        or _snap_gap(to_goal, coverage[FootballField.SPOT], UnavailableReason.SPOT_UNKNOWN)
    )
    if gap is not None:
        return gap
    assert possession is not None and down is not None and distance is not None and to_goal is not None
    if not 1 <= distance <= to_goal:
        return _unavailable(UnavailableReason.DOWN_INCONSISTENT)
    timeouts = state.timeouts
    if timeouts is None or not state.known(FootballField.TIMEOUTS):
        return _unavailable(UnavailableReason.TIMEOUTS_UNKNOWN)
    reductions: frozenset[Reduction] = frozenset()
    receives = False  # the second half's receiver is structurally 0 once it has begun
    if state.period <= _REGULATION_PERIODS // 2:
        receiver = decision.receiver
        if receiver is None:
            return _unavailable(UnavailableReason.RECEIVER_UNKNOWN)
        receives = receiver.side is possession
        if receiver.basis is ReceiverBasis.OPENING_KICKOFF:
            reductions = frozenset({Reduction.GUESSED_RECEIVER})
    defense = other_side(possession)
    scores = {HomeAway.AWAY: state.away_score, HomeAway.HOME: state.home_score}
    left = {HomeAway.AWAY: timeouts.away, HomeAway.HOME: timeouts.home}
    clock = state.clock_seconds
    return FeatureSlice(
        features=WpFeatures(
            receives_second_half=receives,
            home=possession is HomeAway.HOME,
            half_seconds=(state.period % 2) * _QUARTER + clock,
            game_seconds=(_REGULATION_PERIODS - state.period) * _QUARTER + clock,
            score_differential=scores[possession] - scores[defense],
            down=down,
            distance=distance,
            yards_to_goal=to_goal,
            offense_timeouts=left[possession],
            defense_timeouts=left[defense],
        ),
        possession=possession,
        reductions=reductions,
    )


_CacheKey = tuple[LeagueScopedId, Scenario | None]


class NflWinProbability:
    """The pinned nflfastR win probability, as a `GameModel`: ``win`` is real; the rest waits on models not built.

    Answers are cached per contest and branch, and reused only for the very same state: a new generation, a
    corrected value or another game is asked anew. The cache holds the latest answer for at most ``cache_size``
    contests and branches, dropping the oldest.
    """

    def __init__(self, loaded: LoadedModel, *, rules: RulesVersion = RULES, cache_size: int = 64) -> None:
        identity = loaded.entry.identity
        if identity.league is not League.NFL or identity.estimator_schema is not EstimatorSchema.NFLFASTR_WP_11:
            raise ValueError(f"{loaded.model} isn't an NFL model with nflfastR's win-probability inputs")
        if cache_size < 1:
            raise ValueError("the cache holds at least one answer")
        self.loaded = loaded
        self._rules = rules
        self._cache_size = cache_size
        self._cache: OrderedDict[_CacheKey, tuple[DecisionState, Result[WinMeasure]]] = OrderedDict()

    def win(self, state: DecisionState) -> Result[WinMeasure]:
        """The home team's win figure at ``state``, given that the game has a winner; a final's result."""
        key = (state.contest, state.scenario if isinstance(state, HypotheticalFootball) else None)
        cached = self._cache.get(key)
        if cached is not None and cached[0] == state:
            self._cache.move_to_end(key)
            return cached[1]
        result = self._win(state)
        self._cache[key] = (state, result)
        self._cache.move_to_end(key)
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return result

    def next_outcomes(self, state: DecisionState, horizon: ActionHorizon) -> Result[tuple[WeightedNextState, ...]]:
        return Unavailable(UnavailableReason.NOT_IMPLEMENTED)

    def drive_outcomes(
        self, state: ReleasedFootball, horizon: DriveHorizon
    ) -> Result[tuple[WeightedDriveOutcome, ...]]:
        return Unavailable(UnavailableReason.NOT_IMPLEMENTED)

    def expected_swing(self, state: DecisionState, horizon: ActionHorizon) -> Result[AbsoluteWinSwing]:
        return Unavailable(UnavailableReason.NO_SWING_ESTIMATOR)

    def leverage(self, state: DecisionState, horizon: ActionHorizon) -> Result[LeverageIndex]:
        return Unavailable(UnavailableReason.NO_SWING_ESTIMATOR)

    def _win(self, decision: DecisionState) -> Result[WinMeasure]:
        entry = self.loaded.entry
        subject = Subject(
            contest=decision.contest,
            generation=decision.generation,
            scenario=decision.scenario if isinstance(decision, HypotheticalFootball) else None,
        )
        state = decision.state
        if state.interval is FootballInterval.FINAL:
            if not state.known(FootballField.SCORE):
                return Unavailable(UnavailableReason.SCORE_UNKNOWN)
            margin = state.home_score - state.away_score
            home = 1.0 if margin > 0 else 0.0 if margin < 0 else 0.5
            return self._estimate(WinMeasure(home=home, semantics=WinSemantics.TERMINAL), subject, frozenset())
        sliced = features(decision, identity=entry.identity)
        if isinstance(sliced, Unavailable):
            return sliced
        try:
            raw = self.loaded.forest.predict(sliced.features.vector())
        except (NonFinite, OverflowError):  # a score past what float32, or a float, can hold
            return Unavailable(UnavailableReason.NON_FINITE)
        home = raw if sliced.possession is HomeAway.HOME else 1.0 - raw
        measure = WinMeasure(home=home, semantics=WinSemantics.IF_DECISIVE)
        return self._estimate(measure, subject, sliced.reductions)

    def _estimate(
        self, measure: WinMeasure, subject: Subject, reductions: frozenset[Reduction]
    ) -> Estimate[WinMeasure]:
        entry = self.loaded.entry
        return Estimate(
            value=measure,
            subject=subject,
            model=entry.identity.model,
            artifact=entry.artifact.sha256,
            rules=self._rules,
            coverage=Coverage.REDUCED if reductions else Coverage.COMPLETE,
            reductions=reductions,
            capability=entry.permission,
        )


def open_nfl_wp(*, assets: Path = ASSETS, rules: RulesVersion = RULES) -> NflWinProbability | LoadRefused:
    """The NFL win-probability model, loaded and checked, or why it wasn't."""
    loaded = load(ModelId.NFL_WP_FASTR_2_1_0, assets=assets, rules=rules)
    if isinstance(loaded, LoadRefused):
        return loaded
    return NflWinProbability(loaded, rules=rules)
