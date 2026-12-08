"""NFL's red-zone measurement on the board: each live game's released state, measured for `omni-board-policy/5`.

The NFL pipeline (`omni.app.nfl_pipeline`) hands the lens each live game's newest released state once a refresh,
with what it was released with: its generation (a count of the game's released states, so new action tells from a
repeat), the second half's receiver the play feed vouched for, and the game's venue from the schedule release
(`omni.app.nfl_records.NflVenues`, read from the snapshot in hand, never asked for). The lens scores it with the loaded
model through the touchdown reference (`omni.policy.red_zone.measure`); the model's own cache answers a repeat of the
same state without scoring it again. It asks no source, and nothing the board shows reads it: only the board's
policy, and only a policy that weighs it.
"""

from __future__ import annotations

from omni.app.nfl_records import NflVenues
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState
from omni.models.nfl_wp import NflWinProbability
from omni.models.permissions import ModelId
from omni.models.states import HalfReceiver, ReleasedFootball
from omni.models.touchdown import StandardTouchdown
from omni.policy.red_zone import RedZoneOpportunity, RedZoneWeights, measure

__all__ = ["RedZoneLens"]


class RedZoneLens:
    """Measures NFL's released states for the red-zone factor, with one loaded model."""

    def __init__(
        self,
        model: NflWinProbability,
        *,
        venues: NflVenues | None = None,
        reference: StandardTouchdown = StandardTouchdown(),
        weights: RedZoneWeights = RedZoneWeights(),
    ) -> None:
        self._model = model
        self._venues = venues
        self._reference = reference
        self._weights = weights

    @property
    def model(self) -> ModelId:
        return self._model.loaded.model

    def measure(
        self, game: TeamGame, *, generation: int, state: FootballGameState, receiver: HalfReceiver | None
    ) -> RedZoneOpportunity:
        """``game``'s released ``state`` at ``generation``, measured with what it was released with."""
        venue = self._venues.venue(game) if self._venues is not None else None
        released = ReleasedFootball(game=game, generation=generation, state=state, receiver=receiver, venue=venue)
        return measure(released, self._model, reference=self._reference, weights=self._weights, model_id=self.model)
