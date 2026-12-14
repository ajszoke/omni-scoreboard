"""The red-zone factor of `omni-board-policy/5` (`BOARD_POLICY.md` §3.6): a game whose offense is in the red zone
weighs more in rotation, by how much a touchdown on this snap would move the offense's win figure.

```text
S  = max(0, W_offense(reference touchdown) - W_offense(now))      the touchdown reference (`omni.models.touchdown`)
RZ = 1 + min(0.40, 2 * S)
```

It's measured in two places, each from what it alone knows:
- **from the released state** (`measure`), by the NFL pipeline once per released state: a next scrimmage snap in
  regulation, with known possession, a valid down and distance, 1 to 20 yards to the goal, at least 31 seconds left
  in its quarter, and not in the fourth quarter's last two minutes with the offense still behind after a touchdown and
  a kick. The model must score both the state and the touchdown's branch on complete inputs (a guessed receiver, an
  unknown venue or timeouts, a neutral site or a part of the season it wasn't checked on keep it out), and must have
  granted the touchdown reference's use. Anything else is no bump, with the reason (`RedZoneMask`). `S` keeps its
  signed gain for the trace;
- **at the decision** (`RedZoneGate`), by the board's policy: the game is fresh, its card can be drawn, it isn't in a
  break, and it has released new action since its last break or gap. A break's lease running out doesn't turn the
  factor back on; a newer released state does. An outage or an interruption of the board, or the game going stale,
  waits for one too.

The factor changes the game's rotation weight only: no promotion, reminder or interrupt reads it.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from enum import Enum

from omni.core.enum import HomeAway, StrEnumMixin
from omni.core.ids import LeagueScopedId
from omni.domain.football import FootballField, other_side
from omni.models.permissions import ModelId, ModelUse
from omni.models.results import Coverage, Estimate, GameModel, ScenarioSwing, Unavailable, UnavailableReason
from omni.models.states import ReleasedFootball
from omni.models.touchdown import ReferenceVersion, StandardTouchdown

__all__ = [
    "RedZoneFactor",
    "RedZoneGate",
    "RedZoneMask",
    "RedZoneOpportunity",
    "RedZoneWeights",
    "measure",
]

_REGULATION_PERIODS = 4


@dataclass(frozen=True, slots=True, kw_only=True)
class RedZoneWeights:
    """Every constant of the red-zone factor, with `BOARD_POLICY.md` §3.6's values. A change bumps the policy."""

    gain: float = 2.0  # RZ = 1 + min(cap, gain * S)
    cap: float = 0.40
    mass_share: float = 0.25  # a league's mass counts this share of a game's increment
    nearest: int = 1  # yards to the goal a qualifying snap is from
    farthest: int = 20
    quarter_end: int = 30  # seconds: a quarter with this many or fewer left has no factor
    late: int = 120  # the fourth quarter's last seconds, in which an offense still behind after a touchdown has none
    touchdown: int = 7  # the touchdown and the kick, for that check

    def __post_init__(self) -> None:
        if self.gain <= 0 or self.cap <= 0 or not 0 <= self.mass_share <= 1:
            raise ValueError("the factor's gain and cap are positive, and the mass's share is within 0..1")
        if not 1 <= self.nearest <= self.farthest <= 99:
            raise ValueError("the red zone is a span of yards to the goal")

    def factor(self, gain: float) -> float:
        """``RZ = 1 + min(cap, gain_weight * S)`` for a modeled gain ``S`` (0..1), never below 1."""
        return 1.0 + min(self.cap, self.gain * max(gain, 0.0))

    def mass(self, factor: float) -> float:
        """The multiplier a game's league mass counts for a factor of ``factor``: a share of its increment."""
        return 1.0 + self.mass_share * (factor - 1.0)


class RedZoneMask(StrEnumMixin, str, Enum):
    """Why a game's red-zone factor is 1."""

    # From the released state.
    INTERVAL = "interval"  # between periods, or the final
    OVERTIME = "overtime"
    SET_PIECE = "set_piece"  # a kickoff, or the try after a touchdown
    NO_SNAP = "no_snap"  # possession, the down and distance or the spot isn't known: a try, or a gap in the feed
    DOWN_INVALID = "down_invalid"  # a distance of 0, or past the goal line
    OUTSIDE_RED_ZONE = "outside_red_zone"
    CLOCK_UNKNOWN = "clock_unknown"
    QUARTER_END = "quarter_end"  # the quarter's last seconds: its restart isn't an ordinary touchback
    LATE_TRAILING = "late_trailing"  # Q4's last two minutes, still behind after the touchdown: an onside kick is likely
    MODEL_UNAVAILABLE = "model_unavailable"  # the model can't score the state or its branch (the detail says why)
    REDUCED = "reduced"  # an input rests on a guess
    NOT_GRANTED = "not_granted"  # the model hasn't been granted the touchdown reference's use
    # At the decision.
    NOT_MEASURED = "not_measured"  # no measurement: another league's game, or no model
    STALE = "stale"
    NOT_DRAWABLE = "not_drawable"
    BREAK = "break"  # a known break: a timeout, a review, the two-minute warning
    AWAITING_ACTION = "awaiting_action"  # a break came and went with no newer released state since
    GAP = "gap"  # the board or the game's feed had a gap, with no newer released state since


@dataclass(frozen=True, slots=True, kw_only=True)
class RedZoneOpportunity:
    """One released state's red-zone measurement: the touchdown reference's estimate when the model gave one, and
    why the state doesn't qualify, if it doesn't (``mask``; ``detail`` is the model's own reason, when it gave one).

    ``generation`` counts the game's released states, so a newer one tells new action from a repeat of the same.
    """

    contest: LeagueScopedId
    generation: int
    reference: ReferenceVersion
    model: ModelId | None = None  # the model that scored it, when one did
    swing: Estimate[ScenarioSwing] | None = None
    mask: RedZoneMask | None = None
    detail: UnavailableReason | None = None

    def __post_init__(self) -> None:
        if self.generation < 0:
            raise ValueError("a release generation can't be negative")
        if (self.mask is RedZoneMask.MODEL_UNAVAILABLE) != (self.detail is not None):
            raise ValueError("a model's reason comes with, and only with, the model's refusal")
        if self.mask is None and (self.swing is None or self.swing.coverage is not Coverage.COMPLETE):
            raise ValueError("a qualifying state has a complete estimate")
        if self.swing is not None and (
            self.model is not self.swing.model or self.swing.subject.contest != self.contest
        ):
            raise ValueError("an estimate is its own model's, about its own contest")

    @property
    def qualifies(self) -> bool:
        return self.mask is None

    @property
    def signed(self) -> float | None:
        """The touchdown's raw change in the offense's win figure (-1..1), when the model scored it."""
        return self.swing.value.signed if self.swing is not None else None

    @property
    def gain(self) -> float:
        """``S``: the signed gain floored at zero, for a qualifying state; 0 otherwise."""
        signed = self.signed
        return max(0.0, signed) if self.qualifies and signed is not None else 0.0


@dataclass(frozen=True, slots=True, kw_only=True)
class RedZoneFactor:
    """A game's red-zone factor at one decision: ``value`` (RZ, 1 with a mask), why it's 1, and the measurement."""

    contest: LeagueScopedId
    value: float
    mask: RedZoneMask | None
    opportunity: RedZoneOpportunity | None = None

    def __post_init__(self) -> None:
        if self.value < 1.0 or (self.mask is not None and self.value != 1.0):
            raise ValueError("a factor is at least 1, and exactly 1 with a mask")
        if self.opportunity is not None and self.opportunity.contest != self.contest:
            raise ValueError("a factor's measurement is its own game's")


def measure(
    released: ReleasedFootball,
    model: GameModel,
    *,
    reference: StandardTouchdown = StandardTouchdown(),
    weights: RedZoneWeights = RedZoneWeights(),
    model_id: ModelId | None = None,
) -> RedZoneOpportunity:
    """``released``'s red-zone measurement under ``model``: what the touchdown reference is worth, and why it doesn't
    qualify, if it doesn't. ``model_id`` names the model when it refuses, for the trace."""
    opportunity = _Measured(released, reference.version)
    state = released.state
    if state.interval is not None:
        return opportunity.masked(RedZoneMask.INTERVAL)
    if state.known(FootballField.PERIOD) and state.period > _REGULATION_PERIODS:
        return opportunity.masked(RedZoneMask.OVERTIME)
    if state.set_piece is not None:
        return opportunity.masked(RedZoneMask.SET_PIECE)
    offense, down, distance, to_goal = state.possession, state.down, state.distance, state.yards_to_goal
    known = all(state.known(field) for field in (FootballField.POSSESSION, FootballField.DOWN_DISTANCE))
    if offense is None or down is None or distance is None or to_goal is None or not known:
        return opportunity.masked(RedZoneMask.NO_SNAP)
    if not state.known(FootballField.SPOT):
        return opportunity.masked(RedZoneMask.NO_SNAP)
    if not 1 <= distance <= to_goal:
        return opportunity.masked(RedZoneMask.DOWN_INVALID)
    if not weights.nearest <= to_goal <= weights.farthest:
        return opportunity.masked(RedZoneMask.OUTSIDE_RED_ZONE)
    if not state.known(FootballField.CLOCK):
        return opportunity.masked(RedZoneMask.CLOCK_UNKNOWN)
    if state.clock_seconds <= weights.quarter_end:
        return opportunity.masked(RedZoneMask.QUARTER_END)
    if state.known(FootballField.SCORE) and _late_and_behind(released, offense, weights):
        return opportunity.masked(RedZoneMask.LATE_TRAILING)
    swing = reference.evaluate(released, model)
    if isinstance(swing, Unavailable):
        return opportunity.masked(RedZoneMask.MODEL_UNAVAILABLE, detail=swing.reason, model=model_id)
    if swing.coverage is not Coverage.COMPLETE:
        return opportunity.scored(swing, RedZoneMask.REDUCED)
    if swing.capability.grant(swing.model, ModelUse.TD_REFERENCE) is None:
        return opportunity.scored(swing, RedZoneMask.NOT_GRANTED)
    return opportunity.scored(swing, None)


def _late_and_behind(released: ReleasedFootball, offense: HomeAway, weights: RedZoneWeights) -> bool:
    """Whether it's the fourth quarter's last minutes and the offense would still be behind after a touchdown."""
    state = released.state
    if state.period != _REGULATION_PERIODS or state.clock_seconds > weights.late:
        return False
    scores = {HomeAway.AWAY: state.away_score, HomeAway.HOME: state.home_score}
    return scores[offense] + weights.touchdown < scores[other_side(offense)]


@dataclass(frozen=True, slots=True)
class _Measured:
    """A measurement being made: the state, and the reference's version."""

    released: ReleasedFootball
    reference: ReferenceVersion

    def masked(
        self, mask: RedZoneMask, *, detail: UnavailableReason | None = None, model: ModelId | None = None
    ) -> RedZoneOpportunity:
        return RedZoneOpportunity(
            contest=self.released.contest,
            generation=self.released.generation,
            reference=self.reference,
            model=model,
            mask=mask,
            detail=detail,
        )

    def scored(self, swing: Estimate[ScenarioSwing], mask: RedZoneMask | None) -> RedZoneOpportunity:
        return RedZoneOpportunity(
            contest=self.released.contest,
            generation=self.released.generation,
            reference=self.reference,
            model=swing.model,
            swing=swing,
            mask=mask,
        )


@dataclass(frozen=True, slots=True)
class _Blocked:
    """A game's factor held at 1 until a state newer than ``generation`` is released, and why."""

    generation: int
    mask: RedZoneMask


class RedZoneGate:
    """One board's red-zone factors at each decision (`BOARD_POLICY.md` §3.6): the released measurement, unless the
    game is stale, its card can't be drawn, it's in a break, or it has released no newer state since its last break or
    gap."""

    def __init__(self, weights: RedZoneWeights = RedZoneWeights()) -> None:
        self._weights = weights
        self._blocked: dict[LeagueScopedId, _Blocked] = {}
        self._seen: dict[LeagueScopedId, int] = {}  # each game's newest measured generation

    @property
    def weights(self) -> RedZoneWeights:
        return self._weights

    def factor(
        self,
        contest: LeagueScopedId,
        opportunity: RedZoneOpportunity | None,
        *,
        fresh: bool,
        drawable: bool,
        in_break: bool,
    ) -> RedZoneFactor:
        """``contest``'s factor now. A stale game or one in a break is held at 1 until a newer state is released."""
        if opportunity is None:
            return RedZoneFactor(contest=contest, value=1.0, mask=RedZoneMask.NOT_MEASURED)
        generation = opportunity.generation
        self._seen[contest] = generation
        blocked = self._blocked.get(contest)
        if blocked is not None and generation > blocked.generation:  # new action released since
            del self._blocked[contest]
            blocked = None
        mask: RedZoneMask | None
        if not fresh:
            mask = RedZoneMask.STALE
            self._blocked[contest] = _Blocked(generation, RedZoneMask.GAP)
        elif in_break:
            mask = RedZoneMask.BREAK
            self._blocked[contest] = _Blocked(generation, RedZoneMask.AWAITING_ACTION)
        elif blocked is not None:
            mask = blocked.mask
        elif not drawable:
            mask = RedZoneMask.NOT_DRAWABLE
        else:
            mask = opportunity.mask
        value = 1.0 if mask is not None else self._weights.factor(opportunity.gain)
        return RedZoneFactor(contest=contest, value=value, mask=mask, opportunity=opportunity)

    def gap(self) -> None:
        """The board had a gap (an outage, an interruption): every game it has measured waits for a newer state."""
        for contest, generation in self._seen.items():
            self._blocked[contest] = _Blocked(generation, RedZoneMask.GAP)

    def forget(self, keep: Collection[LeagueScopedId]) -> None:
        """Forget the games no longer described."""
        self._blocked = {contest: each for contest, each in self._blocked.items() if contest in keep}
        self._seen = {contest: generation for contest, generation in self._seen.items() if contest in keep}
