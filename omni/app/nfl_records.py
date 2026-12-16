"""NFL's pregame records: each club's regular-season W-L-T, counted by Omni from nflverse's schedule.

**Which game.** A board's game is NFLMeta's; the schedule's is nflverse's (`omni.providers.nflverse_schedules`). They
are matched by a typed identity (`ScheduleIdentity`): the same season (the year it began, so a January or February
postseason game is the year before's), a compatible type (the regular season's REG; the postseason's WC, DIV, CON or
SB; any while NFLMeta can't say), and the same away and home franchises, with the kickoffs no more than
`KICKOFF_TOLERANCE` apart to corroborate it. Anything but exactly one candidate is no match, and the card shows no
records. A preseason game has none, and neither has a game in week 1, with no week before it.

**Through which week.** The records count through the latest regular-season week settled before the game's own: a
regular-season game's weeks before its own, a postseason game's whole regular season. A week is settled when every
game filed under it has a final that counts, and a final counts once its kickoff is `SETTLED_AFTER` before the moment
the records are counted. So a week with a game still to play, or postponed and not yet re-filed, holds the cutoff at
the week before, and a final the file holds that the board couldn't have seen yet (a replay against today's file)
never counts. A club with a game of its own through the cutoff that doesn't count (a postponed game left behind in an
earlier week) has no record: None, never a guess, and never a made-up 0-0.

**Counting.** Only complete regular-season finals: each a win and a loss, or a tie for both clubs.

**Venues.** The same match gives a game's venue (`ScheduleBook.venue`): whether the schedule plays it at the home
team's site or a neutral one, as a fact naming the schedule's game and the snapshot it was read from
(`omni.models.states.VenueFact`). NFLMeta never says, and the NFL win-probability model scores only a home site. A
game with no single match, or whose row doesn't say, has no venue: unknown, never home.

**Render-only.** The records ride on the pregame card (`omni.cards.football.FootballPregamePayload`) and, with the
game's result counted in, on the final's (`LiveFootballCardPayload.records`), and nowhere else. The board's policy
never reads them: NFL's `GameFacts.records` stays unknown, so they move no share, turn or stake.

**On the board** (`PlannedNflRecords`), the schedule is read through the board's plan when the pipeline asks for a
game's records (`PollSource.SCHEDULE_RELEASE`, backfill, on nflverse's own account, never NFLMeta's): when there's
no snapshot, or the one in hand was fetched `REFRESH_EVERY` ago. A failed read is asked again on the release's own
cadence (`SCHEDULE_RELEASE_POLICY`), the snapshot in hand standing meanwhile. Each read is kept in a cache, so a
restart starts from it. A venue is read from the snapshot in hand alone: asking for one never asks for a read.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from omni.app.poll_plan import PollKey, PollPlan, PollPolicy, PollPriority, PollSource
from omni.core.clock import Clock
from omni.core.enum import League, SeasonStage
from omni.core.ids import LeagueScopedId
from omni.domain.contest import TeamGame
from omni.domain.football_records import FootballRecord, RegularSeasonRecords
from omni.models.states import Venue, VenueFact
from omni.providers.base import CurrentSlate, PollScope
from omni.providers.nflverse_schedules import (
    NFLVERSE_SOURCE,
    SCHEDULE_TIMEZONE,
    NflGameType,
    NflLocation,
    ScheduleCache,
    ScheduleGame,
    ScheduleSnapshot,
)

__all__ = [
    "KICKOFF_TOLERANCE",
    "REFRESH_EVERY",
    "SCHEDULE_RELEASE_KEY",
    "SCHEDULE_RELEASE_POLICY",
    "SETTLED_AFTER",
    "NflRecords",
    "NflVenues",
    "PlannedNflRecords",
    "ScheduleBook",
    "ScheduleIdentity",
    "season_of",
]

KICKOFF_TOLERANCE = timedelta(hours=48)  # a flexed or weather-moved kickoff is still the same game
SETTLED_AFTER = timedelta(hours=6)  # a final counts once its kickoff is this long past
REFRESH_EVERY = timedelta(days=1)  # the schedule is read again once the snapshot in hand is this old
# The release is read once a day at most; this is how soon a failed read is asked again.
SCHEDULE_RELEASE_POLICY = PollPolicy(
    every=timedelta(hours=1), keep_for=timedelta(days=2), answer_within=timedelta(minutes=2)
)
SCHEDULE_RELEASE_KEY: PollKey[ScheduleSnapshot] = PollKey(
    PollSource.SCHEDULE_RELEASE, PollScope(NFLVERSE_SOURCE, League.NFL, CurrentSlate())
)
_FIRST_POSTSEASON_MONTH = 1  # a season's postseason runs into January and February of the next year
_LAST_POSTSEASON_MONTH = 2

_VENUES = {NflLocation.HOME: Venue.HOME_SITE, NflLocation.NEUTRAL: Venue.NEUTRAL_SITE}

_TYPES: dict[SeasonStage, frozenset[NflGameType]] = {
    SeasonStage.REGULAR: frozenset({NflGameType.REGULAR}),
    SeasonStage.POSTSEASON: frozenset(kind for kind in NflGameType if kind.postseason),
    SeasonStage.UNKNOWN: frozenset(NflGameType),
}


def season_of(kickoff: datetime) -> int:
    """The season a kickoff falls in, by the year it began: a game in January or February is the year before's."""
    local = kickoff.astimezone(SCHEDULE_TIMEZONE)
    postseason = _FIRST_POSTSEASON_MONTH <= local.month <= _LAST_POSTSEASON_MONTH
    return local.year - 1 if postseason else local.year


@dataclass(frozen=True, slots=True)
class ScheduleIdentity:
    """Which of the schedule's games a board's game is."""

    contest: LeagueScopedId  # the board's (NFLMeta's) game
    scheduled: ScheduleGame  # nflverse's


class ScheduleBook:
    """One snapshot, indexed for matching and counting."""

    def __init__(self, snapshot: ScheduleSnapshot) -> None:
        self.snapshot = snapshot
        self._pairs: dict[tuple[int, str, str], list[ScheduleGame]] = defaultdict(list)
        self._regular: dict[int, dict[int, list[ScheduleGame]]] = defaultdict(lambda: defaultdict(list))
        for game in snapshot.games:
            self._pairs[(game.season, game.away, game.home)].append(game)
            if game.game_type is NflGameType.REGULAR:
                self._regular[game.season][game.week].append(game)

    def identify(self, game: TeamGame) -> ScheduleIdentity | None:
        """The schedule's game ``game`` is, or None with no single match."""
        types = _TYPES.get(game.stage)
        if types is None:
            return None  # a preseason or exhibition game: no regular-season game to be
        candidates = [
            scheduled
            for scheduled in self._pairs.get(
                (season_of(game.scheduled_start), game.away.abbreviation, game.home.abbreviation), ()
            )
            if scheduled.game_type in types and abs(scheduled.kickoff - game.scheduled_start) <= KICKOFF_TOLERANCE
        ]
        if len(candidates) != 1:
            return None
        return ScheduleIdentity(game.id, candidates[0])

    def venue(self, game: TeamGame) -> VenueFact | None:
        """Where the schedule plays ``game``; None when it isn't matched, or its row doesn't say."""
        identity = self.identify(game)
        scheduled = identity.scheduled if identity is not None else None
        location = scheduled.location if scheduled is not None else None
        if scheduled is None or location is None:
            return None
        return VenueFact(
            venue=_VENUES[location],
            source=NFLVERSE_SOURCE,
            revision=self.snapshot.revision,
            scheduled=scheduled.game_id,
        )

    def records(self, game: TeamGame, as_of: datetime) -> RegularSeasonRecords | None:
        """Both clubs' records for ``game`` as counted at ``as_of``; None when the game isn't matched, no week is
        settled before it, or neither club's record can be verified."""
        identity = self.identify(game)
        if identity is None:
            return None
        scheduled = identity.scheduled
        weeks = self._regular.get(scheduled.season, {})
        before = scheduled.week if scheduled.game_type is NflGameType.REGULAR else None
        prior = {week: games for week, games in weeks.items() if before is None or week < before}
        settled = [week for week, games in prior.items() if all(_counts(each, as_of) for each in games)]
        if not settled:
            return None
        cutoff = max(settled)
        through = [each for week, games in prior.items() if week <= cutoff for each in games]
        away, home = _record(scheduled.away, through, as_of), _record(scheduled.home, through, as_of)
        if away is None and home is None:
            return None
        return RegularSeasonRecords(
            away=away,
            home=home,
            season=scheduled.season,
            through_week=cutoff,
            snapshot=self.snapshot.revision,
            game_week=before,
        )


def _counts(game: ScheduleGame, as_of: datetime) -> bool:
    """Whether a regular-season game's final counts at ``as_of``: it has one, and it's long enough over."""
    return game.score is not None and game.kickoff + SETTLED_AFTER <= as_of


def _record(club: str, games: list[ScheduleGame], as_of: datetime) -> FootballRecord | None:
    """``club``'s record from ``games``; None if one of its own doesn't count yet."""
    wins = losses = ties = 0
    for game in games:
        if club not in (game.away, game.home):
            continue
        score = game.score
        if score is None or not _counts(game, as_of):
            return None
        mine, theirs = (score.away, score.home) if club == game.away else (score.home, score.away)
        if mine > theirs:
            wins += 1
        elif mine < theirs:
            losses += 1
        else:
            ties += 1
    return FootballRecord(wins=wins, losses=losses, ties=ties)


class NflRecords(Protocol):
    """Where the NFL pipeline gets a game's records for its pregame card."""

    def records(self, game: TeamGame, as_of: datetime) -> RegularSeasonRecords | None:
        """``game``'s clubs' records as counted at ``as_of``; None without them."""
        ...  # pragma: no cover


class NflVenues(Protocol):
    """Where the board reads an NFL game's venue: the schedule release's word, as a fact."""

    def venue(self, game: TeamGame) -> VenueFact | None:
        """Where ``game`` is played; None when nothing says."""
        ...  # pragma: no cover


class PlannedNflRecords:
    """NFL's records on the board: nflverse's schedule read through the plan, at most once a day, and cached."""

    def __init__(
        self,
        plan: PollPlan,
        clock: Clock,
        read: Callable[[datetime], ScheduleSnapshot],
        *,
        cache: ScheduleCache | None = None,
    ) -> None:
        if PollSource.SCHEDULE_RELEASE not in plan.capacity():
            raise ValueError("the plan has no policy for NFL's schedule release")
        self._plan = plan
        self._clock = clock
        self._read = read
        self._cache = cache
        self._lock = threading.Lock()  # the book, shared with the poller's worker as its read returns
        held = cache.load() if cache is not None else None
        self._book = ScheduleBook(held) if held is not None else None

    @property
    def snapshot(self) -> ScheduleSnapshot | None:
        """The snapshot the records are counted from; None before the first."""
        with self._lock:
            return self._book.snapshot if self._book is not None else None

    def records(self, game: TeamGame, as_of: datetime) -> RegularSeasonRecords | None:
        """``game``'s records from the snapshot in hand, asking for a newer one when it's due."""
        at = self._clock.read()
        with self._lock:
            book = self._book
        if book is None or at.utc >= book.snapshot.fetched + REFRESH_EVERY:
            self._plan.want(SCHEDULE_RELEASE_KEY, self._fetch, priority=PollPriority.BACKFILL, at=at)
        return book.records(game, as_of) if book is not None else None

    def venue(self, game: TeamGame) -> VenueFact | None:
        """``game``'s venue from the snapshot in hand; None without one. It asks for no read of its own."""
        with self._lock:
            book = self._book
        return book.venue(game) if book is not None else None

    def _fetch(self, asked: datetime) -> ScheduleSnapshot:
        snapshot = self._read(asked)
        book = ScheduleBook(snapshot)
        with self._lock:
            self._book = book
        self._plan.drop(SCHEDULE_RELEASE_KEY)  # read: not asked again until it's a day old
        if self._cache is not None:
            self._cache.save(snapshot)
        return snapshot
