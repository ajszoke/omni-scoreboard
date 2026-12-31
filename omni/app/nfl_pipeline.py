"""LiveFootballPipeline: NFL's answers into TV-safe cards on the shared board.

The NFL counterpart of `omni.app.pipeline.LiveBaseballPipeline`, under the same rules wherever they apply. Each pass
the loop hands it the board's NFL games and a reading of the clock. It takes each live or final game's new answers
from its `NflFeeds`, each once and oldest first, so no play the feed delivered between two passes is lost, and cards
the game for its phase:

- **upcoming** — a `PREGAME` card (`FootballPregamePayload`, drawn by the football pregame renderer) for a game the
  slate calls scheduled or pregame: its kickoff as NFLMeta schedules it, counted down, with the clubs'
  regular-season records when a records source can verify them (`omni.app.nfl_records`). One card per game, under a
  key of its own (``<game>:pregame``), so a reschedule updates that card and its window in place.
  - **The window is on the card**, so the queue holds it to it whatever the board's policy: it may first show
    `NflCardPolicy.pregame_lead` (90 minutes) before kickoff, and it expires at kickoff. Its turn is 8 s, its minimum
    and its maximum alike, so a turn that starts before its latest start (8 s before kickoff, which the queue and the
    board check again at the turn's first frame) ends by kickoff. It comes down on an earlier status that isn't
    upcoming (live, delayed, suspended, postponed, canceled, final), or when the game leaves the slate. Once kickoff
    has passed with no new one, it's done: it isn't staged again unless the schedule names a new kickoff, so a game
    that's late to start shows no pregame past its time, and a card the queue let go (expired, or too late to start)
    stays gone. A kickoff still to be set has no card.
  - **The window keeps to the wall clock**, which the kickoff, the ramp and each pass's own check of the kickoff are
    read on. The card is staged when the slate first lists its game, hours before its window opens, so each pass pins
    the window anew (`InterleavedCardQueue.repin`). Kept from the first pass, the pin would hold the window to the
    monotonic clock, and on a host whose two clocks drift apart could close it minutes before kickoff: the queue lets
    an aired card go at its pinned expiry without a word, and it isn't staged again.
  - **The records** are counted at each pass until the card may first show, then frozen: the first records in hand
    once its window opens are the card's until it's gone. A card whose window opened with none takes the first that
    come before kickoff. They ride on the card alone; the policy's view never carries them.
- **live** — a `LIVE_GAME` card drawn by the live football renderer, from the newest state to have cleared the TV
  delay, with when a halftime ends (delayed to the viewer's clock) so the break counts down.
  - **The win meter**, when the board reads one. The market moves on a play as it happens, while the feed reports it
    20 to 30 seconds later, so a price as fresh as the feed's answer would give the play away early. The meter takes
    the newest reading that arrived no later than `NflCardPolicy.meter_lag` before the answer whose state is on the
    card, and drops it once it's `meter_max_age` older than that on the broadcast's clock: the delay, the lag and the
    max age past its own arrival. A stale card shows no meter, and a final has none.
  - **The caption** (`last_play`) is the game's line: the newest released play, staged with which entry it is and its
    bounds (`StagedCaption`). It may first go up until it's `NflCardPolicy.recent_line` (5 minutes) past its release,
    routine or major, and is gone one of the live card's longest turns after that, so a line up by then holds to its
    turn's end; the board's policy picks the turns that show it (`omni.tower.director`). Once a newer answer's field
    has moved on from the one the play's own answer showed, the play no longer describes the field, and goes. It airs
    only beside a field whose score agrees with its own answer's: until that field is released, the card shows the
    field alone, as it does in a break or while the feed has gone quiet.
  - **The strip's panels.** While no caption is up, the strip shows one of the game's panels (`StripPanel`): what's
    next at a break, the line score, the team stats, the passers, the players in the latest plays, those the answer's
    numbers vouch for (`NflLiveSnapshot.box`, released with its field). Which panels a strip may show is one rule
    for every state, between plays, at any break or at the final (`strip_panels`), and one rotation times them
    (`omni.app.nfl_strip`): each holds its card's whole turn (`NflCardPolicy.strip_turn`, 12 s) from the first
    confirmed frame whose strip carried it, then the next takes its place, picking up where it left off. A caption
    always takes the strip at once.
  - **The line never goes back in the game.** A play older than one already released never captions the card,
    must-show or not: an undated play waits the full delay from its receipt, so a newer one can clear first.
  - **A line goes unseen** when it goes with no confirmed frame ever having carried it (`presented`); it needs none to
    go up. The pass says so, and why (`CaptionMiss`): a newer play took its place or cleared the delay first, the
    field moved on, the game moved past it (superseded), or it was too late to start. It names the play by its game
    and its label alone (`EntryLabel`: its weight, kind and play number), never the feed's words, so the log can say
    whether a play the panel never showed was in the feed.
  - **A must-show holds the line** (`FootballEvent.must_show`: a score or a turnover, and a ruling that leaves its
    play one; a kickoff or a punt is routine, and never does). Until a confirmed frame has carried it, neither a newer
    play nor a field that moved on takes its place while it's recent; once one has, it holds a turn of its card longer
    (`NflCardPolicy.must_show_hold`), so it stays up through the turn it went up in. The lines behind it wait their
    turn, oldest first: another must-show holds its place the same way, and the newest play's line comes last,
    replaced by a newer play as ever. A must-show beside a newer field than its own answer's is history, and airs
    whatever that field's score, unless that score took points back. Past its 5 minutes it gives way, as any line
    would.
    - **Taken back.** A newer answer's field with less on either side than the line's own answer showed has had a
      score corrected, maybe the line's own play, with no ruling to say so: beside it the line would tell what the
      score no longer has, so it goes at once, held or not (`CaptionMiss.TAKEN_BACK`).
    - **Superseded.** So a held line never contradicts the field beside it, it gives way once the game has moved past
      it: a score once a newer score is released (its own try is none), a turnover once the ball has changed hands
      again (a punt, a kickoff after a score, another turnover; `FootballEvent.scored`, `changes_hands`). One the
      field still reflects holds as above.
    - **Ruled out.** A ruling on a held play (a review of that same play, at a newer revision) that changes whether it
      scored or gave the ball over ends its place at once: a reversed interception or touchdown no longer happened,
      and the ruling takes the line. One that upholds the call leaves it holding, and waits behind it.
    - **Overturned on air.** A ruling that changes a call a confirmed frame already showed holds the line as a
      must-show does, whatever it leaves, so the panel shows the correction too. It gives way to a newer score or to
      the ball changing hands again, and past its 5 minutes. A call no frame showed is ruled out quietly, and a
      ruling that leaves neither a score nor a turnover is then routine.
  - The plays in a game's first answer are from before the board tuned in, and what an outage's catch-up brings is
    history: none of them captions the card, nor is offered.
- **final** — a result comes only from an answer that itself says the game is over. The first is held for the TV
  delay from its receipt; then a `FINAL` card, drawn by the same renderer in its final state, lives out the
  post-game window (30 minutes, as baseball's). Its strip turns through the same panels, the line score first, as
  NBA's final starts with its line score: one a turn of its own (`NflCardPolicy.final_strip_turn`, 8 s), so each time
  the final comes back it shows the next. The field keeps the final score and the winner's treatment, and a deciding
  play's caption, when the drain brings one, takes the strip as any caption does. With a records source, it carries
  each club's regular-season record with the game's result counted in (`RegularSeasonRecords.after`), as NBA's final
  does: counted from the source when it reveals, and recounted with the result a correction brings. It names the
  game's live card as the one it replaces, so a board showing that card hands off rather than cutting it, and finals
  air in the order their games ended (by when the feed first said so). It names the play that decided it, when that
  play was offered (`decided_by`, and its own card to air first). Until it reveals, the live card carries on from the
  states already in the delay. A later final answer with a different result is a new observation, held through the
  delay from its own receipt, and then corrects the card in place, within the card's own window; a final whose
  window is over stays gone. While the schedule calls a game final and its feed doesn't yet, the live card carries
  on, and goes stale `confirm_within` after the schedule first said so, though no sooner than that word clears the
  delay (it says the game is over); the pass reports the game as unconfirmed from then too. A host's gap drops a
  final not yet shown, which then reveals only from an answer after it (`interrupted`).
  - **The drain.** The feed is read for a while after the final, for late plays and fixes. A play it brings that
    decided the game (`InterruptClass.DECISIVE_LATE_WINNER`, read against the last live state) updates the revealed
    final once, as its caption and the play that decided it; one that can't (the final's window is over, or it
    already names one) is dropped, and the pass says why. Nothing the drain brings is offered for promotion. That
    caption keeps the strip's bounds (`NflCardPolicy`; `CLOCK_AND_SCHEDULING.md`, the strip's hard ends): it starts
    only when a frame that carried it is confirmed shown (`presented`), a routine entry within 60 s of its release
    and a major one (a score, a turnover, a ruling) within 120 s, and is gone by 90 s and 150 s. One no confirmed
    frame carried by its latest start is dropped, and the pass says so (`CaptionMiss`): it's never shown late.

**Release.** Every hold (a state, a play, a result) is pinned when it is admitted, on the monotonic clock, by the
board's `ReleaseGuard` for NFL's own delay: a play whose write time is credible at receipt + the delay less its age,
told on the source's own clock, and everything else at receipt + the full delay. A wall-clock jump after that changes
nothing already held.

**Staleness.** A live card is current while its game's feed is still observing the game: for an answer's
`current_for` when the source says, and otherwise for two of the cadence the answer recommends, from the arrival of
the answer that first brought the newest time the feed observed the game at (``observed_at``); through a halftime
hold, until the break the newest answer names is over and that long again. A repeat of that time counts from its own
arrival while the time has stood still no longer than that, so a feed that has stopped observing the game goes stale
on time, however often it answers. A held row (`NflLiveSnapshot.rejected`: a late copy, no time, a suspect clock) is
the newest answer again, and counts as a repeat; it brings nothing else, and is told by its note. Times are read in
the epoch the feed's clock gives them (`ClockVerdict`): a step back of that clock, once borne out, starts the mark
over, so a feed whose clock went back stays current as it answers. While the feed gives no time, an answer counts
from its arrival only when it moves the game on, so one that never changes goes stale a span after the last that
did. A live game with no answer at all is stale at once. Once not current, the card is marked stale (drawn dimmed),
and `stale_for` after it, it comes down. It's current again only once its feed is and a state the feed observed after
the newest time it had when the card went stale (in a new epoch, one that arrived after) has cleared the delay: until
then, what it shows is from before. It is measured on the monotonic clock.

**The policy's view.** Each pass ends with what the board's policy may read (`omni.policy.view.PolicyView`), from
released state only (`omni.app.policy_facts`):
- **each game carded live:** its leverage (the labeled proxy) from the newest state to have cleared the delay, whether
  its card is current, and the break and action evidence the detectors (`omni.events.nfl_breaks`) found in each
  answer, held through the delay with that answer's state. A stoppage row shows on one look only, so it's remembered
  until a later snap supersedes it. Its records are unknown: the pregame and final cards' are for the cards alone.
- **its red-zone measurement**, given a model to measure with (`omni.app.nfl_red_zone.RedZoneLens`, for
  `omni-board-policy/5` in shadow): the newest released state, its release generation (a count of the game's released
  states, so a repeat of the same one isn't new action), the second half's receiver its answer carried, and the
  game's venue from the schedule. Without one it's None.
- **offers:** a released play whose class scores (`classify_football_event`, on the released states either side of
  it) is offered once the state after it has cleared the delay too. Each names a card of its own, fixed for that
  play's revision: the field its answer showed, with the play as its caption (a `BIG_PLAY` card the live football
  renderer draws). Its moment is the play it's about: a review's ruling is that play's next revision, and a try
  merges into its touchdown. Once a ruling on a play is released, the play's older card and offer are withdrawn.
  - **The swing.** When the board reads a market, a play's class also reads how far the market moved across it
    (`omni.policy.interrupts.win_swing`): from its reading `meter_lag` before the answer before the play's, to its
    reading `meter_lag` before the play's own answer, as the meter reads each. Ten points or more is a win swing at
    any point in the game (`InterruptClass.WIN_SWING`). Those readings span every play one answer brought, so the
    swing is put down to one of them: the answer's first score, turnover or ruling, else its last play.

**Notes.** What the feed says about a poll reaches the warnings in our own words alone (`FeedNote.ours`): its kind,
how many, and which entry by our own label. The feed's own words go only to a log stamped to expire. An answer that
changes what its game's live field rests on (`NflLiveSnapshot.basis`) is told too, by the live card and typed reasons
alone, once per change (`PipelineResult.fields`), and so is each touchdown's try an answer settles, by the live card
and our own classes alone (`NflLiveSnapshot.tries`, `PipelineResult.tries`). Nothing the pass reports is news before
the broadcast is. A note that tells of the game itself (`FeedNoteKind.tells_the_game`: a late play by its label, a
final's gap), the field an answer rests on and the tries it settles are held with the answer and told once it clears
the delay as its state does, every answer's in order (against the field last told), however many clear in one pass;
a note of the feed alone (a read, the place in it, a play it lacks, a row's time) is told at once. A game the schedule
calls final while its feed doesn't is reported, and dims, no sooner than the schedule's word clears the delay; a
play's caption reads nothing of its answer's field before that field clears.

**Priority** is the scheduler's bands: a favorite's game (`Favorites`, for NFL's own clubs) is in the favorite band;
the others are normal.

A game that leaves the live and final phases has its live card and its plays' cards dropped; one that leaves the
slate has its final dropped too, and one no longer upcoming its pregame card. The pipeline reads only what the feeds
already hold, so a refresh never waits on the network.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import Enum
from types import MappingProxyType
from typing import Any, Iterable

from omni.app.football_board import (
    MAJOR_HARD_END,
    MAJOR_START_WITHIN,
    METER_LAG,
    METER_MAX_AGE,
    ROUTINE_HARD_END,
    ROUTINE_START_WITHIN,
)
from omni.app.nfl_feeds import NflFeeds, NflReading
from omni.app.nfl_red_zone import RedZoneLens
from omni.app.nfl_strip import StripRotation
from omni.app.nfl_records import NflRecords
from omni.app.pipeline import CONFIRM_WITHIN, STALE_FOR, GameMeter, PipelineResult
from omni.app.policy_facts import (
    OFFER_LIFETIME,
    AwaitingSuccessor,
    PlayContext,
    ReleasedBreaks,
    StandingOffers,
    interrupt_stakes,
    major_offer,
)
from omni.cards.base import (
    CardId,
    CardKind,
    CardPriority,
    DedupeKey,
    DisplayTiming,
    EndBasis,
    GameEnd,
    LayoutSupport,
    ScoreboardCard,
)
from omni.cards.football import (
    FootballPregamePayload,
    LiveFootballCardPayload,
    PlayRef,
    ScheduledKickoff,
    StagedCaption,
    StripPanel,
    strip_panels,
)
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import DisplayPriority, GameStatus, PanelProfile, StrEnumMixin
from omni.core.ids import LeagueScopedId
from omni.core.time import DurationSeconds
from omni.domain.baseball import WinProbability
from omni.domain.basketball import BySide
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState
from omni.domain.football_basis import FieldBasis, SettledTry
from omni.domain.football_box import FootballBox
from omni.domain.football_records import FootballRecord, RegularSeasonRecords
from omni.events.football import FootballEvent, FootballEventKind
from omni.events.nfl_breaks import nfl_break_evidence, nfl_latest_action
from omni.models.states import HalfReceiver
from omni.policy.interrupts import SWING_KINDS, InterruptClass, classify_football_event, win_swing
from omni.policy.ladder import CardTimingPolicy
from omni.policy.leverage import football_proxy
from omni.policy.promotion import CandidateOrigin, PromotionKey
from omni.policy.view import GameFacts, PolicyView
from omni.preferences.favorites import Favorites
from omni.providers.nflmeta import ClockPlace, FeedNote, FeedNoteKind, NflPhase
from omni.queue.delay_policy import Arrival, DelayPolicy, Held, ReleaseGuard
from omni.queue.delayed_event_stream import DelayedEventStream
from omni.queue.delayed_feed import DelayedFeed
from omni.queue.scheduler import InterleavedCardQueue
from omni.renderers.live_football import NO_STRIP_NOTE
from omni.tower.interruption import Interruption

__all__ = ["CaptionMiss", "LiveFootballPipeline", "NflCardPolicy", "PREGAME_LAYOUT"]

_CALLS = frozenset({FootballEventKind.PLAY, FootballEventKind.REVIEW})  # what a ruling on a play can overturn

# The live football renderer draws all three profiles; the stack and the single make do without the strip.
_LAYOUT = LayoutSupport(profiles=frozenset(PanelProfile), compromise_notes=(NO_STRIP_NOTE,))
PREGAME_LAYOUT = LayoutSupport(
    profiles=frozenset(PanelProfile),
    compromise_notes=(
        "stack_64x64: no record week; KICK for KICKOFF, and a narrow space after it with a two-digit hour",
        "single_64x32: color bars for the tiles, no record week, KICK for KICKOFF, and a one-letter meridiem (1:00P)",
    ),
)
"""The NFL pregame card's boards and compromises."""
_UPCOMING = frozenset({GameStatus.SCHEDULED, GameStatus.PREGAME})  # a slate's statuses a pregame card stands on
_TIMING = CardTimingPolicy()
_FAVORITE_SCORE = 30.0  # the scheduler's favorite weight, as baseball's scorer gives it
_NORMAL = CardPriority(band=DisplayPriority.NORMAL, score=0.0)


class CaptionMiss(StrEnumMixin, str, Enum):
    """Why an entry staged to caption a card never did."""

    TOO_LATE = "too late to start"  # no confirmed frame carried it by its latest start
    REPLACED = "a newer play took its place"  # a live card's line, before a confirmed frame carried it
    FIELD_MOVED = "the field moved on"  # a newer answer's field no longer showed what its play left
    OUT_OF_ORDER = "a newer play cleared the delay first"  # the line never goes back in the game
    NEWER_SCORE = "superseded: a newer score"  # a held score, once a newer one cleared the delay
    HANDS_CHANGED = "superseded: the ball changed hands again"  # a held turnover, once a play gave the ball over
    RULED_OUT = "ruled out: a ruling changed the call"  # a held play, once a ruling on it changed what it was
    TAKEN_BACK = "taken back: the score fell below its play's"  # a newer field took back points its answer showed
    FINAL_OVER = "its final's window is over"  # the drain brought the deciding play after its final had gone
    FINAL_DECIDED = "its final already names the play that decided it"


@dataclass(frozen=True, slots=True, kw_only=True)
class NflCardPolicy:
    """How NFL's cards are timed: their turns, the live card's line and the other captions' lifetimes, a play's own
    card, how old the meter's reading may be, and when a quiet feed's card dims and goes."""

    live_min_display: DurationSeconds = DurationSeconds(8)
    live_max_display: DurationSeconds = DurationSeconds(30)
    final_min_display: DurationSeconds = DurationSeconds(8)
    final_max_display: DurationSeconds = DurationSeconds(20)
    pregame_lead: timedelta = _TIMING.pregame_lead  # a pregame card may first show this long before kickoff
    pregame_display: DurationSeconds = DurationSeconds(8)  # its turn: its minimum and maximum, so a whole turn fits
    play_min_display: DurationSeconds = DurationSeconds(8)  # a play's own card: a promoted major's airtime
    play_max_display: DurationSeconds = DurationSeconds(12)
    play_window: timedelta = OFFER_LIFETIME  # and it's staged as long as its offer stands
    postgame_window: timedelta = timedelta(minutes=30)  # how long a final lingers after its reveal
    recent_line: timedelta = timedelta(minutes=5)  # the live card's line may first go up until it's this old
    # A play's own card and a final's deciding play keep the strip's bounds:
    routine_start_within: timedelta = ROUTINE_START_WITHIN  # a routine caption not up by then never goes up
    routine_hard_end: timedelta = ROUTINE_HARD_END  # and is gone by then, up or not
    major_start_within: timedelta = MAJOR_START_WITHIN  # a score, a turnover, a ruling
    major_hard_end: timedelta = MAJOR_HARD_END
    current_cadences: int = 2  # an answer that doesn't say how long it's current is current for this many cadences
    stale_for: timedelta = STALE_FOR  # a stale live card comes down this long after it went stale
    confirm_within: timedelta = CONFIRM_WITHIN  # how long the schedule may call a game final before its feed must
    meter_lag: timedelta = METER_LAG  # the meter's reading arrived at least this long before the answer on the card
    meter_max_age: timedelta = METER_MAX_AGE  # a reading this much older than its lag is no reading at all
    strip_turn: timedelta = timedelta(seconds=12)  # each strip panel's turn on the live card: its whole turn, as NBA's
    final_strip_turn: timedelta = timedelta(seconds=8)  # and on the final: its whole 8 s turn

    def caption_bounds(self, major: bool) -> tuple[timedelta, timedelta]:
        """How long after its release a play's own caption, or a final's, may first go up, and when it's gone."""
        if major:
            return self.major_start_within, self.major_hard_end
        return self.routine_start_within, self.routine_hard_end

    def line_bounds(self) -> tuple[timedelta, timedelta]:
        """How long after its release the live card's line may first go up, and when it's gone: one of the card's
        longest turns later, so a line up by its latest start holds to its turn's end."""
        return self.recent_line, self.recent_line + self.live_max_display.as_timedelta()

    def must_show_hold(self) -> timedelta:
        """How long a must-show line holds its place once a confirmed frame first carried it: one of the live card's
        longest turns, so it stays up through the turn it went up in."""
        return self.live_max_display.as_timedelta()


@dataclass(frozen=True, slots=True)
class _Field:
    """What an answer puts on the card: the game's state, and when the break it's in ends, if it says; who receives
    the second half's kickoff, as the answer vouched for it (released with the state, for a model); and the game's
    numbers as its plays vouched for them, for the strip's panels."""

    state: FootballGameState
    break_ends_at: datetime | None = None
    receiver: HalfReceiver | None = None
    box: FootballBox | None = None


@dataclass(frozen=True, slots=True)
class _Told:
    """What an answer tells the log of its game, held with it through the delay: its notes that tell of the game itself
    (`FeedNoteKind.tells_the_game`), the touchdowns' tries it settled, and what its field rests on (None for one whose
    field isn't told: a final's answer once the final shows)."""

    notes: tuple[FeedNote, ...]
    tries: tuple[SettledTry, ...]
    basis: FieldBasis | None


@dataclass(frozen=True, slots=True)
class _Play:
    """A play held in the delay: its place in the feed, the answer that brought it, and the moment it is."""

    order: int
    event: FootballEvent
    answer: MonotonicTime  # that answer's receipt
    field: tuple[object, ...] | None  # the field that answer showed: where the play left the game
    context: PlayContext[FootballGameState]  # the released states either side of it, once they clear
    moment: PromotionKey  # the play it's about: a review's ruling and a try share their play's
    revision: int  # how many rulings that play has had by this entry

    @property
    def ref(self) -> PlayRef:
        return PlayRef(self.event.key, self.moment.play, self.revision)

    @property
    def score(self) -> tuple[int, int] | None:
        """The score its own answer showed: what a field beside its caption must agree with."""
        after = self.context.after
        return _score(after) if after is not None else None


@dataclass(frozen=True, slots=True)
class _ReleasedPlay:
    """A play that has cleared the delay: its game, the play, and when it cleared."""

    game: TeamGame
    play: _Play
    eligible: MonotonicTime


@dataclass(slots=True)
class _Caption:
    """An entry staged to caption a card, from its release until it's gone; a final's is started once a confirmed
    frame carried it by its latest start, and a live card's line notes when one first carried it."""

    play: _Play
    staged: StagedCaption
    started: bool = False
    shown: MonotonicTime | None = None  # a live card's line: when a confirmed frame first carried it
    must_show: bool = False  # a live card's line: it holds its place until shown (`_must_show`)


@dataclass(frozen=True, slots=True)
class _PlayCard:
    """An offered play's own card: its dedupe key, the play, and whether that play decided the game."""

    key: str
    play: PlayRef
    decisive: bool


@dataclass(slots=True)
class _Live:
    """What the pipeline keeps of one NFL game's plays and field, while it cards the game live and through its final's
    drain."""

    game: TeamGame  # as the slate last listed it
    states: DelayedFeed[_Field]
    plays: DelayedEventStream[_Play]
    breaks: ReleasedBreaks  # its break and action evidence, held with the states
    meter: GameMeter  # the market's reading beside the field
    told: DelayedEventStream[_Told]  # what each answer tells the log of the game, held with it
    telling: int = 0  # answers held in ``told`` so far: each one's key
    primed: bool = False  # its first answer's plays were set aside as from before the board tuned in
    last: FootballGameState | None = None  # the newest live answer's state: the one before the next answer's plays
    last_arrived: ClockReading | None = None  # when that answer arrived
    rulings: dict[str, int] = field(default_factory=dict)  # each play's rulings so far, by the play it's about
    offered: int = 0  # plays offered so far: each one's place in the feed
    shown: Held[_Field] | None = None  # the newest state to have cleared the delay
    # Its lines, oldest first: each must-show still holding its place, then the newest play's. The first is the card's.
    lines: list[_Caption] = field(default_factory=list)
    captioned: int = 0  # the place of the newest play to have captioned the card: no older one ever does
    card: str | None = None  # its live card's dedupe key, while that card is staged
    awaiting: AwaitingSuccessor[_ReleasedPlay] = field(default_factory=AwaitingSuccessor)  # the state after?
    released: dict[str, int] = field(default_factory=dict)  # each play's newest revision released, by its moment
    aired: dict[str, _Play] = field(default_factory=dict)  # each play's call as a confirmed frame last showed it
    cards: dict[str, _PlayCard] = field(default_factory=dict)  # each offered play's own card, by its moment
    ended: datetime | None = None  # when its final was first answered, for one a host's gap left unshown
    generation: int = 0  # its released states so far: a new one counts, a repeat of the newest doesn't
    counted: FootballGameState | None = None  # the newest released state counted
    basis: FieldBasis | None = None  # what the newest released field rested on, as the pass last told it
    strip: StripRotation = field(default_factory=StripRotation)  # its strip's panels while no caption is up


@dataclass(slots=True)
class _Currency:
    """How current a game's answers say its field is: the newest time its feed observed the game at (``mark``; None
    while it gives none), when the answer that first brought it arrived (``moved``; while there's no time, the newest
    that moved the game on), the newest answer that counts toward currency (``counted``), the newest answer of all,
    for the halftime hold it names (``newest``), and the epoch of the feed's clock those times are in (``epoch``,
    `ClockVerdict`)."""

    mark: datetime | None
    moved: MonotonicTime
    counted: NflReading
    newest: NflReading
    epoch: int = 0


@dataclass(slots=True)
class _Final:
    """A game the feed has said is over: its final answers through the delay, and its card once revealed."""

    answers: DelayedFeed[_Field]
    seen: datetime  # when the first answer that said so arrived: the end, as far as the board can tell
    reveal: MonotonicTime  # when that answer clears the delay
    key: str | None = None  # its card's dedupe key, once revealed
    live: _Live | None = None  # the game's plays, kept for the drain once revealed
    caption: _Caption | None = None  # a deciding play the drain brought, captioning the card
    decided: bool = False  # it names the play that decided it
    strip: StripRotation = field(default_factory=StripRotation)  # its strip's panels while no caption is up
    records: RegularSeasonRecords | None = None  # the clubs' records before it, counted when it reveals


@dataclass(frozen=True, slots=True)
class _Pregame:
    """An upcoming game's pregame card, as staged: its key and its window."""

    key: str
    timing: DisplayTiming


@dataclass(slots=True)
class _Pass:
    """What one pass did, gathered as it goes."""

    pregames: list[CardId] = field(default_factory=list)
    ingested: list[CardId] = field(default_factory=list)
    finals: list[CardId] = field(default_factory=list)
    ends: list[tuple[CardId, GameEnd]] = field(default_factory=list)
    corrections: list[CardId] = field(default_factory=list)
    fields: list[tuple[CardId, FieldBasis]] = field(default_factory=list)
    tries: list[tuple[CardId, SettledTry]] = field(default_factory=list)
    held: set[LeagueScopedId] = field(default_factory=set)
    releases: list[tuple[LeagueScopedId, MonotonicTime]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    carding: set[LeagueScopedId] = field(default_factory=set)  # games whose live card is kept up this pass
    over: set[LeagueScopedId] = field(default_factory=set)  # games over by their schedule or their feed
    upcoming: set[LeagueScopedId] = field(default_factory=set)  # games whose pregame card is kept this pass


class LiveFootballPipeline:
    """Composes NFL answers → delay → cards → queue for the board's NFL games."""

    def __init__(
        self,
        *,
        feeds: NflFeeds,
        delay_policy: DelayPolicy,
        queue: InterleavedCardQueue,
        favorites: Favorites = Favorites(),
        policy: NflCardPolicy = NflCardPolicy(),
        records: NflRecords | None = None,
        red_zone: RedZoneLens | None = None,
    ) -> None:
        self._feeds = feeds
        self._guard = ReleaseGuard(delay_policy)
        self._queue = queue
        self._favorites = favorites
        self._policy = policy
        self._records = records  # the pregame card's records; None leaves them unknown
        self._red_zone = red_zone  # what measures each live game for the red-zone factor; None measures nothing
        self._pregames: dict[LeagueScopedId, _Pregame] = {}  # each upcoming game's pregame card, as staged
        self._frozen: dict[LeagueScopedId, RegularSeasonRecords] = {}  # its records, once its window has opened
        self._live: dict[LeagueScopedId, _Live] = {}  # games carded live, or holding their live card for a final
        self._finals: dict[LeagueScopedId, _Final] = {}  # games whose feed has said they're over
        self._unconfirmed: dict[LeagueScopedId, MonotonicTime] = {}  # final by the schedule, not yet the feed: since
        self._stale: dict[LeagueScopedId, MonotonicTime] = {}  # when a game's live card stopped being current
        self._answering: set[LeagueScopedId] = set()  # stale games whose feed is current again: the outage is ending
        # A stale game's feed's newest time when it went stale, which a state must be observed after to bring it back
        # (None: by arrival)
        self._stale_marks: dict[LeagueScopedId, datetime | None] = {}
        self._currency: dict[LeagueScopedId, _Currency] = {}  # how current each game's answers say its field is
        self._current_until: dict[LeagueScopedId, MonotonicTime] = {}  # when a game's answers stop being current
        self._offers = StandingOffers()
        self._woke: MonotonicTime = MonotonicTime(0.0)  # the last host interruption's end, on the monotonic clock
        self._woken: dict[LeagueScopedId, Held[_Field] | None] = {}  # each game's field released before it
        self._lock = threading.Lock()  # `presented` comes from the frame thread
        self._presented: dict[tuple[LeagueScopedId, PlayRef], MonotonicTime] = (
            {}
        )  # first confirmed, since the last pass
        self._strips_shown: list[tuple[LeagueScopedId, CardKind, int, MonotonicTime, StripPanel | None]] = []

    def refresh(self, games: Iterable[TeamGame], *, at: ClockReading) -> PipelineResult:
        """Take each live or final game's new answers as of ``at``, surface its phase's card into the queue, and drop
        what's done.

        Another game's answers wait in its feed: one the feed already calls live while the slate hasn't caught up
        is taken, from its first answer, once the slate says so.
        """
        self._guard.observe(at)
        self._take_presented()
        out = _Pass()
        for game in games:
            if game.status is GameStatus.LIVE or game.status is GameStatus.FINAL:
                self._card(game, self._feeds.take(game), at, out)
            elif game.status in _UPCOMING and game.id not in self._live and game.id not in self._finals:
                self._surface_pregame(game, at, out)
        removed = self._drop(out)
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
            unconfirmed=tuple(sorted(self._said_final(at), key=str)),
            corrections=tuple(out.corrections),
            fields=tuple(out.fields),
            tries=tuple(out.tries),
            policy=self._policy_view(at),
        )

    def presented(self, card: ScoreboardCard[Any], at: ClockReading, *, occurrence: int) -> None:
        """The display confirmed a frame of ``card`` shown at ``at``, in that card's turn ``occurrence``: a caption it
        carried first went up then, if that was before its latest start; and a live or final card's strip panel starts
        its turn, if its strip carried one. Safe from the frame thread; the next refresh takes it in."""
        payload = card.payload
        if not isinstance(payload, LiveFootballCardPayload):
            return
        with self._lock:
            if card.kind in _STRIP_KINDS:
                vacant = payload.panel if payload.last_play is None else None
                self._strips_shown.append((card.contest.id, card.kind, occurrence, at.monotonic, vacant))
            if payload.last_play is not None and payload.caption is not None:
                self._presented.setdefault((card.contest.id, payload.caption.play), at.monotonic)

    def next_deadline(self, at: ClockReading) -> MonotonicTime | None:
        """When the pipeline would next surface or drop something by itself, as of ``at``: a state, a play or a
        result clearing the delay, or what an answer tells the log, a line's end or a must-show's giving way, a
        final's caption's latest start or hard end, a strip panel's turn ending, a live card going stale, or a stale
        card coming down."""
        instants: list[MonotonicTime | None] = []
        for live in self._live.values():
            instants += [live.states.next_eligible(at), live.plays.next_eligible(), *self._line_changes(live)]
            instants += [live.strip.next_change(at.monotonic), live.told.next_eligible()]
        for final in self._finals.values():
            instants += [
                final.answers.next_eligible(at),
                *_bounds(final.caption),
                final.strip.next_change(at.monotonic),
            ]
            if final.live is not None:
                instants += [final.live.plays.next_eligible(), final.live.told.next_eligible()]
        instants += [since + self._policy.stale_for for since in self._stale.values()]
        instants += [until for game_id, until in self._current_until.items() if game_id not in self._stale]
        lag = self._guard.policy.broadcast_lag.as_timedelta()
        instants += [since + lag for since in self._unconfirmed.values()]
        instants += [
            self._unconfirmed_by(since) for game_id, since in self._unconfirmed.items() if game_id not in self._stale
        ]
        return min((instant for instant in instants if instant is not None and instant > at.monotonic), default=None)

    def _said_final(self, at: ClockReading) -> list[LeagueScopedId]:
        """The games the schedule calls final while their feed doesn't, each once the schedule's word has cleared the
        delay: it says the game is over, which is no sooner news than the broadcast's own final."""
        lag = self._guard.policy.broadcast_lag.as_timedelta()
        return [game_id for game_id, since in self._unconfirmed.items() if since + lag <= at.monotonic]

    def _unconfirmed_by(self, since: MonotonicTime) -> MonotonicTime:
        """When a game the schedule has called final since ``since`` goes stale while its feed doesn't: `confirm_within`
        later, and no sooner than the schedule's word clears the delay, since a dimmed card would tell it."""
        return since + max(self._policy.confirm_within, self._guard.policy.broadcast_lag.as_timedelta())

    def _take_presented(self) -> None:
        """Note when a confirmed frame first carried each live card's line, start each final's staged caption a
        confirmed frame carried by its latest start, and time each live or final card's strip panel."""
        with self._lock:
            presented, self._presented = self._presented, {}
            strips, self._strips_shown = self._strips_shown, []
        for game_id, kind, occurrence, at, panel in strips:
            owner = self._live.get(game_id) if kind is CardKind.LIVE_GAME else self._finals.get(game_id)
            if owner is not None:
                owner.strip.shown(occurrence, at, panel)
        for (game_id, play), shown in presented.items():
            live = self._live.get(game_id)
            if live is not None:
                for line in live.lines:
                    if line.staged.play == play and line.shown is None:
                        line.shown = shown
                        _air(live, line.play)
            final = self._finals.get(game_id)
            caption = final.caption if final is not None else None
            if caption is not None and caption.staged.play == play and shown < caption.staged.latest_start:
                caption.started = True

    # --- an upcoming game -----------------------------------------------------------------------------------------

    def _surface_pregame(self, game: TeamGame, at: ClockReading, out: _Pass) -> None:
        """An upcoming game's pregame card, its window from `NflCardPolicy.pregame_lead` before kickoff to kickoff,
        pinned anew as this pass reads the clock. A kickoff past, or still to be set, has none; and a card the queue let
        go isn't staged again for the same kickoff."""
        kickoff = game.scheduled_start
        if game.start_tbd or at.utc >= kickoff:
            return
        timing = DisplayTiming(
            available_at=kickoff - self._policy.pregame_lead,
            min_display=self._policy.pregame_display,
            max_display=self._policy.pregame_display,
            expires_at=kickoff,
        )
        key = f"{game.id}:pregame"
        out.upcoming.add(game.id)
        staged = self._pregames.get(game.id)
        current = self._queue.card(key)
        if staged is not None and staged.timing == timing and current is None:
            return  # its window ran out, or it was too late to start: only a new kickoff stages it again
        payload = FootballPregamePayload(
            kickoff=ScheduledKickoff(kickoff, game.id.source), records=self._pregame_records(game, timing, at)
        )
        card = ScoreboardCard(
            id=CardId(key),
            kind=CardKind.PREGAME,
            contest=game,
            timing=timing,
            priority=self._priority(game),
            layout_support=PREGAME_LAYOUT,
            dedupe_key=DedupeKey(key),
            payload=payload,
        )
        self._pregames[game.id] = _Pregame(key, timing)
        if current != card:
            self._queue.ingest(card, at)
            out.pregames.append(card.id)
        # Staged hours before its window, the card would otherwise keep its first pass's pin, and the window would
        # follow the monotonic clock wherever that has drifted from the wall clock the kickoff is read on.
        self._queue.repin(key, at)

    def _pregame_records(self, game: TeamGame, timing: DisplayTiming, at: ClockReading) -> RegularSeasonRecords | None:
        """The records for a game's pregame card: counted afresh until its window opens, then the first in hand
        once it has, kept until the card is gone."""
        frozen = self._frozen.get(game.id)
        if frozen is not None or self._records is None:
            return frozen
        records = self._records.records(game, at.utc)
        if records is not None and at.utc >= timing.available_at:
            self._frozen[game.id] = records
        return records

    # --- one game -----------------------------------------------------------------------------------------------

    def _card(self, game: TeamGame, readings: list[NflReading], at: ClockReading, out: _Pass) -> None:
        """A live or final game: take its answers in, then card it for where it stands. What the answers tell the log
        of the game goes once each has cleared the delay (`_hold_told`)."""
        final = self._finals.get(game.id)
        if final is not None and final.key is not None:
            out.over.add(game.id)
            drained = final.live
            assert drained is not None  # a revealed final keeps its game's plays
            self._hold_told(game, drained, readings, at, out, fields=False)
            self._drain(game, final, readings, at, out)
            self._tell(game, drained, at, out)
            return
        live = self._live.get(game.id)
        if live is None:
            live = _Live(
                game,
                DelayedFeed(self._guard),
                DelayedEventStream(self._guard),
                ReleasedBreaks(self._guard),
                self._meter(),
                DelayedEventStream(self._guard),
                strip=StripRotation(self._policy.strip_turn),
            )
            self._live[game.id] = live
        live.game = game
        self._hold_told(game, live, readings, at, out, fields=True)
        # Answers taken while its feed is out of date end an outage: what they bring is a catch-up.
        outage = game.id in self._stale and game.id not in self._answering
        origin = CandidateOrigin.CATCH_UP if outage else CandidateOrigin.LIVE
        for reading in readings:
            self._admit(game, live, reading, at, out, origin)
        final = self._finals.get(game.id)
        if final is not None or game.status is GameStatus.FINAL:
            out.over.add(game.id)
        if final is None:
            if game.status is GameStatus.FINAL:
                self._unconfirmed.setdefault(game.id, at.monotonic)  # the feed hasn't caught up with the schedule
            self._note_staleness(game, at, out)
        self._release_plays(game, live, at, out)
        self._settle_plays(game, live, at, out)
        surfaced = self._surface_live(game, live, at, out)
        if final is None:
            self._enforce_staleness(game.id, live, at)
        else:
            self._reveal_final(game, final, live, at, out, surfaced=surfaced)
        self._tell(game, live, at, out)
        if final is None or final.key is None:
            out.carding.add(game.id)

    @staticmethod
    def _hold_told(
        game: TeamGame, live: _Live, readings: list[NflReading], at: ClockReading, out: _Pass, *, fields: bool
    ) -> None:
        """What each answer tells the log: of its feed (a read, the place in it, a play it lacks, a row's time), now;
        of the game itself, held with the answer and told once it clears the delay as its state does (`_tell`), so no
        line is news before the broadcast is: its notes that tell of the game (`FeedNoteKind.tells_the_game`: a late
        play by its label, a final's gap), each try it settled, and, with ``fields``, what its field rests on. A held
        row is the newest answer given again: its row's time is all it tells."""
        for reading in readings:
            snapshot = reading.snapshot
            out.warnings.extend(_noted(game.id, (note for note in snapshot.notes if not note.kind.tells_the_game)))
            notes = tuple(note for note in snapshot.notes if note.kind.tells_the_game)
            told = _Told(notes, (), None)
            if not snapshot.rejected:
                told = _Told(notes, snapshot.tries, snapshot.basis if fields else None)
            if told != _Told((), (), None):
                live.telling += 1
                live.told.push(told, Arrival(received=reading.arrived), at, key=str(live.telling))

    @staticmethod
    def _tell(game: TeamGame, live: _Live, at: ClockReading, out: _Pass) -> None:
        """What each answer held in the delay tells of the game once it has cleared, named by the game's live card: its
        notes, what its field rests on when that's changed since the last told, and each try it settled. Every
        answer's are told, in order, however many clear in one pass."""
        card = CardId(_live_key(game))
        for held in live.told.release(at):
            told = held.value
            out.warnings.extend(_noted(game.id, told.notes))
            if told.basis is not None and told.basis != live.basis:
                live.basis = told.basis
                out.fields.append((card, told.basis))
            out.tries.extend((card, settled) for settled in told.tries)

    def _admit(
        self, game: TeamGame, live: _Live, reading: NflReading, at: ClockReading, out: _Pass, origin: CandidateOrigin
    ) -> None:
        """One answer: its plays into the delay, and its state as the field or, once the game is over, the result. A
        live state's break and action evidence is held with it. ``origin`` is where the answer came from. A held row
        is the newest answer again: it counts toward currency as a repeat would (`_count`), and brings nothing else."""
        snapshot = reading.snapshot
        self._count(game.id, reading)
        if snapshot.rejected:
            return
        # The row that bears out a step back of its feed's clock gives no time to age its plays by: the full delay.
        reset = snapshot.clock.place is ClockPlace.RESET
        arrival = Arrival(received=reading.arrived, as_of=None if reset else snapshot.observed_at)
        state = snapshot.state
        context = PlayContext(
            live.last, state, self._guard.pin(arrival, at), origin, live.last_arrived, reading.arrived
        )
        self._offer_plays(
            game, live, snapshot.events, _field_of(state) if state is not None else None, arrival, at, context
        )
        if state is None:
            return  # before kickoff: nothing to show
        if snapshot.phase is NflPhase.POST:
            self._confirm_final(game, live, _Field(state, box=snapshot.box), arrival, at)
        elif game.id not in self._finals:
            # A final's plays are read against the last live state; the next answer's read the market from its arrival.
            live.last, live.last_arrived = state, reading.arrived
            live.states.push(_Field(state, snapshot.break_ends_at, snapshot.receiver, snapshot.box), arrival, at)
            evidence = nfl_break_evidence(snapshot, reading.arrived)
            live.breaks.push(evidence, nfl_latest_action(snapshot, reading.arrived), arrival, at)

    @staticmethod
    def _offer_plays(
        game: TeamGame,
        live: _Live,
        events: tuple[FootballEvent, ...],
        field: tuple[object, ...] | None,
        arrival: Arrival,
        at: ClockReading,
        context: PlayContext[FootballGameState],
    ) -> None:
        """Hold an answer's plays in the delay, each from its own write time when that's credible; the first
        answer's plays are from before the board tuned in, so they're set aside. ``field`` is the answer's, and
        ``context`` its place in the game. A review's ruling is a new revision of the play it rules on."""
        if not live.primed:
            live.primed = True
            for event in events:
                live.plays.mark_seen(event.key)
            return
        for event in events:
            live.offered += 1
            about = str(event.play) if event.play is not None else event.key
            ruled = event.kind is FootballEventKind.REVIEW
            revision = live.rulings.get(about, 0) + (1 if ruled else 0)
            play = _Play(
                live.offered, event, arrival.received.monotonic, field, context, PromotionKey(game.id, about), revision
            )
            if live.plays.push(play, replace(arrival, occurred=event.written_at), at, key=event.key) and ruled:
                live.rulings[about] = revision

    def _release_plays(self, game: TeamGame, live: _Live, at: ClockReading, out: _Pass) -> None:
        """The newest play to clear the delay becomes the newest line, in place of the one before unless that's a
        must-show holding its place, and a held must-show it moves the game past gives way (`_superseded`). A play
        older than one already out never captions the card, and is said to have gone unseen. A ruling withdraws what
        stood for the play it rules on. Each live play waits for the state after it to clear too, to be offered for
        promotion; an outage's catch-up is history, and set aside."""
        caught_up = 0
        for held in live.plays.release(at):
            play = held.value
            self._supersede(live, play)
            self._give_way(game, live, play, at.monotonic, out)
            newest = play.order > live.captioned
            if newest:
                live.captioned = play.order
                if live.lines and not self._holding(live.lines[-1], at.monotonic):
                    self._gone(game, live.lines.pop(), CaptionMiss.REPLACED, out)  # a newer play takes its place
            if play.context.origin is not CandidateOrigin.LIVE:
                caught_up += 1
                continue
            if newest:
                live.lines.append(self._line_of(play, held.release, must_show=_must_show(live, play)))
            else:  # an undated play waits the full delay from its receipt, so a newer one can clear first
                self._missed(game, play, CaptionMiss.OUT_OF_ORDER, out)
            live.awaiting.add(play.context.settled, _ReleasedPlay(game, play, held.release))
        if caught_up:
            out.skipped.append(f"{game.id}: {caught_up} from an outage's catch-up set aside")

    def _supersede(self, live: _Live, play: _Play) -> None:
        """A play's newest revision is out: its older revision's own card and offer no longer stand."""
        moment = play.moment.play
        newest = live.released.get(moment)
        if newest is not None and play.revision <= newest:
            return
        live.released[moment] = play.revision
        staged = live.cards.get(moment)
        if staged is not None:
            del live.cards[moment]
            self._queue.remove(staged.key)
            self._offers.withdraw(play.moment)

    def _settle_plays(self, game: TeamGame, live: _Live, at: ClockReading, out: _Pass) -> None:
        """Each released play whose successor has cleared too: offered if its class scores, naming a card of its own
        (the field its answer showed, with the play as its caption), unless a ruling on it is out already. The play
        each answer's market swing is put down to (`_swung`) is classed with that swing."""
        settled = live.awaiting.ready(at.monotonic)
        # A play a ruling on it has overtaken no longer stands: it's neither offered nor put down for a swing.
        standing = [each for each in settled if each.play.revision >= live.released[each.play.moment.play]]
        swung = _swung(standing)
        for released in standing:
            play = released.play
            moment = play.moment.play
            context = play.context
            swing = self._swing(game, context) if play.event.key in swung else None
            classification = classify_football_event(
                play.event, before=context.before, after=context.after, swing=swing
            )
            staged = live.cards.get(moment)
            key = staged.key if staged is not None else _play_key(game, play)
            offer = major_offer(
                classification.event_class,
                key=play.moment,
                card=DedupeKey(key),
                eligible=released.eligible,
                predecessor=football_proxy(context.before) if context.before is not None else None,
                stakes=interrupt_stakes(game, None),  # NFL has no records source yet
                revision=play.revision,
                origin=context.origin,
            )
            if offer is None:
                continue
            if staged is None:  # a try merges into its touchdown's card
                card = self._play_card(game, play, released.eligible, at)
                self._queue.ingest(card, at)
                out.ingested.append(card.id)
                decisive = classification.event_class is InterruptClass.DECISIVE_LATE_WINNER
                live.cards[moment] = _PlayCard(key, play.ref, decisive)
            self._offers.add(offer)

    def _surface_live(self, game: TeamGame, live: _Live, at: ClockReading, out: _Pass) -> bool:
        """Card the newest state to have cleared the delay, with its caption; report the game held while a newer
        one is still inside it and none cleared this pass. Whether one did."""
        safe = live.states.latest_eligible(at)
        if safe is not None:
            live.shown = safe
            if safe.value.state != live.counted:  # a new state released, not a repeat of the newest
                live.generation, live.counted = live.generation + 1, safe.value.state
        else:
            release = live.states.next_eligible(at)
            if release is not None:
                out.held.add(game.id)  # a newer state is still inside the TV delay
                out.releases.append((game.id, release))
        shown = live.shown
        if shown is None:
            return False
        since = self._recover(game.id, shown)
        if since is not None and at.monotonic.since(since) >= self._policy.stale_for:
            return safe is not None  # its card is down for staleness: nothing goes up until a newer state clears
        stale = since is not None
        caption = self._caption(game, live, shown, at, out, stale=stale)
        as_of = self._lagged(shown.arrival.received)  # the market, lag before the shown answer
        live.meter.admit(self._feeds.win_probability(game, as_of), as_of)
        meter = live.meter.current(at)
        panel = _strip_panel(live.strip, shown.value, at)
        card = self._live_card(game, shown.value, caption, None if stale else meter, panel, at)
        current = self._queue.card(card.dedupe_key.raw)
        recovered = current is not None and current.stale_since is not None and since is None and safe is not None
        if current is None or current.payload != card.payload or current.priority != card.priority or recovered:
            self._queue.ingest(card, at)
            out.ingested.append(card.id)
        live.card = card.dedupe_key.raw
        return safe is not None

    def _recover(self, game_id: LeagueScopedId, shown: Held[_Field]) -> MonotonicTime | None:
        """When a game's live card went stale, or None once it's current: its feed answering again, and a state it
        observed since it went stale released (`_observed_since`)."""
        since = self._stale.get(game_id)
        if since is None or game_id not in self._answering or not self._observed_since(game_id, shown, since):
            return since
        del self._stale[game_id], self._stale_marks[game_id]
        self._answering.discard(game_id)
        return None

    def _observed_since(self, game_id: LeagueScopedId, shown: Held[_Field], since: MonotonicTime) -> bool:
        """Whether a released state is one its feed observed after the game's card went stale: after the newest time
        the feed had then, so a repeat of what the card already showed brings nothing back; by its arrival when there's
        no time to tell by (a feed that gives none, or a card stale since a host's gap)."""
        mark = self._stale_marks[game_id]
        observed = shown.arrival.as_of
        if mark is None or observed is None:
            return shown.arrival.received.monotonic >= since
        return observed > mark

    def _caption(
        self, game: TeamGame, live: _Live, shown: Held[_Field], at: ClockReading, out: _Pass, *, stale: bool
    ) -> _Caption | None:
        """The line to caption the card beside ``shown``, or None for the field alone: the oldest of the game's lines.

        A must-show ahead of newer lines gives way once it has held its place (`_holding`). The newest line goes for
        good at its hard end, or once a newer answer's field has moved on from its own answer's, unless it's a
        must-show holding its place. While the feed is quiet, in a break, or before the field that agrees with its
        score is released, the card shows the field alone; a line beside a newer answer's field is history, and its
        score needn't agree, unless that field has taken back points the line's own answer showed: then the line goes,
        held or not (`_taken_back`). A play that clears the delay early, by a credible write time, captions nothing
        until its own answer's field has cleared too (`PlayContext.settled`), since its score is that field's. A line
        that goes before a confirmed frame carried it is said to have gone unseen.
        """
        now = at.monotonic
        lines = live.lines
        taken = [_taken_back(shown, line) for line in lines]
        for line, gone in zip(lines, taken):
            if gone:
                self._gone(game, line, CaptionMiss.TAKEN_BACK, out)
        lines[:] = [line for line, gone in zip(lines, taken) if not gone]
        while len(lines) > 1 and not self._holding(lines[0], now):
            self._gone(game, lines.pop(0), CaptionMiss.TOO_LATE, out)
        if lines:
            newest = lines[-1]
            moved = _moved(shown, newest)
            if now >= newest.staged.hard_end or (moved and not self._holding(newest, now)):
                self._gone(game, lines.pop(), CaptionMiss.FIELD_MOVED if moved else CaptionMiss.TOO_LATE, out)
        if not lines:
            return None
        caption = lines[0]
        if now < caption.play.context.settled:
            return None  # its own answer's field is still in the delay: nothing may be read against it yet
        state = shown.value.state
        history = shown.arrival.received.monotonic > caption.play.answer  # beside a newer answer's field
        if stale or state.interval is not None or (not history and _score(state) != caption.play.score):
            return None
        return caption

    def _give_way(self, game: TeamGame, live: _Live, newer: _Play, now: MonotonicTime, out: _Pass) -> None:
        """Each must-show holding its place that ``newer`` has moved the game past, or ruled out, gives way
        (`_superseded`), so a held line never contradicts the field beside it."""
        kept: list[_Caption] = []
        for line in live.lines:
            why = _superseded(line.play, newer) if self._holding(line, now) else None
            if why is None:
                kept.append(line)
            else:
                self._gone(game, line, why, out)
        live.lines = kept

    def _gone(self, game: TeamGame, line: _Caption, why: CaptionMiss, out: _Pass) -> None:
        """A line leaves the card: said to have gone unseen, and why, when no confirmed frame ever carried it."""
        if line.shown is None:
            self._missed(game, line.play, why, out)

    def _holding(self, line: _Caption, now: MonotonicTime) -> bool:
        """Whether a line is a must-show still holding its place as of ``now`` (`_holds_until`)."""
        return line.must_show and now < self._holds_until(line)

    def _holds_until(self, line: _Caption) -> MonotonicTime:
        """Until when a must-show line holds its place: while it may still first go up, and once a confirmed frame
        has carried it, a turn of its card from then (`NflCardPolicy.must_show_hold`), within the same window."""
        window = line.staged.latest_start
        if line.shown is None:
            return window
        held = line.shown + self._policy.must_show_hold()
        return held if held < window else window

    def _line_changes(self, live: _Live) -> list[MonotonicTime]:
        """When a game's lines next change by themselves: the newest line's hard end (it has no start to miss), and
        when a must-show gives way to a line behind it, or to a field that moved on from it."""
        lines = live.lines
        if not lines:
            return []
        newest = lines[-1]
        instants = [newest.staged.hard_end]
        if len(lines) > 1:
            instants.append(self._holds_until(lines[0]))
        elif newest.must_show and live.shown is not None and _moved(live.shown, newest):
            instants.append(self._holds_until(newest))
        return instants

    # --- the final --------------------------------------------------------------------------------------------

    def _confirm_final(self, game: TeamGame, live: _Live, result: _Field, arrival: Arrival, at: ClockReading) -> None:
        """An answer that says the game is over: the first starts its reveal, and each is held through the delay, with
        its numbers. The game ended when it was first answered final, before a host's gap or after."""
        final = self._finals.get(game.id)
        if final is not None:
            final.answers.push(result, arrival, at)
            return
        answers: DelayedFeed[_Field] = DelayedFeed(self._guard)
        answers.push(result, arrival, at)
        seen = live.ended if live.ended is not None else arrival.received.utc
        strip = StripRotation(self._policy.final_strip_turn)
        self._finals[game.id] = _Final(answers, seen=seen, reveal=self._guard.pin(arrival, at), strip=strip)
        # The feed agrees with the schedule now, and the live card is held for the reveal.
        self._unconfirmed.pop(game.id, None)
        self._stale.pop(game.id, None)
        self._stale_marks.pop(game.id, None)
        self._answering.discard(game.id)
        self._current_until.pop(game.id, None)

    def _reveal_final(
        self, game: TeamGame, final: _Final, live: _Live, at: ClockReading, out: _Pass, *, surfaced: bool
    ) -> None:
        """Reveal the final card once its result clears the delay, or hold it while it can't yet. It names the play
        that decided it, when that play was offered: its own card airs first.

        A held final is reported as a live game's newer state is (`_surface_live`): only on a pass that cleared no
        state of its game (``surfaced``), and by the earliest release in the delay, a live state's while one waits.
        So the report reads the same whether what waits is the result or one more live state."""
        shown = final.answers.latest_eligible(at)
        if shown is None:
            if not surfaced and game.id not in out.held:
                out.held.add(game.id)
                out.releases.append((game.id, final.reveal))
            return
        decisive = [card for card in live.cards.values() if card.decisive]
        decided = decisive[-1] if decisive else None
        ended = GameEnd(final.seen, EndBasis.FIRST_SEEN)
        available = at.project(final.reveal)
        final.records = self._records.records(game, at.utc) if self._records is not None else None
        card = ScoreboardCard(
            id=CardId(f"{game.id}:final"),
            kind=CardKind.FINAL,
            contest=game,
            timing=DisplayTiming(
                available_at=available,
                min_display=self._policy.final_min_display,
                max_display=self._policy.final_max_display,
                expires_at=available + self._policy.postgame_window,
            ),
            priority=_NORMAL,
            layout_support=_LAYOUT,
            dedupe_key=DedupeKey(f"{game.id}:final"),
            payload=LiveFootballCardPayload(
                state=shown.value.state,
                decided_by=decided.play if decided else None,
                box=shown.value.box,
                panel=_strip_panel(final.strip, shown.value, at),
                records=_after(final.records, shown.value.state),
            ),
            replaces=DedupeKey(live.card) if live.card is not None else None,
            ended=ended,
            after=(DedupeKey(decided.key),) if decided is not None else (),
        )
        self._queue.ingest(card, at)
        final.key, final.live, final.decided = card.dedupe_key.raw, live, decided is not None
        out.finals.append(card.id)
        out.ends.append((card.id, ended))

    def _drain(self, game: TeamGame, final: _Final, readings: list[NflReading], at: ClockReading, out: _Pass) -> None:
        """A revealed final, while its feed drains: each later final answer, and the plays it brings, through the
        delay. A deciding play updates the final; a different result corrects it."""
        live = final.live
        assert live is not None  # a revealed final keeps its game's plays
        for reading in readings:
            snapshot = reading.snapshot
            state = snapshot.state
            if snapshot.rejected or snapshot.phase is not NflPhase.POST or state is None:
                continue  # a held row, or a live answer after the final, changes nothing
            arrival = Arrival(received=reading.arrived, as_of=snapshot.observed_at)
            final.answers.push(_Field(state, box=snapshot.box), arrival, at)
            context = PlayContext(live.last, state, self._guard.pin(arrival, at))
            self._offer_plays(game, live, snapshot.events, _field_of(state), arrival, at, context)
        for held in live.plays.release(at):
            live.awaiting.add(held.value.context.settled, _ReleasedPlay(game, held.value, held.release))
        for released in live.awaiting.ready(at.monotonic):
            self._decided(game, final, released, at, out)
        self._correct_final(final, at, out)
        self._final_caption(game, final, at, out)
        self._final_strip(final, at, out)

    def _decided(self, game: TeamGame, final: _Final, released: _ReleasedPlay, at: ClockReading, out: _Pass) -> None:
        """A play the drain brought, once the answer after it has cleared too: if it decided the game, it updates the
        revealed final once, as its caption and the play that decided it; one that can't is dropped, said so. Nothing
        else the drain brings is told: the game is over, and none of it is offered."""
        play = released.play
        context = play.context
        classification = classify_football_event(play.event, before=context.before, after=context.after)
        if classification.event_class is not InterruptClass.DECISIVE_LATE_WINNER:
            return
        assert final.key is not None
        card = self._queue.card(final.key)
        if card is None:
            self._missed(game, play, CaptionMiss.FINAL_OVER, out)
            return
        if final.decided:
            self._missed(game, play, CaptionMiss.FINAL_DECIDED, out)
            return
        caption = self._caption_of(play, released.eligible)
        final.caption, final.decided = caption, True
        payload = replace(card.payload, last_play=play.event.summary, caption=caption.staged, decided_by=play.ref)
        self._queue.ingest(replace(card, payload=payload), at)
        out.ingested.append(card.id)

    def _correct_final(self, final: _Final, at: ClockReading, out: _Pass) -> None:
        """A revealed final: a later final answer with a different result corrects the card once it clears the
        delay, while the card's own window lasts."""
        assert final.key is not None
        card = self._queue.card(final.key)
        if card is None:
            return  # its window is over: a correction doesn't bring it back
        newest = final.answers.latest_eligible(at)
        if newest is None:
            return
        shown: FootballGameState = card.payload.state
        result = newest.value
        if _result(result.state) != _result(shown):
            payload = replace(
                card.payload,
                state=result.state,
                box=result.box,
                panel=_strip_panel(final.strip, result, at),
                records=_after(final.records, result.state),
            )
            self._queue.ingest(replace(card, payload=payload), at)
            out.corrections.append(card.id)

    def _final_caption(self, game: TeamGame, final: _Final, at: ClockReading, out: _Pass) -> None:
        """A revealed final's caption, from the drain: gone at its hard end, once a correction leaves its score
        behind, or at its latest start (said so) when no confirmed frame has carried it."""
        caption = final.caption
        if caption is None:
            return
        assert final.key is not None
        card = self._queue.card(final.key)
        now = at.monotonic
        late = not caption.started and now >= caption.staged.latest_start
        if card is None:
            final.caption = None
            return
        if not late and now < caption.staged.hard_end and _score(card.payload.state) == caption.play.score:
            return
        final.caption = None
        if late:
            self._missed(game, caption.play, CaptionMiss.TOO_LATE, out)
        self._queue.ingest(replace(card, payload=replace(card.payload, last_play=None, caption=None)), at)

    def _final_strip(self, final: _Final, at: ClockReading, out: _Pass) -> None:
        """A revealed final's strip: the next panel once the one up has had its turn, as a live card's."""
        assert final.key is not None
        card = self._queue.card(final.key)
        if card is None:
            return
        payload: LiveFootballCardPayload = card.payload
        panel = final.strip.panel(at.monotonic, strip_panels(payload.state, payload.box))
        if panel is not payload.panel:
            self._queue.ingest(replace(card, payload=replace(payload, panel=panel)), at)
            out.ingested.append(card.id)

    # --- staleness ------------------------------------------------------------------------------------------

    def _note_staleness(self, game: TeamGame, at: ClockReading, out: _Pass) -> None:
        """Whether a game's live card is current as of ``at``, and if not, since when.

        It stops being current when its answers stop being (`_count`), at once when it has no answer at all, or, for
        a game the schedule calls final, `confirm_within` after the schedule first said so while its feed hasn't, and
        no sooner than that word clears the delay (`_unconfirmed_by`).
        A stale game whose answers are current again is answering: it's current once a state its feed observed since
        clears the delay (`_recover`).
        """
        currency = self._currency.get(game.id)
        points: list[tuple[MonotonicTime, str]] = []
        if currency is None:
            out.skipped.append(f"{game.id}: no answer yet")
            points.append((at.monotonic, ""))  # reported as skipped
            self._current_until.pop(game.id, None)
        else:
            until = self._current_until[game.id] = self._current_until_of(currency)
            if until <= at.monotonic:
                points.append((until, "its feed's newest answer is out of date"))
        unconfirmed = self._unconfirmed.get(game.id)
        if unconfirmed is not None and self._unconfirmed_by(unconfirmed) <= at.monotonic:
            points.append((self._unconfirmed_by(unconfirmed), "the schedule says final, and its feed doesn't"))
        if not points:
            if game.id in self._stale:
                self._answering.add(game.id)
            return
        self._answering.discard(game.id)
        point, why = min(points, key=lambda candidate: candidate[0])
        since = self._stale.get(game.id)
        if since is not None and since <= point:
            return
        self._stale[game.id] = point
        self._stale_marks.setdefault(game.id, currency.mark if currency is not None else None)  # as it went stale
        if since is None and why:
            out.warnings.append(f"{game.id}: stale: {why}")

    def _count(self, game_id: LeagueScopedId, reading: NflReading) -> None:
        """Note how current an answer makes its game's field, and keep it as the game's newest answer. One its feed
        observed after the newest time it had moves the mark, and counts from its arrival; one that repeats that time
        counts from its own while the mark has stood still no longer than an answer counts for (`_span`), and not
        after, so a feed that has stopped observing the game goes stale on time however often it answers. A held row
        is the newest answer again (`NflLiveSnapshot.rejected`): a repeat. Any other counts for nothing.

        A step back of the feed's clock, once borne out, starts a new epoch (`ClockVerdict`): the times before it say
        nothing of the times after, so the mark starts over from the answer that bore it out, and a card that went
        stale before it comes back by what arrives after it went stale (`_observed_since`). Until the feed gives a
        time, an answer counts from its arrival only when it moves the game on from the last that did (`_progressed`),
        so a feed whose answers never change goes stale a span after the last that moved it."""
        snapshot = reading.snapshot
        observed, arrived, epoch = snapshot.observed_at, reading.arrived.monotonic, snapshot.clock.epoch
        currency = self._currency.get(game_id)
        if currency is None or currency.epoch != epoch:
            self._currency[game_id] = _Currency(observed, arrived, reading, reading, epoch)
            if game_id in self._stale_marks:
                self._stale_marks[game_id] = None  # its old times say nothing now: it comes back by arrival
            return
        currency.newest = reading
        if observed is not None and (currency.mark is None or observed > currency.mark):
            currency.mark, currency.moved, currency.counted = observed, arrived, reading
        elif observed is None and currency.mark is None:
            if _progressed(reading, currency.counted):
                currency.moved, currency.counted = arrived, reading
        elif observed == currency.mark and arrived.since(currency.moved) <= self._span(reading):
            currency.counted = reading

    def _span(self, reading: NflReading) -> timedelta:
        """How long an answer counts as current: its stated span, or two of the cadence it recommends."""
        span = reading.current_for
        if span is None:
            span = reading.snapshot.poll_every.as_timedelta() * self._policy.current_cadences
        return span

    def _current_until_of(self, currency: _Currency) -> MonotonicTime:
        """When a game's answers stop being current: the span of the newest that counts from its arrival (`_span`);
        through a halftime hold, not before the break the newest answer names is over and that span again. The board
        holds its own reads through the break, so the feed's clock standing still then is no sign of anything."""
        counted, newest = currency.counted, currency.newest
        until = counted.arrived.monotonic + self._span(counted)
        ends = newest.snapshot.break_ends_at
        if ends is not None:
            until = max(until, newest.arrived.monotonic + (ends - newest.arrived.utc) + self._span(newest))
        return until

    def _enforce_staleness(self, game_id: LeagueScopedId, live: _Live, at: ClockReading) -> None:
        """A game whose live card isn't current: the card is marked stale, and comes down `stale_for` after."""
        since = self._stale.get(game_id)
        if self._woken_field(game_id, live):  # its field is from before the host's gap: stale since the gap
            since = self._stale[game_id] = self._woke if since is None else min(since, self._woke)
            self._stale_marks.setdefault(game_id, None)  # an answer since the gap brings it back, by its arrival
        if since is None or live.card is None:
            return
        if at.monotonic.since(since) >= self._policy.stale_for:
            self._queue.remove(live.card)
            live.card, live.shown, live.lines = None, None, []
            return
        card = self._queue.card(live.card)
        if card is not None and card.stale_since is None:
            self._queue.ingest(replace(card, stale_since=at.project(since)), at)

    # --- teardown ---------------------------------------------------------------------------------------------

    def _drop(self, out: _Pass) -> tuple[LeagueScopedId, ...]:
        """Drop what the games this pass left behind; return the games whose live card came down.

        A game no longer upcoming loses its pregame card and its records. A game no longer carded live (its final
        revealed, or it left the live and final phases) loses its live card and what was kept for it; one that left
        with no final revealed loses its plays' own cards too. A game no longer over by its schedule or its feed (it
        left the slate) loses its final too.
        """
        for game_id in set(self._pregames) - out.upcoming:
            self._queue.remove(self._pregames.pop(game_id).key)
            self._frozen.pop(game_id, None)
        removed: list[LeagueScopedId] = []
        for game_id in set(self._live) - out.carding:
            live = self._live.pop(game_id)
            if live.card is not None:
                self._queue.remove(live.card)
                removed.append(game_id)
            final = self._finals.get(game_id)
            if final is None or final.live is not live:
                self._forget_plays(live)
        for game_id in set(self._finals) - out.over:
            final = self._finals.pop(game_id)
            if final.key is not None:
                self._queue.remove(final.key)
            if final.live is not None:
                self._forget_plays(final.live)
        for game_id in set(self._unconfirmed) - out.over:
            del self._unconfirmed[game_id]
        for game_id in set(self._stale) - out.carding:
            del self._stale[game_id], self._stale_marks[game_id]
        self._answering &= set(self._stale)
        for game_id in set(self._current_until) - out.carding:
            del self._current_until[game_id]
        for game_id in set(self._currency) - out.carding:
            del self._currency[game_id]
        return tuple(sorted(removed, key=str))

    def _forget_plays(self, live: _Live) -> None:
        """A game's plays leave the board: their own cards come down, and their offers are withdrawn."""
        for moment, card in live.cards.items():
            self._queue.remove(card.key)
            self._offers.withdraw(PromotionKey(live.game.id, moment))
        live.cards.clear()

    # --- what the board's policy reads --------------------------------------------------------------------------

    def _policy_view(self, at: ClockReading) -> PolicyView:
        """What the board's policy may read after this pass: each game carded live, from its newest released state,
        and the offers whose cards are staged."""
        games: dict[LeagueScopedId, GameFacts] = {}
        for game_id, live in self._live.items():
            live.breaks.release(at)
            if live.card is None:
                continue
            assert live.shown is not None  # a staged card shows the newest released state
            shown = live.shown.value
            red_zone = None
            if self._red_zone is not None:
                red_zone = self._red_zone.measure(
                    live.game, generation=live.generation, state=shown.state, receiver=shown.receiver
                )
            games[game_id] = GameFacts(
                game=live.game,
                leverage=football_proxy(shown.state),
                fresh=game_id not in self._stale,
                breaks=live.breaks.breaks,
                action=live.breaks.action,
                red_zone=red_zone,
            )
        offers = self._offers.current(at.monotonic, lambda card: self._queue.card(card.raw) is not None)
        return PolicyView(MappingProxyType(games), offers)

    # --- cards ------------------------------------------------------------------------------------------------

    def _caption_of(self, play: _Play, release: MonotonicTime) -> _Caption:
        """``play`` staged as a caption from its ``release``, with its bounds."""
        return self._staged(play, release, self._policy.caption_bounds(play.event.major))

    def _line_of(self, play: _Play, release: MonotonicTime, *, must_show: bool) -> _Caption:
        """``play`` staged as the live card's line from its ``release``, with its bounds; ``must_show`` holds its
        place until shown."""
        line = self._staged(play, release, self._policy.line_bounds())
        line.must_show = must_show
        return line

    @staticmethod
    def _staged(play: _Play, release: MonotonicTime, bounds: tuple[timedelta, timedelta]) -> _Caption:
        start_within, hard_end = bounds
        staged = StagedCaption(play=play.ref, latest_start=release + start_within, hard_end=release + hard_end)
        return _Caption(play, staged)

    def _live_card(
        self,
        game: TeamGame,
        shown: _Field,
        caption: _Caption | None,
        meter: WinProbability | None,
        panel: StripPanel | None,
        at: ClockReading,
    ) -> ScoreboardCard[LiveFootballCardPayload]:
        """A live card for ``game`` showing ``shown``, ``caption``, ``meter`` and the strip's ``panel``, its halftime
        counting down on the viewer's clock."""
        ends = shown.break_ends_at
        lag = self._guard.policy.broadcast_lag.as_timedelta()
        key = _live_key(game)
        return ScoreboardCard(
            id=CardId(key),
            kind=CardKind.LIVE_GAME,
            contest=game,
            timing=DisplayTiming(
                available_at=at.utc,
                min_display=self._policy.live_min_display,
                max_display=self._policy.live_max_display,
            ),
            priority=self._priority(game),
            layout_support=_LAYOUT,
            dedupe_key=DedupeKey(key),
            payload=LiveFootballCardPayload(
                state=shown.state,
                last_play=caption.play.event.summary if caption is not None else None,
                break_ends_at=ends + lag if ends is not None else None,
                caption=caption.staged if caption is not None else None,
                win_probability=meter,
                box=shown.box,
                panel=panel,
            ),
        )

    def _play_card(
        self, game: TeamGame, play: _Play, eligible: MonotonicTime, at: ClockReading
    ) -> ScoreboardCard[LiveFootballCardPayload]:
        """An offered play's own card, fixed for its revision: the field its answer showed, with the play as its
        caption, from the play's release for as long as its offer stands."""
        after = play.context.after
        assert after is not None  # its class read the state after it
        key = _play_key(game, play)
        available = at.project(eligible)
        return ScoreboardCard(
            id=CardId(key),
            kind=CardKind.BIG_PLAY,
            contest=game,
            timing=DisplayTiming(
                available_at=available,
                min_display=self._policy.play_min_display,
                max_display=self._policy.play_max_display,
                expires_at=available + self._policy.play_window,
            ),
            priority=self._priority(game),
            layout_support=_LAYOUT,
            dedupe_key=DedupeKey(key),
            payload=LiveFootballCardPayload(
                state=after, last_play=play.event.summary, caption=self._caption_of(play, eligible).staged
            ),
        )

    def _lagged(self, arrived: ClockReading) -> ClockReading:
        """`NflCardPolicy.meter_lag` before an answer that arrived at ``arrived``: the market's newest reading by then
        can't know of a play the answer doesn't."""
        lag = self._policy.meter_lag
        return ClockReading(arrived.utc - lag, arrived.monotonic + -lag)

    def _swing(self, game: TeamGame, context: PlayContext[FootballGameState]) -> float | None:
        """How far the market moved across a play (`win_swing`): from its reading the lag before the answer before the
        play's, to its reading the lag before the play's own answer, as the meter reads each. None without both."""
        if context.before_arrived is None or context.after_arrived is None:
            return None
        before = self._feeds.win_probability(game, self._lagged(context.before_arrived))
        after = self._feeds.win_probability(game, self._lagged(context.after_arrived))
        return win_swing(before.value if before is not None else None, after.value if after is not None else None)

    def _meter(self) -> GameMeter:
        """A game's meter, its reading standing until it's `NflCardPolicy.meter_max_age` older than the lag on the
        broadcast's clock."""
        delay = self._guard.policy.broadcast_lag.as_timedelta()
        return GameMeter(delay + self._policy.meter_lag + self._policy.meter_max_age)

    def _priority(self, game: TeamGame) -> CardPriority:
        """The favorite band for a game with one of NFL's favorites in it, naming the better-ranked; else normal."""
        rank = self._favorites.of(game)
        if rank is None:
            return _NORMAL
        leader = game.away if self._favorites.rank(game.away) == rank else game.home
        return CardPriority(
            band=DisplayPriority.FAVORITE,
            score=_FAVORITE_SCORE,
            reasons=(f"favorite #{rank} {leader.abbreviation}",),
        )

    # --- a host's interruption ---------------------------------------------------------------------------------

    def interrupted(self, interruption: Interruption) -> None:
        """The host slept or stalled (`BOARD_POLICY.md` §6, "Wake or output loss": a complete fresh reading is
        required): what the pipeline held from before the gap is history. Each live game's states, plays and break
        evidence still in the delay go, with its caption and the offers waiting; its next answer's plays are set
        aside, as a first answer's are, so a batch the gap held back can't caption or promote; and the field its card
        shows, released before the gap, is drawn stale from the gap's end (coming down `stale_for` later) until a
        state answered after it clears the delay. Its meter's reading goes too. (An output loss is the display's: the
        loop tells the pipelines only of a host's gap.)

        A final not yet shown goes too: its game is live again, and its final reveals only from a final answer after
        the gap, the full delay later (still ordered by when its game was first answered final). A final already
        shown stands; a later final answer, or a play the drain brought, still in the delay goes, and so do the plays
        in its next answer, as a live game's do. The feeds are asked to read each game whose final answer went
        (`NflFeeds.read_again`)."""
        self._guard.distrust(interruption.after)  # what a wake admits waits its full delay until the clock settles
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
            drained = final.live
            assert drained is not None  # a revealed final keeps its game's plays
            drained.plays, drained.awaiting = DelayedEventStream(self._guard), AwaitingSuccessor()
            drained.primed = False  # its next answer's plays are history, as a live game's are
            final.strip.reset()
        for game_id, live in self._live.items():
            self._forget_plays(live)  # a play's own card from before the gap is history, as its offer is
            live.states, live.plays = DelayedFeed(self._guard), DelayedEventStream(self._guard)
            live.breaks = ReleasedBreaks(self._guard)
            live.primed, live.last, live.last_arrived, live.lines = False, None, None, []
            live.awaiting, live.meter = AwaitingSuccessor(), self._meter()
            live.strip.reset()
            self._woken[game_id] = live.shown
        self._offers = StandingOffers()
        with self._lock:
            self._presented.clear()  # a confirmation from before the gap starts nothing after it
            self._strips_shown.clear()
        self._feeds.read_again(again)

    def _woken_field(self, game_id: LeagueScopedId, live: _Live) -> bool:
        """Whether a game's card still shows the field it showed when the host's gap ended."""
        if game_id not in self._woken:
            return False
        if live.shown is self._woken[game_id]:
            return True
        del self._woken[game_id]  # a field released since: current again, as its answers say
        return False

    @staticmethod
    def _missed(game: TeamGame, play: _Play, why: CaptionMiss, out: _Pass) -> None:
        """A staged entry that never aired, said by our own label: never the feed's words."""
        revision = f" r{play.revision}" if play.revision else ""
        out.skipped.append(f"{game.id}: {play.event.label}{revision} unseen ({why.value})")


def _play_key(game: TeamGame, play: _Play) -> str:
    """The dedupe key of a play's own card: its game, the play it's about, and the revision."""
    return f"{game.id}:play:{play.moment.play}:r{play.revision}"


def _swung(plays: Iterable[_ReleasedPlay]) -> set[str]:
    """Of the plays settled together, the one each answer's market swing is put down to, by its key: the answer's
    first score, turnover or ruling, else its last play (`SWING_KINDS`). The readings either side of an answer span
    every play it brought, so the swing is one play's, and the big one is likeliest to have made it."""
    answers: dict[MonotonicTime, list[FootballEvent]] = {}
    for released in plays:
        if released.play.event.kind in SWING_KINDS:
            answers.setdefault(released.play.answer, []).append(released.play.event)
    return {next((event for event in events if event.major), events[-1]).key for events in answers.values()}


def _bounds(caption: _Caption | None) -> list[MonotonicTime]:
    """When a final's staged caption next changes by itself: its latest start while it hasn't started, and its hard
    end."""
    if caption is None:
        return []
    staged = caption.staged
    return [staged.hard_end] if caption.started else [staged.latest_start, staged.hard_end]


def _superseded(held: _Play, newer: _Play) -> CaptionMiss | None:
    """Why a newer play ends a held line's place, or None while the field still reflects it: a score's once a newer
    score is out (its own try is no score of its own), and a turnover's once the ball has changed hands again (a punt,
    a kickoff after a score, another turnover). A must-show that put points up is a score, a defense's touchdown too;
    every other is a turnover. A ruling held only for overturning a call already shown (`_must_show`) leaves neither,
    and gives way to either. A ruling on the held play itself ends it only if it changed the call (`_rules_on`)."""
    if newer.order < held.order:
        return None
    if _rules_on(newer, held):
        return CaptionMiss.RULED_OUT if _standing(newer.event) != _standing(held.event) else None
    event = newer.event
    if event.scored and (held.event.scored or not held.event.must_show):
        return CaptionMiss.NEWER_SCORE
    if held.event.scored:
        return None
    return CaptionMiss.HANDS_CHANGED if event.changes_hands else None


def _must_show(live: _Live, play: _Play) -> bool:
    """Whether a play's line holds its place until shown: a must-show (`FootballEvent.must_show`), or a ruling that
    changes a call a confirmed frame already showed, so the panel shows the correction too."""
    aired = live.aired.get(play.moment.play)
    corrects = aired is not None and _rules_on(play, aired) and _standing(play.event) != _standing(aired.event)
    return play.event.must_show or corrects


def _air(live: _Live, play: _Play) -> None:
    """A confirmed frame showed ``play``'s line: if it's a call (the play, or a ruling on it), it's the call the panel
    last showed for its play. A try is no call of its own: its touchdown's stands."""
    if play.event.kind in _CALLS:
        live.aired[play.moment.play] = play


def _rules_on(newer: _Play, held: _Play) -> bool:
    """Whether ``newer`` is a ruling on ``held``'s own play: a review of the same play, at a newer revision. A try
    shares its touchdown's play and revision, and is no ruling."""
    return (
        newer.event.kind is FootballEventKind.REVIEW and newer.moment == held.moment and newer.revision > held.revision
    )


def _standing(event: FootballEvent) -> tuple[bool, bool, bool]:
    """What a play stands as, for whether a ruling changed the call: whether it scored, gave the ball over, and was a
    score or a turnover at all (`FootballEvent.must_show`)."""
    return event.scored, event.changes_hands, event.scored_or_turned_over


def _taken_back(shown: Held[_Field], line: _Caption) -> bool:
    """Whether a newer answer's field than the one a line's play left has less on either side than that answer's
    score. A score falls only through a correction, which may have taken the line's own play back."""
    own, state = line.play.score, shown.value.state
    newer = shown.arrival.received.monotonic > line.play.answer
    return own is not None and newer and (state.away_score < own[0] or state.home_score < own[1])


def _moved(shown: Held[_Field], line: _Caption) -> bool:
    """Whether a newer answer's field than the one a line's play left has moved on from it."""
    return shown.arrival.received.monotonic > line.play.answer and _field_of(shown.value.state) != line.play.field


_STRIP_KINDS = frozenset({CardKind.LIVE_GAME, CardKind.FINAL})  # the cards whose strip turns through the panels


def _strip_panel(strip: StripRotation, shown: _Field, at: ClockReading) -> StripPanel | None:
    """The panel a card's strip shows beside ``shown`` as of ``at``: live, at a break or at the final, one rule picks
    the panels (`strip_panels`) and one rotation times them."""
    return strip.panel(at.monotonic, strip_panels(shown.state, shown.box))


def _after(records: RegularSeasonRecords | None, state: FootballGameState) -> BySide[FootballRecord | None] | None:
    """A final's records with its result counted in; None with none counted."""
    return records.after(state.away_score, state.home_score) if records is not None else None


def _field_of(state: FootballGameState) -> tuple[object, ...]:
    """What the field shows: the score, the period or break, and the next snap, or over halftime who receives the
    second half's kickoff. The clock alone doesn't count."""
    return (
        state.period,
        state.interval,
        state.away_score,
        state.home_score,
        state.possession,
        state.down,
        state.distance,
        state.yards_to_goal,
        state.set_piece,
        state.receiving,
    )


def _live_key(game: TeamGame) -> str:
    """A game's live card's id and dedupe key."""
    return f"{game.id}:live"


def _progressed(reading: NflReading, over: NflReading) -> bool:
    """Whether an answer with no time moves its game on from ``over``, the last that did: it brings plays, or a field
    that differs without stepping the game's time back (an earlier period, or more on the same period's clock). A copy
    from before ``over`` doesn't, nor does the same answer again."""
    if reading.snapshot.events:
        return True
    state, then = reading.snapshot.state, over.snapshot.state
    if state is None or then is None:
        return state is not None and then is None  # kicked off
    back = state.period < then.period or (state.period == then.period and state.clock_seconds > then.clock_seconds)
    return state != then and not back


def _score(state: FootballGameState) -> tuple[int, int]:
    return state.away_score, state.home_score


def _noted(game: LeagueScopedId, notes: Iterable[FeedNote]) -> list[str]:
    """An answer's notes as warning lines, in our own words alone: a line a kind, with how many there were and what
    each was about. The feed's own words never go into one."""
    kinds: dict[FeedNoteKind, list[FeedNote]] = {}
    for note in notes:
        kinds.setdefault(note.kind, []).append(note)
    lines = []
    for kind, noted in kinds.items():
        count = f" x{len(noted)}" if len(noted) > 1 else ""
        said = "; ".join(dict.fromkeys(part for note in noted for part in note.ours))
        lines.append(f"{game}: {kind.value}{count}" + (f": {said}" if said else ""))
    return lines


def _result(state: FootballGameState) -> tuple[int, int, int]:
    """What a final card says the result was: the score, and the period it ended in (overtime or not)."""
    return state.away_score, state.home_score, state.period
