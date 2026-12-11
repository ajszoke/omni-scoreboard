"""The red-zone touchdown reference: how much a touchdown on this snap would move the offense's win figure.

`StandardTouchdown` is the fixed, versioned branch `omni-board-policy/5` reads (`ReferenceVersion.TD_REF_1`):
- **the score:** the team with the ball scores a touchdown on this snap and makes the kick, seven points in all;
- **the restart:** the other team has first-and-10 at its own 35, where a touchback off the next kickoff puts it;
- **the clock:** six game seconds later, in the same quarter. A state with six seconds or fewer left in its quarter
  has no branch (the restart would land on the quarter's end);
- **the timeouts:** each side keeps the ones it had before the snap.

Possession changes hands, so whether the team with the ball is the home team, the sign of the score difference and
whether it receives the second half's kickoff all change with it. The model's adapter reads each of those from the
side that has the ball (`omni.models.nfl_wp.features`), so the branch changes only who has the ball, the score, the
spot, the down and distance, and the clock; the venue and the second half's receiver stay the anchor's.

Both figures are converted to the original offense's view: ``before`` at the released state, ``after`` at the branch.
The gain ``after - before`` is the payoff *given* that touchdown: it says nothing of the chance of scoring one. It
can be negative (the model has already credited the drive, and scoring gives the ball back), and it's kept signed;
the policy floors it at zero.

A branch is a `HypotheticalFootball`: it names its anchor and its scenario, and is never a released snapshot. Only its
estimate leaves this module.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from enum import Enum

from omni.core.enum import HomeAway, StrEnumMixin
from omni.domain.coverage import FieldCoverage
from omni.domain.football import FootballField, other_side
from omni.models.results import (
    Coverage,
    Estimate,
    GameModel,
    Result,
    ScenarioSwing,
    Unavailable,
    UnavailableReason,
)
from omni.models.states import HypotheticalFootball, ReleasedFootball, Scenario

__all__ = ["ReferenceVersion", "StandardTouchdown", "TouchdownScenario"]

_REGULATION_PERIODS = 4
_SCENARIO_FIELDS = (FootballField.POSSESSION, FootballField.DOWN_DISTANCE, FootballField.SPOT)


class ReferenceVersion(StrEnumMixin, str, Enum):
    """A touchdown reference branch's published identity: a change to any of its assumptions gets a new one."""

    TD_REF_1 = "td-ref/1"  # seven points, the other team's first-and-10 at its own 35, six seconds later


@dataclass(frozen=True, slots=True, kw_only=True)
class TouchdownScenario:
    """The branch's assumptions, with the version that names them."""

    version: ReferenceVersion = ReferenceVersion.TD_REF_1
    points: int = 7  # the touchdown and the made kick
    restart_to_goal: int = 65  # the other team's own 35: 65 yards from the goal it attacks
    restart_down: int = 1
    restart_distance: int = 10
    elapsed: int = 6  # game seconds the snap, the try and the restart take

    def __post_init__(self) -> None:
        if self.points < 1 or self.elapsed < 1:
            raise ValueError("a touchdown scores, and its snap takes time")
        if not 1 <= self.restart_distance <= self.restart_to_goal <= 99 or not 1 <= self.restart_down <= 4:
            raise ValueError("the restart is a legal snap")


class StandardTouchdown:
    """The red-zone touchdown reference (`omni.models.results.TouchdownReference`) under one fixed scenario."""

    def __init__(self, scenario: TouchdownScenario = TouchdownScenario()) -> None:
        self.scenario = scenario

    @property
    def version(self) -> ReferenceVersion:
        return self.scenario.version

    def branch(self, anchor: ReleasedFootball) -> HypotheticalFootball | Unavailable:
        """The state the touchdown would leave, or why ``anchor`` has none: no snap to score on, a period that isn't
        regulation's, or too little of the quarter left for the restart."""
        state = anchor.state
        if state.interval is not None:
            return Unavailable(UnavailableReason.INTERVAL)
        if state.set_piece is not None:
            return Unavailable(UnavailableReason.SET_PIECE)
        offense = state.possession
        if offense is None or not state.known(FootballField.POSSESSION):
            return Unavailable(UnavailableReason.POSSESSION_UNKNOWN)
        if not state.known(FootballField.PERIOD):
            return Unavailable(UnavailableReason.PERIOD_UNKNOWN)
        if state.period > _REGULATION_PERIODS:
            return Unavailable(UnavailableReason.OVERTIME)
        if not state.known(FootballField.SCORE):
            return Unavailable(UnavailableReason.SCORE_UNKNOWN)
        if not state.known(FootballField.CLOCK):
            return Unavailable(UnavailableReason.CLOCK_UNKNOWN)
        clock = state.clock_seconds - self.scenario.elapsed
        if clock <= 0:
            return Unavailable(UnavailableReason.CLOCK_BOUNDARY)
        points = {HomeAway.AWAY: state.away_score, HomeAway.HOME: state.home_score}
        points[offense] += self.scenario.points
        restart = dataclasses.replace(
            state,
            clock_seconds=clock,
            away_score=points[HomeAway.AWAY],
            home_score=points[HomeAway.HOME],
            possession=other_side(offense),
            down=self.scenario.restart_down,
            distance=self.scenario.restart_distance,
            yards_to_goal=self.scenario.restart_to_goal,
            coverage=state.coverage.updated(dict.fromkeys(_SCENARIO_FIELDS, FieldCoverage.REPORTED)),
        )
        return HypotheticalFootball(anchor=anchor, scenario=Scenario.TOUCHDOWN_REFERENCE, state=restart)

    def evaluate(self, state: ReleasedFootball, model: GameModel) -> Result[ScenarioSwing]:
        """The branch's swing for the team with the ball, scored by ``model``: its win figure at ``state`` and after
        the touchdown, both from its view; or why there's none. The estimate is reduced when either figure is."""
        now = model.win(state)
        if isinstance(now, Unavailable):
            return now
        branch = self.branch(state)
        if isinstance(branch, Unavailable):
            return branch
        after = model.win(branch)
        if isinstance(after, Unavailable):
            return after
        offense = state.state.possession
        assert offense is not None  # the branch has one
        reductions = now.reductions | after.reductions
        return Estimate(
            value=ScenarioSwing(
                scenario=Scenario.TOUCHDOWN_REFERENCE,
                side=offense,
                before=now.value.of(offense),
                after=after.value.of(offense),
            ),
            subject=after.subject,
            model=after.model,
            artifact=after.artifact,
            rules=after.rules,
            coverage=Coverage.REDUCED if reductions else Coverage.COMPLETE,
            reductions=reductions,
            capability=after.capability,
        )
