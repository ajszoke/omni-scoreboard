"""AppLoop: the deterministic orchestration passes (ROADMAP A0 spine capstone).

The board refreshes and paints on separate cadences:

- **`refresh(at)`**, the decision pass, wires the spine end to end:
  1. ask each schedule source (a `ScopeSource`) what its scopes said: the scopes its window covers, and what
     each one it asked last answered, or why it failed;
  2. take each answer into its scope and reconcile the board's contests across scopes (`ContestStore`), so a
     scope that fails keeps what it had and another league's scopes carry on regardless;
  3. run each league's card pipeline (delay-safe, no spoilers) over its own games, both staging into the one card
     queue, and drop what can no longer air: `LiveBaseballPipeline` over the baseball games, and, when the board
     has them, `LiveFootballPipeline` over the NFL games and `LiveBasketballPipeline` over the NBA games. No game reaches a pipeline that can't draw it: another
     league's games stay members, and count toward its health, but have no cards until a pipeline of their own
     joins the board. Each pipeline gets the whole clock reading: its holds are pinned, and released, on the
     monotonic clock, so a wall-clock jump can't release one early. What they did is reported as one result;
  4. publish the staged cards to the board together with how far their source can be trusted, how
     many games have nothing to show because they wait out the TV delay or their feed has stopped
     answering, and what the board's policy reads (`omni.policy.view.PolicyView`: both leagues' games
     carded live and their offers, from released state only, each offer naming a card still staged): one
     numbered input, so a paint on the frame thread sees all of a refresh or none of it.
     Each league's health is its current scope's, judged on the monotonic clock. The board's is its
     healthiest league's, so one league going offline doesn't take another's cards down; with one league
     it is that league's. While a quota holds a league's current scope back, its reason says so, and the
     league's own health carries the quota's word apart (`LeagueHealth.quota`), so a spent account stays in view
     while another league keeps the board healthy.
     A league is offline once `offline_after` has passed since a read of its scope was due. A scope's answer
     counts as fresh for its `max_age`, which runs `FRESH_PAST_DUE` past when its next read falls due, so a
     scope that is quiet by plan (NFL before kickoff, through a lone game's halftime hold, after the last final)
     is never offline, and one that missed its due read goes offline `offline_after` later.
- **`paint(at)`** asks the board (`BoardSession`) what should be up: a card, chosen by the queue and
  held by its dwell, or an explicit frame (idle, held, offline). It draws that through the
  `RendererRegistry`, a stale card dimmed, and hands it to the display. The display's word that the frame is
  on the panel starts a card's dwell, books its turn in the queue and starts its lines scrolling (each line's
  start is kept by the card's time on the board and its lane, while every frame shown draws it), so a card that
  never reached the panel spends none of its turn. All three count from when the display showed the frame:
  - a display whose commit puts the frame up before it returns (the emulator's `MatrixDisplaySink`): given the
    clock, the paint reads it again once the commit returns, so a slow draw or swap doesn't eat into the card's
    time;
  - a display across a link that says which frames it showed (an `AcknowledgingSink`: the board's receiver,
    through `omni.app.frame_stream.StreamDisplaySink`): the frame is sent with an id, and nothing is booked until
    the display confirms that id, at the instant the app heard so (`FrameShown`). Each paint first takes in what
    the display said since the last. A frame sent before one the display confirmed, and not confirmed itself, was
    replaced: it's never credited. Word that the display lost its panel (`DisplayLost`) clears every frame in
    flight, and a frame unconfirmed `UNSHOWN_AFTER` after it was sent is given up on. The board judges each
    landing against the cue's latest start and grant (an accidental display counts for nothing), and a frame the
    display credits only on its own say-so (an older receiver) doesn't count as confirmed (`BoardSession`).
  Painting runs at a frame rate, so scrolling lines, countdowns and blinks move, and never fetches.
- **`run_once(at)`** is one refresh, then one paint: the single deterministic pass replay drives.
- **Interruptions** (`omni.tower.interruption`, `BOARD_POLICY.md` §6 "Wake or output loss"). Given an
  `InterruptionPolicy`, each pass hands its reading to an `InterruptionWatch` as it starts, which finds a host's
  suspend (the suspend-inclusive clock running ahead of the monotonic one, or without it the wall clock, ambiguously)
  or a stall (a pass long past its health tick); and the display's word that it lost its panel (`DisplayLost`) is an
  output loss, with or without a policy. Each interruption is taken in before the pass applies any result or cues
  anything:
  - after a host's gap, the refresh tells the sources that hold answers (`InterruptibleSource`: the poll plan's) to
    drop what they held from before it and ask again promptly, and each pipeline to drop what it held in the delay
    and draw its live field stale until a state answered after the gap clears the delay; it publishes with the
    interruption taken in, and the board airs nothing from an input published before it;
  - the paint tells the board (`BoardSession.interrupted`): the card up comes down, counted to the last moment its
    display is known to have shown it, and what was cued or in flight is void; after an output loss, the time until
    the next confirmed frame is unknown display time.
  The paint that puts up the first frame after an interruption says so (`Painted.resumed`), for the trace. With a
  policy, the loop wakes at least every health tick (`next_deadline`), whatever its polls are doing.
- **`refresh_deadline(at)`** says when a refresh next has something to do by itself (a play clearing
  the delay, the source going stale, a card running out of time to air); **`next_deadline(at)`** adds
  the board's own (a card's minimum, its turn, its expiry).

Both passes are deterministic for a given clock reading and collaborators, so the real-time runner is a
thin wrapper and a `FakeClock` with a fixture timeline yields stable traces. Render and display failures
are isolated: a paint reports its failure in `Painted.render_error` and the loop keeps going.

Each card that reaches the panel is traced at its first committed frame, with how its matchup was drawn
(`Presentation`).

**Watchers** (`PanelWatcher`), when given, are told of every frame the display said it showed, at the reading it
counts from (confirmed or on the display's say-so, whatever the board made of it), and of every interruption the
board takes in, for a record of what was on the panel (`omni.app.nba_recording`). They hear of the frames the lines'
clock counts as taken, and only those: a frame replaced before its word, lost in flight or never handed over tells
them nothing. They decide nothing. One that raises, its own failure's handling included, is stopped for the rest of
the run and the board paints on without it: the paint says so once (`Painted.watchers_stopped`), by the watcher's class
and the type of what it raised alone, so nothing of the panel or of the failure's words reaches the trace.

**Shadows** (`omni.tower.shadow.ShadowLane`), when given, decide beside the board from the very input the board just
cued from (`BoardCue.input`, whatever a refresh has published since), at each paint, each with its own queue and
simulated receipts; the interruptions the board takes in reach them first, as they reach the board. What each decided
comes back on a paint (`Painted.shadows`), each step stamped with the generation of the input it decided from, as the
paint is with its cue's (`Painted.generation`), for the trace. A shadow reads nothing the board doesn't already hold and
tells nothing back: no source, pipeline, queue booking or frame changes because of it. Nor can it hold up or stop the
board's frame:
- a paint hands a shadow its step only once the frame is drawn and handed to the display;
- given a clock (the running board's every paint is), each shadow steps on a worker of its own, a daemon thread the
  paint never waits on: the paint hands over the step's inputs, all immutable (the board's input whole, its reading,
  the interruptions since), at most `SHADOW_BACKLOG` waiting, and takes what the worker decided since, without waiting
  for either. So its steps come back a paint or more after their own, stamped with their own instants. Without a clock
  (a replay, a test), each steps on the frame thread after the frame, untimed, and comes back on the same paint;
- one that raises, taking in an interruption or stepping, is stopped for the rest of the run, and so is one that
  overruns: a step, timed whole on the paint's clock, that runs past its budget (`SHADOW_BUDGET`; its catch-up on its
  own deadlines stops partway once it has), or a worker with its backlog already waiting. A step that overran, or that
  finished after its shadow was stopped, comes back late, and is discarded. The paint says so once (`Painted.stopped`),
  an overrun by its counts alone: its comparison with the board is unusable from that step's instant. Stopping, rather
  than starting it afresh or skipping steps, keeps a fault that would recur on the same input from costing every frame,
  and bounds what a slow shadow takes from the frame thread's share of the interpreter; a fresh shadow would decide from
  none of the board's history, and a thinned one from part of it, so neither's comparison would be usable.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Collection, Hashable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from enum import Enum
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

from omni.app.contest_store import ContestStore, ProviderStatus, Reconciliation, ScopeHealth
from omni.app.display import DisplaySink
from omni.app.frame_stream import AcknowledgingSink, DisplayLost
from omni.app.nba_pipeline import LiveBasketballPipeline
from omni.app.nfl_pipeline import LiveFootballPipeline
from omni.app.pipeline import (
    FeedFetcher,
    GameLinesFetcher,
    LiveBaseballPipeline,
    PipelineResult,
    PregameDetailsFetcher,
    WinProbFetcher,
)
from omni.cards.base import CardId, ScoreboardCard
from omni.core.clock import Clock, ClockReading, MonotonicTime
from omni.core.enum import League, Sport, StrEnumMixin
from omni.core.ids import LeagueScopedId
from omni.domain.contest import TeamGame
from omni.policy.view import EMPTY_POLICY_VIEW, PolicyView
from omni.providers.base import PollScope, ScopeSource
from omni.queue.scheduler import InterleavedCardQueue, Missed, SelectionReason
from omni.renderers.board_frame import BoardFrameRenderer
from omni.renderers.canvas import DimmedCanvas
from omni.renderers.context import RenderContext
from omni.renderers.image import LogoStore
from omni.renderers.period_style import PeriodStyle
from omni.renderers.registry import RendererRegistry
from omni.renderers.text_lane import DEFAULT_MARQUEE, LaneClock, LaneFrame, Marquee, MarqueeStyle, TextLane
from omni.renderers.visual_treatment import MatchupVisualTreatment, VisualContrastPolicy, resolve_matchup_treatment
from omni.tower.board import (
    BoardCue,
    BoardFrame,
    BoardHealth,
    BoardInput,
    BoardNote,
    BoardPayload,
    BoardPolicy,
    BoardSession,
    CommitOutcome,
    FrameKind,
    SourceHealth,
)
from omni.tower.interruption import Interruption, InterruptionPolicy, InterruptionWatch
from omni.tower.shadow import ShadowLane, ShadowOverran, ShadowStep
from omni.tower.lane import ChangeKind, LaneChange, earliest
from omni.tower.segment import Surface
from omni.policy.names import PolicyName
from omni.policy.settings import PolicySettings
from omni.preferences.favorites import Favorites
from omni.tower.decisions import PolicyDecision

__all__ = [
    "FRESH_PAST_DUE",
    "OFFLINE_AFTER",
    "SHADOW_BACKLOG",
    "SHADOW_BUDGET",
    "UNSHOWN_AFTER",
    "AppLoop",
    "InterruptibleSource",
    "LeagueHealth",
    "Painted",
    "PanelWatcher",
    "Presentation",
    "QuotaNote",
    "Refresh",
    "ShadowFault",
    "ShadowStopped",
    "TickResult",
    "WatcherStopped",
]

# How long past when a read of the schedule was due the board waits for an answer before it takes its cards down
# and says it's offline.
OFFLINE_AFTER = timedelta(minutes=10)

# How long past when its next read falls due a scope's answer counts as fresh: every source's today (MLB's slate,
# NFL's scopes, a supervised provider's). A scope's `max_age` is that much past its due read.
FRESH_PAST_DUE = timedelta(minutes=2)

# A frame sent to a display that confirms what it shows, unconfirmed this long after it was sent, is given up on.
UNSHOWN_AFTER = timedelta(seconds=30)

# The longest one of a shadow's steps may run, whole, before the shadow is stopped: five frames at 10 a second. A shadow
# kept up by a paint every tenth of a second has a deadline or none to catch up on, its turns being seconds long.
SHADOW_BUDGET = timedelta(milliseconds=500)

# The most of a shadow's steps that may wait for its worker: its budget's worth of frames at 10 a second. A worker with
# that many waiting is behind the board by its budget, and is stopped as a step past its budget is.
SHADOW_BACKLOG = 5

# Why a quota is holding a scope's asks back, while it is: e.g. "quota: NFLMeta rows 8% left, background slowed".
QuotaNote = Callable[[PollScope], str | None]

# The board's health is its healthiest league's.
_HEALTHIEST_FIRST = {SourceHealth.FRESH: 0, SourceHealth.STALE: 1, SourceHealth.OFFLINE: 2}


@dataclass(frozen=True, slots=True, kw_only=True)
class LeagueHealth:
    """How far the board can trust one league's schedule, judged from its current scope's health."""

    league: League
    source: SourceHealth
    scope: ScopeHealth  # the league's current scope, as the store has it
    reason: str = ""  # why it's stale or offline, or that a quota is holding its schedule back
    changes_at: MonotonicTime | None = None  # when this next changes by itself
    quota: str | None = None  # why a quota is holding its schedule back, while one is, healthy or not


@dataclass(frozen=True, slots=True, kw_only=True)
class Refresh:
    """What one refresh found (deterministic for a given input)."""

    at: datetime
    provider_status: ProviderStatus  # the status of the league whose health the board was told
    health: BoardHealth  # what the board was told: its source's health, and games held in the TV delay
    reconciliation: Reconciliation  # what changed in the board's contests
    pipeline: PipelineResult  # what every league's pipeline did, together
    unseen: tuple[Missed, ...] = ()  # cards that left before they ever aired, and why
    leagues: tuple[LeagueHealth, ...] = ()  # each covered league's health, in the order first covered
    policy: PolicyView = EMPTY_POLICY_VIEW  # what the board's policy was told: both leagues', its offers' cards staged


@dataclass(frozen=True, slots=True, kw_only=True)
class Presentation:
    """A card's first committed frame: what went up, why, and how its teams were drawn."""

    at: datetime
    card: CardId
    reason: SelectionReason
    treatment: MatchupVisualTreatment | None  # None for a card without two team rows
    contrast: VisualContrastPolicy  # the legibility policy the treatment was resolved under


class ShadowFault(StrEnumMixin, str, Enum):
    """Why a shadow beside the board was stopped."""

    INTERRUPTION = "taking in an interruption failed"
    STEP = "its step failed"
    OVERRAN = "it ran past its time"  # a step past its budget, or its worker's backlog full


@dataclass(frozen=True, slots=True, kw_only=True)
class ShadowStopped:
    """A shadow stopped for the rest of the run, and why: its comparison with the board is unusable from ``at``."""

    policy: PolicyName
    base: PolicyName | None  # the policy it layered over
    at: datetime  # the paint whose step it stopped in, its first step not to come back
    fault: ShadowFault
    error: str  # what it raised; for an overrun, how far over it was, in counts alone
    generation: int  # the board's input it was deciding from


@dataclass(frozen=True, slots=True, kw_only=True)
class WatcherStopped:
    """A panel watcher stopped for the rest of the run, because it raised: which one, by its class, and the type of what
    it raised. Nothing more, so nothing of what the panel showed, or of the failure's words, reaches the trace."""

    watcher: str  # its class's name
    error: str  # the type of what it raised


@dataclass(frozen=True, slots=True, kw_only=True)
class Painted:
    """What one paint did."""

    at: datetime
    shown: CardId | None  # the card committed this frame; None for a frame, or when the paint failed
    reason: SelectionReason | None = None  # why the queue chose the card shown
    frame: FrameKind | None = None  # the explicit frame committed, when that's what is up
    stale: bool = False  # the card was drawn marked stale
    render_error: str | None = None  # an isolated render or display failure, if any
    presented: Presentation | None = None  # set on a card's first committed frame
    changes: tuple[LaneChange[BoardPayload], ...] = ()  # what the board did since the last paint
    notes: tuple[BoardNote, ...] = ()  # what the board noted since the last paint
    decisions: tuple[PolicyDecision, ...] = ()  # what the board's policy decided since the last paint
    confirmed: tuple[int, ...] = ()  # frames sent that the display confirmed since the last paint, each matched once
    interrupted: tuple[Interruption, ...] = ()  # interruptions the board took in this paint
    resumed: Interruption | None = None  # the paint's first frame up is the first since this interruption
    unknown_display: timedelta = timedelta(0)  # display time unknown after output losses, so far
    shadows: tuple[ShadowStep, ...] = ()  # the steps the shadows beside the board finished since the last paint
    generation: int = 0  # the board's input its cue was decided from (`BoardInput.generation`); a shadow step, its own
    stopped: tuple[ShadowStopped, ...] = ()  # shadows stopped this paint, each for the rest of the run
    watchers_stopped: tuple[WatcherStopped, ...] = ()  # panel watchers stopped this paint, each for the rest of the run


@dataclass(frozen=True, slots=True, kw_only=True)
class TickResult:
    """A trace of one ``run_once`` pass: a refresh, then a paint (deterministic for a given input)."""

    provider_status: ProviderStatus
    reconciliation: Reconciliation  # what changed in the board's contests
    pipeline: PipelineResult
    shown: CardId | None  # the card committed to the display this tick
    frame: FrameKind | None  # the explicit frame committed this tick
    render_error: str | None  # an isolated render/display failure, if any


@runtime_checkable
class InterruptibleSource(Protocol):
    """A schedule source that holds answers between passes (one on the poll plan): told of a host's interruption (a
    suspend or a stall, never an output loss), it drops what it held from before the gap, so nothing asked before it
    is admitted after, and asks again promptly."""

    def interrupted(
        self, interruption: Interruption, *, held: Collection[PollScope], contests: Collection[LeagueScopedId]
    ) -> None: ...


class PanelWatcher(Protocol):
    """Told what the panel showed, for a record of it: each frame the display said it showed, at the reading it counts
    from, drawn stale or not; and each interruption the board takes in, as the card up comes down. It decides nothing.
    One that raises is told nothing more for the rest of the run, and the board paints on without it."""

    def shown(self, payload: BoardPayload, at: ClockReading, *, stale: bool) -> None: ...

    def interrupted(self, interruption: Interruption) -> None: ...


@dataclass(frozen=True, slots=True)
class _Sent:
    """A frame sent to a display that confirms what it shows, and what to book once it does."""

    frame: int  # its id
    cue: BoardCue
    lanes: _ShownLines  # its lines' starts
    context: RenderContext  # how it was drawn
    drawn: ClockReading


@dataclass(frozen=True, slots=True)
class _ShadowJob:
    """One paint's step for a shadow: the input the board's cue was decided from, the paint's reading, the interruptions
    the board took in since the shadow's last step, and the paint's clock to time the step on (None: untimed). Each is
    immutable, the input whole as one refresh published it, so a shadow on its worker shares nothing the frame thread
    changes."""

    input: BoardInput
    at: ClockReading
    gaps: tuple[Interruption, ...]
    clock: Clock | None


class _Timer:
    """A step's time from its start, on the clock its paint was given, against its budget."""

    def __init__(self, clock: Clock, budget: timedelta) -> None:
        self._read = clock.monotonic
        self._started = self._read()
        self._until = self._started + budget

    def past(self) -> timedelta | None:
        """How long the step has run, once that's past its budget; None while it's within it."""
        now = self._read()
        return now.since(self._started) if now >= self._until else None

    def overdue(self) -> bool:
        return self.past() is not None


def _step(shadow: ShadowLane, job: _ShadowJob, budget: timedelta) -> ShadowStep | ShadowStopped:
    """``shadow``'s step for ``job``, the interruptions since its last step first: what it decided, or why it stopped.
    On the job's clock the whole step is timed from its start: a catch-up stops partway once it's past ``budget``, and a
    step that ran past it by any other part (taking the board's input, its last decision) is stopped all the same, what
    it decided discarded. Untimed without a clock."""
    timer = _Timer(job.clock, budget) if job.clock is not None else None
    overdue = timer.overdue if timer is not None else None
    fault = ShadowFault.INTERRUPTION
    try:
        for interruption in job.gaps:
            shadow.interrupted(interruption, overdue=overdue)
        fault = ShadowFault.STEP
        step = shadow.step(job.input, job.at, overdue=overdue)
    except ShadowOverran as exc:
        return _shadow_stopped(shadow, job, ShadowFault.OVERRAN, f"{type(exc).__name__}: {exc}")
    except Exception as exc:
        return _shadow_stopped(shadow, job, fault, f"{type(exc).__name__}: {exc}")
    ran = timer.past() if timer is not None else None
    if ran is not None:
        return _shadow_stopped(shadow, job, ShadowFault.OVERRAN, f"its step ran {_ms(ran)}, past its {_ms(budget)}")
    return step


def _shadow_stopped(shadow: ShadowLane, job: _ShadowJob, fault: ShadowFault, error: str) -> ShadowStopped:
    return ShadowStopped(
        policy=shadow.policy,
        base=shadow.base,
        at=job.at.utc,
        fault=fault,
        error=error,
        generation=job.input.generation,
    )


def _ms(span: timedelta) -> str:
    return f"{span / timedelta(milliseconds=1):.0f} ms"


class _ShadowWorker:
    """One shadow's steps, on a daemon thread of its own, in the order their paints handed them over.

    The frame thread hands over each step (`submit`) and takes what was decided since (`decided`), and never waits on
    the worker for either: the two share only a lock held for a list's append or swap, never across a step. A worker
    with its backlog already waiting is stopped as the step is handed over, from the first step it hasn't finished: the
    one under way, or else the oldest waiting. A step that overran, or one that finished after its shadow was stopped,
    decided too late: it's discarded, and nothing after a stop comes back. Once stopped, the thread ends as soon as it's
    out of the step under way. A step that never returns keeps its thread for the life of the process, holding no lock,
    though one that keeps computing still takes its turns of the interpreter."""

    def __init__(self, shadow: ShadowLane, *, budget: timedelta, backlog: int) -> None:
        self._shadow = shadow
        self._budget = budget
        self._backlog = backlog
        self._lock = threading.Lock()
        self._ready = threading.Condition(self._lock)  # a step is waiting
        self._waiting: deque[_ShadowJob] = deque()  # handed over, not yet begun, oldest first
        self._working: _ShadowJob | None = None  # the step under way
        self._done: list[ShadowStep | ShadowStopped] = []  # decided and not yet taken, oldest first; a stop last
        self._stopped = False
        self._thread = threading.Thread(target=self._run, name="shadow", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def submit(self, job: _ShadowJob) -> None:
        """Hand ``job`` over, without waiting: with the backlog already waiting, the shadow is stopped instead."""
        with self._lock:
            if self._stopped:
                return
            if len(self._waiting) >= self._backlog:
                behind = self._working if self._working is not None else self._waiting[0]
                error = f"{len(self._waiting)} of its steps waiting, its most"
                self._stop(_shadow_stopped(self._shadow, behind, ShadowFault.OVERRAN, error))
                return
            self._waiting.append(job)
            self._ready.notify()

    def decided(self) -> list[ShadowStep | ShadowStopped]:
        """What it decided since it was last asked, oldest first, without waiting; a stop, if any, last."""
        with self._lock:
            done, self._done = self._done, []
            return done

    def _stop(self, stopped: ShadowStopped) -> None:
        """Stop for the rest of the run: ``stopped`` is the last thing it says, and nothing waiting is stepped."""
        self._stopped = True
        self._waiting.clear()
        self._done.append(stopped)

    def _run(self) -> None:
        while self._work():
            pass

    def _work(self) -> bool:
        """Take the next step, waiting for one, and decide it; whether to go on."""
        with self._lock:
            while not self._waiting and not self._stopped:
                self._ready.wait()
            if self._stopped:
                return False
            job = self._working = self._waiting.popleft()
        outcome = _step(self._shadow, job, self._budget)
        with self._lock:
            self._working = None
            if self._stopped:
                return False  # stopped while it stepped: what it decided came too late
            if isinstance(outcome, ShadowStopped):
                self._stop(outcome)
                return False
            self._done.append(outcome)
            return True


class AppLoop:
    """Holds the spine's collaborators; refreshes and paints one pass at a time."""

    def __init__(
        self,
        *,
        schedules: Sequence[ScopeSource],
        store: ContestStore,
        pipeline: LiveBaseballPipeline,
        queue: InterleavedCardQueue,
        registry: RendererRegistry,
        sink: DisplaySink | AcknowledgingSink,
        fetch_feed: FeedFetcher,
        fetch_win_probability: WinProbFetcher | None = None,
        fetch_fallback_win_probability: WinProbFetcher | None = None,
        fetch_pregame_details: PregameDetailsFetcher | None = None,
        fetch_game_lines: GameLinesFetcher | None = None,
        logos: LogoStore | None = None,
        display_timezone: tzinfo | None = None,
        marquee: MarqueeStyle = DEFAULT_MARQUEE,
        period_style: PeriodStyle = PeriodStyle.ORDINAL,
        policy: BoardPolicy = BoardPolicy(),
        offline_after: timedelta = OFFLINE_AFTER,
        quota: QuotaNote | None = None,
        football: LiveFootballPipeline | None = None,
        basketball: LiveBasketballPipeline | None = None,
        settings: PolicySettings | None = None,
        favorites: Favorites = Favorites(),
        fresh_past_due: timedelta = FRESH_PAST_DUE,
        interruptions: InterruptionPolicy | None = None,
        shadows: Sequence[ShadowLane] = (),
        shadow_budget: timedelta = SHADOW_BUDGET,
        shadow_backlog: int = SHADOW_BACKLOG,
        watchers: Sequence[PanelWatcher] = (),
    ) -> None:
        if not schedules:
            raise ValueError("a board needs at least one schedule source")
        if shadow_backlog < 1:
            raise ValueError("a shadow's worker needs room for a step to wait")
        # What the user set about how the board shares its airtime. None keeps the scheduler's bands
        # (omni-board-policy/1), as a replay or a test that predates the policy decides.
        self._settings = settings if settings is not None else PolicySettings(policy=PolicyName.BOARD_V1)
        self._schedules = tuple(schedules)
        self._store = store
        self._pipeline = pipeline
        self._football = football  # NFL's cards, staged into the same queue; None: NFL's games have no cards
        self._basketball = basketball  # NBA's, likewise
        self._queue = queue
        self._registry = registry
        self._sink = sink
        self._sent: deque[_Sent] = deque()  # frames sent to it and not yet confirmed, oldest first
        self._presented: Presentation | None = None  # a card's first frame confirmed since the last paint
        self._confirmed: list[int] = []  # the frames confirmed since the last paint
        self._last_swap: ClockReading | None = None  # the last frame the display confirmed
        # A host's gaps are watched for only given a policy; every interruption, an output loss too, is numbered.
        self._watching = interruptions is not None
        self._watch = InterruptionWatch(interruptions if interruptions is not None else InterruptionPolicy())
        self._lock = threading.Lock()
        self._for_refresh: list[Interruption] = []  # host interruptions the next refresh takes in
        self._for_paint: list[Interruption] = []  # interruptions the next paint takes in
        self._taken = 0  # the newest host interruption a refresh has taken in
        self._resuming: Interruption | None = None  # the newest interruption, until a frame goes up after it
        self._resumed: Interruption | None = None
        self._interrupted: list[Interruption] = []
        self._fetch_feed = fetch_feed
        self._fetch_win_probability = fetch_win_probability  # optional per-game win-prob fetch; None -> no meter
        self._fetch_fallback_win_probability = fetch_fallback_win_probability  # takes over when that goes quiet
        self._fetch_pregame_details = fetch_pregame_details  # optional records + starters; None -> a plain pregame
        self._fetch_game_lines = fetch_game_lines  # optional pregame odds; None -> no odds
        self._logos = logos  # ambient tile store handed to every RenderContext; None -> color-bar fallback
        self._marquee = marquee  # how lines scroll
        self._period_style = period_style  # how a basketball card names the period
        self._lanes = LaneClock()  # when each line went up, by the card's time on the board
        self._display_timezone = display_timezone  # the zone board clocks read in; None -> the render clock's
        self._offline_after = offline_after
        self._fresh_past_due = fresh_past_due
        self._quota = quota  # why a quota holds a scope back; None: no quota is consulted
        self._board = BoardSession(queue, sink.profile, policy=policy, settings=settings, favorites=favorites)
        self._shadows = list(shadows)  # policies beside the board, for the trace alone, while they run
        self._shadow_budget = shadow_budget
        self._shadow_backlog = shadow_backlog
        self._workers: dict[ShadowLane, _ShadowWorker] = {}  # each running shadow's, from the first paint given a clock
        self._shadow_gaps: list[Interruption] = []  # interruptions the board took in, for the shadows' next step
        self._shadowed: tuple[ShadowStep, ...] = ()  # what they decided since the last paint
        self._stopped: list[ShadowStopped] = []  # the shadows stopped since the last paint
        self._frames = BoardFrameRenderer()
        self._health_changes_at: MonotonicTime | None = None  # when a league's health next changes by itself
        self._watchers = list(watchers)  # told what the panel showed, for a record of it, until one raises
        self._unwatched: list[WatcherStopped] = []  # the watchers stopped since the last paint

    @property
    def settings(self) -> PolicySettings:
        """The board policy's user settings this board runs with."""
        return self._settings

    def refresh(self, at: ClockReading) -> Refresh:
        """One refresh as of ``at``: bring the cards up to date, and tell the board how its source stands."""
        now = at.utc
        self._observe(at)
        for interruption in self._take(self._for_refresh):
            self._data_interrupted(interruption)
        held = self._store.scopes
        for schedule in self._schedules:
            self._store.take(schedule.observe(at, held))
        reconciliation = self._store.reconcile(at.monotonic)

        games = [contest for contest in self._store.contests if isinstance(contest, TeamGame)]
        pipeline_result = self._pipeline.refresh(
            [game for game in games if game.sport is Sport.BASEBALL],
            at=at,
            fetch_feed=self._fetch_feed,
            fetch_win_probability=self._fetch_win_probability,
            fetch_fallback_win_probability=self._fetch_fallback_win_probability,
            fetch_pregame_details=self._fetch_pregame_details,
            fetch_game_lines=self._fetch_game_lines,
        )
        if self._football is not None:
            football = self._football.refresh([game for game in games if game.league is League.NFL], at=at)
            pipeline_result = _together(pipeline_result, football)
        if self._basketball is not None:
            basketball = self._basketball.refresh([game for game in games if game.league is League.NBA], at=at)
            pipeline_result = _together(pipeline_result, basketball)
        unseen = tuple(self._queue.prune(at))
        leagues = tuple(self._judge(league) for league in self._store.league_healths(at.monotonic))
        health, status = self._health(leagues, pipeline_result)
        view = pipeline_result.policy
        offers = tuple(offer for offer in view.offers if self._queue.card(offer.card.raw) is not None)
        policy = PolicyView(view.games, offers)  # an offer whose card the prune just took has nothing to promote
        self._board.publish(health, policy=policy, after=self._taken)
        return Refresh(
            at=now,
            provider_status=status,
            health=health,
            reconciliation=reconciliation,
            pipeline=pipeline_result,
            unseen=unseen,
            leagues=leagues,
            policy=policy,
        )

    def paint(self, at: ClockReading, *, clock: Clock | None = None) -> Painted:
        """Draw what the board says should be up at ``at``, and hand it to the display; then step the shadows beside
        it.

        The frame counts from when the display showed it. A display that confirms what it shows books each frame
        when its word arrives, at the instant it was heard. Otherwise the commit shows the frame: ``clock``, when
        given, is read again once the commit returns, and that reading starts a card's dwell, books it and starts
        its lines. Without one (a replay, a test), no time passes between the two.

        Given ``clock``, the shadows step on their workers from this paint on, each step timed on the clock it was
        handed over with, and the paint never waits on them; without one, before any paint was given one, each steps
        here after the frame, untimed.
        """
        self._observe(at)
        self._interrupt_board()  # a host's gap first: a frame sent before it books nothing after it
        self._credit(at)
        self._interrupt_board()  # then a loss the display just reported
        cue = self._board.cue(at)
        shown = self._show(cue, at, clock)
        self._step_shadows(cue, at, clock)  # only now: nothing a shadow does can hold up or stop the board's frame
        if isinstance(shown, Exception):
            return self._failed(at, cue, shown)
        return self._painted(shown, cue)

    def _show(self, cue: BoardCue, at: ClockReading, clock: Clock | None) -> ClockReading | Exception:
        """Draw ``cue`` and hand it to the display: the reading its frame counts from, or the failure that kept it off
        the panel."""
        payload = cue.payload
        lanes = _ShownLines(self._lanes, (Surface.BOARD, cue.occurrence), at.monotonic)
        context = RenderContext(
            profile=self._sink.profile,
            now=at.utc,
            monotonic=at.monotonic,
            logos=self._logos,
            timezone=self._display_timezone,
            marquee=Marquee(style=self._marquee, clock=lanes),
            period_style=self._period_style,
        )
        # Isolate render and display failures: never crash the loop. A card that can't be drawn is set aside
        # so the board moves on; a display that fails spends no airtime, and the cue is tried again.
        try:
            frame = self._sink.new_frame()
        except Exception as exc:
            return exc
        canvas = DimmedCanvas(frame) if cue.stale else frame
        try:
            if isinstance(payload, BoardFrame):
                self._frames.render(payload, context, canvas)
            else:
                self._registry.render(payload, context, canvas)
        except Exception as exc:
            self._board.failed(cue, at)
            return exc
        sink = self._sink
        if isinstance(sink, AcknowledgingSink):  # a display that confirms what it shows
            try:
                sent = sink.send(frame)
            except Exception as exc:
                return exc
            self._sent.append(_Sent(sent, cue, lanes, context, at))
            self._credit(at)  # a frame the display shows already is confirmed at once
            return at
        try:
            sink.commit(frame)  # it shows the frame as it commits it
        except Exception as exc:
            return exc
        shown = at
        if clock is None:
            lanes.commit()
        else:
            shown = clock.read()
            lanes.shown(shown.monotonic)
        self._commit(cue, context, shown, confirmed=True)
        return shown

    def _step_shadows(self, cue: BoardCue, at: ClockReading, clock: Clock | None) -> None:
        """Step each running shadow at ``at`` on the input ``cue`` was decided from, the interruptions the board took
        in since its last step first. From the first paint given ``clock``, each step is handed to the shadow's worker,
        and what the workers decided since comes back, neither waited on; before then, each shadow steps here. Each runs
        on its own: one that raises or overruns is stopped for the rest of the run, and the paint says so."""
        job = _ShadowJob(cue.input, at, tuple(self._shadow_gaps), clock)
        self._shadow_gaps = []
        if clock is not None and not self._workers:
            self._workers = {shadow: self._worker(shadow) for shadow in self._shadows}
        steps: list[ShadowStep] = []
        for shadow in tuple(self._shadows):
            worker = self._workers.get(shadow)
            if worker is None:  # no paint has been given a clock: it steps here
                outcomes = [_step(shadow, job, self._shadow_budget)]
            else:
                worker.submit(job)
                outcomes = worker.decided()
            for outcome in outcomes:
                if isinstance(outcome, ShadowStopped):  # from its instant, nothing it decides compares with the board
                    self._shadows.remove(shadow)
                    self._workers.pop(shadow, None)
                    self._stopped.append(outcome)
                else:
                    steps.append(outcome)
        self._shadowed = tuple(steps)

    def _worker(self, shadow: ShadowLane) -> _ShadowWorker:
        worker = _ShadowWorker(shadow, budget=self._shadow_budget, backlog=self._shadow_backlog)
        worker.start()
        return worker

    def _credit(self, at: ClockReading) -> None:
        """Book what the display confirmed since it was last asked, as of ``at``: each confirmed frame's cue, at the
        instant its word was heard. Frames sent before a confirmed one, and not confirmed themselves, were replaced:
        they're never credited. A lost panel clears every frame in flight."""
        display = self._sink
        if not isinstance(display, AcknowledgingSink):
            return
        for receipt in display.receipts():
            if isinstance(receipt, DisplayLost):
                self._raise(self._output_lost(receipt, at))
                self._sent.clear()  # what was in flight went to a panel that's gone
                continue
            sent = self._match(receipt.frame)
            if sent is None:
                continue  # not one in flight: replaced, given up on, or sent to a panel since lost
            heard = receipt.heard if receipt.heard is not None else at.monotonic
            shown = ClockReading(at.project(heard), heard)
            sent.lanes.shown(heard)
            self._confirmed.append(sent.frame)
            self._last_swap = shown
            self._commit(sent.cue, sent.context, shown, confirmed=receipt.confirmed)
        while self._sent and at.monotonic.since(self._sent[0].drawn.monotonic) >= UNSHOWN_AFTER:
            self._sent.popleft()

    def _match(self, frame: int) -> _Sent | None:
        """The frame in flight with id ``frame``, once confirmed; any sent before it are dropped as replaced."""
        if all(sent.frame != frame for sent in self._sent):
            return None
        while self._sent[0].frame != frame:
            self._sent.popleft()
        return self._sent.popleft()

    def _commit(self, cue: BoardCue, context: RenderContext, shown: ClockReading, *, confirmed: bool) -> None:
        """``cue``'s frame is on the panel as of ``shown``: tell the board, then the leagues' pipelines, and note a
        card's first frame. The pipelines hear only of a frame the display confirmed and the board let stand (it put
        its card up or continued it): a voided frame starts no caption and times no panel, nor does a frame credited
        on a display's say-so."""
        payload = cue.payload
        self._tell(lambda watcher: watcher.shown(payload, shown, stale=cue.stale))
        outcome = self._board.committed(cue, shown, confirmed=confirmed)
        if confirmed and outcome.stands and not isinstance(payload, BoardFrame):
            if self._football is not None:
                self._football.presented(payload, shown, occurrence=cue.occurrence)  # a caption or a panel went up
            if self._basketball is not None:  # its panel's halves, its captions
                self._basketball.presented(payload, shown, occurrence=cue.occurrence)
        if outcome is not CommitOutcome.UP:
            return
        if self._resuming is not None:
            self._resumed, self._resuming = self._resuming, None  # the first frame up since the interruption
        if cue.reason is not None and not isinstance(payload, BoardFrame):
            self._presented = Presentation(
                at=shown.utc,
                card=payload.id,
                reason=cue.reason,
                treatment=_treatment(payload, context),
                contrast=context.contrast,
            )

    def _tell(self, tell: Callable[[PanelWatcher], None]) -> None:
        """Tell each watcher still told, through ``tell``. One that raises, its own failure's handling included, is told
        nothing more for the rest of the run, and the paint says so by its class and the type of what it raised."""
        for watcher in tuple(self._watchers):
            try:
                tell(watcher)
            except Exception as exc:  # a record of the panel never takes the panel down
                self._watchers.remove(watcher)
                self._unwatched.append(WatcherStopped(watcher=type(watcher).__name__, error=type(exc).__name__))

    def _painted(self, at: ClockReading, cue: BoardCue) -> Painted:
        """What this paint did: the frame or card it drew and handed over, and what the board did meanwhile."""
        payload = cue.payload
        said = self._said(cue)
        if isinstance(payload, BoardFrame):
            return Painted(at=at.utc, shown=None, frame=payload.kind, **said)
        return Painted(at=at.utc, shown=payload.id, reason=cue.reason, stale=cue.stale, **said)

    def _said(self, cue: BoardCue) -> dict[str, Any]:
        """What the board did, noted and decided since the last paint, what the display confirmed and the
        interruptions taken in meanwhile, and what the shadows decided from ``cue``'s input: each is said once."""
        changes, notes, decisions = self._board_says()
        said: dict[str, Any] = {
            "changes": changes,
            "notes": notes,
            "decisions": decisions,
            "presented": self._presented,
            "confirmed": tuple(self._confirmed),
            "interrupted": tuple(self._interrupted),
            "resumed": self._resumed,
            "unknown_display": self._board.unknown_display,
            "shadows": self._shadowed,
            "generation": cue.input.generation,
            "stopped": tuple(self._stopped),
            "watchers_stopped": tuple(self._unwatched),
        }
        self._presented, self._confirmed, self._interrupted, self._resumed = None, [], [], None
        self._shadowed, self._stopped, self._unwatched = (), [], []
        return said

    def _failed(self, at: ClockReading, cue: BoardCue, exc: Exception) -> Painted:
        return Painted(at=at.utc, shown=None, render_error=f"{type(exc).__name__}: {exc}", **self._said(cue))

    # --- interruptions -------------------------------------------------------------------------------------------

    def _observe(self, at: ClockReading) -> None:
        """A pass begins at ``at``: whether the gap since the last shows a host's interruption."""
        if not self._watching:
            return
        interruption = self._watch.observe(at)
        if interruption is not None:
            self._raise(interruption)

    def _raise(self, interruption: Interruption) -> None:
        """An interruption, for the passes to take in: a host's gap for both, an output loss for the paint's."""
        with self._lock:
            if interruption.host:
                self._for_refresh.append(interruption)
            self._for_paint.append(interruption)

    def _take(self, pending: list[Interruption]) -> list[Interruption]:
        with self._lock:
            taken = list(pending)
            pending.clear()
            return taken

    def _interrupt_board(self) -> None:
        """The interruptions raised for the paint, taken in before it cues: what was in flight is void, and the
        board's presentation with it."""
        for interruption in self._take(self._for_paint):
            self._sent.clear()  # sent before the interruption: its word renews nothing
            self._board.interrupted(interruption)
            self._tell(lambda watcher: watcher.interrupted(interruption))
            self._shadow_gaps.append(interruption)  # the shadows take it in before their next step, after the frame
            self._resuming = interruption
            self._interrupted.append(interruption)

    def _data_interrupted(self, interruption: Interruption) -> None:
        """A host's gap, before this refresh takes in any answer: the sources that hold answers drop what they
        held from before it, and the pipelines what they held in the delay."""
        held = self._store.scopes
        contests = [contest.id for contest in self._store.contests]
        for schedule in self._schedules:
            if isinstance(schedule, InterruptibleSource):
                schedule.interrupted(interruption, held=held, contests=contests)
        self._pipeline.interrupted(interruption)
        if self._football is not None:
            self._football.interrupted(interruption)
        if self._basketball is not None:
            self._basketball.interrupted(interruption)
        self._taken = interruption.serial

    def _output_lost(self, lost: DisplayLost, at: ClockReading) -> Interruption:
        """The display lost its panel: an output loss, from its last word (or the last frame it confirmed)."""
        since = lost.since
        before = ClockReading(at.project(since), since) if since is not None else self._last_swap or at
        return self._watch.output_lost(
            before=before,
            after=at,
            old_session=lost.session,
            new_session=lost.session + 1,
            last_swap=self._last_swap,
            outstanding=tuple(sent.frame for sent in self._sent),
        )

    def _board_says(
        self,
    ) -> tuple[tuple[LaneChange[BoardPayload], ...], tuple[BoardNote, ...], tuple[PolicyDecision, ...]]:
        """What the board did, noted and decided since it was last asked."""
        return tuple(self._board.changes()), tuple(self._board.notes()), tuple(self._board.decisions())

    def run_once(self, at: ClockReading) -> TickResult:
        """One refresh, then one paint, at ``at``."""
        refresh = self.refresh(at)
        painted = self.paint(at)
        return TickResult(
            provider_status=refresh.provider_status,
            reconciliation=refresh.reconciliation,
            pipeline=refresh.pipeline,
            shown=painted.shown,
            frame=painted.frame,
            render_error=painted.render_error,
        )

    def refresh_deadline(self, at: ClockReading) -> MonotonicTime | None:
        """When a refresh would next find something changed by itself, as of ``at``, in either league: a state,
        play or result clearing the delay, a caption's time running out, a live card going stale or a stale game's
        cards coming down, the source going stale or offline, or a card that hasn't aired running out of time to
        (it's dropped then, and traced as missed)."""
        missed = self._queue.next_miss(at)
        football = self._football.next_deadline(at) if self._football is not None else None
        basketball = self._basketball.next_deadline(at) if self._basketball is not None else None
        return earliest((self._pipeline.next_deadline(at), football, basketball, self._health_changes_at, missed))

    def next_deadline(self, at: ClockReading) -> MonotonicTime | None:
        """When either pass next has something to do by itself, as of ``at``; watching for interruptions, at the
        next health tick at the latest, whatever the polls are doing."""
        tick = self._watch.next_tick() if self._watching else None
        return earliest((self.refresh_deadline(at), self._board.next_deadline(at), tick))

    def _health(self, leagues: Sequence[LeagueHealth], result: PipelineResult) -> tuple[BoardHealth, ProviderStatus]:
        """The board's view of its source (its healthiest league's schedule) and that league's status, with how
        many games have nothing on the board because their card is still inside the TV delay or their feed has
        stopped answering. Notes when any league's health next changes by itself."""
        carded = self._queue.contests()
        held = sum(1 for game_id in result.held if game_id not in carded)
        held_until = min((at for game_id, at in result.releases if game_id not in carded), default=None)
        unfed = sum(1 for game_id in result.stale if game_id not in carded)
        self._health_changes_at = earliest(league.changes_at for league in leagues)
        healthiest = min(leagues, key=lambda league: _HEALTHIEST_FIRST[league.source])
        health = BoardHealth(
            source=healthiest.source, reason=healthiest.reason, held=held, held_until=held_until, unfed=unfed
        )
        return health, healthiest.scope.status

    def _judge(self, scope: ScopeHealth) -> LeagueHealth:
        """How far the board can trust a league's schedule, from its current scope's health. A quota holding
        the scope back is the reason, fresh or not: it's why no newer answer came. It's offline `offline_after`
        past when a read of the scope was due."""
        league = scope.scope.league
        held = self._quota(scope.scope) if self._quota is not None else None
        error = held or scope.error or "no answer"
        if scope.fresh_from is None or scope.age is None:
            reason = f"no schedule yet: {error}"
            return LeagueHealth(league=league, source=SourceHealth.OFFLINE, scope=scope, reason=reason, quota=held)
        # Ages are whole seconds, and a limit is passed only once a full second over it.
        second = timedelta(seconds=1)
        since = scope.fresh_from.monotonic
        offline = max(scope.max_age - self._fresh_past_due, timedelta(0)) + self._offline_after
        if scope.age > offline:
            reason = f"no schedule for over {_span(self._offline_after)}: {error}"
            return LeagueHealth(league=league, source=SourceHealth.OFFLINE, scope=scope, reason=reason, quota=held)
        if scope.status is ProviderStatus.STALE:
            reason = f"no schedule for over {_span(scope.max_age)}: {error}"
            changes_at = since + offline + second
            return LeagueHealth(
                league=league, source=SourceHealth.STALE, scope=scope, reason=reason, changes_at=changes_at, quota=held
            )
        return LeagueHealth(
            league=league,
            source=SourceHealth.FRESH,
            scope=scope,
            reason=held or "",
            changes_at=since + scope.max_age + second,
            quota=held,
        )


class _ShownLines(LaneFrame):
    """A frame's view of the board's lane clock that remembers the lines and parts drawn through it, so one new in
    the frame starts when the display took the frame rather than when it was drawn.

    It draws through an ordinary view as of the frame's moment. Once the frame is shown, the same lines and parts
    are asked again through a view as of that moment, and that view's starts are the ones kept.
    """

    def __init__(self, lanes: LaneClock, presentation: Hashable, at: MonotonicTime) -> None:
        super().__init__(lanes, presentation, at, {}, {})
        self._lanes = lanes
        self._of = presentation
        self._drawn = lanes.frame(presentation, at)
        self._asked: list[tuple[TextLane, str, bool]] = []
        self._parts_asked: list[Hashable] = []

    def elapsed(self, lane: TextLane, text: str, *, overflows: bool) -> float | None:
        self._asked.append((lane, text, overflows))
        return self._drawn.elapsed(lane, text, overflows=overflows)

    def went_up(self, part: Hashable) -> float:
        self._parts_asked.append(part)
        return self._drawn.went_up(part)

    def commit(self) -> None:
        """The display took this frame the moment it was drawn: its lines' starts stand as drawn."""
        self._drawn.commit()

    def shown(self, at: MonotonicTime) -> None:
        """The display took this frame at ``at``: its lines' starts stand, a new one's counted from then."""
        view = self._lanes.frame(self._of, at)
        for lane, text, overflows in self._asked:
            view.elapsed(lane, text, overflows=overflows)
        for part in self._parts_asked:
            view.went_up(part)
        view.commit()


def _together(first: PipelineResult, second: PipelineResult) -> PipelineResult:
    """Two pipelines' passes as one: each kind of card, hold and final from both, ids sorted where a pass sorts
    them."""
    return PipelineResult(
        pregames=first.pregames + second.pregames,
        statuses=first.statuses + second.statuses,
        ingested=first.ingested + second.ingested,
        big_plays=first.big_plays + second.big_plays,
        no_hitters=first.no_hitters + second.no_hitters,
        finals=first.finals + second.finals,
        held=tuple(sorted(first.held + second.held, key=str)),
        removed=tuple(sorted(first.removed + second.removed, key=str)),
        skipped=first.skipped + second.skipped,
        warnings=first.warnings + second.warnings,
        stale=tuple(sorted(first.stale + second.stale, key=str)),
        releases=tuple(sorted(first.releases + second.releases, key=lambda release: str(release[0]))),
        ends=first.ends + second.ends,
        unconfirmed=tuple(sorted(first.unconfirmed + second.unconfirmed, key=str)),
        corrections=first.corrections + second.corrections,
        fields=first.fields + second.fields,
        tries=first.tries + second.tries,
        policy=PolicyView(
            MappingProxyType({**first.policy.games, **second.policy.games}), first.policy.offers + second.policy.offers
        ),
    )


def _span(span: timedelta) -> str:
    """A limit as a log reads it: ``2m``, or ``90s`` when it isn't whole minutes."""
    seconds = int(span.total_seconds())
    return f"{seconds // 60}m" if seconds % 60 == 0 else f"{seconds}s"


def _treatment(card: ScoreboardCard[Any], context: RenderContext) -> MatchupVisualTreatment | None:
    """How a card's two team rows were drawn: logo variants, tile or bar, meter colors.

    The variants and colors don't depend on where a renderer puts its rows, so the rows' tops here
    are nominal; the trace reads only what's independent of them.
    """
    if not isinstance(card.contest, TeamGame):
        return None
    return resolve_matchup_treatment(
        card.contest.away,
        card.contest.home,
        profile=context.profile,
        logos=context.logos,
        policy=context.contrast,
        away_top=0,
        home_top=0,
    )
