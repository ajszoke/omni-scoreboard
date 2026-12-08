"""The states a game model reads: a released game state, or a hypothetical branch anchored to one.

A model reads only what the board has released: one generation's game state, with the schedule's facts about the
contest. Anything the model needs that the state doesn't say comes with its provenance, as the second half's
receiver does, and the game's venue: whether it's played at the home team's site or a neutral one, as the schedule
release says (NFLMeta never says). A branch ("what if a touchdown were scored on this snap") is a separate type that names its anchor
and scenario, so it can never pass for a real snapshot.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TypeAlias

from omni.core.enum import HomeAway, League, StrEnumMixin
from omni.core.ids import LeagueScopedId, SourceRef
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState

__all__ = [
    "DecisionState",
    "HalfReceiver",
    "HypotheticalFootball",
    "ReceiverBasis",
    "ReleasedFootball",
    "Scenario",
    "Venue",
    "VenueFact",
]


class ReceiverBasis(StrEnumMixin, str, Enum):
    """What says who receives the second half's kickoff."""

    REPORTED_TOSS = "reported_toss"  # the coin toss and the choice after it, as reported
    # Inferred: whoever kicked off the first half receives the second. A toss winner who chooses to kick instead of
    # deferring makes that wrong, so a model treats it as a guess.
    OPENING_KICKOFF = "opening_kickoff"


@dataclass(frozen=True, slots=True, kw_only=True)
class HalfReceiver:
    """Who receives the second half's kickoff, and on what basis."""

    side: HomeAway
    basis: ReceiverBasis


class Venue(StrEnumMixin, str, Enum):
    """Where a game is played, as a model's support reads it."""

    HOME_SITE = "home_site"  # the designated home team's
    NEUTRAL_SITE = "neutral_site"


@dataclass(frozen=True, slots=True, kw_only=True)
class VenueFact:
    """Where a game is played, and what says so: a schedule release's own game (``scheduled``, its id there), read
    from one snapshot of it (``revision``, the snapshot's pin: the SHA-256 of the file as fetched)."""

    venue: Venue
    source: SourceRef
    revision: str
    scheduled: str

    def __post_init__(self) -> None:
        if not self.scheduled or not self.revision:
            raise ValueError("a venue names the schedule's game and the snapshot it was read from")


@dataclass(frozen=True, slots=True, kw_only=True)
class ReleasedFootball:
    """One released NFL game state, as a model reads it: the contest, the release generation it was published
    under, the state, who receives the second half's kickoff (None when nothing says), and where the game is played
    (None when nothing says)."""

    game: TeamGame
    generation: int
    state: FootballGameState
    receiver: HalfReceiver | None = None
    venue: VenueFact | None = None

    def __post_init__(self) -> None:
        if self.game.league is not League.NFL:
            raise ValueError(f"{self.game.id} isn't an NFL game")
        if self.generation < 0:
            raise ValueError("a release generation can't be negative")

    @property
    def contest(self) -> LeagueScopedId:
        return self.game.id


class Scenario(StrEnumMixin, str, Enum):
    """A hypothetical branch from a released state."""

    # The possession team scores a touchdown on this snap and makes the kick; the other team starts first-and-10 at
    # its own 35, six game seconds later, with the timeouts both had before the snap.
    TOUCHDOWN_REFERENCE = "td-ref"


@dataclass(frozen=True, slots=True, kw_only=True)
class HypotheticalFootball:
    """A branch from ``anchor``: the state ``scenario`` would leave. It shares the anchor's contest, generation and
    second-half receiver, and is never a released snapshot."""

    anchor: ReleasedFootball
    scenario: Scenario
    state: FootballGameState

    @property
    def game(self) -> TeamGame:
        return self.anchor.game

    @property
    def generation(self) -> int:
        return self.anchor.generation

    @property
    def receiver(self) -> HalfReceiver | None:
        return self.anchor.receiver

    @property
    def venue(self) -> VenueFact | None:
        return self.anchor.venue

    @property
    def contest(self) -> LeagueScopedId:
        return self.anchor.contest


# What a game model reads. Baseball's and basketball's released states join this when their models do.
DecisionState: TypeAlias = ReleasedFootball | HypotheticalFootball
