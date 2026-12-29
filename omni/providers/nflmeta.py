"""NFLMeta's live scores, for a followed game or a slate of games, put into the board's football types.

NFLMeta re-publishes each game's scoreboard about every ten seconds and says so in its response, so the
provider is polled at that pace. Each poll is one request against a monthly quota, which is what the
halftime hold is for: the first time a game reaches halftime, the provider marks the moment, and once the
half's plays are in it makes no request until `HALFTIME_HOLD` after it, answering with what it last saw.

The scoreboard moves first. The play behind it lands in the play-change feed about ten seconds later,
and the scoreboard says when by matching that play (`PlaySyncStatus.MATCHED`), which is when the feed is
read (or on every poll, with `PlayFeedPace.EVERY_POLL`, for a plan whose quota allows it). A matched
scoreboard that changes with no new play behind it (a review moving the ball back, the try after a
touchdown) means a correction is on its way, so the feed is watched for a short while. A matched play
that a complete read doesn't have yet is read for again, for up to `MISMATCH_RETRY`. The feed carries no
timeouts and no win probability; timeouts and challenges come from the play text (`PlayLedger`), and the
meter from elsewhere.

**The down line.** The scoreboard's line (``situation``) is the next snap's: its side, down and distance, and its spot
when NFLMeta could parse one from the line's words (a down stands without it, `_read_line`). A score that posts while
the line stands still leaves the line behind: it's from before the score, and it's held until the feed writes a new
one. A touchdown's try belongs to its touchdown, so a try whose point posts after the kickoff's line leaves that line
standing (`_left_behind`). While no down stands, the plays put a kickoff in its place when one is next
(`PlayLedger.kickoff_call`), until the scoreboard has posted a down for the receiving side since the score or the
period's start: the kickoff is done then, whatever the plays haven't caught up with (`_kickoff_passed`). A try the
plays owe, the 1st and 10 a kickoff leaves, and a spot from a kick's words defer to a down line the provider takes in
the same way (`_with_plays`). Each answer says what its field rests on (`NflLiveSnapshot.basis`).

**The clock.** The scoreboard's clock is the one at the snap of the play it last posted (``play_sync``), beside the
next snap's line. After a play that stopped the clock (an incompletion, late out of bounds), it shows where the play
before it left the clock, a play behind the line. No column carries a play's end: the feed names where a stopped clock
stands only in a row it writes after the play, a club's timeout ("Timeout #2 by CIN at 01:46") or a row led by its
clock tag ("(1:46)": a pre-snap foul, the next snap ahead of the scoreboard). So the newest such row in the period,
after the play the scoreboard posted, stands for the clock (`_newest_clock`): placed by the match's number, never at a
break. With no row after the play, the clock waits for the next snap's: nothing the feed sends sooner reads it.

Breaks drain the feed too:
- **Halftime**, until the half's last play is in, for up to `HALFTIME_GRACE`. A board that starts
  mid-break drains too, when its first read of the game didn't finish. The hold runs from the break's
  onset (when the half ended, as near as the provider can tell), not from when the drain finished.
- **The final**, for `FINAL_DRAIN`, ending with one last read at or after its end. Each answer while
  it drains says how long is left (`NflLiveSnapshot.drain_left`), so the asker can keep to the live pace
  and ask on the boundary, however slowly NFLMeta says to poll a finished game. If that last read leaves
  the plays short of the game's end (it didn't finish, or the feed never wrote the end), the gap is
  noted (`FeedNoteKind.FINAL_INCOMPLETE`), and the game settles anyway. A score no play accounts for is
  shown from the scoreboard on that read, since nothing is read after it.

**The try's kind.** The board names a try by its kind only when a fresh down line places it. So while a touchdown's try
is owed, each answer classes what its down line says of the kind, part by part (`TryLine`), and the answer the try
settles with carries those classes beside the kind it turned out to be (`NflLiveSnapshot.tries`, `_watch_try`), for a
log to count whether the line ever tells it.

A row the game's feed clock can't place at or after the newest taken for its game (`FeedClock`, by ``observed_at``)
answers as if its poll hadn't happened: the last answer, no events, and a note saying why (`NflLiveSnapshot.rejected`).
It feeds nothing, and the play feed isn't read, so the next poll reads on from where the last left off. A row behind
the newest by no more than `LATE_COPY_SPAN` is a late copy (`FeedNoteKind.OLDER_ANSWER`), and one with no time can't
be placed at all (`UNTIMED_ANSWER`). One further behind may be the feed's clock gone back, or one stray cached row, so
it's held as a suspect (`SUSPECT_CLOCK`): the clock is taken to have gone back only once the row after it bears it
out with its game as far on as the newest's (no earlier period, neither score lower), and a row back on the newest's
own clock ends the suspicion. A repeat (as old as the newest) is taken, and so is every row until one with a time has
been. Each answer carries the clock's verdict on its row (`ClockVerdict`): where it placed it, and the epoch it reads
it in, which a step back of the clock starts anew, so the plan and the board's currency go by the same clock.

Each poll is given the clock's two readings. Instants are dated on the wall clock: the break's onset
(for its countdown), when the feed wrote a play, an injury's report. Spans run on the monotonic clock:
the halftime hold and its grace, the final's drain, the correction watch, the mismatch re-reads and the
score backstop. So a wall-clock step neither stops nor stretches any of them.

A read of the feed keeps what it got: each page that arrives is kept, the place in the feed moves only
past what was kept, and a read that fails partway carries on from there at the next poll. Only plays
that were read and kept count toward being caught up.

Each entry a play brings is dated by when the feed wrote it (`FootballEvent.written_at`): the one change to that
play in the read that brought it, which is the revision the entry announces. A correction (a ruling, a try) is
dated by the change that carried it, not by the play it corrects. A play the read brings more than one change of (a
snap and its try, or a score revision, read together) can't say which write the entry stands for: it stays undated,
and waits the full delay from its receipt. That's how a board tells a play that reached it late, and never releases
a later revision early on its snap's time.

**Slate reads** list several games in one live-scores request, with no plays (`NflSlate`):
- `day_list`, unfiltered: every game NFLMeta lists for the day, finals and games not yet started included. It
  bills each game and each of its injury entries, so a board reads it once a day, for the games' ids.
- `live_scores`, the listed games in progress (``phase=in``, halftime included), by id: a game not started or
  already final isn't listed, and bills nothing.
- `scoreboard`, one game by its id: a game's last read once it has left the games in progress.

Each gives a `NflLiveSnapshot` per game it could read, with no events and nothing proven about the plays; a final
is settled, since nothing is left to ask. NFLMeta files a game under its kickoff's date in the league's own time
zone (`SCHEDULE_TIMEZONE`).

Raw JSON stays in this module: what leaves it is a `NflLiveSnapshot`, or a `NflSlate` of them.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo

from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import GameStatus, HomeAway, League, SeasonStage, StrEnumMixin
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.time import DurationSeconds
from omni.domain import rules
from omni.domain.contest import TeamGame
from omni.domain.coverage import CoverageMap, FieldCoverage
from omni.domain.football import (
    FootballField,
    FootballGameState,
    FootballInterval,
    PlaySummary,
    PlayTone,
    SetPiece,
    other_side,
)
from omni.domain.football_basis import (
    FieldBasis,
    KickoffReason,
    LineBasis,
    LineGap,
    PlaysBasis,
    ScorePosting,
    SettledTry,
    TryBall,
    TryDown,
    TryKind,
    TryLine,
    TryOutcome,
    TryTold,
    TryWords,
    TryYards,
)
from omni.domain.football_box import FootballBox
from omni.events.football import (
    ConversionResult,
    EntryLabel,
    FieldGoalResult,
    FootballEvent,
    FootballEventKind,
    FootballPlay,
    FootballPlayType,
)
from omni.events.football_ledger import KickoffCall, PendingTry, PlayLedger
from omni.models.states import HalfReceiver, ReceiverBasis
from omni.providers.base import ProviderError
from omni.providers.nfl_teams import NflTeamRegistry, canonical_abbreviation

__all__ = [
    "CORRECTION_WATCH",
    "DEFAULT_POLL",
    "FINAL_DRAIN",
    "HALFTIME_GRACE",
    "HALFTIME_HOLD",
    "INJURY_NEWS",
    "LATE_COPY_SPAN",
    "MAX_GAME_IDS",
    "MISMATCH_RETRY",
    "NFLMETA_SOURCE",
    "SCHEDULE_TIMEZONE",
    "ClockPlace",
    "ClockVerdict",
    "FeedClock",
    "FeedNote",
    "FeedNoteKind",
    "GameMark",
    "InjuryStatus",
    "NflLiveSnapshot",
    "NflMetaFetcher",
    "NflMetaLiveProvider",
    "NflPhase",
    "NflSlate",
    "PlayFeedPace",
    "PlaySyncStatus",
    "SCORE_BACKSTOP",
]

NFLMETA_SOURCE = SourceRef("nflmeta")
SCHEDULE_TIMEZONE = ZoneInfo("America/New_York")  # the league's own: a game is filed under its kickoff's date here
MAX_GAME_IDS = 100  # the most games one live-scores read may name
HALFTIME_HOLD = timedelta(minutes=13)  # no requests until this long after a game's halftime began
HALFTIME_GRACE = timedelta(seconds=30)  # the hold waits up to this long for the half's last play to land
FINAL_DRAIN = timedelta(minutes=2)  # after the final, the feed is still read this long for its last plays and fixes
CORRECTION_WATCH = timedelta(seconds=45)  # how long to keep reading the play feed for an expected correction
MISMATCH_RETRY = timedelta(seconds=30)  # how long to re-read for a matched play the feed doesn't have yet
SCORE_BACKSTOP = timedelta(minutes=2)  # a score no play accounts for is shown from the scoreboard after this
LATE_COPY_SPAN = timedelta(minutes=2)  # a row further behind the newest taken is held until the next bears it out
INJURY_NEWS = timedelta(minutes=10)  # a board starting up still announces an injury this recent
DEFAULT_POLL = DurationSeconds(10)  # NFLMeta's own recommended pace, used until a response says otherwise
_PLAY_PAGE = 100
_CATCH_UP_PAGES = 30  # a first look reads the whole game so far, corrections and all
_MAX_PLAY_PAGES = 5  # a whole game's plays fit in three pages; past five something is looping
_REJECTED_CURSOR = frozenset({400, 410})  # the feed's answers for a place in it that's malformed or gone
_REGULAR_SEASON_WEEKS = 18  # a later week is the postseason, whose overtime has its own timeouts

# How the provider reads the API: a path and its query, to the parsed response.
NflMetaFetcher = Callable[[str, Mapping[str, str | int]], Any]


class NflPhase(StrEnumMixin, str, Enum):
    """Where a game is in its day, as NFLMeta names it."""

    PRE = "pre"
    IN = "in"
    POST = "post"


class PlaySyncStatus(StrEnumMixin, str, Enum):
    """Whether the scoreboard's latest play has its row in the play feed yet.

    Only `MATCHED` says anything about the plays: `UNKNOWN` is a scoreboard with no play to point at
    (before kickoff, after the final) and `STALE` one that can't be taken as current.
    """

    MATCHED = "matched"
    AWAITING_PLAY = "awaiting_play"
    STALE = "stale"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: object) -> PlaySyncStatus:
        return cls.UNKNOWN


class PlayFeedPace(StrEnumMixin, str, Enum):
    """When the play feed is read: when the scoreboard points at a new play, or on every poll.

    Every poll finds a play as soon as the feed has it, including one the scoreboard never points at,
    for about twice the requests.
    """

    ON_CHANGE = "on-change"
    EVERY_POLL = "every-poll"


class FeedNoteKind(StrEnumMixin, str, Enum):
    """Something about a poll worth a line in the log, though nothing the board shows."""

    PLAY_READ_FAILED = "play read failed"  # kept what arrived; the rest is read next poll
    CURSOR_RESET = "cursor reset"  # the feed refused our place in it: re-read from its start, quietly
    LATE_PLAY = "late play"  # first seen after a later play: counted in the stats, not shown
    PLAY_MISSING = "matched play missing"  # the scoreboard names a play a complete read doesn't have
    FINAL_INCOMPLETE = "final plays incomplete"  # the final's last read left the plays short: parked without the rest
    OLDER_ANSWER = "older answer"  # observed before the newest one taken for the game: the newest stands, unmoved
    UNTIMED_ANSWER = "untimed answer"  # no time to place it by, once one with a time was taken: the newest stands
    SUSPECT_CLOCK = "suspect clock"  # further behind than a late copy: held until the row after it bears it out

    @property
    def tells_the_game(self) -> bool:
        """Whether a note of this kind tells something of the game itself, so it's no sooner news than its answer: a
        late play's label weighs and kinds the play, and a final's gap says the game is over. The rest tell only of
        the feed: a read, the place in it, a play it lacks, a row's time."""
        return self in _OF_THE_GAME


_OF_THE_GAME = frozenset({FeedNoteKind.LATE_PLAY, FeedNoteKind.FINAL_INCOMPLETE})


@dataclass(frozen=True, slots=True)
class FeedNote:
    """A note about a poll. Our own parts may go anywhere: its kind, what happens next (``detail``), and the entry
    it's about by our own label (``entry``). ``quoting`` is the feed's own words (a play's text, a failure's message),
    which only a log stamped to expire may keep (`omni.app.run_log`)."""

    kind: FeedNoteKind
    detail: str | None = None
    entry: EntryLabel | None = None
    quoting: str | None = None

    @property
    def ours(self) -> tuple[str, ...]:
        """What the note says in our own words, past its kind: the entry it's about, then what happens next."""
        entry = str(self.entry) if self.entry is not None else None
        return tuple(part for part in (entry, self.detail) if part is not None)

    @property
    def told(self) -> str:
        """The note in our own words: its kind, the entry it's about, and what happens next."""
        return ": ".join((self.kind.value, *self.ours))

    @property
    def quoted(self) -> str:
        """The note as a stamped log keeps it: in the feed's words, when it quotes the feed."""
        return f"{self.kind.value}: {self.quoting}" if self.quoting is not None else self.told


class ClockPlace(StrEnumMixin, str, Enum):
    """Where a game's feed clock placed a row, against the newest taken for the game (`FeedClock.place`)."""

    AHEAD = "ahead"  # observed after the newest taken, or the first with a time: taken, and the clock moves on
    REPEAT = "repeat"  # observed at the newest taken's time: taken, and the clock stands
    UNTIMED = "untimed"  # no time, while none has been taken: taken, with nothing to place it by
    RESET = "reset"  # the clock gone back, borne out by this row with its game as far on: taken, in a new epoch
    LATE_COPY = "late copy"  # behind the newest by no more than `LATE_COPY_SPAN`: held (`FeedNoteKind.OLDER_ANSWER`)
    SUSPECT = "suspect"  # further behind, or a step back its game doesn't bear out: held (`FeedNoteKind.SUSPECT_CLOCK`)
    NO_TIME = "no time"  # no time, once one with a time was taken: held (`FeedNoteKind.UNTIMED_ANSWER`)

    @property
    def held(self) -> bool:
        """Whether a row placed here is held: answered as the newest taken again, for its note alone."""
        return self in _HELD_PLACES


_HELD_PLACES = frozenset({ClockPlace.LATE_COPY, ClockPlace.SUSPECT, ClockPlace.NO_TIME})


@dataclass(frozen=True, slots=True)
class ClockVerdict:
    """How a game's feed clock placed one row (`FeedClock.place`): where, and the epoch it reads the row in. The
    provider, the plan and the board's currency all go by this one verdict. A step back of the clock that's borne out
    starts a new epoch, so whatever counts by the feed's own times starts over from it, rather than waiting for the
    feed to observe the game past a time from before the step."""

    place: ClockPlace = ClockPlace.AHEAD
    epoch: int = 0

    @property
    def held(self) -> bool:
        return self.place.held


@dataclass(frozen=True, slots=True)
class GameMark:
    """How far on a row has the game, for whether a step back of its feed's clock is borne out: its period and each
    side's score. Before kickoff it's nowhere yet."""

    period: int = 0
    away: int = 0
    home: int = 0

    @classmethod
    def of(cls, state: FootballGameState | None) -> GameMark:
        """Where ``state`` has the game; before kickoff (no state), nowhere yet."""
        return cls(state.period, state.away_score, state.home_score) if state is not None else cls()

    def behind(self, other: GameMark) -> bool:
        """Whether this is behind ``other``: an earlier period, or either side's score lower."""
        return self.period < other.period or self.away < other.away or self.home < other.home


@dataclass(slots=True)
class FeedClock:
    """Where a game's feed clock stands, by the rows taken for it: the newest time one was observed at, how far on the
    newest taken row had the game, a row held as a suspected step back of the clock while one is, and the clock's
    epoch.

    NFLMeta observes a game about every ten seconds, so a row observed before the newest taken is a copy from before
    it, and moving the field to it would move the game back. A row far behind could instead be the feed's clock gone
    back, so it's held as a suspect, and the clock is taken to have gone back once the row after it bears that out:
    observed after it by no more than `LATE_COPY_SPAN`, as the feed's next look would be, still further behind the
    newest than a late copy, and with the game as far on as the newest had it (`GameMark`). One stray cached row (or
    the same one served again) can't roll the field back that way, nor can a lagging cache's old rows, however their
    times run on; and a row back on the newest's clock, a late copy of it included, ends the suspicion. A step back
    taken starts a new epoch.
    """

    newest: datetime | None = None
    suspect: datetime | None = None
    game: GameMark = GameMark()  # nowhere yet, until a row is taken
    epoch: int = 0

    def place(self, observed_at: datetime | None, game: GameMark) -> tuple[ClockVerdict, FeedNote | None]:
        """Where a row observed at ``observed_at``, with the game at ``game``, stands; for one held, the note it's held
        with, the newest taken standing.

        A row is taken until one with a time has been, since there's nothing to place it against; after that, one at
        or after the newest is taken (a repeat is as old), and so is the row after a suspect that bears it out.
        """
        epoch, newest = self.epoch, self.newest
        if newest is None:
            return ClockVerdict(ClockPlace.UNTIMED if observed_at is None else ClockPlace.AHEAD, epoch), None
        if observed_at is None:
            note = FeedNote(FeedNoteKind.UNTIMED_ANSWER, "no time to place it by: the newest taken stands")
            return ClockVerdict(ClockPlace.NO_TIME, epoch), note
        behind = newest - observed_at
        if behind <= timedelta(0):
            return ClockVerdict(ClockPlace.AHEAD if behind else ClockPlace.REPEAT, epoch), None
        said = f"observed {behind.total_seconds():g} s before the newest taken"
        if behind <= LATE_COPY_SPAN:
            self.suspect = None  # the feed's clock is where it was: the suspect was a stray copy
            return ClockVerdict(ClockPlace.LATE_COPY, epoch), FeedNote(
                FeedNoteKind.OLDER_ANSWER, f"{said}: that one stands"
            )
        suspect, self.suspect = self.suspect, observed_at
        held = ClockVerdict(ClockPlace.SUSPECT, epoch)
        if suspect is None or not suspect < observed_at <= suspect + LATE_COPY_SPAN:
            return held, FeedNote(FeedNoteKind.SUSPECT_CLOCK, f"{said}: held until a later row bears it out")
        if game.behind(self.game):
            # Old rows whose times run on, from a cache that lags: the game they show is from before the newest.
            return held, FeedNote(FeedNoteKind.SUSPECT_CLOCK, f"{said}: its game is behind the newest's: held")
        return ClockVerdict(ClockPlace.RESET, epoch + 1), None  # borne out: the feed's clock has gone back

    def take(self, verdict: ClockVerdict, observed_at: datetime | None, game: GameMark) -> None:
        """A row taken as ``verdict`` placed it: its time is the newest from now on, and how far on it has the game, no
        step back is suspected, and the clock reads in the verdict's epoch. One with no time leaves the time as it was.
        """
        if observed_at is not None:
            self.newest, self.suspect = observed_at, None
        self.game, self.epoch = game, verdict.epoch


class InjuryStatus(StrEnumMixin, str, Enum):
    """Where an in-game injury stands."""

    QUESTIONABLE_TO_RETURN = "questionable_to_return"
    DOUBTFUL_TO_RETURN = "doubtful_to_return"
    OUT = "out"
    RETURNED = "returned"
    OTHER = "other"

    @classmethod
    def _missing_(cls, value: object) -> InjuryStatus:
        return cls.OTHER

    @property
    def words(self) -> str:
        return _INJURY_WORDS[self]

    @property
    def headline(self) -> str:
        """The caption's lead: a player back in the game is off the injury report, which the headline says before
        the club (``INJURY OFF BUF``), so a return doesn't read at a glance as a new injury."""
        return "INJURY OFF" if self is InjuryStatus.RETURNED else "INJURY"


_INJURY_WORDS = {
    InjuryStatus.QUESTIONABLE_TO_RETURN: "questionable to return",
    InjuryStatus.DOUBTFUL_TO_RETURN: "doubtful to return",
    InjuryStatus.OUT: "out",
    InjuryStatus.RETURNED: "returned",
    InjuryStatus.OTHER: "being evaluated",
}
_INTERVALS: tuple[tuple[str, FootballInterval], ...] = (  # by how the status text starts
    ("halftime", FootballInterval.HALFTIME),
    ("end of 2nd", FootballInterval.HALFTIME),
    ("end of", FootballInterval.END_OF_QUARTER),
)
# An end-of status in words that name the period it ends: "End of 1st", "End of 4th Quarter", "End of Regulation",
# "End of OT", "End of 2nd Overtime", "End of 2OT". NFLMeta types the status as free text and documents no wording
# for it, so anything else is read by how it starts (`_INTERVALS`).
_ENDED = re.compile(
    r"end of (?:(?P<regulation>regulation)|(?:(?P<ordinal>\d)(?:st|nd|rd|th)?\s*)?(?P<unit>quarter|qtr|overtime|ot)?)"
)
_OVERTIME_UNITS = frozenset({"overtime", "ot"})
_REGULATION_PERIODS = 4
_HALFTIME_PERIOD = 2
_FIELD = 100  # goal line to goal line
# Where a try is snapped from, by its kind: an extra point from the 15 (since 2015), a two-point try from the 2.
_TRY_SPOTS: dict[int | None, SetPiece] = {15: SetPiece.EXTRA_POINT, 2: SetPiece.TWO_POINT}
_GAME_STATUS = {NflPhase.PRE: GameStatus.PREGAME, NflPhase.IN: GameStatus.LIVE, NflPhase.POST: GameStatus.FINAL}
_NEXT_SNAP = (FootballField.POSSESSION, FootballField.DOWN_DISTANCE, FootballField.SPOT)
_COUNTS = (FootballField.TIMEOUTS, FootballField.CHALLENGES)  # what each side has left, which only the plays tell
_CORRECTIONS = frozenset({FootballEventKind.REVIEW, FootballEventKind.CONVERSION})


@dataclass(frozen=True, slots=True, kw_only=True)
class NflLiveSnapshot:
    """One look at a game: who's playing, how it stands, and what's happened since the last look.

    ``state`` is None before kickoff. ``events`` usually trail ``state``: the scoreboard shows a play's
    result before the play itself arrives, and ``caught_up`` says whether it has. ``settled`` means the
    final is in and the feed has had its time for late plays and fixes: there's nothing left to ask.
    Until then, ``drain_left`` says how long the final's drain has to its last read.

    ``receiver`` is who receives the second half's kickoff, inferred from the opening kickoff once the play feed
    has been read through (a model's first-half input), and None until then or without one; its basis says it's
    inferred, since a toss winner who chooses to kick makes it wrong.

    ``basis`` is what the field rests on (`FieldBasis`): the scoreboard's down line as read, and what the plays put in
    the down's place or beside it (a kickoff, a try, the snap after a kickoff, a spot from a kick). None before
    kickoff.

    ``box`` is the game's numbers as the plays tell them (`PlayLedger.box`): the line score while it agrees with the
    score, and the rest once the play feed has been read through. None before kickoff, or with nothing to vouch for.

    ``tries`` are the touchdowns' tries that settled with this answer (`SettledTry`, `_watch_try`): each by the kind it
    turned out to be, with what the down line said of it while it was owed. An answer given again (inside the halftime
    hold, or for a held row) carries none.

    ``clock`` is the game's feed clock's verdict on the row (`ClockVerdict`): where it placed it, and in which epoch. A
    slate's answer has none of its own until the plan's clock places it.
    """

    game: TeamGame
    phase: NflPhase
    state: FootballGameState | None
    events: tuple[FootballEvent, ...]
    caught_up: bool
    break_ends_at: datetime | None  # when the halftime hold runs out: the break as the board counts it
    observed_at: datetime | None
    poll_every: DurationSeconds
    settled: bool = False
    notes: tuple[FeedNote, ...] = ()
    drain_left: timedelta | None = None  # while the final drains: how long after this look its last read is due
    receiver: HalfReceiver | None = None
    basis: FieldBasis | None = None
    box: FootballBox | None = None
    tries: tuple[SettledTry, ...] = ()
    clock: ClockVerdict = ClockVerdict()

    @property
    def rejected(self) -> bool:
        """Whether this is the last answer again because its poll's row was held (`FeedClock`): a late copy, a row
        with no time, or a suspect clock. Nothing in it is news, and its note is the only thing it says."""
        return self.clock.held


@dataclass(frozen=True, slots=True, kw_only=True)
class NflSlate:
    """One live-scores read that lists games: an answer for each row it could read, the id of every game it
    listed (read or not), and a warning for each row it couldn't read."""

    snapshots: tuple[NflLiveSnapshot, ...] = ()
    listed: frozenset[int] = frozenset()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Injury:
    player: str
    team: str
    injury: str | None
    status: InjuryStatus


@dataclass(slots=True)
class _OwedTry:
    """A touchdown's try from when it's first owed until it settles: the side that scored, the touchdown's row once the
    plays have it (that side's first touchdown after play ``after``), whether the scoreboard has posted the touchdown,
    the try's points once it posts them (1 or 2), and each down line shown while the try was owed, by how many answers
    showed it."""

    side: HomeAway
    after: int
    touchdown: int | None = None
    posted: bool = False
    points: int | None = None
    lines: dict[TryLine, int] = field(default_factory=dict)


@dataclass(slots=True)
class _TryWatch:
    """A game's touchdown tries between polls: the one owed, the scoreboard's score and the newest play as of the last
    answer, and each side's newest touchdown done with, so none is watched twice."""

    owed: _OwedTry | None = None
    scores: tuple[int, int] | None = None
    latest: int = -1
    done: dict[HomeAway, int] = field(default_factory=dict)


@dataclass(slots=True)
class _TrackedGame:
    """What the provider remembers of one game between polls."""

    ledger: PlayLedger | None = None
    latest: NflLiveSnapshot | None = None
    clock: FeedClock = field(default_factory=FeedClock)  # by the rows taken: one it holds answers with ``latest``
    halftime_seen: ClockReading | None = None  # when this game was first seen at halftime
    joined_at_half: bool = False  # the provider's first look at it was at halftime
    halftime_at: ClockReading | None = None  # the break's onset, once the half's plays are in: the hold runs from it
    break_timed: bool = True  # whether the onset is known well enough to count the break down
    final_at: MonotonicTime | None = None  # when this game was first seen final
    settled: bool = False  # the final's drain has had its last read: nothing is left to ask
    cursor: str | None = None
    play_ids: set[str] = field(default_factory=set)  # every play the change feed has delivered and we kept
    written_at: dict[int, datetime] = field(default_factory=dict)  # when the feed first wrote each play
    read_for: str | None = None  # the matched play the feed was last read through for, so it's read once
    missing: tuple[str, MonotonicTime] | None = None  # a matched play a complete read lacked, and since when
    draining: bool = False  # the last read stopped short of the feed's end; the next poll reads on
    matched_board: tuple[Any, ...] | None = None  # the scoreboard as of the last matched play
    watch_until: MonotonicTime | None = None  # reading the feed every poll until then, for a correction
    injuries: dict[tuple[str, str], _Injury] | None = None  # None until the first look
    caught_up_plays: bool = False  # the play feed has been read to its end since the last (re)start
    stale_line: tuple[Any, ...] | None = None  # a down line the feed left behind when the score moved
    left_by: ScorePosting | None = None  # the score that left it behind
    last_line: tuple[Any, ...] | None = None
    last_scores: tuple[int, int] | None = None
    try_for: HomeAway | None = None  # a touchdown the scoreboard posted whose try hasn't posted yet
    try_lines: int = 0  # lines the feed has written since that touchdown posted
    sequences: int = 0  # scoring sequences the scoreboard has posted: a touchdown's try belongs to its touchdown's
    epoch: tuple[int, int] | None = None  # the period and the scoring sequence `downs` were posted in
    # Sides the scoreboard has posted a down for in that epoch, each with the first line it posted one in.
    downs: dict[HomeAway, tuple[Any, ...] | None] = field(default_factory=dict)
    shown_points: dict[HomeAway, int] = field(default_factory=dict)  # scored from the scoreboard alone
    gaps: dict[HomeAway, tuple[MonotonicTime, int]] = field(default_factory=dict)  # since, and the newest play then
    baselined: bool = False  # gaps already open on the first full look are old news, not events
    tries: _TryWatch = field(default_factory=_TryWatch)  # the try owed, while one is, and what its down line said


@dataclass(slots=True)
class _PlayBatch:
    """One read of the play feed: what arrived, and where in the feed it leaves us."""

    cursor: str | None
    plays: list[FootballPlay] = field(default_factory=list)
    kept_ids: set[str] = field(default_factory=set)
    written_at: dict[int, datetime] = field(default_factory=dict)  # each play's first change in the read
    dated: dict[int, datetime | None] = field(default_factory=dict)  # its one change's write; None: several, or none
    complete: bool = False  # read through to the feed's end
    restarted: bool = False  # the feed refused the cursor: the next read starts over from its start
    notes: list[FeedNote] = field(default_factory=list)


class NflMetaLiveProvider:
    """Answers "how does this game stand, and what just happened?", holding off over halftime."""

    def __init__(
        self,
        registry: NflTeamRegistry,
        *,
        fetch: NflMetaFetcher,
        halftime_hold: timedelta = HALFTIME_HOLD,
        play_feed: PlayFeedPace = PlayFeedPace.ON_CHANGE,
    ) -> None:
        self._registry = registry
        self._fetch = fetch
        self._hold = halftime_hold
        self._play_feed = play_feed
        self._games: dict[int, _TrackedGame] = {}

    @property
    def schedule_timezone(self) -> ZoneInfo:
        """The time zone whose calendar date NFLMeta files a game under."""
        return SCHEDULE_TIMEZONE

    def find_game(self, away: str, home: str) -> int | None:
        """Today's game between ``away`` and ``home`` (any spelling a feed uses), or None."""
        wanted = (canonical_abbreviation(away), canonical_abbreviation(home))
        for row in _rows(self._get("/api/v1/live-scores", {})):
            if (_abbreviation(row, "away_team"), _abbreviation(row, "home_team")) == wanted:
                return int(row["game_id"])
        return None

    def holding(self, game_id: int, at: ClockReading) -> bool:
        """Whether ``game_id`` is inside its halftime hold as of ``at``, when polling it makes no request."""
        tracked = self._games.get(game_id)
        return (
            tracked is not None
            and tracked.halftime_at is not None
            and tracked.latest is not None
            and at.monotonic.since(tracked.halftime_at.monotonic) < self._hold
        )

    def hold_ends(self, game_id: int) -> MonotonicTime | None:
        """When ``game_id``'s halftime hold runs out, on the monotonic clock, once the hold has begun; None before."""
        tracked = self._games.get(game_id)
        if tracked is None or tracked.halftime_at is None:
            return None
        return tracked.halftime_at.monotonic + self._hold

    def day_list(self) -> NflSlate:
        """Every game NFLMeta lists for the day, read unfiltered: not started, in progress and final alike.

        Raises `ProviderError` when the read fails.
        """
        return self._slate({})

    def live_scores(self, game_ids: Collection[int]) -> NflSlate:
        """The scores of those of ``game_ids`` in progress (halftime included), read together; no plays.

        Raises `ProviderError` when the read fails, and `ValueError` for no ids or more than `MAX_GAME_IDS`.
        """
        if not 0 < len(game_ids) <= MAX_GAME_IDS:
            raise ValueError(f"a live-scores read names 1 to {MAX_GAME_IDS} games, not {len(game_ids)}")
        named = ",".join(str(game_id) for game_id in sorted(game_ids))
        return self._slate({"phase": NflPhase.IN.value, "game_ids": named})

    def scoreboard(self, game_id: int) -> NflLiveSnapshot:
        """One game's scoreboard, read by its id, with no plays.

        Raises `ProviderError` when the read fails, or doesn't list the game in a row it can read.
        """
        slate = self._slate({"game_id": game_id})
        wanted = str(game_id)
        snapshot = next((each for each in slate.snapshots if each.game.id.raw == wanted), None)
        if snapshot is None:
            why = "; ".join(slate.warnings) if game_id in slate.listed else "no longer lists it"
            raise ProviderError(f"NFLMeta has no readable game {game_id}: {why}")
        return snapshot

    def poll(self, game_id: int, at: ClockReading) -> NflLiveSnapshot:
        """The game as it stands at ``at``; inside the halftime hold, the last answer (with no new events),
        unasked. A row the game's feed clock holds (`FeedClock`) answers with the last answer too, noted, and feeds
        nothing.

        Raises `ProviderError` when the feed fails or no longer lists the game.
        """
        tracked = self._games.setdefault(game_id, _TrackedGame())
        if self.holding(game_id, at) and tracked.latest is not None:
            again = ClockVerdict(ClockPlace.REPEAT, tracked.clock.epoch)
            return dataclasses.replace(tracked.latest, events=(), notes=(), tries=(), clock=again)
        first_look = tracked.latest is None
        body = self._get("/api/v1/live-scores", {"game_id": game_id})
        row = next((r for r in _rows(body) if r.get("game_id") == game_id), None)
        if row is None:
            raise ProviderError(f"NFLMeta no longer lists game {game_id}")
        observed_at = _instant(row.get("observed_at"))
        try:
            game = self._game(row)
            phase = NflPhase(row["phase"])
            state = _state(row, game) if phase is not NflPhase.PRE else None
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError(f"NFLMeta sent an unreadable game {game_id}: {exc}") from exc
        mark = GameMark.of(state)
        verdict, held = tracked.clock.place(observed_at, mark)
        if held is not None:
            assert tracked.latest is not None  # the clock holds a row only against one taken
            return dataclasses.replace(tracked.latest, events=(), notes=(held,), tries=(), clock=verdict)  # unread
        left_by = _left_behind(tracked, row, state) if state is not None else None
        if state is not None and left_by is not None:
            left_behind = {field: FieldCoverage.UNAVAILABLE for field in _NEXT_SNAP if state.known(field)}
            state = _marked(state, left_behind, possession=None, down=None, distance=None, yards_to_goal=None)
        if state is not None:
            _posted_down(tracked, state, _line_key(row.get("situation")))
        if phase is NflPhase.POST and tracked.final_at is None:
            tracked.final_at = at.monotonic
        at_half = state is not None and state.interval is FootballInterval.HALFTIME
        # A break drains the feed: halftime until its hold begins, the final until a read at its drain's end.
        final_at = tracked.final_at if not tracked.settled else None  # the final drains from then
        draining = (at_half and tracked.halftime_at is None) or final_at is not None
        ledger = tracked.ledger if tracked.ledger is not None else PlayLedger(game.away, game.home)
        notes: list[FeedNote] = []
        plays = self._follow_plays(game_id, tracked, ledger, row, at, drain=draining, notes=notes)
        tracked.ledger = ledger
        drain_left = FINAL_DRAIN - at.monotonic.since(final_at) if final_at is not None else None
        last_read = drain_left is not None and drain_left <= timedelta(0)
        if last_read:
            tracked.settled, drain_left = True, None  # that was the drain's last read
        scored: list[FootballEvent] = []
        if state is not None:
            scored = _unexplained_points(game, tracked, ledger, state, at.monotonic, last=last_read)
        events = scored + plays + _injury_events(tracked, row, at.utc)
        receiver = basis = box = None
        tries: tuple[SettledTry, ...] = ()
        if state is not None:
            postseason = game.stage is SeasonStage.POSTSEASON
            call = ledger.kickoff_call(state.period) if tracked.caught_up_plays else None
            passed = call is not None and _kickoff_passed(tracked, call)
            state = _with_plays(
                _newest_clock(state, row, ledger),
                ledger,
                postseason=postseason,
                known=tracked.caught_up_plays,
                behind=bool(tracked.gaps),
                overtime_rule=rules.overtime(game),
                kickoff_due=not passed,
                opening_line=_opening_line(tracked, state, _line_key(row.get("situation"))),
            )
            receiver = _half_receiver(ledger, known=tracked.caught_up_plays)
            basis = _field_basis(state, _read_line(row.get("situation"), game), left_by, call, passed=passed)
            box = ledger.box(state, complete=tracked.caught_up_plays)
            tries = _watch_try(tracked, row, game, state, ledger, basis.line, last=last_read)
        caught_up = _caught_up(row, phase, tracked, ledger)
        if last_read and not caught_up:  # parked short of the game's end: say why
            short = "the last read after the final didn't finish" if tracked.draining else "no end of game in the feed"
            notes.append(FeedNote(FeedNoteKind.FINAL_INCOMPLETE, short))
        if at_half and tracked.halftime_at is None:
            _drain_half(tracked, ledger, at, first_look=first_look, caught_up=caught_up)
        timed = at_half and tracked.halftime_at is not None and tracked.break_timed
        tracked.latest = NflLiveSnapshot(
            game=game,
            phase=phase,
            state=state,
            events=tuple(events),
            caught_up=caught_up,
            break_ends_at=tracked.halftime_at.utc + self._hold if timed and tracked.halftime_at else None,
            observed_at=observed_at,
            poll_every=_poll_every(body),
            settled=tracked.settled,
            notes=tuple(notes),
            drain_left=drain_left,
            receiver=receiver,
            basis=basis,
            box=box,
            tries=tries,
            clock=verdict,
        )
        tracked.clock.take(verdict, observed_at, mark)
        return tracked.latest

    def _follow_plays(
        self,
        game_id: int,
        tracked: _TrackedGame,
        ledger: PlayLedger,
        row: Mapping[str, Any],
        at: ClockReading,
        *,
        drain: bool,
        notes: list[FeedNote],
    ) -> list[FootballEvent]:
        """Read the play feed when there's something new in it, and keep what the read brings."""
        if tracked.settled:
            return []  # the final has had its drain, finished or not: nothing more is read
        status, play_id = _sync(row)
        board = _board_key(row)
        read = drain or not tracked.caught_up_plays or tracked.draining or self._play_feed is PlayFeedPace.EVERY_POLL
        if status is PlaySyncStatus.MATCHED:
            if play_id is not None and play_id not in tracked.play_ids and play_id != tracked.read_for:
                read = True
            elif tracked.matched_board is not None and board != tracked.matched_board:
                tracked.watch_until = at.monotonic + CORRECTION_WATCH  # the scoreboard moved with no new play
            tracked.matched_board = board
        if tracked.watch_until is not None and at.monotonic < tracked.watch_until:
            read = True
        if not read:
            return []
        batch = self._read_plays(game_id, tracked)
        announce = tracked.caught_up_plays and not batch.restarted
        events = ledger.absorb(batch.plays, announce=announce)
        if not announce and not batch.complete:
            events = []  # still catching up on the game: nothing is news until all of it is in
        events = [_dated(event, batch.dated) for event in events]
        tracked.cursor = batch.cursor
        tracked.play_ids |= batch.kept_ids
        for number, written in batch.written_at.items():
            tracked.written_at[number] = min(written, tracked.written_at.get(number, written))
        tracked.draining = not batch.complete
        if batch.restarted:
            tracked.caught_up_plays = False
        if batch.complete:
            tracked.caught_up_plays = True
            if status is PlaySyncStatus.MATCHED:
                _read_through(tracked, play_id, at.monotonic, notes)
        if any(event.kind in _CORRECTIONS for event in events):
            tracked.watch_until = None
        notes += batch.notes
        notes += [_late(event) for event in ledger.held_back]
        return events

    def _read_plays(self, game_id: int, tracked: _TrackedGame) -> _PlayBatch:
        """Every play change since the cursor (the first read starts from the game's first play).

        A page that fails ends the read with what came before it: those pages are kept, and the next
        read starts after them. A cursor the feed refuses starts the reading over from the feed's start.
        """
        batch = _PlayBatch(cursor=tracked.cursor)
        for _ in range(_MAX_PLAY_PAGES if tracked.caught_up_plays else _CATCH_UP_PAGES):
            query: dict[str, str | int] = {"limit": _PLAY_PAGE}
            if batch.cursor is not None:
                query["cursor"] = batch.cursor
            try:
                body = self._get(f"/api/v1/games/{game_id}/play-changes", query)
            except ProviderError as exc:
                if batch.cursor is not None and getattr(exc.__cause__, "code", None) in _REJECTED_CURSOR:
                    batch.cursor, batch.restarted = None, True
                    batch.notes.append(FeedNote(FeedNoteKind.CURSOR_RESET, quoting=str(exc)))
                else:
                    batch.notes.append(FeedNote(FeedNoteKind.PLAY_READ_FAILED, quoting=str(exc)))
                return batch
            for change in _rows(body):
                if (play := _play(change)) is None:
                    continue
                batch.plays.append(play)
                if isinstance(change.get("source_play_id"), str):
                    batch.kept_ids.add(change["source_play_id"])
                if (written := _instant(change.get("changed_at"))) is not None:
                    batch.written_at[play.number] = min(written, batch.written_at.get(play.number, written))
                if play.number in batch.dated and batch.dated[play.number] != written:
                    batch.dated[play.number] = None  # written more than once in the read: which write is whose?
                else:
                    batch.dated[play.number] = written
            meta = (body or {}).get("meta") or {}
            batch.cursor = meta.get("next_cursor") or batch.cursor
            if not meta.get("has_more"):
                batch.complete = True
                break
        return batch

    def _slate(self, query: Mapping[str, str | int]) -> NflSlate:
        """A live-scores read of several games, each row that can be read as an answer with no plays."""
        body = self._get("/api/v1/live-scores", query)
        poll_every = _poll_every(body)
        snapshots: list[NflLiveSnapshot] = []
        listed: set[int] = set()
        warnings: list[str] = []
        for row in _rows(body):
            game_id = row.get("game_id")
            if type(game_id) is int:
                listed.add(game_id)
            try:
                snapshots.append(self._listed(row, poll_every))
            except (KeyError, TypeError, ValueError) as exc:
                warnings.append(f"game {game_id}: unreadable ({type(exc).__name__}: {exc})")
        return NflSlate(snapshots=tuple(snapshots), listed=frozenset(listed), warnings=tuple(warnings))

    def _listed(self, row: Mapping[str, Any], poll_every: DurationSeconds) -> NflLiveSnapshot:
        """A slate's row as an answer: the scoreboard alone, no plays read. A final is settled: nothing is left
        to ask of it."""
        game = self._game(row)
        phase = NflPhase(row["phase"])
        state = _without_plays(_state(row, game)) if phase is not NflPhase.PRE else None
        line = _read_line(row.get("situation"), game)
        basis = _field_basis(state, line, None, None, passed=False) if state is not None else None
        return NflLiveSnapshot(
            game=game,
            phase=phase,
            state=state,
            events=(),
            caught_up=False,
            break_ends_at=None,
            observed_at=_instant(row.get("observed_at")),
            poll_every=poll_every,
            settled=phase is NflPhase.POST,
            basis=basis,
        )

    def _game(self, row: Mapping[str, Any]) -> TeamGame:
        kickoff = _instant(row.get("kickoff_at"))
        if kickoff is None:
            raise ValueError("no kickoff time")
        return TeamGame(
            id=LeagueScopedId(League.NFL, NFLMETA_SOURCE, str(row["game_id"])),
            league=League.NFL,
            status=_GAME_STATUS[NflPhase(row["phase"])],
            scheduled_start=kickoff,
            away=self._registry.resolve(row["away_team"]["abbr"]),
            home=self._registry.resolve(row["home_team"]["abbr"]),
            stage=_stage(row),
        )

    def _get(self, path: str, query: Mapping[str, str | int]) -> Any:
        try:
            return self._fetch(path, query)
        except Exception as exc:
            raise ProviderError(f"NFLMeta fetch failed for {path}: {exc}") from exc


def _read_through(tracked: _TrackedGame, play_id: str | None, now: MonotonicTime, notes: list[FeedNote]) -> None:
    """A complete read for a matched scoreboard. Its play is read for once it's in; while it isn't, the
    feed is read for it again each poll, until `MISMATCH_RETRY` has passed since the first read lacked it."""
    if play_id is None or play_id in tracked.play_ids:
        tracked.read_for, tracked.missing = play_id, None
    elif tracked.missing is None or tracked.missing[0] != play_id:
        tracked.missing = (play_id, now)
        notes.append(FeedNote(FeedNoteKind.PLAY_MISSING, "not in the feed yet: reading again next poll"))
    elif now.since(tracked.missing[1]) >= MISMATCH_RETRY:
        tracked.read_for, tracked.missing = play_id, None
        notes.append(FeedNote(FeedNoteKind.PLAY_MISSING, "still not in the feed: waiting for the next play"))


def _dated(event: FootballEvent, dated: Mapping[int, datetime | None]) -> FootballEvent:
    """``event``, dated by when the feed wrote its play's one change in the read that brought it: the revision it
    announces. Undated when the read brought several changes of that play (a try, a score revision or a ruling read
    with its snap), or didn't say: then it waits the full delay from its receipt."""
    written = dated.get(event.play) if event.play is not None else None
    return dataclasses.replace(event, written_at=written)


def _drain_half(
    tracked: _TrackedGame, ledger: PlayLedger, at: ClockReading, *, first_look: bool, caught_up: bool
) -> None:
    """Halftime, before its hold: the hold begins once the half's plays are in, or after `HALFTIME_GRACE`.

    Seen live, the half's last play is in once the scoreboard's play has landed, and the break began
    when halftime was first seen. Joined mid-break, the game so far has to be read through first; the
    break began when the feed wrote the half's last play, when that read finished and says so. That
    instant is placed on the monotonic clock as ``at`` reads it, for the hold to run from.
    """
    if tracked.halftime_seen is None:
        tracked.halftime_seen, tracked.joined_at_half = at, first_look
    seen = tracked.halftime_seen
    read_all = tracked.caught_up_plays and not tracked.draining
    if not (read_all if tracked.joined_at_half else caught_up) and at.monotonic.since(seen.monotonic) < HALFTIME_GRACE:
        return
    began = tracked.written_at.get(ledger.latest) if tracked.joined_at_half and read_all else None
    if began is not None and began < seen.utc:  # the half ended before it was seen
        tracked.halftime_at = ClockReading(began, at.monotonic + (began - at.utc))
    else:
        tracked.halftime_at = seen
    tracked.break_timed = began is not None or not tracked.joined_at_half


def _sync(row: Mapping[str, Any]) -> tuple[PlaySyncStatus, str | None]:
    sync = row.get("play_sync") or {}
    play_id = sync.get("last_play_id")
    return PlaySyncStatus(sync.get("status")), play_id if isinstance(play_id, str) else None


def _posted(row: Mapping[str, Any]) -> int | None:
    """The number of the play the scoreboard last posted, when the feed has that play's row to place it by (a match,
    by its number); None otherwise."""
    number = (row.get("play_sync") or {}).get("last_play_number")
    matched = _sync(row)[0] is PlaySyncStatus.MATCHED
    return number if matched and isinstance(number, int) else None


def _newest_clock(state: FootballGameState, row: Mapping[str, Any], ledger: PlayLedger) -> FootballGameState:
    """The state with the newest reading of the game clock the feed has given (the module's "The clock").

    The scoreboard's clock is the one at the snap of the play it last posted, so a row the feed wrote after that play
    that reads the clock (`PlayLedger.clock_after`) is newer: where a stopped clock stands, or the next snap's. Only a
    row placed after the posted play counts (by the match's number), and none at a break."""
    posted = _posted(row)
    if state.interval is not None or posted is None:
        return state
    reading = ledger.clock_after(posted, state.period)
    if reading is None:
        return state
    return _marked(state, {FootballField.CLOCK: FieldCoverage.REPORTED}, clock_seconds=reading)


def _left_behind(tracked: _TrackedGame, row: Mapping[str, Any], state: FootballGameState) -> ScorePosting | None:
    """What left the scoreboard's down line behind, while it's held as left behind; None while it's taken.

    The scoreboard can post a score before it writes the line after it, so a line that stood still while the score
    moved is from before the score: it's held as left behind until the feed writes a new one. The line is all of it
    (its words, side, down, distance and spot), so one the feed has moved on in any part is taken.

    A touchdown's try belongs to the touchdown's scoring sequence, and its point can post well after the touchdown's,
    once the feed has written the kickoff's line. So the try leaves the line the touchdown left behind held, and a line
    the feed wrote since taken: only the line that stood when the sequence's points first posted is from before them.
    The try is owed from the touchdown's posting until it posts, another score does, or the feed writes its second
    line since (`_TRY_LINES`): by then the receiving side has snapped, and a missed try, which posts nothing, is long
    done, so a later two for that side is a score of its own.
    """
    line = _line_key(row.get("situation"))
    scores = (state.away_score, state.home_score)
    if tracked.try_for is not None and line != tracked.last_line:
        tracked.try_lines += 1
        if tracked.try_lines >= _TRY_LINES:
            tracked.try_for = None
    last = tracked.last_scores
    if last is not None and scores != last:
        posting, side = _posting(last, scores, tracked.try_for)
        tracked.try_for, tracked.try_lines = (side if posting is ScorePosting.TOUCHDOWN else None), 0
        if posting is not ScorePosting.TRY:
            tracked.sequences += 1
            if line is not None and line == tracked.last_line:
                tracked.stale_line, tracked.left_by = line, posting
    if line != tracked.stale_line:
        tracked.stale_line = tracked.left_by = None
    tracked.last_scores, tracked.last_line = scores, line
    return tracked.left_by


def _line_key(situation: Any) -> tuple[Any, ...] | None:
    """The scoreboard's down line, to tell whether it moved: its words and each part it places; None with no line."""
    if not isinstance(situation, Mapping):
        return None
    return tuple(situation.get(part) for part in ("text", "possession_abbr", "down", "distance", "yardline_100"))


_TRY_LINES = 2  # a touchdown's try posts before the feed's second line after it: the kickoff's, then the first snap's
_POSTINGS = {
    6: ScorePosting.TOUCHDOWN,
    7: ScorePosting.TOUCHDOWN_AND_TRY,
    8: ScorePosting.TOUCHDOWN_AND_TRY,
    3: ScorePosting.FIELD_GOAL,
    2: ScorePosting.TWO_POINTS,
}


def _posting(
    before: tuple[int, int], after: tuple[int, int], try_for: HomeAway | None
) -> tuple[ScorePosting, HomeAway | None]:
    """How the scoreboard's score moved, and for which side when one side alone gained: one or two to the side
    whose touchdown's try is owed (``try_for``) is that try."""
    gains = {HomeAway.AWAY: after[0] - before[0], HomeAway.HOME: after[1] - before[1]}
    moved = [side for side, gained in gains.items() if gained]
    if len(moved) != 1 or gains[moved[0]] < 0:
        return ScorePosting.UNUSUAL, None
    side, points = moved[0], gains[moved[0]]
    if side is try_for and points <= 2:
        return ScorePosting.TRY, side
    return _POSTINGS.get(points, ScorePosting.UNUSUAL), side


def _posted_down(tracked: _TrackedGame, state: FootballGameState, line: tuple[Any, ...] | None) -> None:
    """Note which side the scoreboard has posted a down for (one the provider takes, not left behind), in the period
    and scoring sequence it was posted in, and the first ``line`` it posted one in: what `_kickoff_passed` and
    `_opening_line` read."""
    epoch = (state.period, tracked.sequences)
    if tracked.epoch != epoch:
        tracked.epoch, tracked.downs = epoch, {}
    if state.down is not None and state.possession is not None:
        tracked.downs.setdefault(state.possession, line)


def _opening_line(tracked: _TrackedGame, state: FootballGameState, line: tuple[Any, ...] | None) -> bool:
    """Whether ``state``'s down is the first the scoreboard posted for its side since the score or the period began
    (``line``): a kick's next snap, and the only line a kick's spot can fill (`_spotted`). Any later line is a later
    snap's."""
    return state.possession is not None and tracked.downs.get(state.possession, line) == line


def _kickoff_passed(tracked: _TrackedGame, call: KickoffCall) -> bool:
    """Whether the kickoff the plays call for is done by the scoreboard: it has posted a down for the receiving side
    (either side, when the kicker isn't known) since the score, in the same period, or since the period began.

    The plays trail the scoreboard, so they can still call for a kickoff (a re-kick included) after the scoreboard
    has put the ball in play. The scoreboard's line is the newer word: once it has, the kickoff isn't put back in the
    down's place when the line is later left behind, unreadable or gone.
    """
    if call.kicker is None:
        return bool(tracked.downs)
    return other_side(call.kicker) in tracked.downs


def _unexplained_points(
    game: TeamGame,
    tracked: _TrackedGame,
    ledger: PlayLedger,
    state: FootballGameState,
    now: MonotonicTime,
    *,
    last: bool = False,
) -> list[FootballEvent]:
    """Scores the scoreboard shows that no play accounts for, once the feed has plainly skipped them.

    The plays usually catch up within half a minute. A score is shown from the scoreboard when the
    feed delivers a later play without it, after `SCORE_BACKSTOP`, or on the ``last`` read of the game.
    A try still owed after a touchdown in the feed is left to its own row, however late: the
    scoreboard already shows it.
    """
    if not tracked.caught_up_plays:
        return []  # the plays so far aren't all in yet
    sides = (
        (HomeAway.AWAY, state.away_score, game.away.abbreviation),
        (HomeAway.HOME, state.home_score, game.home.abbreviation),
    )
    if not tracked.baselined:
        tracked.baselined = True
        tracked.shown_points = {side: max(scored - ledger.points(side), 0) for side, scored, _ in sides}
        return []
    events: list[FootballEvent] = []
    for side, scored, team in sides:
        accounted = ledger.points(side, shown=True)  # a late play's points are the scoreboard's to show
        shown = min(tracked.shown_points.get(side, 0), max(scored - accounted, 0))  # real plays caught up
        tracked.shown_points[side] = shown
        gap = scored - accounted - shown
        if gap <= 0:
            tracked.gaps.pop(side, None)
            continue
        if gap <= 2 and ledger.try_pending(side):
            continue
        since, newest = tracked.gaps.setdefault(side, (now, ledger.latest))
        if last or ledger.latest > newest or now.since(since) >= SCORE_BACKSTOP:
            events += _score_events(team, gap, side, scored)
            tracked.shown_points[side] = shown + gap
            tracked.gaps.pop(side, None)
    return events


def _score_events(team: str, points: int, side: HomeAway, total: int) -> list[FootballEvent]:
    """Points on the scoreboard that no play accounts for, as one strip event.

    The same points can come from more than one sequence of plays, so the event says only who scored
    how many, and that the play behind them wasn't reported.
    """
    summary = PlaySummary(tone=PlayTone.SCORE, headline=f"{team} +{points}", detail="Score update; play not reported")
    key = f"score:{side.value}:{total}"
    return [FootballEvent(key=key, kind=FootballEventKind.SCORE, summary=summary, scored=True)]


def _caught_up(row: Mapping[str, Any], phase: NflPhase, tracked: _TrackedGame, ledger: PlayLedger) -> bool:
    """Whether the play feed has delivered the play behind the scoreboard.

    Only a matched scoreboard names that play. After the final it names none, and the feed's own
    end-of-game row says the plays are in. Otherwise nothing proves they are.
    """
    if tracked.draining:
        return False
    status, play_id = _sync(row)
    if status is PlaySyncStatus.MATCHED:
        return play_id is None or play_id in tracked.play_ids
    return phase is NflPhase.POST and ledger.ended


def _stage(row: Mapping[str, Any]) -> SeasonStage:
    """The game's part of the season, by its week: the regular season's are numbered first, and a later week is
    the postseason. A row without a week is UNKNOWN. Whether a preseason week is numbered apart is unverified until
    one is seen."""
    week = row.get("week")
    if type(week) is not int or week < 1:
        return SeasonStage.UNKNOWN
    return SeasonStage.POSTSEASON if week > _REGULAR_SEASON_WEEKS else SeasonStage.REGULAR


def _marked(
    state: FootballGameState, coverage: Mapping[FootballField, FieldCoverage], **changes: Any
) -> FootballGameState:
    """``state`` with ``changes`` made, and ``coverage`` saying what the changed fields now rest on."""
    return dataclasses.replace(state, coverage=state.coverage.updated(coverage), **changes)


def _from_feed(value: object) -> FieldCoverage:
    """A field the scoreboard row gives (REPORTED), or leaves None (UNAVAILABLE)."""
    return FieldCoverage.UNAVAILABLE if value is None else FieldCoverage.REPORTED


def _from_plays(value: object) -> FieldCoverage:
    """A field the plays work out (INFERRED), or can't (UNAVAILABLE)."""
    return FieldCoverage.UNAVAILABLE if value is None else FieldCoverage.INFERRED


def _with_plays(
    state: FootballGameState,
    ledger: PlayLedger,
    *,
    postseason: bool,
    known: bool = True,
    behind: bool = False,
    overtime_rule: rules.Overtime = rules.Overtime.UNKNOWN,
    kickoff_due: bool = True,
    opening_line: bool = True,
) -> FootballGameState:
    """The state with what only the plays can tell: timeouts, challenges, a touchdown's try, who has a kickoff
    coming, and the snap a kickoff leaves.

    Until the play feed has been read through (``known``), the ledger holds only part of the game, so
    its counts would be guesses: no timeouts or challenges show, and nothing is inferred from it.

    While a touchdown's try is owed, the scorer has the ball and the try takes the down's place (`_trying`), unless
    the scoreboard already gives the other side the ball (`_try_line`): the plays trail the scoreboard. In overtime
    one is owed unless the touchdown ended the game, as the game's ``overtime_rule`` decides (`_try_owed`).

    Otherwise the scoreboard's own down line (taken, not left behind) is the next snap, and nothing the plays infer
    replaces it;
    one without its spot takes the spot where a kick left the ball, when it's that kick's next snap (`_spotted`): the
    first down its side was posted since the score or the period began (``opening_line``), with no points on the
    scoreboard that no play accounts for (``behind``).
    With no down line from the scoreboard (none, an unreadable one, or one a score left behind), the plays place the
    next snap: a kickoff when one is due, and once it has been kicked, the receiver's 1st and 10 where the kick left
    the ball (`PlayLedger.after_kick`). That 1st and 10 waits while the scoreboard shows points no play accounts for
    yet (``behind``), since the kickoff may no longer be the newest snap, and at 0:00, when the period has no snap
    left. The scoreboard's own line replaces it as soon as it gives one.

    Over halftime no one has the ball: the plays tell who receives the second half's kickoff
    (``receiving``), and timeouts start over, so none show. At regulation's end overtime has its own
    toss, so no one has the ball or is known to receive it yet; after the final, nothing is left to
    spend. In overtime every review is the booth's, so no challenges show, and postseason overtime's
    timeouts (three for each of its halves) aren't counted yet, so none show there either.

    The coverage says which of those a None is: a count the plays can't give yet is UNAVAILABLE, one
    with nothing to count is NOT_APPLICABLE, and whatever the plays do give is INFERRED.

    A kickoff the scoreboard has already put in play isn't ``kickoff_due`` (`_kickoff_passed`), and isn't shown.
    """
    if not known:
        return _marked(state, dict.fromkeys(_COUNTS, FieldCoverage.UNAVAILABLE), timeouts=None, challenges=None)
    overtime = state.period > _REGULATION_PERIODS
    challenges = None if overtime else ledger.challenges()
    timeouts = None if overtime and postseason else ledger.timeouts(state.period)
    counted = {
        FootballField.TIMEOUTS: _from_plays(timeouts),
        FootballField.CHALLENGES: FieldCoverage.NOT_APPLICABLE if overtime else FieldCoverage.INFERRED,
    }
    spent = dict.fromkeys(_COUNTS, FieldCoverage.NOT_APPLICABLE)
    interval = state.interval
    if interval is FootballInterval.FINAL:
        return _marked(state, spent, timeouts=None, challenges=None)
    if interval is FootballInterval.HALFTIME:
        receiver = ledger.second_half_receiver()
        coverage = {
            **counted,
            FootballField.RECEIVING: _from_plays(receiver),
            FootballField.TIMEOUTS: FieldCoverage.NOT_APPLICABLE,  # they start over for the second half
        }
        return _marked(state, coverage, receiving=receiver, timeouts=None, challenges=challenges)
    if interval is FootballInterval.END_OF_QUARTER and state.period == _REGULATION_PERIODS:
        to_overtime = {**spent, **dict.fromkeys(_NEXT_SNAP, FieldCoverage.NOT_APPLICABLE)}
        return _marked(
            state,
            to_overtime,
            possession=None,
            down=None,
            distance=None,
            yards_to_goal=None,
            timeouts=None,
            challenges=None,
        )
    state = _marked(state, counted, timeouts=timeouts, challenges=challenges)
    if interval is not None:
        return state
    owed = ledger.pending_try(state.period)
    if owed is not None and _try_owed(ledger, owed, state.period, overtime_rule) and _try_line(state, owed.side):
        return _trying(state, owed.side)
    if state.down is not None:
        return _spotted(state, ledger, opening=opening_line and not behind)  # the scoreboard's own line
    if kickoff_due and (kickoff := ledger.next_kickoff(state.period)) is not None:
        kicker, kicked_from = kickoff  # the kicking side has the ball, at its own yard line
        to_goal = _FIELD - kicked_from if kicked_from is not None else None
        coverage = {
            FootballField.POSSESSION: _from_plays(kicker),
            FootballField.SPOT: _from_plays(to_goal),
            FootballField.DOWN_DISTANCE: FieldCoverage.NOT_APPLICABLE,  # a kickoff has no down
        }
        return _marked(state, coverage, set_piece=SetPiece.KICKOFF, possession=kicker, yards_to_goal=to_goal)
    period_over = state.known(FootballField.CLOCK) and state.clock_seconds == 0
    if behind or period_over or (snap := ledger.after_kick(state.period)) is None:
        return state
    coverage = {
        FootballField.POSSESSION: FieldCoverage.INFERRED,
        FootballField.DOWN_DISTANCE: FieldCoverage.INFERRED,
        FootballField.SPOT: _from_plays(snap.yards_to_goal),
    }
    return _marked(
        state, coverage, possession=snap.side, down=1, distance=snap.distance, yards_to_goal=snap.yards_to_goal
    )


def _try_owed(ledger: PlayLedger, touchdown: PendingTry, period: int, rule: rules.Overtime) -> bool:
    """Whether a ``touchdown`` whose try the feed hasn't written still has one to come. In regulation it does (the try
    waived on a game's last play ends with the final). In overtime it doesn't once the touchdown ended the game: any
    touchdown, where the first one wins, and where each team gets the ball, one by the side that leads once the other
    has had it (`PlayLedger.overtime_won`). An overtime whose rule isn't known is held to be that one, in force in the
    regular season and the postseason alike since 2025."""
    if period <= _REGULATION_PERIODS:
        return True
    if rule is rules.Overtime.TEN_MINUTES_FIRST_TOUCHDOWN_WINS:
        return False
    return not ledger.overtime_won(touchdown)


def _try_line(state: FootballGameState, scorer: HomeAway) -> bool:
    """Whether the try after ``scorer``'s touchdown takes the down's place: unless the scoreboard gives the other side
    the ball. The plays trail the scoreboard, so a line that does is a later snap's (the receiver's, after the
    kickoff), and it stands. The scorer's own line is the try's, and its spot tells the try's kind (`_trying`)."""
    return state.possession is not other_side(scorer)


def _spotted(state: FootballGameState, ledger: PlayLedger, *, opening: bool) -> FootballGameState:
    """The scoreboard's own down line, with a spot it lacks filled in from where a kick left the ball when the line is
    plainly that kick's next snap (``opening``): the side the plays give the ball to, at the 1st and 10 they place.
    Otherwise a missing spot stays unknown."""
    if state.yards_to_goal is not None or not opening:
        return state
    snap = ledger.after_kick(state.period)
    if snap is None or snap.yards_to_goal is None or snap.side is not state.possession:
        return state
    if (state.down, state.distance) != (1, snap.distance):
        return state  # a penalty or a snap since the kick: its spot is no longer the line's
    return _marked(state, {FootballField.SPOT: FieldCoverage.INFERRED}, yards_to_goal=snap.yards_to_goal)


def _trying(state: FootballGameState, scorer: HomeAway) -> FootballGameState:
    """The try after ``scorer``'s touchdown, named in the down's place. Only a fresh scoreboard line placing the
    scorer's ball tells its kind: an extra point at the 15, a two-point try at the 2. Any other spot, or no fresh line,
    leaves it a try of unknown kind, with that spot or none. A try has no down, whatever the line says."""
    placed = state.possession is scorer and state.yards_to_goal is not None  # a line a score left behind is gone
    to_goal = state.yards_to_goal if placed else None
    coverage = {
        FootballField.POSSESSION: FieldCoverage.INFERRED,
        FootballField.DOWN_DISTANCE: FieldCoverage.NOT_APPLICABLE,
    }
    if not placed:
        coverage[FootballField.SPOT] = FieldCoverage.UNAVAILABLE
    kind = _TRY_SPOTS.get(to_goal, SetPiece.TRY)
    return _marked(state, coverage, set_piece=kind, possession=scorer, down=None, distance=None, yards_to_goal=to_goal)


# What a yardage on the down line says of a try's kind: the marks a try is snapped from, as `_TRY_SPOTS` places them.
_TRY_YARDS = {15: TryYards.KICK, 2: TryYards.TWO}
# Words that name one kind of try, and words that give a down and distance.
_KIND_WORDS = (
    (TryWords.KICK, re.compile(r"\b(?:pat|xp|extra[ -]?point|kick)\b", re.IGNORECASE)),
    (TryWords.TWO, re.compile(r"\b(?:2[ -]?pt|two[ -]?point|conversion)\b", re.IGNORECASE)),
)
_DOWN_WORDS = re.compile(r"\b(?:1st|2nd|3rd|4th)\s*(?:&|and)\s*(?:\d+|goal|inches)\b", re.IGNORECASE)
_TRY_POINTS: dict[int | None, TryOutcome] = {1: TryOutcome.KICK, 2: TryOutcome.TWO}  # a try's points, by its kind
_TOUCHDOWN = 6  # a touchdown's points, before its try


def _watch_try(
    tracked: _TrackedGame,
    row: Mapping[str, Any],
    game: TeamGame,
    state: FootballGameState,
    ledger: PlayLedger,
    line: LineBasis,
    *,
    last: bool,
) -> tuple[SettledTry, ...]:
    """The tries that settle with this answer, once it has counted what its down line (``line`` says what became of
    it) tells of an owed try's kind.

    A touchdown's try is owed from the first of the scoreboard posting the touchdown and the plays' row for it without
    its result (`PlayLedger.pending_try`). Each answer outside a break counts its down line (`_try_line_of`) while
    either still owes it: the scoreboard until it posts the try's points or moves on (`_TrackedGame.try_for`), the
    plays until their row has the result or a later snap. It settles by the plays once the touchdown's row carries the
    try's result, whose column tells the kind. With no result row, it settles once it's plainly done (the plays have a
    later snap and the scoreboard no longer owes it, another score posts, or the final has had its last read), by the
    points the scoreboard posted for it: one for a kick, two for a two; with neither, it's unsettled. A touchdown taken
    back has no try, nor does one that ended the game in overtime: those settle as nothing.
    """
    watch = tracked.tries
    settled: list[SettledTry] = []
    scores = (state.away_score, state.home_score)
    if watch.scores is not None and scores != watch.scores:
        settled += _try_scored(watch, ledger, watch.scores, scores)
    watch.scores = scores
    rule = rules.overtime(game)
    pending = ledger.pending_try(state.period) if tracked.caught_up_plays else None
    if pending is not None and not _try_owed(ledger, pending, state.period, rule):
        pending = None
    if watch.owed is None and pending is not None and pending.play > watch.done.get(pending.side, -1):
        watch.owed = _OwedTry(pending.side, pending.play - 1, touchdown=pending.play)
    owed = watch.owed
    if owed is not None:
        _find_touchdown(owed, ledger, pending, watch.done.get(owed.side, -1))
        posting = tracked.try_for is owed.side
        if (posting or (pending is not None and pending.play == owed.touchdown)) and state.interval is None:
            seen = _try_line_of(row.get("situation"), game, owed.side, line)  # a break's line isn't the try's
            owed.lines[seen] = owed.lines.get(seen, 0) + 1
        settled += _try_done(watch, owed, ledger, rule, known=tracked.caught_up_plays, posting=posting, last=last)
    watch.latest = ledger.latest
    return tuple(settled)


def _try_scored(
    watch: _TryWatch, ledger: PlayLedger, before: tuple[int, int], after: tuple[int, int]
) -> list[SettledTry]:
    """A change of the scoreboard's score, for the tries it's about: the owed try's own touchdown or points (or those
    points taken back), or a new touchdown, whose try is owed from now (its points too, when they post with it). Any
    other change leaves the owed try plainly done, and settles it; one that takes its touchdown back leaves no try."""
    gains = {HomeAway.AWAY: after[0] - before[0], HomeAway.HOME: after[1] - before[1]}
    moved = [side for side, gained in gains.items() if gained]
    side, gained = (moved[0], gains[moved[0]]) if len(moved) == 1 else (None, 0)
    touchdown = _TOUCHDOWN <= gained <= _TOUCHDOWN + 2
    owed, settled = watch.owed, []
    if owed is not None and side is owed.side:
        if owed.points is None and 0 < gained <= 2:
            owed.points = gained
            return []
        if owed.points is not None and gained == -owed.points:
            owed.points = None  # a correction: the try isn't done with
            return []
        if touchdown and not owed.posted:  # the plays had its touchdown first
            owed.posted, owed.points = True, gained - _TOUCHDOWN or None
            return []
    if owed is not None:
        settled = _try_ended(watch, ledger, tried=not (side is owed.side and gained <= -_TOUCHDOWN))
    if side is not None and touchdown:
        watch.owed = _OwedTry(side, watch.latest, posted=True, points=gained - _TOUCHDOWN or None)
    return settled


def _find_touchdown(owed: _OwedTry, ledger: PlayLedger, pending: PendingTry | None, done: int) -> None:
    """Tie the owed try to its touchdown's row, once the plays have it: its side's first touchdown since the try was
    first owed, or the one the plays owe a try now, whose row came before the scoreboard posted it. ``done`` is the
    side's newest touchdown already done with."""
    if owed.touchdown is not None:
        return
    found = ledger.touchdown_after(owed.side, max(owed.after, done))
    if found is not None:
        owed.touchdown = found.number
    elif pending is not None and pending.side is owed.side and pending.play > done:
        owed.touchdown = pending.play


def _try_done(
    watch: _TryWatch,
    owed: _OwedTry,
    ledger: PlayLedger,
    rule: rules.Overtime,
    *,
    known: bool,
    posting: bool,
    last: bool,
) -> list[SettledTry]:
    """The owed try, if it's done: its touchdown's row has the try's result, or the plays (read through, ``known``)
    have a later snap with none, once the scoreboard no longer owes its points (``posting``: they can post after the
    kickoff); on the final's ``last`` read, whatever it's come to. A row that no longer stands, or a touchdown that
    ended the game, leaves no try."""
    row = _touchdown_row(owed, ledger)
    if owed.touchdown is not None and row is None:
        return _try_ended(watch, ledger, tried=False)
    if row is not None:
        if row.conversion is not None:
            return _try_ended(watch, ledger)
        touchdown = PendingTry(owed.side, row.number)
        if not _try_owed(ledger, touchdown, row.quarter, rule):
            return _try_ended(watch, ledger, tried=False)
        if known and not posting and ledger.pending_try(row.quarter) != touchdown:
            return _try_ended(watch, ledger)
    return _try_ended(watch, ledger) if last else []


def _try_ended(watch: _TryWatch, ledger: PlayLedger, *, tried: bool = True) -> list[SettledTry]:
    """End the owed try: what it settled as, unless its touchdown has no try (``tried``). Its touchdown is done with
    either way, so it isn't watched again."""
    owed = watch.owed
    assert owed is not None
    watch.owed = None
    if owed.touchdown is not None:
        watch.done[owed.side] = max(owed.touchdown, watch.done.get(owed.side, -1))
    return [_settled_try(owed, _touchdown_row(owed, ledger))] if tried else []


def _touchdown_row(owed: _OwedTry, ledger: PlayLedger) -> FootballPlay | None:
    """The owed try's touchdown, as its row now stands, while it stands; None before the plays have it."""
    if owed.touchdown is None:
        return None
    row = ledger.touchdown_after(owed.side, owed.touchdown - 1)
    return row if row is not None and row.number == owed.touchdown else None


def _settled_try(owed: _OwedTry, row: FootballPlay | None) -> SettledTry:
    """What an owed try turned out to be: the kind its touchdown's ``row`` has a result for, else the kind the points
    the scoreboard posted for it say, else unsettled."""
    lines = tuple(owed.lines.items())
    if row is not None and row.extra_point is not None:
        return SettledTry(kind=TryOutcome.KICK, told_by=TryTold.PLAYS, lines=lines)
    if row is not None and row.two_point is not None:
        return SettledTry(kind=TryOutcome.TWO, told_by=TryTold.PLAYS, lines=lines)
    posted = _TRY_POINTS.get(owed.points)
    if posted is not None:
        return SettledTry(kind=posted, told_by=TryTold.POINTS, lines=lines)
    return SettledTry(kind=TryOutcome.UNSETTLED, lines=lines)


def _try_line_of(situation: Any, game: TeamGame, scorer: HomeAway, line: LineBasis) -> TryLine:
    """The scoreboard's down line (the row's ``situation``) while ``scorer``'s try is owed, each part classed alone by
    what it says of the try's kind (`TryLine`). ``line`` is what became of it: one left behind is from before the
    score, so it says nothing of the try."""
    read = _read_line(situation, game) if line is not LineBasis.LEFT_BEHIND else None
    if read is None:
        return TryLine(line=line)
    holder, raw_down = read.possession, situation.get("down")
    return TryLine(
        line=line,
        ball=TryBall.NONE if holder is None else TryBall.SCORER if holder is scorer else TryBall.OTHER,
        down=TryDown.GIVEN if isinstance(raw_down, int) and 1 <= raw_down <= 4 else TryDown.NONE,
        distance=_try_yards(situation.get("distance")),
        spot=_try_yards(situation.get("yardline_100")),
        words=_try_words(situation.get("text")),
    )


def _try_yards(raw: Any) -> TryYards:
    """What a yardage on the down line says of a try's kind (`_TRY_YARDS`)."""
    return _TRY_YARDS.get(raw, TryYards.NEITHER) if isinstance(raw, int) else TryYards.NONE


def _try_words(raw: Any) -> TryWords:
    """What the down line's words say of a try's kind: words for one kind name it; words for both, or for neither but
    a down and distance, don't."""
    if not isinstance(raw, str) or not raw.strip():
        return TryWords.NONE
    named = [kind for kind, words in _KIND_WORDS if words.search(raw)]
    if len(named) == 1:
        return named[0]
    return TryWords.DOWN if not named and _DOWN_WORDS.search(raw) else TryWords.OTHER


def _half_receiver(ledger: PlayLedger, *, known: bool) -> HalfReceiver | None:
    """Who receives the second half's kickoff, as the opening kickoff says, once the play feed has been read through
    (``known``): a ledger with only part of the game might not hold the opening kickoff, and its first kickoff in
    the first quarter could be a later one. None until then, or with no opening kickoff in the plays."""
    side = ledger.second_half_receiver() if known else None
    return HalfReceiver(side=side, basis=ReceiverBasis.OPENING_KICKOFF) if side is not None else None


def _without_plays(state: FootballGameState) -> FootballGameState:
    """A state no plays were read for. The counts only the plays give stay a gap, except where there is nothing
    to count: after the final, and the timeouts over halftime, which start over for the second half."""
    if state.interval is FootballInterval.FINAL:
        return _marked(state, dict.fromkeys(_COUNTS, FieldCoverage.NOT_APPLICABLE))
    if state.interval is FootballInterval.HALFTIME:
        return _marked(state, {FootballField.TIMEOUTS: FieldCoverage.NOT_APPLICABLE})
    return state


def _late(event: FootballEvent) -> FeedNote:
    """A late play's note: the entry by our own label, and its words for a stamped log only."""
    summary = event.summary
    words = summary.headline + (f" | {summary.detail}" if summary.detail else "")
    return FeedNote(FeedNoteKind.LATE_PLAY, entry=event.label, quoting=words)


def _board_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
    """What a scoreboard shows, to tell whether it moved."""
    situation = row.get("situation") or {}
    scores = ((row.get("away_team") or {}).get("score"), (row.get("home_team") or {}).get("score"))
    return (row.get("period"), row.get("clock"), scores, situation.get("possession_abbr"), situation.get("text"))


def _injury_events(tracked: _TrackedGame, row: Mapping[str, Any], now: datetime) -> list[FootballEvent]:
    """An event for each injury reported since the last look, or whose status changed.

    On a first look, only an injury reported within `INJURY_NEWS` is news; older ones are just noted.
    """
    seen = tracked.injuries
    current: dict[tuple[str, str], _Injury] = {}
    recent: set[tuple[str, str]] = set()
    for raw in row.get("injuries") or []:
        if isinstance(raw, Mapping) and isinstance(raw.get("player_name"), str):
            team = canonical_abbreviation(str(raw.get("team_abbr") or ""))
            injury = raw.get("injury") if isinstance(raw.get("injury"), str) else None
            reported = _Injury(raw["player_name"], team, injury, InjuryStatus(raw.get("state")))
            current[(reported.player, reported.team)] = reported
            reported_at = _instant(raw.get("reported_at"))
            if reported_at is not None and now - reported_at <= INJURY_NEWS:
                recent.add((reported.player, reported.team))
    tracked.injuries = {**(seen or {}), **current}
    events: list[FootballEvent] = []
    for key, reported in current.items():
        if seen is None and key not in recent:
            continue
        if seen is not None and key in seen and seen[key].status is reported.status:
            continue
        what = f" ({reported.injury})" if reported.injury else ""
        summary = PlaySummary(
            tone=PlayTone.ALERT,
            headline=f"{reported.status.headline} {reported.team}".strip(),
            detail=f"{reported.player}{what}, {reported.status.words}",
        )
        event_key = f"injury:{reported.team}:{reported.player}:{reported.status.value}"
        events.append(FootballEvent(key=event_key, kind=FootballEventKind.INJURY, summary=summary))
    return events


def _play(change: Mapping[str, Any]) -> FootballPlay | None:
    """A play-change record as a typed play, or None if it isn't readable as one."""
    raw = change.get("play")
    if not isinstance(raw, Mapping) or not isinstance(raw.get("play_number"), int):
        return None
    yards = raw.get("yards_gained")
    offense = raw.get("posteam_abbr")
    field_goal, extra_point, two_point = (
        raw.get(column) for column in ("field_goal_result", "extra_point_result", "two_point_conv_result")
    )
    return FootballPlay(
        number=raw["play_number"],
        revision=int(change.get("revision") or 0),
        play_type=FootballPlayType(raw.get("play_type")),
        quarter=int(raw.get("quarter") or 1),
        description=str(raw.get("description") or ""),
        offense=canonical_abbreviation(offense) if isinstance(offense, str) else None,
        yards_gained=yards if isinstance(yards, int) else None,
        first_down=bool(raw.get("first_down")),
        touchdown=bool(raw.get("touchdown")),
        interception=bool(raw.get("interception")),
        fumble_lost=bool(raw.get("fumble_lost")),
        penalty=bool(raw.get("penalty")),
        field_goal=FieldGoalResult(field_goal) if isinstance(field_goal, str) else None,
        extra_point=ConversionResult(extra_point) if isinstance(extra_point, str) else None,
        two_point=ConversionResult(two_point) if isinstance(two_point, str) else None,
    )


def _rows(body: Any) -> list[Mapping[str, Any]]:
    data = body.get("data") if isinstance(body, Mapping) else None
    return [row for row in data or [] if isinstance(row, Mapping)]


def _abbreviation(row: Mapping[str, Any], side: str) -> str | None:
    raw = (row.get(side) or {}).get("abbr")
    return canonical_abbreviation(raw) if isinstance(raw, str) else None


def _poll_every(body: Any) -> DurationSeconds:
    raw = ((body or {}).get("meta") or {}).get("recommended_poll_seconds")
    return DurationSeconds(int(raw)) if isinstance(raw, int) and raw > 0 else DEFAULT_POLL


def _instant(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _clock_seconds(raw: str) -> int:
    minutes, _, seconds = raw.partition(":")
    return int(minutes) * 60 + int(seconds or 0)


def _interval(status_detail: str) -> FootballInterval | None:
    detail = status_detail.strip().lower()
    return next((interval for start, interval in _INTERVALS if detail.startswith(start)), None)


def _ended_period(status_detail: str, period: int) -> int | None:
    """The period an end-of status says has just ended, or None where its words name none (``period`` is the row's).

    A bare ordinal is a quarter, unless the row's period is the overtime it would count (``End of 2nd`` in the
    second overtime): there the two agree, where a quarter would put the break four periods back."""
    match = _ENDED.fullmatch(status_detail.strip().lower())
    if match is None:
        return None
    if match["regulation"]:
        return _REGULATION_PERIODS
    ordinal, unit = match["ordinal"], match["unit"]
    if unit in _OVERTIME_UNITS:
        return _REGULATION_PERIODS + int(ordinal or 1)
    if ordinal is None:
        return None  # "End of Quarter" doesn't say which
    nth = int(ordinal)
    if unit is None and period == _REGULATION_PERIODS + nth:
        return period
    return nth if 1 <= nth <= _REGULATION_PERIODS else None


@dataclass(frozen=True, slots=True)
class _Line:
    """The scoreboard's down line as read: what of the next snap it places, and the checks it failed."""

    possession: HomeAway | None
    down: int | None
    distance: int | None
    yards_to_goal: int | None
    gaps: tuple[LineGap, ...]


def _read_line(situation: Any, game: TeamGame) -> _Line | None:
    """The scoreboard's down line (the row's ``situation``) as far as it can be placed; None when the row gives none.

    Nothing is placed without a side of the game's own to have the ball, and no down without its distance. A down
    stands without its spot: NFLMeta parses the spot from the line's words, and leaves it null when it can't or when
    the words disagree with the down, while it gives a line at all only with a valid down, distance and side. A spot
    on a goal line (0 or 100) is none a snap is taken from.
    """
    if not isinstance(situation, Mapping):
        return None
    holder = situation.get("possession_abbr")
    sides = {game.away.abbreviation: HomeAway.AWAY, game.home.abbreviation: HomeAway.HOME}
    possession = sides.get(canonical_abbreviation(holder)) if isinstance(holder, str) else None
    raw_down, raw_distance, raw_yards = (situation.get(k) for k in ("down", "distance", "yardline_100"))
    yards = raw_yards if isinstance(raw_yards, int) and 1 <= raw_yards <= 99 else None
    down = raw_down if isinstance(raw_down, int) and 1 <= raw_down <= 4 else None
    distance = max(raw_distance, 0) if isinstance(raw_distance, int) else None
    read = {LineGap.POSSESSION: possession, LineGap.SPOT: yards, LineGap.DOWN: down, LineGap.DISTANCE: distance}
    gaps = tuple(gap for gap, value in read.items() if value is None)
    if possession is None:
        return _Line(None, None, None, None, gaps)
    if down is None or distance is None:
        return _Line(possession, None, None, yards, gaps)
    return _Line(possession, down, distance, yards, gaps)


def _field_basis(
    state: FootballGameState,
    line: _Line | None,
    left_by: ScorePosting | None,
    call: KickoffCall | None,
    *,
    passed: bool,
) -> FieldBasis:
    """What ``state``'s field rests on: what became of the scoreboard's down ``line`` (left behind by ``left_by``),
    and what the plays inferred in the down's place or beside it (`_inferred`)."""
    if state.set_piece is None and state.coverage[FootballField.DOWN_DISTANCE] is FieldCoverage.NOT_APPLICABLE:
        return FieldBasis(line=LineBasis.BREAK)
    if left_by is not None:
        basis = FieldBasis(line=LineBasis.LEFT_BEHIND, left_by=left_by)
    elif line is None:
        basis = FieldBasis(line=LineBasis.ABSENT)
    else:
        basis = FieldBasis(line=LineBasis.TAKEN if line.down is not None else LineBasis.UNREADABLE, gaps=line.gaps)
    plays, why = _inferred(state, call, passed=passed)
    return dataclasses.replace(basis, plays=plays, why=why) if plays is not None else basis


_TRY_KINDS = {SetPiece.EXTRA_POINT: TryKind.KICK, SetPiece.TWO_POINT: TryKind.TWO, SetPiece.TRY: TryKind.UNKNOWN}


def _inferred(
    state: FootballGameState, call: KickoffCall | None, *, passed: bool
) -> tuple[PlaysBasis | None, KickoffReason | TryKind | None]:
    """What the plays put in ``state``'s down's place or beside it, and why: the kickoff ``call`` (set aside when the
    scoreboard has ``passed`` it), a try by its kind, the 1st and 10 a kickoff left, or the spot a kick gave the
    scoreboard's own down."""
    piece = state.set_piece
    if piece is not None and piece.is_try:
        return PlaysBasis.TRY, _TRY_KINDS[piece]
    if piece is SetPiece.KICKOFF:
        return PlaysBasis.KICKOFF, call.reason if call is not None else None
    if state.coverage[FootballField.DOWN_DISTANCE] is FieldCoverage.INFERRED:
        return PlaysBasis.AFTER_KICKOFF, None
    if state.down is not None and state.coverage[FootballField.SPOT] is FieldCoverage.INFERRED:
        return PlaysBasis.SPOT_FROM_KICK, None
    if passed and call is not None and state.interval is None and state.down is None:
        return PlaysBasis.KICKOFF_SET_ASIDE, call.reason
    return None, None


def _state(row: Mapping[str, Any], game: TeamGame) -> FootballGameState:
    """The scoreboard row as a football state, with what each field rests on.

    The row has no timeouts or challenges; only the plays can give those (`_with_plays`). A part the row leaves
    out shows a stand-in where the board needs one: the 1st period, a 0:00 clock, play on. The next snap's
    possession, down and spot are None when the row doesn't place them (`_read_line`: a down stands without its spot),
    and mean nothing over halftime or after the final. Over halftime what's left to tell is who receives the second
    half's kickoff, which only the plays may (`receiving`); at the end of a tied regulation, overtime's coin toss
    hasn't said yet.

    A break whose words name the period it ends (`_ended_period`) is that period's, whatever the row's period says:
    the row's can already read the period to come, as at a tied regulation's end, which then drew as overtime's.
    """
    final = row["phase"] == NflPhase.POST
    detail = row.get("status_detail")
    period, clock = int(row["period"]), row.get("clock")
    ended = None if final else _ended_period(str(detail or ""), period)
    interval: FootballInterval | None
    if ended is not None:
        period = ended
        interval = FootballInterval.HALFTIME if ended == _HALFTIME_PERIOD else FootballInterval.END_OF_QUARTER
    else:
        interval = FootballInterval.FINAL if final else _interval(str(detail or ""))
        if interval is FootballInterval.HALFTIME and period > _HALFTIME_PERIOD:
            interval = FootballInterval.END_OF_QUARTER  # words that read as halftime past the 2nd: overtime has none
    # Between quarters the situation is the next snap's, by the same team; over halftime it's stale.
    live = row["phase"] == NflPhase.IN and interval is not FootballInterval.HALFTIME
    line = _read_line(row.get("situation"), game) if live else None
    possession, down, distance, yards_to_goal = (
        (line.possession, line.down, line.distance, line.yards_to_goal)
        if line is not None
        else (None, None, None, None)
    )
    coverage = {
        FootballField.PERIOD: FieldCoverage.REPORTED if period >= 1 else FieldCoverage.DEFAULTED,
        FootballField.CLOCK: FieldCoverage.REPORTED if clock else FieldCoverage.DEFAULTED,
        FootballField.INTERVAL: FieldCoverage.REPORTED if final or detail else FieldCoverage.DEFAULTED,
        FootballField.TIMEOUTS: FieldCoverage.UNAVAILABLE,
        FootballField.CHALLENGES: FieldCoverage.UNAVAILABLE,
        FootballField.RECEIVING: FieldCoverage.NOT_APPLICABLE,  # only halftime, and a tied regulation's end, await one
    }
    if live:
        coverage.update(
            {
                FootballField.POSSESSION: _from_feed(possession),
                FootballField.DOWN_DISTANCE: _from_feed(down),
                FootballField.SPOT: _from_feed(yards_to_goal),
            }
        )
    else:
        coverage.update(dict.fromkeys(_NEXT_SNAP, FieldCoverage.NOT_APPLICABLE))
        if not final:
            coverage[FootballField.RECEIVING] = FieldCoverage.UNAVAILABLE  # halftime's receiver, until the plays say
    state = FootballGameState(
        period=max(period, 1),
        clock_seconds=_clock_seconds(str(clock or "0:00")),
        away_score=int(row["away_team"]["score"]),
        home_score=int(row["home_team"]["score"]),
        possession=possession,
        down=down,
        distance=distance,
        yards_to_goal=yards_to_goal,
        interval=interval,
        coverage=CoverageMap.of(coverage),
    )
    if state.overtime_next:  # overtime's coin toss decides who receives
        state = _marked(state, {FootballField.RECEIVING: FieldCoverage.UNAVAILABLE})
    return state
