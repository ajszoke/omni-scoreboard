"""LiveBasketballPipeline: NBA's reads into TV-safe cards on the shared board.

The NBA counterpart of `omni.app.nfl_pipeline.LiveFootballPipeline`, under the same rules wherever they apply. Each pass
the loop hands it the board's NBA games and a reading of the clock. It takes each game's new reads from its `NbaFeeds`,
each once and in arrival order, through the game's own `BasketballFeedDeriver`, and cards the game for where it stands:

- **upcoming** (the slate's row has it scheduled or postponed): a `PREGAME` card, the tip (or ``PPD``), each club's
  record and standing ranks once the season's finals are read, the favorite's line when the sportsbook has one, and no
  score to spoil, so no delay.
- **live** (the slate has it under way): a `LIVE_GAME` card from the newest slate state to have cleared the TV delay,
  the side whose timeout is on while one is (released through the delay, until the clock runs again: the single
  board shows ``TO`` for it), each club's record (as of the tip: the night's own final isn't counted until it's
  revealed), the win meter when the board reads one (the newest reading that arrived no later than the state beside
  it, aged from its own arrival and dropped `NbaCardPolicy.meter_expiry` past the delay, so it never knows more than
  the score), a halftime counting down to 15 minutes after the first halftime read (on the viewer's clock), and the
  bottom panel (`omni.app.nba_panel`):
  the play queue and the stat rotation, its stat panels from the newest players' lines to have cleared the delay (the
  duel without a player whose line shows six fouls, once their foul-out has had its turn, until the final); and
  each team's fouls in the period on the card (`omni.app.nba_fouls`), counted from the deriver's personal fouls as each
  lines read is taken in, and released with that read. Each game's count is kept while it's live
  (`omni.app.nba_fouls_store`), so a restart takes it up again from its first lines read, when that read agrees with
  it, as a host's gap does.
  - **The captions** come from the deriver, each held through the delay from the arrival of the read that told it, then
    staged on the panel with its bounds and its players' lines as that read had them. They start only when a frame
    carrying them is confirmed shown (`presented`), and are dropped, never shown late, past their latest start; the
    pass says so, as it does for a turnover the panel sets aside for a play behind it. What the deriver holds back (a
    basket waiting for its assist, a trip waiting to end) isn't staged until it tells it.
  - **Without the players' lines** (Free, or a key whose tier refuses them) the card runs on the slate alone: no
    captions, no foul counts, and the line score in the bottom panel.
  - A game's first lines read is the deriver's baseline; the reads taken while its card is stale (an outage) are a
    catch-up, and none of their captions or timeouts is staged.
  - **The observed run** (`omni.events.basketball_run`): every slate state of the game, fed to its run tracker in
    order as it clears the delay. The card carries the run on as of the pass, read against the score it shows, so a
    run never leads the score beside it: on with 6 points from two observed deltas while the other side's score
    stands, recomputed from every sample, off 24 released seconds after its newest delta, and while the game is late
    and close (the close-game alert has more use there). An answer keeps it on one 12 s turn as the interval it is
    (``MIN 7-2``); three scoring changes since it went on decide it afresh; any other end takes it off at once. A
    host's gap ends it.
- **final**: a result comes only from a slate read that itself says the game is over. The first is held for the TV delay
  from its receipt; then a `FINAL` card, the same frame in its final state, with its own bottom panel rotating as at any
  break from the line score (`omni.app.nba_panel`), each club's best player from the newest released lines, and records
  that include the night's game (its result, as that read says it, is counted in the standings as it's revealed), lives
  out the post-game window (30 minutes). It names the live card as the one it replaces, and the finals air in the order
  their games ended (by when the slate first said so). Until it reveals, the live card carries on. Later reads drain
  into it: a different final result corrects it, newer lines its best players, while its window lasts. A winner a later
  final read corrects moves the records once that read clears the delay, after the window too. A host's gap drops a
  final not yet shown, which then reveals only from a read after it (`interrupted`).

**Release.** Every hold (a state, a lines read, a caption, a timeout's onset or end, a result) is pinned when it's
admitted, on the monotonic clock, by the board's `ReleaseGuard` for NBA's own delay, at receipt + the delay:
BALLDONTLIE dates nothing it sends.

**Staleness**, as NFL's: a live card is current while its game's newest read is (two of its read's cadence); once not,
it's drawn stale, and `NbaCardPolicy.stale_for` later it comes down, until a state read after it went stale clears the
delay.

**Records and ranks** come from `NbaStandings`, replaced by each complete season read the feeds hand over, and with
each revealed final's result counted in, as the newest of its reads to clear the delay says it. A game the pipeline
holds (carded live, or over) counts only that way: never as a season read has it, so a final still in the delay is in
no record, even on a board started after it was read. Every card a pass surfaces, and the policy's view, reads the
records as of the results released by then. Until a season read is in, a card shows none.

**The policy's view** (`omni.policy.view.PolicyView`): each game carded live, from released state only: its leverage
(the labeled proxy, `basketball_proxy`), whether its card is current, both clubs' records as they stood (unknown until
the season is read), whether it's an NBA Cup knockout game, and the break evidence the detector
(`omni.events.nba_breaks`) found in each read, held through the delay with that read: its timeouts, begun and ended,
and the breaks between periods. A catch-up's timeouts lend nothing. NBA offers nothing for promotion.

**Priority** is the scheduler's bands: a game with one of NBA's favorites is in the favorite band; the others normal.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Any, Generic, TypeVar

from omni.app.nba_feeds import NbaFeeds, NbaReading
from omni.app.nba_fouls import FoulTally, TallyState, TeamFouls
from omni.app.nba_fouls_store import FoulKeeper
from omni.app.nba_panel import BottomPanelQueue, PanelPolicy, PanelView, QueuedCaption
from omni.app.nba_score_hold import ScoreHold, ScoreHoldPolicy
from omni.app.pipeline import STALE_FOR, GameMeter, PipelineResult
from omni.app.policy_facts import ReleasedBreaks
from omni.cards.base import CardId, CardKind, CardPriority, DedupeKey, DisplayTiming, EndBasis, GameEnd, ScoreboardCard
from omni.cards.basketball import (
    FINAL_LAYOUT,
    GAME_LAYOUT,
    PREGAME_LAYOUT,
    BasketballGameCardPayload,
    BasketballPregameCardPayload,
    BestPlayers,
    BottomPanel,
)
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import DisplayPriority, HomeAway
from omni.core.ids import LeagueScopedId
from omni.core.time import DurationSeconds
from omni.domain.baseball import WinLossRecord
from omni.domain.basketball import (
    BasketballGameState,
    BasketballPhase,
    BasketballSide,
    BySide,
    PlayerLine,
    ScoringRun,
    StandingRanks,
)
from omni.domain.basketball_reads import LinesRead, SlateRead
from omni.domain.contest import TeamGame
from omni.events.basketball import FoulOut
from omni.events.basketball_feed import BasketballFeedDeriver, FeedCaption, TimeoutEnd, TimeoutOnset
from omni.events.basketball_run import RunPolicy, RunSample, ScoringRunTracker
from omni.events.nba_breaks import NbaBreaks
from omni.policy.leverage import Leverage, basketball_proxy
from omni.policy.pool import MatchupRecords, TeamRecord
from omni.policy.view import GameFacts, PolicyView
from omni.preferences.favorites import Favorites
from omni.providers.balldontlie import CupStage, Pregame, SlateGame
from omni.providers.nba_standings import GameResult, NbaStandings
from omni.providers.nba_teams import NbaTeamRegistry
from omni.queue.delay_policy import Arrival, DelayPolicy, Held, ReleaseGuard
from omni.queue.delayed_feed import DelayedFeed
from omni.queue.scheduler import InterleavedCardQueue
from omni.tower.interruption import Interruption

__all__ = ["LiveBasketballPipeline", "NbaCardPolicy"]

T = TypeVar("T")

_FAVORITE_SCORE = 30.0  # the scheduler's favorite weight, as baseball's scorer gives it
_NORMAL = CardPriority(band=DisplayPriority.NORMAL, score=0.0)
_KNOCKOUT = frozenset({CupStage.QUARTERFINAL, CupStage.SEMIFINAL, CupStage.CHAMPIONSHIP})
_PANELED = frozenset({CardKind.LIVE_GAME, CardKind.FINAL})  # the cards whose bottom panel the pipeline times
_NO_FOULS: BySide[int | None] = BySide(None, None)
_LINES_KEPT = 40  # the players' lines reads kept once released, for a score held back to an earlier caption: 200 s
# of reads every 5 s, past the longest a caption may wait


@dataclass(frozen=True, slots=True, kw_only=True)
class NbaCardPolicy:
    """How NBA's cards are timed: their turns, the post-game window, halftime's length for its countdown, when a quiet
    feed's card goes, the bottom panel's timing, and what an observed run takes."""

    live_min_display: DurationSeconds = DurationSeconds(8)
    live_max_display: DurationSeconds = DurationSeconds(30)
    final_min_display: DurationSeconds = DurationSeconds(8)
    final_max_display: DurationSeconds = DurationSeconds(20)
    pregame_min_display: DurationSeconds = DurationSeconds(8)
    pregame_max_display: DurationSeconds = DurationSeconds(20)
    postgame_window: timedelta = timedelta(minutes=30)
    halftime: timedelta = timedelta(minutes=15)  # the rule's halftime, which its countdown runs down
    meter_expiry: timedelta = timedelta(minutes=3)  # a meter reading stands this long past the delay since it arrived
    stale_for: timedelta = STALE_FOR
    panel: PanelPolicy = PanelPolicy()
    run: RunPolicy = RunPolicy()
    score: ScoreHoldPolicy = ScoreHoldPolicy()


class _Holding(Generic[T]):
    """Items held through the delay, each released once, in the order admitted."""

    def __init__(self, guard: ReleaseGuard) -> None:
        self._guard = guard
        self._held: list[Held[T]] = []

    def push(self, value: T, arrival: Arrival, at: ClockReading) -> None:
        self._held.append(Held(value, arrival, self._guard.pin(arrival, at)))

    def release(self, at: ClockReading) -> list[Held[T]]:
        ready = [held for held in self._held if held.release <= at.monotonic]
        self._held = [held for held in self._held if held.release > at.monotonic]
        return ready

    def next_release(self) -> MonotonicTime | None:
        return min((held.release for held in self._held), default=None)

    def waiting(self) -> tuple[T, ...]:
        """The items still inside the delay, in the order admitted."""
        return tuple(held.value for held in self._held)


def _sides(read: LinesRead) -> BySide[tuple[PlayerLine, ...]]:
    """Each team's players' lines in a read."""
    return BySide(
        tuple(roster.line for roster in read.side(HomeAway.AWAY)),
        tuple(roster.line for roster in read.side(HomeAway.HOME)),
    )


@dataclass(frozen=True, slots=True)
class _Told:
    """A caption the deriver told, and the arrival of the players' lines that told it (None for a slate read's)."""

    told: FeedCaption
    lines: MonotonicTime | None


@dataclass(frozen=True, slots=True)
class _Sampled:
    """A slate read's state for the run tracker, and how long the read counts as current."""

    state: BasketballGameState
    fresh_for: timedelta


@dataclass(slots=True)
class _Live:
    """What the pipeline keeps of one game while it cards it live and through its final's drain."""

    game: TeamGame
    states: DelayedFeed[BasketballGameState]
    lines: DelayedFeed[LinesRead]
    fouls: DelayedFeed[TeamFouls]  # the foul count after each lines read, held with it
    captions: _Holding[_Told]
    timeouts: _Holding[TimeoutOnset | TimeoutEnd]
    breaks: ReleasedBreaks  # its break evidence, held with the reads that showed it
    detector: NbaBreaks
    meter: GameMeter
    samples: _Holding[_Sampled]  # each slate state, held for the run tracker
    run: ScoringRunTracker
    deriver: BasketballFeedDeriver = field(default_factory=BasketballFeedDeriver)
    tally: FoulTally = field(default_factory=FoulTally)  # the deriver's fouls, counted as they're told
    panel: BottomPanelQueue = field(default_factory=BottomPanelQueue)
    hold: ScoreHold = field(default_factory=ScoreHold)  # each side's risen score, held green
    told: int = 0  # captions staged so far: each one's place
    shown: Held[BasketballGameState] | None = None  # the newest state to have cleared the delay
    shown_lines: Held[LinesRead] | None = None  # the newest players' lines to have cleared it
    recent_lines: list[Held[LinesRead]] = field(default_factory=list)  # those released lately, oldest first
    shown_fouls: TeamFouls | None = None  # the foul count released with them
    open: set[tuple[HomeAway, MonotonicTime]] = field(default_factory=set)  # released timeouts not over
    halftime: datetime | None = None  # when the halftime on the card was first read
    view: PanelView | None = None  # what the card showed beside its panel at the last pass
    card: str | None = None  # its live card's dedupe key, while that card is staged
    ended: datetime | None = None  # when its final was first read, for one a host's gap left unshown


@dataclass(slots=True)
class _Final:
    """A game the slate has said is over: its final reads through the delay, and its card once revealed."""

    answers: DelayedFeed[BasketballGameState]
    seen: datetime  # when the first read that said so arrived: the end, as far as the board can tell
    reveal: MonotonicTime  # when that read clears the delay
    key: str | None = None  # its card's dedupe key, once revealed
    live: _Live | None = None  # the game's reads, kept for the drain once revealed
    shown: BasketballGameState | None = None  # the newest final read to have cleared the delay
    credited: GameResult | None = None  # the result the standings count for it: the one ``shown`` says


@dataclass(slots=True)
class _Pass:
    """What one pass did, gathered as it goes."""

    pregames: list[CardId] = field(default_factory=list)
    ingested: list[CardId] = field(default_factory=list)
    finals: list[CardId] = field(default_factory=list)
    ends: list[tuple[CardId, GameEnd]] = field(default_factory=list)
    corrections: list[CardId] = field(default_factory=list)
    held: set[LeagueScopedId] = field(default_factory=set)
    releases: list[tuple[LeagueScopedId, MonotonicTime]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    upcoming: set[LeagueScopedId] = field(default_factory=set)  # games whose pregame card is kept up this pass
    carding: set[LeagueScopedId] = field(default_factory=set)  # games whose live card is kept up this pass
    over: set[LeagueScopedId] = field(default_factory=set)  # games over by their slate


@dataclass(frozen=True, slots=True)
class _Shown:
    """A frame the display confirmed: the game whose live or final card it was (None for any other card), whether it
    was the final's, the card's turn on the board, when it was shown, and its bottom panel."""

    game: LeagueScopedId | None
    final: bool
    occurrence: int
    at: MonotonicTime
    bottom: BottomPanel | None


class LiveBasketballPipeline:
    """Composes NBA reads → deriver → delay → cards → queue for the board's NBA games."""

    def __init__(
        self,
        *,
        feeds: NbaFeeds,
        delay_policy: DelayPolicy,
        queue: InterleavedCardQueue,
        favorites: Favorites = Favorites(),
        policy: NbaCardPolicy = NbaCardPolicy(),
        registry: NbaTeamRegistry | None = None,
        fouls: FoulKeeper | None = None,
    ) -> None:
        self._feeds = feeds
        self._kept_fouls = fouls  # each live game's foul count, kept across a restart
        self._guard = ReleaseGuard(delay_policy)
        self._queue = queue
        self._favorites = favorites
        self._policy = policy
        self._standings = NbaStandings(registry if registry is not None else NbaTeamRegistry.default())
        self._season: ClockReading | None = None  # the arrival of the season read the standings stand on
        self._live: dict[LeagueScopedId, _Live] = {}
        self._finals: dict[LeagueScopedId, _Final] = {}
        self._pregames: dict[LeagueScopedId, str] = {}  # each upcoming game's pregame card key
        self._stale: dict[LeagueScopedId, MonotonicTime] = {}  # when a game's live card stopped being current
        self._answering: set[LeagueScopedId] = set()  # stale games whose feed is current again
        self._current_until: dict[LeagueScopedId, MonotonicTime] = {}
        self._woke: MonotonicTime = MonotonicTime(0.0)  # the last host interruption's end
        self._woken: dict[LeagueScopedId, Held[BasketballGameState] | None] = {}  # each game's state shown before it
        self._lock = threading.Lock()  # `presented` comes from the frame thread
        self._presented: list[_Shown] = []

    def refresh(self, games: Iterable[TeamGame], *, at: ClockReading) -> PipelineResult:
        """Take each game's new reads as of ``at``, card it for where it stands, and drop what's done."""
        self._guard.observe(at)
        rows = [(game, self._feeds.slate_game(game)) for game in games]
        self._count_results(rows, at)
        self._take_presented()
        out = _Pass()
        for game, row in rows:
            if row is None:
                continue  # not read yet
            if row.pregame is not None and game.id not in self._live and game.id not in self._finals:
                self._surface_pregame(game, row.pregame, at, out)
            elif row.read is not None or game.id in self._live or game.id in self._finals:
                self._card(game, row, self._feeds.take(game), at, out)
        removed = self._drop(out)
        self._keep_fouls(at)
        return PipelineResult(
            pregames=tuple(out.pregames),
            statuses=(),
            ingested=tuple(out.ingested),
            big_plays=(),
            no_hitters=(),
            finals=tuple(out.finals),
            held=tuple(sorted(out.held, key=str)),
            removed=removed,
            skipped=tuple(out.skipped),
            warnings=tuple(out.warnings),
            stale=tuple(sorted(self._stale, key=str)),
            releases=tuple(sorted(out.releases, key=lambda release: str(release[0]))),
            ends=tuple(out.ends),
            unconfirmed=(),
            corrections=tuple(out.corrections),
            policy=self._policy_view(at),
        )

    def presented(self, card: ScoreboardCard[Any], at: ClockReading, *, occurrence: int) -> None:
        """The display confirmed a frame of ``card`` shown at ``at``, in that card's turn ``occurrence``: a live or
        final NBA card's panel times its halves and starts what it carried; any other card ends the NBA cards' turns.
        Safe from the frame thread; the next refresh takes it in."""
        payload = card.payload
        ours = card.kind in _PANELED and isinstance(payload, BasketballGameCardPayload)
        shown = _Shown(
            game=card.contest.id if ours else None,
            final=card.kind is CardKind.FINAL,
            occurrence=occurrence,
            at=at.monotonic,
            bottom=payload.bottom if ours else None,
        )
        with self._lock:
            self._presented.append(shown)

    def next_deadline(self, at: ClockReading) -> MonotonicTime | None:
        """When the pipeline would next change something by itself, as of ``at``: a state, lines, a caption, a timeout
        or a result clearing the delay, the bottom panel's next change, a run going off, a live card going stale, or a
        stale card coming down."""
        instants: list[MonotonicTime | None] = []
        for live in self._live.values():
            instants += [
                live.states.next_eligible(at),
                live.lines.next_eligible(at),
                live.captions.next_release(),
                live.timeouts.next_release(),
                live.run.next_change(at.monotonic),
            ]
            if live.view is not None:
                instants.append(live.panel.next_change(at.monotonic, live.view))
                instants.append(live.hold.next_change(live.view))
        for final in self._finals.values():
            instants += [final.answers.next_eligible(at)]
            if final.live is not None:  # revealed: its panel is the final card's
                view = final.live.view
                assert view is not None  # its card's payload, drawn at the reveal, set it
                instants += [final.live.lines.next_eligible(at), final.live.panel.next_change(at.monotonic, view)]
        instants += [since + self._policy.stale_for for since in self._stale.values()]
        instants += [until for game_id, until in self._current_until.items() if game_id not in self._stale]
        return min((instant for instant in instants if instant is not None and instant > at.monotonic), default=None)

    def interrupted(self, interruption: Interruption) -> None:
        """The host slept or stalled: what the pipeline held from before the gap is history (`BOARD_POLICY.md` §6,
        "Wake or output loss": a complete fresh reading is required). Each live game's reads still in the delay go,
        with its deriver's memory (its next lines read is a fresh baseline) and the foul counts held with them (none
        shows until the new baseline's count clears, which takes up the count from before the gap when that read
        agrees with it, as after a restart, and starts afresh when not), its panel's waiting captions, its open
        timeouts and its run; the state its card shows, released before the gap, is drawn stale from the gap's end
        until a state read after it clears the delay.

        A final not yet shown goes too: its game is live again, and its final reveals only from a final read after the
        gap, the full delay later (still ordered by when its game was first read final). A final already shown stands,
        with its result in the records; a later final read or newer lines still in the delay go. The feeds are asked to
        read each game whose final read went (`NbaFeeds.read_again`)."""
        self._guard.distrust(interruption.after)
        self._woke = interruption.after.monotonic
        again: list[LeagueScopedId] = []
        for game_id, final in list(self._finals.items()):
            if final.key is None:
                del self._finals[game_id]
                self._live[game_id].ended = final.seen  # its game is still carded live, until its final shows
                again.append(game_id)
                continue
            if final.answers.pending():
                again.append(game_id)
            final.answers = DelayedFeed(self._guard)
            live = final.live
            assert live is not None  # a revealed final keeps its game's reads
            live.lines = DelayedFeed(self._guard)
            live.panel.reset()
        for game_id, live in self._live.items():
            live.states, live.lines = DelayedFeed(self._guard), DelayedFeed(self._guard)
            live.fouls = DelayedFeed(self._guard)
            live.captions, live.timeouts = _Holding(self._guard), _Holding(self._guard)
            live.breaks, live.detector = ReleasedBreaks(self._guard), NbaBreaks(game_id)
            live.samples = _Holding(self._guard)
            live.run.outage()
            live.deriver, live.tally, live.shown_fouls = BasketballFeedDeriver(), FoulTally(live.tally.state()), None
            live.panel.reset()
            live.hold.reset()
            live.open.clear()
            self._woken[game_id] = live.shown
        with self._lock:
            self._presented.clear()
        self._feeds.read_again(again)

    # --- what the display showed ------------------------------------------------------------------------------

    def _take_presented(self) -> None:
        """Hand each confirmed frame to the panels: the card's own to its panel (a live card's, or a revealed final's),
        any other ending the others' turns."""
        with self._lock:
            presented, self._presented = self._presented, []
        panels = [(game_id, False, live.panel) for game_id, live in self._live.items()]
        panels += [
            (game_id, True, final.live.panel)
            for game_id, final in self._finals.items()
            if final.key is not None and final.live is not None
        ]
        for shown in presented:
            for game_id, final, panel in panels:
                if game_id == shown.game and final is shown.final and shown.bottom is not None:
                    panel.shown(shown.occurrence, shown.at, shown.bottom)
                else:
                    panel.off_air()

    def _count_results(self, rows: list[tuple[TeamGame, SlateGame | None]], at: ClockReading) -> None:
        """The records, before any card this pass reads them. A game the pipeline holds (carded live, or over) or is
        about to (its row has it under way or over) counts only by its own final, once that clears the delay; every
        other final as the newest complete season read has it."""
        held = self._live.keys() | self._finals.keys()
        held |= {game.id for game, row in rows if row is not None and row.read is not None}
        self._take_season(held)
        credited = {game_id for game_id, final in self._finals.items() if final.credited is not None}
        for game_id in held - credited:
            self._standings.withdraw(game_id)  # what a season read had of it, before the pipeline held it
        for game, row in rows:
            final = self._finals.get(game.id)
            if final is not None and row is not None:
                self._settle(row, final, at)

    def _take_season(self, held: set[LeagueScopedId]) -> None:
        """Count the records from a newer complete read of the season's finals, if one came in, but for the games
        ``held``: each of those counts only as the board has shown it."""
        season = self._feeds.season()
        if season is None or (self._season is not None and season.arrived.monotonic <= self._season.monotonic):
            return
        self._standings.replace(result for result in season.results if result.game not in held)
        self._season = season.arrived

    # --- one game -----------------------------------------------------------------------------------------------

    def _surface_pregame(self, game: TeamGame, pregame: Pregame, at: ClockReading, out: _Pass) -> None:
        """A game not yet under way: its pregame card, with the records and ranks once the season is read."""
        ranks: BySide[StandingRanks | None] = BySide(None, None)
        if self._season is not None:
            ranks = BySide(self._standings.ranks(game.away), self._standings.ranks(game.home))
        payload = BasketballPregameCardPayload(
            phase=pregame.phase, tip=pregame.tip, records=self._records(game), ranks=ranks, line=self._feeds.line(game)
        )
        key = f"{game.id}:pregame"
        card = ScoreboardCard(
            id=CardId(key),
            kind=CardKind.PREGAME,
            contest=game,
            timing=DisplayTiming(
                available_at=at.utc,
                min_display=self._policy.pregame_min_display,
                max_display=self._policy.pregame_max_display,
            ),
            priority=self._priority(game),
            layout_support=PREGAME_LAYOUT,
            dedupe_key=DedupeKey(key),
            payload=payload,
        )
        current = self._queue.card(key)
        if current is None or current.payload != payload or current.priority != card.priority:
            self._queue.ingest(card, at)
            out.pregames.append(card.id)
        self._pregames[game.id] = key
        out.upcoming.add(game.id)

    def _card(self, game: TeamGame, row: SlateGame, readings: list[NbaReading], at: ClockReading, out: _Pass) -> None:
        """A game under way or over: take its reads in, then card it for where it stands."""
        final = self._finals.get(game.id)
        if final is not None and final.key is not None:
            out.over.add(game.id)
            self._drain(game, row, final, readings, at, out)
            return
        live = self._live.get(game.id)
        if live is None:
            live = self._live[game.id] = _Live(
                game,
                DelayedFeed(self._guard),
                DelayedFeed(self._guard),
                DelayedFeed(self._guard),
                _Holding(self._guard),
                _Holding(self._guard),
                ReleasedBreaks(self._guard),
                NbaBreaks(game.id),
                GameMeter(self._guard.policy.broadcast_lag.as_timedelta() + self._policy.meter_expiry),
                _Holding(self._guard),
                ScoringRunTracker(self._policy.run),
                tally=FoulTally(self._kept_fouls.take(game.id) if self._kept_fouls is not None else None),
                panel=BottomPanelQueue(self._policy.panel),
                hold=ScoreHold(self._policy.score),
            )
        live.game = game
        catching_up = game.id in self._stale and game.id not in self._answering
        for reading in readings:
            self._admit(game, live, reading, at, out, catching_up=catching_up)
        final = self._finals.get(game.id)
        if final is None:
            self._note_staleness(game, at, out)
        else:
            out.over.add(game.id)
        self._release(game, live, at, out)
        self._surface_live(game, live, at, out)
        for missed in live.panel.missed():
            kind = type(missed.caption).__name__
            out.skipped.append(f"{game.id}: caption {missed.order} ({kind}) unseen (too late to start)")
        for passed in live.panel.set_aside():
            kind = type(passed.caption).__name__
            out.skipped.append(f"{game.id}: caption {passed.order} ({kind}) set aside for a play behind it")
        if final is None:
            self._enforce_staleness(game.id, live, at)
        else:
            self._reveal_final(game, row, final, live, at, out)
        if final is None or final.key is None:
            out.carding.add(game.id)

    def _admit(
        self, game: TeamGame, live: _Live, reading: NbaReading, at: ClockReading, out: _Pass, *, catching_up: bool
    ) -> None:
        """One read: through the deriver, its state or lines into the delay, what the deriver told after it, and the
        break evidence it shows. A lines read's foul count goes into the delay with it. A read taken while the game's
        card is stale is a catch-up: the plays and timeouts it told are history, and lend nothing, though its fouls
        still count; and the deriver takes its period's timeout order as unknown, since the gap may have hidden some."""
        read = reading.read
        update = live.deriver.read(read, catch_up=catching_up)
        arrival = Arrival(received=reading.arrived)
        fouls = live.tally.read(read, update, arrived=reading.arrived.utc)
        if fouls is not None:
            live.fouls.push(fouls, arrival, at)
        shown = live.detector.read(read, replace(update, timeouts=()) if catching_up else update, reading.arrived)
        live.breaks.push(shown, None, arrival, at)
        if isinstance(read, SlateRead):
            if read.state.phase is BasketballPhase.FINAL:
                self._confirm_final(game, live, read.state, arrival, at)
            elif game.id not in self._finals:
                live.states.push(read.state, arrival, at)
                live.samples.push(_Sampled(read.state, reading.current_for), arrival, at)
        else:
            live.lines.push(read, arrival, at)
        if catching_up:
            if update.captions:
                out.skipped.append(f"{game.id}: {len(update.captions)} from an outage's catch-up set aside")
            return
        lines = reading.arrived.monotonic if isinstance(read, LinesRead) else None
        for told in update.captions:
            live.captions.push(_Told(told, lines), arrival, at)
        for timeout in update.timeouts:
            live.timeouts.push(timeout, arrival, at)

    def _release(self, game: TeamGame, live: _Live, at: ClockReading, out: _Pass) -> None:
        """What cleared the delay: slate states to the run tracker, in order; captions staged on the panel (none without
        the players' lines); and timeouts begun and ended."""
        for sampled in live.samples.release(at):
            live.run.observe(
                RunSample(
                    state=sampled.value.state,
                    arrived=sampled.arrival.received.monotonic,
                    released=sampled.release,
                    fresh_for=sampled.value.fresh_for,
                )
            )
        for held in live.captions.release(at):
            if not self._feeds.lines:
                continue  # on the slate alone, the card has no captions
            caption = held.value.told.caption
            start_within, hard_end = self._policy.panel.bounds(caption)
            live.told += 1
            live.panel.offer(
                QueuedCaption(
                    order=live.told,
                    caption=caption,
                    seen=held.value.told.seen_at,
                    release=held.release,
                    latest_start=held.release + start_within,
                    hard_end=held.release + hard_end,
                    after=held.value.lines,
                    players=held.value.told.players,
                )
            )
        for released in live.timeouts.release(at):
            timeout = released.value
            if isinstance(timeout, TimeoutOnset):
                live.open.add((timeout.side, timeout.onset))
            else:
                live.open.discard((timeout.side, timeout.onset))

    def _surface_live(self, game: TeamGame, live: _Live, at: ClockReading, out: _Pass) -> None:
        """Card the newest state to have cleared the delay, with its panel; report the game held while a newer one is
        still inside it."""
        safe = live.states.latest_eligible(at)
        if safe is not None:
            live.shown = safe
        else:
            release = live.states.next_eligible(at)
            if release is not None:
                out.held.add(game.id)  # a newer state is still inside the TV delay
                out.releases.append((game.id, release))
        lines = live.lines.latest_eligible(at)
        if lines is not None:
            live.shown_lines = lines
            live.recent_lines = [*live.recent_lines[1 - _LINES_KEPT :], lines]  # each read is released once
        fouls = live.fouls.latest_eligible(at)  # pushed with its lines read, so released with it
        if fouls is not None:
            live.shown_fouls = fouls.value
        shown = live.shown
        if shown is None:
            return
        since = self._recover(game.id, shown)
        if since is not None and at.monotonic.since(since) >= self._policy.stale_for:
            return  # its card is down for staleness: nothing goes back up until a newer state clears the delay
        state = shown.value
        if state.phase is BasketballPhase.LIVE and live.open:
            side, _ = max(live.open, key=lambda timeout: timeout[1])
            state = replace(state, timeout=side)  # the newest timeout on: the single board shows TO for it
        if state.phase is not BasketballPhase.HALFTIME:
            live.halftime = None
        elif live.halftime is None:
            live.halftime = shown.arrival.received.utc
        view = PanelView.of(
            state.phase,
            timeout=bool(live.open),
            lines=self._lines_of(live) if self._feeds.lines else None,
            shown=shown.arrival.received.monotonic,
            foul_outs_due=self._foul_outs_due(live),
        )
        live.view = view
        visible = shown.arrival.received
        live.meter.admit(self._feeds.win_probability(game, visible), visible)
        rise = live.hold.shown(state, visible.monotonic, at.monotonic)
        up = live.panel.up()
        if rise is not None and up is not None and live.hold.policy.stale(up, rise):
            live.panel.blank(at.monotonic)
        bottom = live.panel.bottom(at.monotonic, view)
        score = live.hold.show(at.monotonic, state, live.panel.up(), live.panel.behind(view), view)
        run = live.run.run(at.monotonic, score.scores) if state.phase is BasketballPhase.LIVE else None
        if score.held:  # the card as of the caption on screen: a stat panel from the lines before the plays held
            bottom = live.panel.drawn(replace(view, lines=self._lines_before(live, score.held)))
        payload = BasketballGameCardPayload(
            state=self._as_shown(state, score.scores),
            records=self._records(game),
            win_probability=live.meter.current(at),
            bottom=bottom,
            run=run,
            break_ends_at=self._halftime_ends(live.halftime),
            fouls=self._fouls_of(live, state.period),
            just_scored=score.green,
        )
        key = f"{game.id}:live"
        card = ScoreboardCard(
            id=CardId(key),
            kind=CardKind.LIVE_GAME,
            contest=game,
            timing=DisplayTiming(
                available_at=at.utc,
                min_display=self._policy.live_min_display,
                max_display=self._policy.live_max_display,
            ),
            priority=self._priority(game),
            layout_support=GAME_LAYOUT,
            dedupe_key=DedupeKey(key),
            payload=payload,
        )
        current = self._queue.card(key)
        recovered = current is not None and current.stale_since is not None and since is None and safe is not None
        if current is None or current.payload != payload or current.priority != card.priority or recovered:
            self._queue.ingest(card, at)
            out.ingested.append(card.id)
        live.card = key

    @staticmethod
    def _foul_outs_due(live: _Live) -> frozenset[FoulOut]:
        """The foul-outs on their way to the panel: held by the deriver with an and-one's basket, or told and still
        inside the delay. The lines that showed the sixth foul can clear it first, as an and-one's do."""
        told = (each.told.caption for each in live.captions.waiting())
        return frozenset(c for c in (*live.deriver.foul_outs_held, *told) if isinstance(c, FoulOut))

    def _fouls_of(self, live: _Live, period: int) -> BySide[int | None]:
        """Each team's fouls in ``period``, as the newest count to have cleared the delay has them; unknown without
        the players' lines, as the captions are."""
        if not self._feeds.lines or live.shown_fouls is None:
            return _NO_FOULS
        return live.shown_fouls.in_period(period)

    def _halftime_ends(self, began: datetime | None) -> datetime | None:
        """When halftime ends on the viewer's clock: the rule's length from its first read, plus the delay."""
        if began is None:
            return None
        return began + self._policy.halftime + self._guard.policy.broadcast_lag.as_timedelta()

    # --- the final --------------------------------------------------------------------------------------------

    def _confirm_final(
        self, game: TeamGame, live: _Live, state: BasketballGameState, arrival: Arrival, at: ClockReading
    ) -> None:
        """A read that says the game is over: the first starts its reveal, and each is held through the delay. The game
        ended when it was first read final, before a host's gap or after."""
        final = self._finals.get(game.id)
        if final is not None:
            final.answers.push(state, arrival, at)
            return
        answers: DelayedFeed[BasketballGameState] = DelayedFeed(self._guard)
        answers.push(state, arrival, at)
        seen = live.ended if live.ended is not None else arrival.received.utc
        self._finals[game.id] = _Final(answers, seen=seen, reveal=self._guard.pin(arrival, at))
        self._stale.pop(game.id, None)
        self._answering.discard(game.id)
        self._current_until.pop(game.id, None)

    def _reveal_final(
        self, game: TeamGame, row: SlateGame, final: _Final, live: _Live, at: ClockReading, out: _Pass
    ) -> None:
        """Reveal the final once its result clears the delay, its result counted in the standings first; or hold it
        (reported) while it can't yet."""
        self._settle(row, final, at)
        shown = final.shown
        if shown is None:
            out.held.add(game.id)
            out.releases.append((game.id, final.reveal))
            return
        ended = GameEnd(final.seen, EndBasis.FIRST_SEEN)
        available = at.project(final.reveal)
        live.panel = BottomPanelQueue(self._policy.panel)  # the final's own: its rotation starts at the line score
        key = f"{game.id}:final"
        card = ScoreboardCard(
            id=CardId(key),
            kind=CardKind.FINAL,
            contest=game,
            timing=DisplayTiming(
                available_at=available,
                min_display=self._policy.final_min_display,
                max_display=self._policy.final_max_display,
                expires_at=available + self._policy.postgame_window,
            ),
            priority=_NORMAL,
            layout_support=FINAL_LAYOUT,
            dedupe_key=DedupeKey(key),
            payload=self._final_payload(game, shown, live, at),
            replaces=DedupeKey(live.card) if live.card is not None else None,
            ended=ended,
        )
        self._queue.ingest(card, at)
        final.key, final.live = key, live
        out.finals.append(card.id)
        out.ends.append((card.id, ended))

    def _final_payload(
        self, game: TeamGame, state: BasketballGameState, live: _Live, at: ClockReading
    ) -> BasketballGameCardPayload:
        """A final as its card draws it: the records with the result, each club's best player, and its bottom panel,
        rotating as at any break from the line score."""
        lines = self._lines_of(live)
        best = BestPlayers.of(lines.away, lines.home) if lines is not None else None
        view = PanelView.of(state.phase, timeout=False, lines=lines if self._feeds.lines else None, shown=None)
        live.view = view
        bottom = live.panel.bottom(at.monotonic, view)
        return BasketballGameCardPayload(state=state, records=self._records(game), bottom=bottom, best=best)

    def _settle(self, row: SlateGame, final: _Final, at: ClockReading) -> None:
        """Take a final's newest read to have cleared the delay, and count the result it says in the standings in
        place of the one counted before, so the records follow what the board has shown: a corrected winner moves them
        once it's released, and never before."""
        newest = final.answers.latest_eligible(at)
        if newest is None:
            return
        final.shown = newest.value
        result = row.result_of(newest.value)
        if result is not None and result != final.credited:
            self._standings.revise(result)
            final.credited = result

    def _drain(
        self, game: TeamGame, row: SlateGame, final: _Final, readings: list[NbaReading], at: ClockReading, out: _Pass
    ) -> None:
        """A revealed final, while its reads drain: a later final read through the delay corrects its result (in the
        records, after its window too), and newer players' lines its best players, while its window lasts."""
        live = final.live
        assert live is not None  # a revealed final keeps its game's reads
        for reading in readings:
            read = reading.read
            arrival = Arrival(received=reading.arrived)
            if isinstance(read, LinesRead):
                live.lines.push(read, arrival, at)
            elif read.state.phase is BasketballPhase.FINAL:
                final.answers.push(read.state, arrival, at)
        self._settle(row, final, at)
        card = self._queue.card(final.key) if final.key is not None else None
        if card is None:
            return  # its window is over: nothing brings it back
        lines = live.lines.latest_eligible(at)
        if lines is not None:
            live.shown_lines = lines
        assert final.shown is not None  # a revealed final has shown a read
        shown: BasketballGameCardPayload = card.payload
        payload = self._final_payload(game, final.shown, live, at)
        if payload != shown:
            self._queue.ingest(replace(card, payload=payload), at)
            if replace(payload, bottom=shown.bottom) != shown:
                out.corrections.append(card.id)  # its result, records or best players: the panel's turn is no news

    # --- staleness ------------------------------------------------------------------------------------------

    def _note_staleness(self, game: TeamGame, at: ClockReading, out: _Pass) -> None:
        """Whether a game's live card is current as of ``at``, and if not, since when: it stops being current when its
        newest read stops being, and at once when it has none. A stale game whose newest read is current again is
        answering: it's current once a state from then on clears the delay (`_recover`)."""
        latest = self._feeds.latest(game)
        if latest is None:
            out.skipped.append(f"{game.id}: no read yet")
            self._current_until.pop(game.id, None)
            point = at.monotonic
        else:
            until = self._current_until[game.id] = latest.arrived.monotonic + latest.current_for
            if until > at.monotonic:
                if game.id in self._stale:
                    self._answering.add(game.id)
                return
            point = until
        self._answering.discard(game.id)
        since = self._stale.get(game.id)
        if since is not None and since <= point:
            return
        self._stale[game.id] = point
        if since is None and latest is not None:
            out.warnings.append(f"{game.id}: stale: its feed's newest read is out of date")

    def _recover(self, game_id: LeagueScopedId, shown: Held[BasketballGameState]) -> MonotonicTime | None:
        """When a game's live card went stale, or None once it's current: its feed answering again, and a state it
        sent since it went stale released."""
        since = self._stale.get(game_id)
        if since is None or game_id not in self._answering or shown.arrival.received.monotonic < since:
            return since
        del self._stale[game_id]
        self._answering.discard(game_id)
        return None

    def _enforce_staleness(self, game_id: LeagueScopedId, live: _Live, at: ClockReading) -> None:
        """A game whose live card isn't current: the card is marked stale, and comes down `stale_for` after."""
        since = self._stale.get(game_id)
        if self._woken_state(game_id, live):  # its state is from before the host's gap: stale since the gap
            since = self._stale[game_id] = self._woke if since is None else min(since, self._woke)
        if since is None or live.card is None:
            return
        if at.monotonic.since(since) >= self._policy.stale_for:
            self._queue.remove(live.card)
            live.card, live.shown = None, None
            return
        card = self._queue.card(live.card)
        if card is not None and card.stale_since is None:
            self._queue.ingest(replace(card, stale_since=at.project(since)), at)

    def _woken_state(self, game_id: LeagueScopedId, live: _Live) -> bool:
        """Whether a game's card still shows the state it showed when the host's gap ended."""
        if game_id not in self._woken:
            return False
        if live.shown is self._woken[game_id]:
            return True
        del self._woken[game_id]  # a state released since: current again, as its reads say
        return False

    # --- teardown ---------------------------------------------------------------------------------------------

    def _drop(self, out: _Pass) -> tuple[LeagueScopedId, ...]:
        """Drop what the games this pass left behind; return the games whose live card came down."""
        for game_id in set(self._pregames) - out.upcoming:
            self._queue.remove(self._pregames.pop(game_id))
        removed: list[LeagueScopedId] = []
        for game_id in set(self._live) - out.carding:
            live = self._live.pop(game_id)
            if live.card is not None:
                self._queue.remove(live.card)
                removed.append(game_id)
        for game_id in set(self._finals) - out.over:
            final = self._finals.pop(game_id)
            if final.key is not None:
                self._queue.remove(final.key)
        for game_id in set(self._stale) - out.carding:
            del self._stale[game_id]
        self._answering &= set(self._stale)
        for game_id in set(self._current_until) - out.carding:
            del self._current_until[game_id]
        return tuple(sorted(removed, key=str))

    def _keep_fouls(self, at: ClockReading) -> None:
        """Hand each game still live (not over by its slate) its foul count to keep, for a restart to take up."""
        if self._kept_fouls is None:
            return
        tallies: dict[LeagueScopedId, TallyState] = {}
        for game_id, live in self._live.items():
            state = live.tally.state()
            if state is not None and game_id not in self._finals:
                tallies[game_id] = state
        self._kept_fouls.keep(tallies, at)

    # --- what the board's policy reads ------------------------------------------------------------------------

    def _policy_view(self, at: ClockReading) -> PolicyView:
        """What the board's policy may read after this pass: each game carded live, from its newest released state,
        with the break evidence released with it."""
        games: dict[LeagueScopedId, GameFacts] = {}
        for game_id, live in self._live.items():
            live.breaks.release(at)
            if live.card is None:
                continue
            assert live.shown is not None  # a staged card shows the newest released state
            row = self._feeds.slate_game(live.game)
            games[game_id] = GameFacts(
                game=live.game,
                leverage=_leverage(live.shown.value),
                fresh=game_id not in self._stale,
                records=self._matchup(live.game),
                cup_knockout=row is not None and row.cup in _KNOCKOUT,
                breaks=live.breaks.breaks,
            )
        return PolicyView(MappingProxyType(games), ())

    # --- the cards' parts -------------------------------------------------------------------------------------

    def _records(self, game: TeamGame) -> BySide[WinLossRecord | None]:
        """Each club's record, once the season is read."""
        if self._season is None:
            return BySide(None, None)
        return BySide(self._standings.record(game.away), self._standings.record(game.home))

    def _matchup(self, game: TeamGame) -> MatchupRecords | None:
        """Both clubs' records as the policy reads them, once the season is read."""
        records = self._records(game)
        if records.away is None or records.home is None:
            return None
        return MatchupRecords(away=TeamRecord.of(records.away), home=TeamRecord.of(records.home))

    @staticmethod
    def _lines_of(live: _Live) -> BySide[tuple[PlayerLine, ...]] | None:
        """Each team's players' lines, from the newest lines to have cleared the delay."""
        shown = live.shown_lines
        return _sides(shown.value) if shown is not None else None

    @staticmethod
    def _lines_before(live: _Live, held: Sequence[QueuedCaption]) -> BySide[tuple[PlayerLine, ...]]:
        """Each team's players' lines beside a score held back: as the newest read released before the one that told
        the first play ``held`` had them, so no stat leads the score; the oldest kept, if none that old is."""
        # A scoring play is told by the players' lines, so it carries their arrival; its release stands in otherwise.
        told = min(caption.after or caption.release for caption in held)
        older = [lines for lines in live.recent_lines if lines.arrival.received.monotonic < told]
        return _sides((older or live.recent_lines)[-1].value)

    @staticmethod
    def _as_shown(state: BasketballGameState, scores: BySide[int]) -> BasketballGameState:
        """``state`` with each side's score as the card shows it: points held back come off the period on as well."""

        def side(which: HomeAway) -> BasketballSide:
            points = state.side(which)
            held = points.score - scores[which]
            periods = points.periods[:-1] + tuple(last - held for last in points.periods[-1:])
            return replace(points, score=scores[which], periods=periods)

        return replace(state, away=side(HomeAway.AWAY), home=side(HomeAway.HOME))

    def _priority(self, game: TeamGame) -> CardPriority:
        """The favorite band for a game with one of NBA's favorites in it, naming the better-ranked; else normal."""
        rank = self._favorites.of(game)
        if rank is None:
            return _NORMAL
        leader = game.away if self._favorites.rank(game.away) == rank else game.home
        return CardPriority(
            band=DisplayPriority.FAVORITE,
            score=_FAVORITE_SCORE,
            reasons=(f"favorite #{rank} {leader.abbreviation}",),
        )


def _leverage(state: BasketballGameState) -> Leverage:
    """A game's proxy leverage from its released state: at a break its period has run out; with no clock yet in a
    period under way it's yet to start."""
    if state.phase is BasketballPhase.FINAL:
        return basketball_proxy(period=None, clock_seconds=None, away_score=None, home_score=None)
    if state.clock is not None:
        clock = state.clock.tenths / 10
    elif state.phase is BasketballPhase.LIVE:
        clock = (12 if state.period <= 4 else 5) * 60.0
    else:
        clock = 0.0
    return basketball_proxy(
        period=state.period, clock_seconds=clock, away_score=state.away.score, home_score=state.home.score
    )
