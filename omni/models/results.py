"""What a game model answers: an estimate with its provenance, or a typed reason it has none.

Every answer is a `Result`: an `Estimate` or `Unavailable`. A model never makes up a value to fill a gap, so
anything it can't support comes back as `Unavailable` with the reason, and the caller keeps its own fallback.

An estimate records what it's about (the contest, the release generation, and the scenario when it's a
hypothetical branch), the model and artifact that made it, the rule table, how complete its inputs were, and the
model's capability, which says the uses it may serve. A win figure says whose view it is from and what it means.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Generic, Protocol, TypeAlias, TypeVar

from omni.core.enum import HomeAway, StrEnumMixin
from omni.core.ids import LeagueScopedId
from omni.domain.football import FootballGameState
from omni.domain.rules import RulesVersion
from omni.models.permissions import Capability, ModelId, Sha256
from omni.models.states import DecisionState, ReleasedFootball, Scenario

__all__ = [
    "AbsoluteWinSwing",
    "ActionHorizon",
    "Coverage",
    "DriveHorizon",
    "DriveOutcome",
    "Estimate",
    "GameModel",
    "LeverageIndex",
    "Perspective",
    "Reduction",
    "Result",
    "ScenarioSwing",
    "Subject",
    "TouchdownReference",
    "Unavailable",
    "UnavailableReason",
    "WeightedDriveOutcome",
    "WeightedNextState",
    "WinMeasure",
    "WinSemantics",
]

T = TypeVar("T")


def _unit(value: float, what: str) -> None:
    if not (math.isfinite(value) and 0.0 <= value <= 1.0):
        raise ValueError(f"{what} must be a finite value within 0..1, not {value}")


class UnavailableReason(StrEnumMixin, str, Enum):
    """Why a model has no answer."""

    NOT_IMPLEMENTED = "not_implemented"  # the model doesn't offer this at all
    NO_SWING_ESTIMATOR = "no_swing_estimator"  # expected swing and leverage wait on a fitted swing estimator
    UNSUPPORTED_STAGE = "unsupported_stage"  # a part of the season the model has no support for (or unknown)
    UNSUPPORTED_SEASON = "unsupported_season"  # a season outside the rule era the model was checked for
    NEUTRAL_VENUE = "neutral_venue"
    VENUE_UNKNOWN = "venue_unknown"  # the schedule doesn't say whether the site is neutral
    OVERTIME = "overtime"
    INTERVAL = "interval"  # between periods: the end of a quarter, halftime
    SET_PIECE = "set_piece"  # a kickoff or a try: no down to score
    NO_SNAP = "no_snap"  # nothing describes a next scrimmage snap: a try after a score
    SCORE_UNKNOWN = "score_unknown"
    PERIOD_UNKNOWN = "period_unknown"
    CLOCK_UNKNOWN = "clock_unknown"
    CLOCK_BOUNDARY = "clock_boundary"  # 0:00 with no interval named, or a clock past the quarter's length
    POSSESSION_UNKNOWN = "possession_unknown"
    DOWN_UNKNOWN = "down_unknown"
    SPOT_UNKNOWN = "spot_unknown"
    DOWN_INCONSISTENT = "down_inconsistent"  # a distance of 0, or past the goal line
    TIMEOUTS_UNKNOWN = "timeouts_unknown"  # not counted, or counted from a play log not yet read through
    RECEIVER_UNKNOWN = "receiver_unknown"  # in the first half, nothing says who receives the second's kickoff
    NON_FINITE = "non_finite"  # the evaluator refused an input or an output


@dataclass(frozen=True, slots=True)
class Unavailable:
    """No answer, and why."""

    reason: UnavailableReason


class Coverage(StrEnumMixin, str, Enum):
    """How complete an estimate's inputs were."""

    COMPLETE = "complete"  # every input known on a basis the model supports
    REDUCED = "reduced"  # an input rests on a guess; kept apart until its own mask passes validation


class Reduction(StrEnumMixin, str, Enum):
    """What made an estimate reduced."""

    GUESSED_RECEIVER = "guessed_receiver"  # the second half's receiver is inferred from the opening kickoff


@dataclass(frozen=True, slots=True, kw_only=True)
class Subject:
    """What an estimate is about: a contest at one release generation, or a hypothetical branch from it."""

    contest: LeagueScopedId
    generation: int
    scenario: Scenario | None = None  # None: the released state itself

    @property
    def hypothetical(self) -> bool:
        return self.scenario is not None


@dataclass(frozen=True, slots=True, kw_only=True)
class Estimate(Generic[T]):
    """A model's answer and its provenance."""

    value: T
    subject: Subject
    model: ModelId
    artifact: Sha256  # the compiled artifact that made it
    rules: RulesVersion
    coverage: Coverage
    reductions: frozenset[Reduction] = frozenset()
    capability: Capability  # the model's lifecycle and the uses it may serve

    def __post_init__(self) -> None:
        if (self.coverage is Coverage.REDUCED) != bool(self.reductions):
            raise ValueError("a reduced estimate names what reduced it, and only a reduced one does")


Result: TypeAlias = Estimate[T] | Unavailable


class Perspective(StrEnumMixin, str, Enum):
    """Whose view a win figure is from."""

    HOME = "home"  # the designated home team's


class WinSemantics(StrEnumMixin, str, Enum):
    """What a win figure means."""

    # The chance the home team wins, given that the game has a winner. The model was trained without ties, so it
    # supplies no chance of one; it isn't an unconditional win probability.
    IF_DECISIVE = "if_decisive"
    # A final: 1 or 0 for the winner, and 0.5 for a tie, a named neutral equity rather than a probability.
    TERMINAL = "terminal"


@dataclass(frozen=True, slots=True, kw_only=True)
class WinMeasure:
    """A win figure from the home team's view, and what it means."""

    home: float
    semantics: WinSemantics
    perspective: Perspective = Perspective.HOME

    def __post_init__(self) -> None:
        _unit(self.home, "a win figure")
        if self.semantics is WinSemantics.TERMINAL and self.home not in (0.0, 0.5, 1.0):
            raise ValueError("a final's equity is 1 or 0 for the winner, or 0.5 for a tie")

    def of(self, side: HomeAway) -> float:
        """The figure from ``side``'s view."""
        return self.home if side is HomeAway.HOME else 1.0 - self.home

    @property
    def tie(self) -> bool:
        """Whether it's a final that ended tied."""
        return self.semantics is WinSemantics.TERMINAL and self.home == 0.5


class ActionHorizon(StrEnumMixin, str, Enum):
    """How far ahead a prospective answer looks."""

    NEXT_ACTION = "next_action"  # to the next resolved action: a snap, a pitch, a possession


class DriveHorizon(StrEnumMixin, str, Enum):
    """How far ahead a drive's answer looks."""

    CURRENT_DRIVE = "current_drive"


class DriveOutcome(StrEnumMixin, str, Enum):
    """How a football drive ends."""

    TOUCHDOWN = "touchdown"
    FIELD_GOAL = "field_goal"
    SAFETY = "safety"
    TURNOVER = "turnover"
    PUNT = "punt"
    END_OF_HALF = "end_of_half"


@dataclass(frozen=True, slots=True, kw_only=True)
class WeightedNextState:
    """One next state and its chance."""

    probability: float
    state: FootballGameState

    def __post_init__(self) -> None:
        _unit(self.probability, "a next state's chance")


@dataclass(frozen=True, slots=True, kw_only=True)
class WeightedDriveOutcome:
    """One way a drive ends and its chance."""

    probability: float
    outcome: DriveOutcome

    def __post_init__(self) -> None:
        _unit(self.probability, "a drive outcome's chance")


@dataclass(frozen=True, slots=True)
class AbsoluteWinSwing:
    """The expected absolute change in the home team's win figure over a horizon."""

    value: float

    def __post_init__(self) -> None:
        _unit(self.value, "an expected swing")


@dataclass(frozen=True, slots=True, kw_only=True)
class LeverageIndex:
    """An expected swing over its model's pinned reference mean: ``value = swing / normalizer``."""

    value: float
    normalizer: float

    def __post_init__(self) -> None:
        if not (math.isfinite(self.value) and self.value >= 0.0):
            raise ValueError("a leverage index is finite and non-negative")
        if not (math.isfinite(self.normalizer) and self.normalizer > 0.0):
            raise ValueError("a leverage index's normalizer is finite and positive")


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioSwing:
    """How a hypothetical branch would move one side's win figure: ``before`` and ``after``, from ``side``'s view."""

    scenario: Scenario
    side: HomeAway
    before: float
    after: float

    def __post_init__(self) -> None:
        _unit(self.before, "a win figure")
        _unit(self.after, "a win figure")

    @property
    def signed(self) -> float:
        """The change, from ``side``'s view: positive when the branch helps it."""
        return self.after - self.before


class GameModel(Protocol):
    """A league's game model. What it can't support comes back `Unavailable`, never as a made-up value."""

    def win(self, state: DecisionState) -> Result[WinMeasure]:
        """The home team's win figure at ``state``."""
        ...

    def next_outcomes(self, state: DecisionState, horizon: ActionHorizon) -> Result[tuple[WeightedNextState, ...]]:
        """The states the next action can lead to, each with its chance; the chances sum to one."""
        ...

    def drive_outcomes(
        self, state: ReleasedFootball, horizon: DriveHorizon
    ) -> Result[tuple[WeightedDriveOutcome, ...]]:
        """How the current drive can end, each with its chance; the chances sum to one."""
        ...

    def expected_swing(self, state: DecisionState, horizon: ActionHorizon) -> Result[AbsoluteWinSwing]:
        """The expected absolute change in the home team's win figure over ``horizon``."""
        ...

    def leverage(self, state: DecisionState, horizon: ActionHorizon) -> Result[LeverageIndex]:
        """The expected swing over the model's pinned reference mean."""
        ...


class TouchdownReference(Protocol):
    """The red-zone reference branch: how a touchdown on this snap would move the offense's win figure."""

    def evaluate(self, state: ReleasedFootball, model: GameModel) -> Result[ScenarioSwing]:
        """The branch's swing for the possession team, scored by ``model``."""
        ...
