"""The red-zone shadow packet: `omni-board-policy/5` against the board's own policy on the same input, for the bump's
guard.

`/5` (`BOARD_POLICY.md` §3.6) runs in shadow before it may drive the board, as the red-zone factor over the board's own
policy: `/4` on the owner's board (a primetime NFL game ranked as a favorite), or `/3`. This replays it beside that
policy on the same inputs and measures what the red-zone bump changed. Both run as shadows of the board
(`omni.tower.shadow`), the board's own policy as the control: the same published inputs, the same mechanics (their own
queues, receipts the moment a cue is made, decisions exactly at their own deadlines), so the only difference between
them is the factor. Each run names its base (`PacketRun.base`): `/4` unless it says otherwise. Two kinds of run:

- **the committed mixed days** (`run_day`), through the production spine (`omni.replay.mixed.run_mixed`): the real
  pipelines and their delays, NFL's red-zone lens measuring each released state with the pinned model, and both
  shadows beside the board;
- **synthetic pathologies** (`SCENARIOS`, `run_scenario`), at the board's level (`MatchedRun`): typed cards and
  released facts published at set times to a board with both shadows beside it. Each NFL state is measured as the
  pipeline measures it: the pinned model through the touchdown reference, at the schedule's home site, with a
  generation counted per new released state. Their Sunday afternoon games are never primetime, so `/4` ranks them as
  `/3` does; the primetime night runs over both, to show what `/4`'s ranking changes about the bump.

**What it measures** (`PacketRun`):
- **the target change from the bump:** at each `/5` base turn, each league's share of the base airtime with the
  red-zone factors and with every factor at 1, from the same pool, after the favorite floor (the guard's) and before it;
- **confirmed turns** under each policy: each game's base airtime and longest wait (eligible base airtime without a
  turn), rescues, and turns while the favorite floor bound (`omni.replay.scorecard.ScoreKeeper`, fed at each change's
  own instant);
- **red-zone moments:** released NFL states at a red-zone snap (a scrimmage down, 1 to 20 yards from the goal), how
  many qualified as measured and why the rest didn't; and at `/5`'s base decisions, how often one was weighed with its
  factor and what held the rest at 1.

**The guard** (`GUARD`, `BOARD_POLICY.md` §3.6): with a factor above 1 in the pool, the p95 of the per-league target
change after the floor is at most 2 pp and its max at most 4 pp; and no game's longest wait under `/5` is more than
12 s longer than under its base (`WAIT_ALLOWANCE`, pinned in seconds: no starvation regression in confirmed turns).

**The verdict** (`judge`, `judge_packet`) is one of `GuardOutcome`'s, base by base. Before anything is compared, each
material slate (`MATERIAL`: the pathologies that exercise the bump, each over the base it's judged on) must be in the
packet over its base, with support (at least `MIN_SUPPORT` qualified red-zone moments) and a bump (a base decision
with a factor above 1 in its pool); one that isn't makes the verdict INSUFFICIENT, so an empty or partial packet never
reads as holding. Then the guard holds or fails over every run on that base. `/4`, the candidate's base, decides the
packet; `/3` is judged beside it as a comparison and gates nothing, unless its own evidence falls short.

What the packet can't certify: its synthetic games carry the season stage and the timeouts their scripts set, so a
moment qualifies there on inputs the packet gives; and the mixed days' games, through the production spine, have no
verified stage, so none of theirs qualify. The report says so whatever the verdict.

`packet_report` writes it all as markdown, deterministically. NFLMeta's data is never read here: the mixed days and the
pathologies are synthetic, and the model is the pinned nflfastR one.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from omni.app.nfl_red_zone import RedZoneLens
from omni.cards.base import CardId, CardKind, CardPriority, DedupeKey, DisplayTiming, LayoutSupport, ScoreboardCard
from omni.cards.basketball import BasketballGameCardPayload
from omni.cards.football import LiveFootballCardPayload
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import DisplayPriority, GameStatus, HomeAway, League, PanelProfile, SeasonStage, StrEnumMixin
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.time import DurationSeconds
from omni.domain.basketball import BasketballGameState, BasketballPhase, BasketballSide, GameClock
from omni.domain.breaks import BreakConfidence, BreakEvidence, BreakId, BreakKind
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState, SetPiece, TeamTimeouts
from omni.events.break_detection import ActionEvidence
from omni.models.nfl_wp import NflWinProbability, open_nfl_wp
from omni.models.states import HalfReceiver, ReceiverBasis, ReleasedFootball, Venue, VenueFact
from omni.policy.leverage import basketball_proxy, football_proxy
from omni.policy.red_zone import RedZoneMask, RedZoneOpportunity, measure
from omni.policy.names import PolicyName
from omni.policy.settings import PolicySettings
from omni.policy.view import GameFacts, PolicyView
from omni.preferences.favorites import Favorites
from omni.providers.nba_teams import NbaTeamRegistry
from omni.providers.nfl_teams import NflTeamRegistry
from omni.providers.nflverse_schedules import NFLVERSE_SOURCE
from omni.queue.scheduler import InterleavedCardQueue
from omni.replay.mixed import MixedStep, MixedTimeline, run_mixed
from omni.replay.scorecard import ScoreKeeper
from omni.tower.board import BoardFrame, BoardHealth, BoardPayload, BoardSession
from omni.tower.decisions import BaseTurnNote, PolicyDecision
from omni.tower.director import DirectorPolicy, v5_rules
from omni.tower.interruption import Interruption, InterruptionReason
from omni.tower.lane import ChangeKind, LaneChange
from omni.tower.shadow import ShadowLane, ShadowStep

__all__ = [
    "CANDIDATE",
    "GUARD",
    "MATERIAL",
    "MIN_SUPPORT",
    "SCENARIOS",
    "WAIT_ALLOWANCE",
    "Guard",
    "GuardOutcome",
    "GuardVerdict",
    "MatchedRun",
    "Material",
    "PacketKeeper",
    "PacketRun",
    "PacketVerdict",
    "Scenario",
    "Shortfall",
    "TargetChange",
    "judge",
    "judge_packet",
    "packet_report",
    "run_day",
    "run_scenario",
]

_NOT_RED_ZONE = frozenset(
    {
        RedZoneMask.INTERVAL,
        RedZoneMask.OVERTIME,
        RedZoneMask.SET_PIECE,
        RedZoneMask.NO_SNAP,
        RedZoneMask.DOWN_INVALID,
        RedZoneMask.OUTSIDE_RED_ZONE,
        RedZoneMask.CLOCK_UNKNOWN,
    }
)
"""What says a measured state isn't a red-zone snap at all: the rest are red-zone moments, qualified or not."""


WAIT_ALLOWANCE = DurationSeconds(12)
"""How much longer a game's longest wait under `/5` may run than under its base: a comparison tolerance frozen in
seconds, never counted in turns, so a longer turn can't widen it."""

MIN_SUPPORT = 1
"""The fewest qualified red-zone moments a material slate needs: with none, no factor there could rise above 1."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Guard:
    """The guard on the bump's league effect and on starvation, before /5 may reach a board, and the support each
    material slate needs before it's judged at all."""

    p95: float = 0.02  # the 95th percentile of the per-league target change after the floor, with a bump in the pool
    max: float = 0.04
    wait_allowance: DurationSeconds = WAIT_ALLOWANCE
    support: int = MIN_SUPPORT


GUARD = Guard()
CANDIDATE = PolicyName.BOARD_V4  # the base `/5` is judged over: the owner's board's policy; another is a comparison


class GuardOutcome(StrEnumMixin, str, Enum):
    """What the guard says over one base's runs, or over the packet."""

    HOLDS = "holds"
    FAILS = "fails"
    INSUFFICIENT = "insufficient"  # a material slate is missing, or lacks support or a bump: nothing was compared


class Shortfall(StrEnumMixin, str, Enum):
    """Why a material slate can't be judged."""

    MISSING = "missing"  # no run of it in the packet
    OTHER_BASE = "not over its base"  # run, but over another base than the one it's judged on
    SUPPORT = "support below the minimum"  # fewer qualified red-zone moments than the guard needs
    NO_BUMP = "no bump"  # no base decision with a factor above 1 in its pool


@dataclass(frozen=True, slots=True)
class Material:
    """A slate the guard's verdict over ``base`` rests on: its run must be in the packet, over that base, with support
    and a bump."""

    name: str
    base: PolicyName


@dataclass(frozen=True, slots=True, kw_only=True)
class TargetChange:
    """One league's target at one `/5` base decision, with the red-zone factors less with every factor at 1."""

    at: float  # seconds on the run's clock
    league: League
    after: float  # its share after the favorite floor (the guard's)
    before: float  # its share before it
    bumped: bool  # a factor above 1 was in the pool


@dataclass(slots=True)
class _Showing:
    """What one board has up, from its changes."""

    card: ScoreboardCard[Any] | None = None
    frame: str | None = None

    def take(self, changes: Iterable[LaneChange[BoardPayload]]) -> None:
        for change in changes:
            if change.kind is not ChangeKind.UP:
                continue
            payload = change.segment.frames[0]
            if isinstance(payload, BoardFrame):
                self.card, self.frame = None, payload.kind.value
            else:
                self.card, self.frame = payload, None


@dataclass(slots=True)
class _Side:
    """One policy's turns over a run, kept by a scorecard's keeper fed at each change's own instant."""

    keeper: ScoreKeeper = field(default_factory=ScoreKeeper)
    showing: _Showing = field(default_factory=_Showing)

    def take(
        self,
        now: float,
        changes: Sequence[LaneChange[BoardPayload]],
        decisions: Sequence[PolicyDecision],
        view: PolicyView,
    ) -> None:
        """What a board did up to ``now``: each instant a change or a decision was made at, in order, then ``now``."""
        instants = sorted({_seconds(change.at) for change in changes} | {_seconds(note.at) for note in decisions})
        for instant in instants:
            self.showing.take(change for change in changes if _seconds(change.at) == instant)
            notes = [note for note in decisions if _seconds(note.at) == instant]
            self._observe(instant, notes, view)
        self._observe(now, [], view)

    def _observe(self, now: float, decisions: Sequence[PolicyDecision], view: PolicyView) -> None:
        last = self.keeper.last
        when = now if last is None else max(now, last)
        showing = self.showing
        self.keeper.observe(when, decisions=decisions, drawn=showing.card, frame=showing.frame, view=view)


def _seconds(reading: ClockReading) -> float:
    return reading.monotonic.seconds


class PacketKeeper:
    """Watches a matched run: the control shadow under the board's own policy, the candidate under `/5` over it, and the
    red-zone measurements released."""

    def __init__(self) -> None:
        self.control = _Side()
        self.candidate = _Side()
        self.changes: list[TargetChange] = []
        self.moments: dict[tuple[LeagueScopedId, int], RedZoneOpportunity] = {}
        self.weighed: Counter[str] = Counter()  # /5's base decisions with a red-zone moment in the pool, by outcome
        self.games: dict[LeagueScopedId, list[float]] = {}  # each game's target change after the floor, when bumped

    def __call__(self, step: MixedStep) -> None:
        """A mixed run's step (pass the keeper as ``run_mixed``'s ``watch``)."""
        self.observe(step.elapsed.total_seconds(), shadows=step.painted.shadows, view=step.refresh.policy)

    def observe(self, now: float, *, shadows: Sequence[ShadowStep], view: PolicyView) -> None:
        """One step at ``now``: what each shadow did, and the released view they read."""
        for facts in view.games.values():
            measured = facts.red_zone
            if measured is not None:
                self.moments[(measured.contest, measured.generation)] = measured
        for step in shadows:
            if step.policy is PolicyName.BOARD_V5:
                self.candidate.take(now, step.changes, step.decisions, view)
                for decision in step.decisions:
                    if isinstance(decision, BaseTurnNote):
                        self._turn(decision)
            else:
                self.control.take(now, step.changes, step.decisions, view)

    def _turn(self, note: BaseTurnNote) -> None:
        pool, flat = note.targets, note.flat
        assert pool is not None and flat is not None  # a /5 base turn names both
        factors = [game.weight.red_zone for game in pool.games]
        bumped = any(factor is not None and factor.value > 1.0 for factor in factors)
        for league in pool.leagues:
            plain = flat.league(league.league)
            assert plain is not None  # the same pool's leagues
            self.changes.append(
                TargetChange(
                    at=_seconds(note.at),
                    league=league.league,
                    after=league.share - plain.share,
                    before=league.blended - plain.blended,
                    bumped=bumped,
                )
            )
        for game in pool.games if bumped else ():
            plain_game = flat.game(game.contest)
            assert plain_game is not None  # the same pool's games
            self.games.setdefault(game.contest, []).append(game.share - plain_game.share)
        for factor in factors:
            measured = factor.opportunity if factor is not None else None
            if factor is None or measured is None or measured.mask in _NOT_RED_ZONE:
                continue
            self.weighed["weighed" if factor.mask is None else factor.mask.value] += 1

    def run(self, *, name: str, description: str, seconds: float, base: PolicyName) -> PacketRun:
        """What the run measured, once it's done; ``base`` is the control's policy, which `/5` layered over."""
        return PacketRun(
            name=name,
            description=description,
            seconds=seconds,
            base=base,
            control=_turns(self.control.keeper),
            candidate=_turns(self.candidate.keeper),
            changes=tuple(self.changes),
            moments=tuple(self.moments[key] for key in sorted(self.moments, key=lambda key: (str(key[0]), key[1]))),
            weighed=MappingProxyType(dict(sorted(self.weighed.items()))),
            games=MappingProxyType({contest: tuple(changes) for contest, changes in self.games.items()}),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class GameTurns:
    """One game's confirmed base turns under one policy."""

    contest: LeagueScopedId
    favorite: int | None
    actual: float  # seconds of confirmed base airtime
    longest_wait: float  # seconds of eligible base airtime without a turn


@dataclass(frozen=True, slots=True, kw_only=True)
class Turns:
    """One policy's confirmed base turns over a run."""

    base: float
    leagues: Mapping[League, float]
    games: tuple[GameTurns, ...]
    rescues: int
    floor_turns: int

    def game(self, contest: LeagueScopedId) -> GameTurns | None:
        return next((each for each in self.games if each.contest == contest), None)


def _turns(keeper: ScoreKeeper) -> Turns:
    contests = sorted(set(keeper.actual) | set(keeper.longest), key=lambda each: (each.league.value, str(each)))
    return Turns(
        base=keeper.base,
        leagues=MappingProxyType(
            {league: keeper.league_actual[league] for league in League if league in keeper.league_actual}
        ),
        games=tuple(
            GameTurns(
                contest=contest,
                favorite=keeper.favorites.get(contest),
                actual=keeper.actual[contest],
                longest_wait=keeper.longest[contest],
            )
            for contest in contests
        ),
        rescues=keeper.rescues,
        floor_turns=keeper.floor_turns,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class PacketRun:
    """What one matched run measured."""

    name: str
    description: str
    seconds: float
    base: PolicyName  # the board's own policy: the control's, and the one /5 layers over
    control: Turns  # under the base
    candidate: Turns  # under /5
    changes: tuple[TargetChange, ...]
    moments: tuple[RedZoneOpportunity, ...]  # each released state measured, once
    weighed: Mapping[str, int]
    # Each game's target change from the bump after the floor, at each decision with a factor above 1 in the pool.
    games: Mapping[LeagueScopedId, tuple[float, ...]] = MappingProxyType({})

    def bumped(self) -> tuple[TargetChange, ...]:
        """The league changes at decisions with a factor above 1 in the pool."""
        return tuple(change for change in self.changes if change.bumped)

    def red_zone(self) -> tuple[RedZoneOpportunity, ...]:
        """The released states at a red-zone snap."""
        return tuple(each for each in self.moments if each.mask not in _NOT_RED_ZONE)

    def starved(self, guard: Guard = GUARD) -> tuple[tuple[LeagueScopedId, float, float], ...]:
        """Each game whose longest wait under /5 ran past its base's by more than the guard allows."""
        found = []
        for game in self.candidate.games:
            before = self.control.game(game.contest)
            wait = before.longest_wait if before is not None else 0.0
            if game.longest_wait > wait + guard.wait_allowance.value:
                found.append((game.contest, wait, game.longest_wait))
        return tuple(found)

    def support(self) -> int:
        """How many of its red-zone moments qualified: what a bump here could rest on."""
        return sum(1 for each in self.red_zone() if each.qualifies)


# --- the committed mixed days -------------------------------------------------------------------------------------


def run_day(
    name: str,
    description: str,
    timeline: MixedTimeline,
    *,
    favorites: Favorites,
    settings: PolicySettings,
    profile: PanelProfile = PanelProfile.QUAD_128X64,
    lag: DurationSeconds = DurationSeconds(45),
) -> PacketRun:
    """A mixed day through the production spine, with the shadows under the settings' policy and `/5` over it beside the
    board, and NFL's red-zone lens."""
    keeper = PacketKeeper()
    base = settings.policy
    run_mixed(
        timeline,
        profile=profile,
        favorites=favorites,
        broadcast_lag=lag,
        settings=settings,
        watch=keeper,
        shadows=(DirectorPolicy(name=base), v5_rules(base)),
        red_zone=RedZoneLens(_model()),
    )
    seconds = (timeline.end - timeline.start).total_seconds()
    return keeper.run(name=name, description=description, seconds=seconds, base=base)


def _model() -> NflWinProbability:
    model = open_nfl_wp()
    if not isinstance(model, NflWinProbability):  # pragma: no cover - the shipped model passes its checks
        raise RuntimeError(str(model))
    return model


# --- the synthetic pathologies ------------------------------------------------------------------------------------

_T0 = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)  # a Sunday, 1 PM Eastern: a pathology's clock starts here
_NFL_SOURCE = SourceRef("nflmeta")
_NBA_SOURCE = SourceRef("balldontlie")
_NFL_TEAMS = NflTeamRegistry.default(source=_NFL_SOURCE)
_NBA_TEAMS = NbaTeamRegistry.default(source=_NBA_SOURCE)
_ALL = LayoutSupport(profiles=frozenset(PanelProfile))
_NORMAL = CardPriority(band=DisplayPriority.NORMAL, score=0.0)
_TWO_EACH = TeamTimeouts(away=2, home=2)


@dataclass(slots=True)
class _Nfl:
    """An NFL game in a matched run: its newest state, its generation, and its break and action evidence."""

    game: TeamGame
    state: FootballGameState | None = None
    generation: int = 0
    breaks: tuple[BreakEvidence, ...] = ()
    action: ActionEvidence | None = None
    receiver: HalfReceiver | None = None


class MatchedRun:
    """A board under ``policy`` (`/4`, the owner's, unless given), fed cards and released facts at set times, with the
    control under the same policy and the candidate under `/5` over it in shadow beside it. Its clock reads ``origin``
    at its start.

    The board's display confirms every cue the moment it's cued, as the shadows' do. A step runs at each event's
    instant and at the board's and the shadows' own deadlines; a shadow catches up on its own between them anyway.
    """

    def __init__(
        self,
        *,
        favorites: Favorites,
        profile: PanelProfile = PanelProfile.QUAD_128X64,
        policy: PolicyName = PolicyName.BOARD_V4,
        origin: datetime = _T0,
    ) -> None:
        self.favorites = favorites
        self.origin = origin
        self.settings = PolicySettings(policy=policy)
        self.queue = InterleavedCardQueue()
        self.board = BoardSession(self.queue, profile, settings=self.settings, favorites=favorites)
        self.shadows = tuple(
            ShadowLane(profile, self.settings, favorites=favorites, rules=rules)
            for rules in (DirectorPolicy(name=policy), v5_rules(policy))
        )
        self.keeper = PacketKeeper()
        self._model = _model()
        self._facts: dict[LeagueScopedId, GameFacts] = {}
        self._nfl: dict[LeagueScopedId, _Nfl] = {}
        self._events: dict[float, list[Callable[[float], None]]] = {}
        self._view = PolicyView()

    @property
    def policy(self) -> PolicyName:
        """The board's policy: the control's, and the one `/5` layers over."""
        return self.settings.policy

    def at(self, seconds: float) -> ClockReading:
        """The run's clock ``seconds`` after its start."""
        return ClockReading(self.origin + timedelta(seconds=seconds), MonotonicTime(float(seconds)))

    # --- arranging ----------------------------------------------------------------------------------------------

    def nfl(self, raw: str, away: str, home: str) -> TeamGame:
        """A regular-season NFL game under way, at the home team's site, kicked off two hours before the run's start."""
        game = TeamGame(
            id=LeagueScopedId(League.NFL, _NFL_SOURCE, raw),
            league=League.NFL,
            status=GameStatus.LIVE,
            scheduled_start=self.origin - timedelta(hours=2),
            away=_NFL_TEAMS.resolve(away),
            home=_NFL_TEAMS.resolve(home),
            stage=SeasonStage.REGULAR,
        )
        self._nfl[game.id] = _Nfl(game)
        return game

    def nba(self, raw: str, away: str, home: str) -> TeamGame:
        return TeamGame(
            id=LeagueScopedId(League.NBA, _NBA_SOURCE, raw),
            league=League.NBA,
            status=GameStatus.LIVE,
            scheduled_start=self.origin - timedelta(hours=1),
            away=_NBA_TEAMS.resolve(away),
            home=_NBA_TEAMS.resolve(home),
        )

    def show(
        self,
        at: float,
        game: TeamGame,
        state: FootballGameState,
        *,
        fresh: bool = True,
        breaks: tuple[BreakEvidence, ...] | None = None,
        action: ActionEvidence | None = None,
        receiver: HalfReceiver | None = None,
    ) -> None:
        """From ``at``, ``game``'s released state is ``state`` (and its evidence and the second half's receiver, when
        given)."""

        def released(now: float) -> None:
            kept = self._nfl[game.id]
            if state != kept.state:
                kept.state, kept.generation = state, kept.generation + 1
            if breaks is not None:
                kept.breaks = breaks
            if action is not None:
                kept.action = action
            if receiver is not None:
                kept.receiver = receiver
            venue = VenueFact(
                venue=Venue.HOME_SITE, source=NFLVERSE_SOURCE, revision="synthetic", scheduled=game.id.raw
            )
            measured = measure(
                ReleasedFootball(
                    game=game, generation=kept.generation, state=state, receiver=kept.receiver, venue=venue
                ),
                self._model,
                model_id=self._model.loaded.model,
            )
            self._facts[game.id] = GameFacts(
                game=game,
                leverage=football_proxy(state),
                fresh=fresh,
                breaks=kept.breaks,
                action=kept.action,
                red_zone=measured,
            )
            self.queue.ingest(_football_card(game, state, self.origin), self.at(now))

        self._on(at, released)

    def show_nba(self, at: float, game: TeamGame, *, period: int, clock: int, away: int, home: int) -> None:
        """From ``at``, an NBA game in play: the period, the clock's seconds left and the score."""

        def released(now: float) -> None:
            self._facts[game.id] = GameFacts(
                game=game,
                leverage=basketball_proxy(period=period, clock_seconds=clock, away_score=away, home_score=home),
                fresh=True,
            )
            card = _basketball_card(game, self.origin, period=period, clock=clock, away=away, home=home)
            self.queue.ingest(card, self.at(now))

        self._on(at, released)

    def timeout(self, at: float, game: TeamGame, marker: str, *, ended: bool = False) -> BreakEvidence:
        """A team timeout's evidence, released at ``at`` with the game's state then."""
        reading = self.at(at)
        return BreakEvidence(
            id=BreakId(game.id, BreakKind.NFL_TEAM_TIMEOUT, marker),
            received=reading,
            confidence=BreakConfidence.EXPLICIT,
            onset=reading.utc,
            ended=ended,
            as_of=reading.utc,
            released=reading.monotonic,
        )

    def resumed(self, at: float, game: TeamGame, marker: str, closes: Iterable[BreakId]) -> ActionEvidence:
        """Released action at ``at``, closing the breaks ``closes`` names."""
        return ActionEvidence(contest=game.id, marker=marker, received=self.at(at), closes=frozenset(closes))

    def output_lost(self, at: float) -> None:
        """At ``at``, both displays lose their panel for a moment: an output loss for each board."""

        def lost(now: float) -> None:
            interruption = Interruption(
                serial=1, reason=InterruptionReason.OUTPUT_LOSS, before=self.at(now - 1.0), after=self.at(now)
            )
            self.board.interrupted(interruption)
            for shadow in self.shadows:
                shadow.interrupted(interruption)

        self._on(at, lost)

    def _on(self, at: float, event: Callable[[float], None]) -> None:
        self._events.setdefault(float(at), []).append(event)

    # --- running ------------------------------------------------------------------------------------------------

    def run(self, until: float) -> None:
        """From the first event, step at each event's instant and each board's deadlines, up to ``until``."""
        now = min(self._events, default=0.0)
        while now <= until:
            events = self._events.pop(now, [])
            for event in events:
                event(now)
            if events:
                self._view = PolicyView(MappingProxyType(dict(self._facts)))
                self.board.publish(BoardHealth(), self._view)
            self._step(now)
            reading = self.at(now)
            upcoming = [instant for instant in self._events if instant > now]
            deadlines = [self.board.next_deadline(reading), *(shadow.next_deadline(reading) for shadow in self.shadows)]
            for deadline in deadlines:
                if deadline is not None and deadline.seconds > now:
                    upcoming.append(deadline.seconds)
            if not upcoming:
                break
            now = min(upcoming)

    def _step(self, now: float) -> None:
        reading = self.at(now)
        cue = self.board.cue(reading)
        self.board.committed(cue, reading)
        steps = tuple(shadow.step(cue.input, reading) for shadow in self.shadows)  # the input the cue decided from
        self.board.changes(), self.board.decisions()  # the board's own: the shadows are what's compared
        self.keeper.observe(now, shadows=steps, view=self._view)


def _football_card(
    game: TeamGame, state: FootballGameState, origin: datetime
) -> ScoreboardCard[LiveFootballCardPayload]:
    key = f"{game.id}:live"
    return ScoreboardCard(
        id=CardId(key),
        kind=CardKind.LIVE_GAME,
        contest=game,
        timing=DisplayTiming(available_at=origin, min_display=DurationSeconds(8), max_display=DurationSeconds(30)),
        priority=_NORMAL,
        layout_support=_ALL,
        dedupe_key=DedupeKey(key),
        payload=LiveFootballCardPayload(state=state),
    )


def _basketball_card(
    game: TeamGame, origin: datetime, *, period: int, clock: int, away: int, home: int
) -> ScoreboardCard[BasketballGameCardPayload]:
    key = f"{game.id}:live"
    state = BasketballGameState(
        phase=BasketballPhase.LIVE,
        period=period,
        away=BasketballSide(score=away),
        home=BasketballSide(score=home),
        clock=GameClock.of(clock // 60, clock % 60),
    )
    return ScoreboardCard(
        id=CardId(key),
        kind=CardKind.LIVE_GAME,
        contest=game,
        timing=DisplayTiming(available_at=origin, min_display=DurationSeconds(8), max_display=DurationSeconds(30)),
        priority=_NORMAL,
        layout_support=_ALL,
        dedupe_key=DedupeKey(key),
        payload=BasketballGameCardPayload(state=state),
    )


def _snap(
    period: int,
    clock: int,
    away: int,
    home: int,
    ball: HomeAway,
    down: int,
    distance: int,
    to_go: int,
    timeouts: TeamTimeouts | None = _TWO_EACH,
) -> FootballGameState:
    return FootballGameState(
        period=period,
        clock_seconds=clock,
        away_score=away,
        home_score=home,
        possession=ball,
        down=down,
        distance=distance,
        yards_to_goal=to_go,
        timeouts=timeouts,
    )


def _kickoff(period: int, clock: int, away: int, home: int, kicker: HomeAway) -> FootballGameState:
    return FootballGameState(
        period=period,
        clock_seconds=clock,
        away_score=away,
        home_score=home,
        possession=kicker,
        yards_to_goal=65,
        set_piece=SetPiece.KICKOFF,
        timeouts=_TWO_EACH,
    )


_AWAY, _HOME = HomeAway.AWAY, HomeAway.HOME
_NBA_SLATE = (("8001", "BOS", "NYK"), ("8002", "LAL", "GSW"), ("8003", "DEN", "PHX"), ("8004", "MIL", "CHI"))


def _nba_slate(run: MatchedRun, length: float, count: int = 4) -> None:
    """``count`` NBA games through the run, each moving every minute from the third quarter."""
    for index, (raw, away, home) in enumerate(_NBA_SLATE[:count]):
        game = run.nba(raw, away, home)
        for minute in range(int(length // 60) + 1):
            clock = 720 - (minute * 45) % 720
            period = 3 + (minute * 45) // 720
            margin = (index * 5 + minute) % 13 - 6
            run.show_nba(60.0 * minute, game, period=min(period, 4), clock=clock, away=90 + margin, home=90)


def _midfield(run: MatchedRun, game: TeamGame, length: float, *, start: int = 840, margin: int = 3) -> None:
    """An NFL game between the 30s through the run, a snap a minute, never in the red zone."""
    for minute in range(int(length // 60) + 1):
        clock = max(start - 40 * minute, 60)
        to_go = 45 + (minute * 7) % 20
        run.show(60.0 * minute + 5, game, _snap(3, clock, 17 + margin, 17, _AWAY, 1 + minute % 3, 10, to_go))


def _drive(run: MatchedRun, game: TeamGame, at: float, snaps: Sequence[FootballGameState], every: float = 40.0) -> None:
    for index, state in enumerate(snaps):
        run.show(at + every * index, game, state)


@dataclass(frozen=True, slots=True, kw_only=True)
class Scenario:
    """A synthetic pathology: its name, what it exercises, the favorites, its length and its script; the board's
    policy, which `/5` layers over, and when its clock starts. A material one exercises the bump, so the guard's
    verdict over its policy needs it (`MATERIAL`); one that isn't shows the factor held at 1."""

    name: str
    description: str
    favorites: Favorites
    length: float
    script: Callable[[MatchedRun], None]
    policy: PolicyName = PolicyName.BOARD_V4
    origin: datetime = _T0
    material: bool = True


def run_scenario(scenario: Scenario) -> PacketRun:
    """``scenario`` through a matched run."""
    run = MatchedRun(favorites=scenario.favorites, policy=scenario.policy, origin=scenario.origin)
    scenario.script(run)
    run.run(scenario.length)
    return run.keeper.run(
        name=scenario.name, description=scenario.description, seconds=scenario.length, base=run.policy
    )


def _lone_nfl(run: MatchedRun) -> None:
    buf = run.nfl("9101", "BUF", "MIA")
    _drive(
        run,
        buf,
        0,
        [
            _snap(4, 540, 17, 17, _AWAY, 1, 10, 75),
            _snap(4, 500, 17, 17, _AWAY, 2, 4, 69),
            _snap(4, 460, 17, 17, _AWAY, 1, 10, 52),
            _snap(4, 420, 17, 17, _AWAY, 1, 10, 33),
            _snap(4, 380, 17, 17, _AWAY, 1, 10, 18),  # the red zone, Q4 6:20 tied
            _snap(4, 340, 17, 17, _AWAY, 2, 5, 13),
            _snap(4, 300, 17, 17, _AWAY, 3, 1, 9),
            _snap(4, 290, 17, 17, _AWAY, 1, 7, 7),
            _kickoff(4, 280, 24, 17, _AWAY),
            _snap(4, 270, 24, 17, _HOME, 1, 10, 75),
            _snap(4, 230, 24, 17, _HOME, 1, 10, 55),
            _snap(4, 190, 24, 17, _HOME, 1, 10, 30),
            _snap(4, 160, 24, 17, _HOME, 1, 10, 16),  # down seven late: a touchdown ties it
            _snap(4, 130, 24, 17, _HOME, 2, 6, 12),
            _snap(4, 100, 24, 17, _HOME, 3, 2, 8),
        ],
    )
    _nba_slate(run, 1200)


def _two_nfl(run: MatchedRun) -> None:
    sf = run.nfl("9201", "SF", "SEA")
    _drive(
        run,
        sf,
        0,
        [
            _snap(4, 420, 20, 20, _AWAY, 1, 10, 40),
            _snap(4, 380, 20, 20, _AWAY, 1, 10, 19),
            _snap(4, 340, 20, 20, _AWAY, 2, 6, 15),
            _snap(4, 300, 20, 20, _AWAY, 3, 2, 11),
            _snap(4, 260, 20, 20, _AWAY, 1, 9, 9),
            _snap(4, 250, 20, 20, _AWAY, 2, 4, 4),
            _snap(4, 240, 20, 20, _AWAY, 3, 1, 1),
        ],
        every=90.0,
    )
    _midfield(run, run.nfl("9202", "DAL", "NYG"), 900)
    _nba_slate(run, 900, count=2)


def _binding_floor(run: MatchedRun) -> None:
    car = run.nfl("9301", "CAR", "ATL")  # the favorite, well ahead: its floor binds at about 60%
    for minute in range(16):
        run.show(60.0 * minute, car, _snap(4, 600 - 30 * minute, 38, 10, _HOME, 1, 10, 70 - minute))
    det = run.nfl("9302", "DET", "GB")
    _drive(
        run,
        det,
        30,
        [
            _snap(4, 500, 21, 24, _AWAY, 1, 10, 45),
            _snap(4, 460, 21, 24, _AWAY, 1, 10, 17),
            _snap(4, 420, 21, 24, _AWAY, 2, 3, 10),
            _snap(4, 380, 21, 24, _AWAY, 1, 6, 6),
            _snap(4, 340, 21, 24, _AWAY, 2, 3, 3),
        ],
        every=120.0,
    )
    _nba_slate(run, 960, count=3)


def _favorite_red_zone(run: MatchedRun) -> None:
    car = run.nfl("9401", "CAR", "TB")  # the favorite itself in the red zone, close and late
    _drive(
        run,
        car,
        0,
        [
            _snap(4, 480, 13, 17, _AWAY, 1, 10, 41),
            _snap(4, 440, 13, 17, _AWAY, 1, 10, 19),
            _snap(4, 400, 13, 17, _AWAY, 2, 7, 16),
            _snap(4, 360, 13, 17, _AWAY, 3, 3, 12),
            _snap(4, 320, 13, 17, _AWAY, 1, 8, 8),
            _snap(4, 280, 13, 17, _AWAY, 2, 5, 5),
        ],
        every=120.0,
    )
    _midfield(run, run.nfl("9402", "NE", "NYJ"), 840)
    _nba_slate(run, 840, count=2)


def _cap(run: MatchedRun) -> None:
    pit = run.nfl("9501", "PIT", "CIN")  # fourth-and-4 at the 20, tied, Q4 2:30: the touchdown would be worth 35 points
    run.show(0, pit, _snap(4, 210, 20, 20, _AWAY, 1, 10, 48))
    run.show(60, pit, _snap(4, 170, 20, 20, _AWAY, 3, 6, 22))
    run.show(120, pit, _snap(4, 150, 20, 20, _AWAY, 4, 4, 20, timeouts=TeamTimeouts(away=3, home=0)))
    run.show(420, pit, _kickoff(4, 140, 27, 20, _AWAY))
    _nba_slate(run, 720)


def _long_wait(run: MatchedRun) -> None:
    slate = (
        ("9601", "KC", "LV"),
        ("9602", "LAC", "DEN"),
        ("9603", "HOU", "IND"),
        ("9604", "JAX", "TEN"),
        ("9605", "CLE", "BAL"),
        ("9606", "ARI", "LAR"),
        ("9607", "MIN", "CHI"),
        ("9608", "WAS", "PHI"),
    )
    for index, (raw, away, home) in enumerate(slate):
        _midfield(run, run.nfl(raw, away, home), 1500, start=880 - 20 * index, margin=index % 4)
    no = run.nfl("9609", "NO", "ATL")  # a goal-line stand: ten minutes inside the 20
    for minute in range(26):
        to_go = 3 + (minute * 5) % 15
        run.show(
            60.0 * minute + 10, no, _snap(4, 600 - 15 * minute, 17, 20, _AWAY, 1 + minute % 4, min(to_go, 3), to_go)
        )


def _break(run: MatchedRun) -> None:
    sea = run.nfl("9701", "SEA", "LAR")
    stop = run.timeout(130, sea, "to-1")
    called = run.timeout(400, sea, "to-2")
    over = run.timeout(400, sea, "to-2", ended=True)
    run.show(0, sea, _snap(4, 400, 17, 20, _AWAY, 1, 10, 16))
    run.show(60, sea, _snap(4, 360, 17, 20, _AWAY, 2, 6, 12))
    # A timeout in the red zone: its lease runs out (30 s) long before the next snap, and the factor stays off.
    run.show(130, sea, _snap(4, 330, 17, 20, _AWAY, 3, 2, 8), breaks=(stop,))
    run.show(250, sea, _snap(4, 325, 17, 20, _AWAY, 4, 1, 7), action=run.resumed(250, sea, "snap-3", (stop.id,)))
    # Another, which the feed marks over a minute later with no snap since: still off until the next snap.
    snap = _snap(4, 320, 17, 20, _AWAY, 1, 5, 5)
    run.show(400, sea, snap, breaks=(called,))
    run.show(460, sea, snap, breaks=(over,))
    run.show(520, sea, _snap(4, 315, 17, 20, _AWAY, 2, 3, 3), action=run.resumed(520, sea, "snap-5", (called.id,)))
    _midfield(run, run.nfl("9702", "TB", "NO"), 720)
    _nba_slate(run, 720, count=2)


def _stale(run: MatchedRun) -> None:
    gb = run.nfl("9801", "GB", "MIN")
    red = _snap(4, 360, 24, 24, _AWAY, 1, 10, 14)
    run.show(0, gb, _snap(4, 400, 24, 24, _AWAY, 1, 10, 30))
    run.show(60, gb, red)
    run.show(180, gb, red, fresh=False)  # its feed goes quiet: stale
    run.show(300, gb, red)  # current again, with the state it had: no new action yet
    run.show(360, gb, _snap(4, 330, 24, 24, _AWAY, 2, 4, 8))
    run.output_lost(480)  # the board's panel drops for a moment
    run.show(600, gb, _snap(4, 300, 24, 24, _AWAY, 3, 1, 5))
    _midfield(run, run.nfl("9802", "DET", "CHI"), 780)
    _nba_slate(run, 780, count=2)


def _kept_out(run: MatchedRun) -> None:
    ten = run.nfl("9951", "TEN", "HOU")
    guessed = HalfReceiver(side=_HOME, basis=ReceiverBasis.OPENING_KICKOFF)
    run.show(0, ten, _snap(2, 300, 7, 10, _AWAY, 1, 10, 14), receiver=guessed)  # the first half: a guessed receiver
    run.show(120, ten, _snap(2, 25, 7, 10, _AWAY, 2, 6, 10))  # the quarter's last seconds
    run.show(240, ten, _snap(4, 600, 7, 20, _AWAY, 1, 10, 12, timeouts=None))  # timeouts not counted yet
    run.show(360, ten, _snap(4, 90, 7, 20, _AWAY, 1, 10, 12))  # down 13 with 1:30 left: still behind after seven
    run.show(480, ten, _snap(4, 80, 7, 20, _AWAY, 2, 6, 8))
    _midfield(run, run.nfl("9952", "IND", "JAX"), 600)
    _nba_slate(run, 600, count=2)


def _correction(run: MatchedRun) -> None:
    nyj = run.nfl("9901", "NYJ", "BUF")
    run.show(0, nyj, _snap(4, 420, 17, 17, _AWAY, 1, 10, 34))
    run.show(60, nyj, _snap(4, 380, 17, 17, _AWAY, 1, 10, 12))  # released at the 12 ...
    run.show(150, nyj, _snap(4, 380, 17, 17, _AWAY, 1, 10, 32))  # ... and corrected to the 32: the spot was wrong
    run.show(270, nyj, _snap(4, 340, 17, 17, _AWAY, 2, 3, 25))
    _midfield(run, run.nfl("9902", "MIA", "NE"), 600)
    _nba_slate(run, 600, count=2)


def _primetime_night(run: MatchedRun) -> None:
    phi = run.nfl("9991", "PHI", "WAS")  # kicked off at 8:15 PM Eastern: a primetime game
    _drive(
        run,
        phi,
        0,
        [
            _snap(4, 540, 20, 20, _AWAY, 1, 10, 60),
            _snap(4, 500, 20, 20, _AWAY, 1, 10, 45),
            _snap(4, 460, 20, 20, _AWAY, 1, 10, 28),
            _snap(4, 420, 20, 20, _AWAY, 1, 10, 18),  # the red zone, tied with 7:00 left
            _snap(4, 380, 20, 20, _AWAY, 2, 6, 14),
            _snap(4, 345, 20, 20, _AWAY, 3, 2, 10),
            _snap(4, 310, 20, 20, _AWAY, 1, 6, 6),
            _snap(4, 275, 20, 20, _AWAY, 2, 2, 2),
            _kickoff(4, 265, 27, 20, _AWAY),
            _snap(4, 260, 27, 20, _HOME, 1, 10, 75),
            _snap(4, 220, 27, 20, _HOME, 1, 10, 52),
            _snap(4, 180, 27, 20, _HOME, 1, 10, 33),
            _snap(4, 140, 27, 20, _HOME, 1, 10, 17),  # down seven late: a touchdown ties it
            _snap(4, 110, 27, 20, _HOME, 2, 5, 12),
            _snap(4, 80, 27, 20, _HOME, 3, 1, 8),
        ],
        every=60.0,
    )
    cha = run.nba("8101", "CHA", "POR")  # the first NBA favorite, close on the West Coast
    for minute in range(16):
        clock = 720 - (minute * 45) % 720
        period = 3 + (minute * 45) // 720
        run.show_nba(60.0 * minute, cha, period=period, clock=clock, away=100 + minute % 7 - 3, home=100)
    _nba_slate(run, 900, count=3)


_NO_FAVORITES = Favorites()
_CAR = Favorites({League.NFL: ("CAR",)})
_OWNER = Favorites({League.NFL: ("CAR",), League.NBA: ("CHA",)})  # the owner's favorites
_MONDAY_NIGHT = datetime(2026, 12, 1, 3, 15, tzinfo=timezone.utc)  # 10:15 PM Eastern on a Monday
_PRIMETIME = (
    "Monday night: PHI at WAS, kicked off at 8:15 PM Eastern and tied in the fourth quarter, with a red-zone drive each"
    " way, while CHA, the owner's NBA favorite, plays close at POR beside three other NBA games."
)

SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        name="lone NFL game against NBA",
        description="One NFL game, two drives into the red zone late in the fourth quarter, against four NBA games.",
        favorites=_NO_FAVORITES,
        length=1200.0,
        script=_lone_nfl,
    ),
    Scenario(
        name="two NFL games",
        description="One NFL game driving to the goal line late and tied, one between the 30s, and two NBA games.",
        favorites=_NO_FAVORITES,
        length=900.0,
        script=_two_nfl,
    ),
    Scenario(
        name="binding favorite floor",
        description="CAR, the favorite, ahead by four scores (its floor binds), another NFL game in the red zone,"
        " and three NBA games.",
        favorites=_CAR,
        length=960.0,
        script=_binding_floor,
    ),
    Scenario(
        name="the favorite in the red zone",
        description="CAR, the favorite, driving inside the 20 down four late, another NFL game and two NBA games.",
        favorites=_CAR,
        length=840.0,
        script=_favorite_red_zone,
    ),
    Scenario(
        name="the cap",
        description="Fourth-and-4 at the 20, tied with 2:30 left: a touchdown worth 35 points, capped at RZ 1.40,"
        " against four NBA games.",
        favorites=_NO_FAVORITES,
        length=720.0,
        script=_cap,
    ),
    Scenario(
        name="a long wait",
        description="Nine NFL games, one of them inside the 20 for most of 25 minutes.",
        favorites=_NO_FAVORITES,
        length=1500.0,
        script=_long_wait,
    ),
    Scenario(
        name="a break",
        description="A red-zone drive with a team timeout (its lease runs out before the next snap) and a timeout"
        " marked over at once, beside another NFL game and two NBA games.",
        favorites=_NO_FAVORITES,
        length=720.0,
        script=_break,
    ),
    Scenario(
        name="a stale state and a gap",
        description="A red-zone drive whose feed goes stale and comes back with the same state, then the board's"
        " panel drops for a moment.",
        favorites=_NO_FAVORITES,
        length=780.0,
        script=_stale,
    ),
    Scenario(
        name="red-zone snaps kept out",
        description="Red-zone snaps the factor leaves at 1: a first-half snap whose receiver is guessed from the"
        " opening kickoff, a quarter's last seconds, timeouts not yet counted, and a two-score deficit late.",
        favorites=_NO_FAVORITES,
        length=600.0,
        script=_kept_out,
        material=False,  # every one of its snaps is kept at 1: no bump to judge
    ),
    Scenario(
        name="a late correction",
        description="A snap released at the 12 and corrected a minute and a half later to the 32.",
        favorites=_NO_FAVORITES,
        length=600.0,
        script=_correction,
    ),
    Scenario(
        name="a primetime night",
        description=_PRIMETIME + " Under `/4` the primetime game is a second favorite, sharing the floor with CHA.",
        favorites=_OWNER,
        length=900.0,
        script=_primetime_night,
        origin=_MONDAY_NIGHT,
    ),
    Scenario(
        name="a primetime night over /3",
        description=_PRIMETIME + " Under `/3` the primetime game is no favorite, and CHA holds the floor alone.",
        favorites=_OWNER,
        length=900.0,
        script=_primetime_night,
        policy=PolicyName.BOARD_V3,
        origin=_MONDAY_NIGHT,
    ),
)

MATERIAL: tuple[Material, ...] = tuple(
    Material(scenario.name, scenario.policy) for scenario in SCENARIOS if scenario.material
)
"""The slates the guard's verdict rests on, each over the base it's judged on: the pathologies that exercise the bump.
The mixed days aren't among them: their games have no verified stage, so nothing there qualifies."""


# --- the verdict ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class GuardVerdict:
    """The guard over one base: insufficient, with nothing compared, unless every material slate over it is in the
    packet with support and a bump; then it holds or fails over every run on that base, material or not.

    Compared, it keeps the absolute league changes with a bump in the pool, after the floor (``bumped``) and before it
    (``before``), and at every `/5` base decision (``every``); and each game that waited longer under `/5` than the
    guard allows (``starved``)."""

    base: PolicyName
    outcome: GuardOutcome
    runs: tuple[PacketRun, ...]  # every run over the base
    material: tuple[str, ...]  # the slates over it the verdict rests on
    guard: Guard = GUARD
    shortfalls: tuple[tuple[str, Shortfall], ...] = ()  # what each material slate lacks, when one lacks anything
    bumped: tuple[float, ...] = ()
    before: tuple[float, ...] = ()
    every: tuple[float, ...] = ()
    starved: tuple[tuple[str, LeagueScopedId, float, float], ...] = ()

    @property
    def compared(self) -> bool:
        """Whether its evidence sufficed, so the guard was compared at all."""
        return self.outcome is not GuardOutcome.INSUFFICIENT

    def words(self) -> str:
        """The outcome in bold, and what fell short when nothing was compared."""
        said = f"**{self.outcome}**"
        return said if self.compared else f"{said}, nothing compared: {self.lacking()}"

    def lacking(self) -> str:
        """What kept the guard from being compared, slate by slate."""
        if not self.material:
            return "no material slate is judged over it"
        return "; ".join(f"{name}: {shortfall}" for name, shortfall in self.shortfalls)

    def changes(self) -> str:
        """The league changes in words, once compared."""
        return (
            f"p95 {_pp(_p95(self.bumped))}, max {_pp(max(self.bumped))} over {len(self.bumped)} league-decisions;"
            f" before the floor, max {_pp(max(self.before))}"
        )

    def waits(self) -> str:
        """The games that waited longer, in words."""
        allowance = self.guard.wait_allowance.value
        return f"{len(self.starved)} game(s) waited longer under `/5` by more than {allowance} s" + "".join(
            f"; {name}: {contest} {old:.1f} s -> {new:.1f} s" for name, contest, old, new in self.starved
        )


def judge(
    runs: Sequence[PacketRun], base: PolicyName, *, material: Sequence[Material] = MATERIAL, guard: Guard = GUARD
) -> GuardVerdict:
    """The guard over ``base`` from ``runs``: first each material slate judged on it, and only when every one is there
    over it with support and a bump, the comparison, over every run on it."""
    over = tuple(run for run in runs if run.base is base)
    needed = tuple(slate.name for slate in material if slate.base is base)
    shortfalls = tuple((name, short) for name in needed for short in _shortfalls(runs, name, base, guard))
    if shortfalls or not needed:
        return GuardVerdict(
            base=base,
            outcome=GuardOutcome.INSUFFICIENT,
            runs=over,
            material=needed,
            guard=guard,
            shortfalls=shortfalls,
        )
    bumped = tuple(abs(change.after) for run in over for change in run.bumped())
    starved = tuple((run.name, *found) for run in over for found in run.starved(guard))
    within = _p95(bumped) <= guard.p95 and max(bumped) <= guard.max  # every material slate has a bump: never empty
    return GuardVerdict(
        base=base,
        outcome=GuardOutcome.HOLDS if within and not starved else GuardOutcome.FAILS,
        runs=over,
        material=needed,
        guard=guard,
        bumped=bumped,
        before=tuple(abs(change.before) for run in over for change in run.bumped()),
        every=tuple(abs(change.after) for run in over for change in run.changes),
        starved=starved,
    )


def _shortfalls(runs: Sequence[PacketRun], name: str, base: PolicyName, guard: Guard) -> tuple[Shortfall, ...]:
    """What keeps the material slate ``name`` from being judged over ``base``: nothing, when it can be."""
    run = next((each for each in runs if each.name == name and each.base is base), None)
    if run is None:
        return (Shortfall.OTHER_BASE if any(each.name == name for each in runs) else Shortfall.MISSING,)
    short = (Shortfall.SUPPORT,) if run.support() < guard.support else ()
    return short + (() if run.bumped() else (Shortfall.NO_BUMP,))


@dataclass(frozen=True, slots=True, kw_only=True)
class PacketVerdict:
    """The packet's verdicts: over the candidate's base; over each other base a material slate is judged on, as a
    comparison; and the bases runs are over that none is, which aren't judged."""

    candidate: GuardVerdict
    comparisons: tuple[GuardVerdict, ...] = ()
    unjudged: tuple[PolicyName, ...] = ()

    @property
    def outcome(self) -> GuardOutcome:
        """Insufficient when any judged base's evidence falls short; else the candidate's. A comparison's own result
        gates nothing: `/5` over another base never drives a board."""
        if any(not each.compared for each in (self.candidate, *self.comparisons)):
            return GuardOutcome.INSUFFICIENT
        return self.candidate.outcome

    def summary(self) -> str:
        """The verdict in plain words, after "the packet": which way it went and over which base, or what fell
        short."""
        if self.outcome is not GuardOutcome.INSUFFICIENT:
            return f"{self.outcome}: the guard {self.outcome} over {_short(self.candidate.base)}, the candidate's base"
        short = [each for each in (self.candidate, *self.comparisons) if not each.compared]
        return f"is {self.outcome}: nothing compared over " + "; nor over ".join(
            f"{_short(each.base)} ({each.lacking()})" for each in short
        )


def judge_packet(
    runs: Sequence[PacketRun], *, material: Sequence[Material] = MATERIAL, guard: Guard = GUARD
) -> PacketVerdict:
    """Every base the packet claims, judged: the candidate's (`CANDIDATE`) whatever the runs, and each other base a
    material slate is judged on; any other base runs are over isn't judged."""
    others = sorted({slate.base for slate in material} - {CANDIDATE}, key=lambda policy: policy.value)
    judged = {CANDIDATE, *others}
    return PacketVerdict(
        candidate=judge(runs, CANDIDATE, material=material, guard=guard),
        comparisons=tuple(judge(runs, base, material=material, guard=guard) for base in others),
        unjudged=tuple(sorted({run.base for run in runs} - judged, key=lambda policy: policy.value)),
    )


# --- the report -----------------------------------------------------------------------------------------------------


def _p95(values: Sequence[float]) -> float:
    """The 95th percentile of one value or more, by nearest rank."""
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def _pp(value: float) -> str:
    return f"{100 * value:.2f} pp"


def _share(seconds: float, base: float) -> str:
    return f"{seconds:.1f} s ({seconds / base:.1%})" if base else f"{seconds:.1f} s"


def _short(policy: PolicyName) -> str:
    """``/4`` for `omni-board-policy/4`."""
    return "/" + str(policy).rsplit("/", 1)[1]


def _names(runs: Iterable[PacketRun]) -> str:
    return ", ".join(run.name for run in runs) or "no run"


def packet_report(
    days: Sequence[PacketRun],
    scenarios: Sequence[PacketRun],
    *,
    guard: Guard = GUARD,
    material: Sequence[Material] = MATERIAL,
) -> str:
    """The packet as a markdown page, deterministically: its verdict (`judge_packet`), then each run. The headline
    judges the runs over `CANDIDATE`, `/5` as it would run on the owner's board; each other base a material slate is
    judged on is a comparison, judged on its own; and a base runs are over that none is, the page says, isn't
    judged."""
    runs = (*days, *scenarios)
    verdict = judge_packet(runs, material=material, guard=guard)
    lines = [
        "# The red-zone shadow packet: omni-board-policy/5 against the board's own policy",
        "",
        "`/5` is the red-zone factor (`BOARD_POLICY.md` §3.6) over the board's own policy's weights: `/4` on the"
        " owner's board, which ranks a primetime NFL game as a second favorite. That policy runs beside it as the"
        " control, so the two differ by the factor alone. Every run is over `/4` unless its base says otherwise: the"
        " afternoon games here are never primetime, so there `/4` ranks as `/3` does, and the primetime night runs over"
        " both.",
        "",
        "Generated by `tools/red_zone_packet.py` from `omni/replay/red_zone.py`: the committed mixed days and synthetic"
        " pathologies, each run with the control under its base and the candidate under `/5` over it in shadow beside"
        " a board, deciding from the same released inputs. The red-zone figures are the pinned nflfastR model's"
        " through the touchdown reference `td-ref/1`."
        " No NFLMeta data is read.",
        "",
        "## Test scope",
        "",
        "- **What it exercises:** the director's decisions under both policies on the same inputs, each in a shadow"
        " lane with simulated receipts; the mixed days through the production spine (pipelines, delays, the NFL"
        " red-zone lens), the pathologies at the board's level.",
        "- **What it doesn't:** NFLMeta's live answers, physical panel timing, the Pi's budget, and the historical"
        " red-zone check (`tools/models/red_zone_history.py`).",
        "",
        "## Headline",
        "",
        *_headline(verdict, days, runs, material),
        "",
        "| Run | Base | Seconds | Red-zone moments | Qualified | Bumped decisions | p95 after floor |"
        " Max after floor | Max before floor | Longest wait, base | Longest wait /5 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for run in runs:
        bumped = run.bumped()
        after, before = [abs(change.after) for change in bumped], [abs(change.before) for change in bumped]
        lines.append(
            f"| {run.name} | `{_short(run.base)}` | {run.seconds:.0f} | {len(run.red_zone())} | {run.support()}"
            f" | {len({change.at for change in bumped})} | {_pp(_p95(after)) if after else '-'}"
            f" | {_pp(max(after)) if after else '-'} | {_pp(max(before)) if before else '-'}"
            f" | {max((game.longest_wait for game in run.control.games), default=0.0):.1f} s"
            f" | {max((game.longest_wait for game in run.candidate.games), default=0.0):.1f} s |"
        )
    lines.append("")
    for heading, group in (("The committed mixed days", days), ("Synthetic pathologies", scenarios)):
        lines += [f"## {heading}", ""]
        for run in group:
            lines += _run_section(run)
    return "\n".join(lines)


def _headline(
    verdict: PacketVerdict, days: Sequence[PacketRun], runs: Sequence[PacketRun], material: Sequence[Material]
) -> list[str]:
    """The verdict, base by base, what isn't material or judged, and what the packet can't certify."""
    candidate, guard = verdict.candidate, verdict.candidate.guard
    moments = [each for run in candidate.runs for each in run.red_zone()]
    qualified = sum(1 for each in moments if each.qualifies)
    if verdict.outcome is GuardOutcome.INSUFFICIENT:
        packet = f"**{verdict.outcome}**: over a judged base whose evidence falls short, nothing is compared."
    else:
        packet = (
            f"**{verdict.outcome}**, as the guard over `{_short(candidate.base)}`, the candidate's base, does; a"
            " comparison gates nothing, since `/5` over another base never drives a board."
        )
    lines = [
        f"- **The packet:** {packet}",
        f"- **The guard** (p95 ≤ {_pp(guard.p95)}, max ≤ {_pp(guard.max)} per-league target change after the floor"
        f" with a bump in the pool; no game's longest wait more than {guard.wait_allowance.value} s longer under `/5`"
        f" than under its base; compared only once each material slate is there over its base with at least"
        f" {guard.support} qualified red-zone moment and a bump), over the {len(candidate.runs)} runs on"
        f" `{_short(candidate.base)}` and its {len(candidate.material)} material slates: {candidate.words()}.",
    ]
    if candidate.compared:
        lines.append(
            f"- **Per-league target change after the floor**, with a factor above 1 in the pool: {candidate.changes()}."
            f" Over every `/5` base decision: p95 {_pp(_p95(candidate.every))} over {len(candidate.every)}."
        )
    lines.append(
        f"- **Red-zone moments** (a released scrimmage down 1 to 20 yards from the goal): {len(moments)}"
        f" released, {qualified} qualified ({qualified / len(moments):.0%})."
        if moments
        else "- **Red-zone moments:** none."
    )
    if candidate.compared:
        lines.append(f"- **Starvation:** {candidate.waits()}.")
    for other in verdict.comparisons:
        said = (
            f"- **Over `{_short(other.base)}`, for comparison** ({_names(other.runs)}; {len(other.material)}"
            f" material): the guard {'' if other.compared else 'is '}{other.words()}."
        )
        lines.append(
            said + f" Target change after the floor: {other.changes()}. Starvation: {other.waits()}."
            if other.compared
            else said
        )
    for base in verdict.unjudged:
        lines.append(
            f"- **Over `{_short(base)}`: not judged**, as no material slate is judged on it"
            f" ({_names(run for run in runs if run.base is base)})."
        )
    aside = [run for run in runs if run.base not in verdict.unjudged and Material(run.name, run.base) not in material]
    if aside:
        lines.append(
            "- **Not material**, though their turns count over their base: "
            + ", ".join(
                f"{run.name} ({run.support()} of {len(run.red_zone())} red-zone moments qualified)" for run in aside
            )
            + "."
        )
    spine = [each for run in days for each in run.red_zone()]
    masks = Counter(_masked(each) for each in spine if each.mask is not None)
    shown = (
        f"{len(spine)}, {sum(1 for each in spine if each.qualifies)} qualified"
        + (f" ({_counts(masks)})" if masks else "")
        if spine
        else "none"
    )
    lines.append(
        "- **Not certified: season stage and timeouts.** A synthetic slate's games carry the season stage and the"
        " timeouts its script sets, so a moment qualifies there on inputs the packet gives, not on evidence it shows."
        f" Through the production spine, the committed days' red-zone moments: {shown}. A verified stage and current"
        " timeout counts stay a gate before `/5` may drive a board."
    )
    return lines


def _masked(moment: RedZoneOpportunity) -> str:
    """Why a red-zone moment didn't qualify: its mask, and the model's own reason when it gave one."""
    assert moment.mask is not None  # a moment that didn't qualify says why
    return f"{moment.mask.value}" + (f": {moment.detail.value}" if moment.detail is not None else "")


def _run_section(run: PacketRun) -> list[str]:
    masks = Counter(_masked(each) for each in run.red_zone() if each.mask is not None)
    leagues = sorted(set(run.control.leagues) | set(run.candidate.leagues), key=lambda league: league.value)
    base = f"`{_short(run.base)}`"
    lines = [
        f"### {run.name}",
        "",
        run.description,
        "",
        f"- **Base:** {base}; `/5` is the red-zone factor over it.",
        f"- **Confirmed base airtime:** {base} {run.control.base:.1f} s, `/5` {run.candidate.base:.1f} s. Rescues:"
        f" {base} {run.control.rescues}, `/5` {run.candidate.rescues}. Turns with the favorite floor bound: {base}"
        f" {run.control.floor_turns}, `/5` {run.candidate.floor_turns}.",
        f"- **Red-zone moments:** {len(run.red_zone())}, {sum(1 for each in run.red_zone() if each.qualifies)}"
        f" qualified" + (f"; the rest: {_counts(masks)}" if masks else "") + ".",
        f"- **`/5`'s base decisions with a red-zone moment in the pool:** {_counts(run.weighed)}.",
        "",
        f"| League | {base} actual | `/5` actual |",
        "|---|---:|---:|",
    ]
    lines += [
        f"| {league.value} | {_share(run.control.leagues.get(league, 0.0), run.control.base)}"
        f" | {_share(run.candidate.leagues.get(league, 0.0), run.candidate.base)} |"
        for league in leagues
    ]
    lines += [
        "",
        f"| Game | Favorite | {base} actual | `/5` actual | {base} longest wait | `/5` longest wait |"
        " Target change from the bump |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    contests = sorted(
        {game.contest for game in run.control.games} | {game.contest for game in run.candidate.games},
        key=lambda contest: (contest.league.value, str(contest)),
    )
    for contest in contests:
        live, shadow = run.control.game(contest), run.candidate.game(contest)
        either = live if live is not None else shadow
        favorite = either.favorite if either is not None else None
        lines.append(
            f"| {contest} | {favorite if favorite is not None else '-'}"
            f" | {_share(live.actual if live else 0.0, run.control.base)}"
            f" | {_share(shadow.actual if shadow else 0.0, run.candidate.base)}"
            f" | {live.longest_wait if live else 0.0:.1f} s | {shadow.longest_wait if shadow else 0.0:.1f} s"
            f" | {_span(run.games.get(contest, ()))} |"
        )
    return [*lines, ""]


def _span(changes: Sequence[float]) -> str:
    """A game's target changes from the bump, after the floor: their range in points, or ``-`` with none."""
    if not changes:
        return "-"
    low, high = (round(100 * value, 2) + 0.0 for value in (min(changes), max(changes)))  # + 0.0: no "-0.00"
    return f"{low:+.2f} pp" if low == high else f"{low:+.2f} to {high:+.2f} pp"


def _counts(counts: Mapping[str, int]) -> str:
    return ", ".join(f"{name} {count}" for name, count in sorted(counts.items())) or "none"
