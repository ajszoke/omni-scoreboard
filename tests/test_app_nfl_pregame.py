"""NFL's pregame card from the pipeline: one card per upcoming game, its window on the card, a reschedule updating it in
place, what takes it down, and its records counted until it may first show and frozen from then."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from omni.app.nfl_pipeline import PREGAME_LAYOUT, LiveFootballPipeline
from omni.cards.base import CardId, CardKind, DisplayTiming, ScoreboardCard
from omni.cards.football import FootballPregamePayload, ScheduledKickoff
from omni.core.clock import ClockReading, FakeClock
from omni.core.enum import DisplayPriority, GameStatus, League, PanelProfile
from omni.core.ids import LeagueScopedId
from omni.core.time import DurationSeconds
from omni.domain.contest import TeamGame
from omni.domain.football_records import FootballRecord, RegularSeasonRecords
from omni.preferences.favorites import Favorites
from omni.providers.nfl_teams import NflTeamRegistry
from omni.providers.nflmeta import NFLMETA_SOURCE
from omni.queue.delay_policy import DelayPolicy
from omni.queue.scheduler import InterleavedCardQueue
from tests.test_app_nfl_pipeline import KICKOFF, FakeNflFeeds

KICK = datetime(2026, 12, 6, 21, 25, tzinfo=timezone.utc)  # 4:25 PM Eastern
LEAD = timedelta(minutes=90)
_TEAMS = NflTeamRegistry.default(source=NFLMETA_SOURCE)
R = FootballRecord


def upcoming(
    raw: str = "401",
    away: str = "CAR",
    home: str = "MIN",
    *,
    kickoff: datetime = KICK,
    status: GameStatus = GameStatus.PREGAME,
) -> TeamGame:
    return TeamGame(
        id=LeagueScopedId(League.NFL, NFLMETA_SOURCE, raw),
        league=League.NFL,
        status=status,
        scheduled_start=kickoff,
        away=_TEAMS.resolve(away),
        home=_TEAMS.resolve(home),
    )


def records(week: int = 12, away: FootballRecord | None = R(wins=6, losses=5)) -> RegularSeasonRecords:
    return RegularSeasonRecords(away=away, home=R(wins=8, losses=3), season=2026, through_week=week, snapshot="s1")


class FakeRecords:
    """A records source a test sets: what it says now, and every game it was asked about, and when."""

    def __init__(self, said: RegularSeasonRecords | None = None) -> None:
        self.said = said
        self.asked: list[tuple[LeagueScopedId, datetime]] = []

    def records(self, game: TeamGame, as_of: datetime) -> RegularSeasonRecords | None:
        self.asked.append((game.id, as_of))
        return self.said


class Board:
    """The pipeline, with a records source, on a fake clock from ``start``."""

    def __init__(
        self,
        start: datetime = KICK - timedelta(hours=3),
        *,
        said: RegularSeasonRecords | None = None,
        favorites: Favorites = Favorites(),
        with_records: bool = True,
    ) -> None:
        self.clock = FakeClock(start)
        self.feeds = FakeNflFeeds()
        self.queue = InterleavedCardQueue()
        self.records = FakeRecords(said)
        self.pipeline = LiveFootballPipeline(
            feeds=self.feeds,
            delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(45)),
            queue=self.queue,
            favorites=favorites,
            records=self.records if with_records else None,
        )

    @property
    def now(self) -> ClockReading:
        return self.clock.read()

    def at(self, instant: datetime, *games: TeamGame) -> tuple[CardId, ...]:
        """Move on to ``instant`` and refresh; the pregame cards surfaced."""
        self.clock.advance(instant - self.clock.now())
        return self.pipeline.refresh(games, at=self.now).pregames

    def card(self, game: TeamGame) -> ScoreboardCard[FootballPregamePayload] | None:
        return self.queue.card(f"{game.id}:pregame")

    def payload(self, game: TeamGame) -> FootballPregamePayload:
        card = self.card(game)
        assert card is not None
        return card.payload


GAME = upcoming()
KEY = "nfl:nflmeta:401:pregame"


def test_an_upcoming_game_has_a_pregame_card_whose_window_is_its_own() -> None:
    board = Board(said=records())
    assert board.at(KICK - timedelta(hours=3), GAME) == (CardId(KEY),)
    card = board.card(GAME)
    assert card is not None and card.kind is CardKind.PREGAME and card.contest == GAME
    assert card.timing == DisplayTiming(
        available_at=KICK - LEAD, min_display=DurationSeconds(8), max_display=DurationSeconds(8), expires_at=KICK
    )
    assert card.payload == FootballPregamePayload(kickoff=ScheduledKickoff(KICK, NFLMETA_SOURCE), records=records())
    assert card.layout_support == PREGAME_LAYOUT and all(PREGAME_LAYOUT.supports(profile) for profile in PanelProfile)
    assert card.priority.band is DisplayPriority.NORMAL
    assert board.at(KICK - timedelta(hours=2), GAME) == ()  # nothing changed: not staged again
    assert board.queue.eligible(board.now, PanelProfile.QUAD_128X64) == []  # its window isn't open yet
    board.at(KICK - LEAD, GAME)
    assert [each.dedupe_key.raw for each in board.queue.eligible(board.now, PanelProfile.QUAD_128X64)] == [KEY]


def test_a_favorite_s_pregame_is_in_the_favorite_band() -> None:
    board = Board(favorites=Favorites({League.NFL: ["CAR"]}))
    board.at(KICK - timedelta(hours=1), GAME)
    card = board.card(GAME)
    assert card is not None and card.priority.band is DisplayPriority.FAVORITE
    assert card.priority.reasons == ("favorite #1 CAR",)


def test_a_scheduled_game_has_one_as_a_pregame_one_does_and_a_kickoff_to_be_set_has_none() -> None:
    board = Board()
    board.at(KICK - timedelta(hours=2), upcoming(status=GameStatus.SCHEDULED))
    assert board.card(GAME) is not None
    board.at(KICK - timedelta(hours=2), dataclasses.replace(GAME, start_tbd=True))
    assert board.card(GAME) is None


def test_a_reschedule_updates_the_same_card_and_its_window_in_place() -> None:
    board = Board()
    board.at(KICK - timedelta(hours=1), GAME)
    later = KICK + timedelta(hours=3)  # flexed to the night game
    assert board.at(KICK - timedelta(minutes=50), upcoming(kickoff=later)) == (CardId(KEY),)
    card = board.card(GAME)
    assert card is not None and card.timing.available_at == later - LEAD and card.timing.expires_at == later
    assert card.payload.kickoff.at == later
    assert board.queue.eligible(board.now, PanelProfile.QUAD_128X64) == []  # its new window hasn't opened
    assert len(board.queue) == 1  # still the one card


@pytest.mark.parametrize(
    "status",
    [
        GameStatus.LIVE,
        GameStatus.DELAYED,
        GameStatus.SUSPENDED,
        GameStatus.POSTPONED,
        GameStatus.CANCELED,
        GameStatus.FINAL,
        GameStatus.UNKNOWN,
    ],
)
def test_a_status_that_isn_t_upcoming_takes_it_down_before_kickoff(status: GameStatus) -> None:
    board = Board(said=records())
    board.at(KICK - timedelta(minutes=30), GAME)
    board.at(KICK - timedelta(minutes=5), dataclasses.replace(GAME, status=status))
    assert board.card(GAME) is None


def test_a_game_that_leaves_the_slate_takes_its_card_and_records_with_it() -> None:
    board = Board(said=records())
    board.at(KICK - timedelta(minutes=30), GAME)
    board.at(KICK - timedelta(minutes=29))
    assert board.card(GAME) is None
    board.records.said = records(week=11)
    board.at(KICK - timedelta(minutes=28), GAME)  # back: its records are counted afresh
    assert board.payload(GAME).records == records(week=11)


def test_a_game_late_to_start_has_no_pregame_past_its_kickoff() -> None:
    """Still listed pregame after its kickoff (a delayed start, or a slate that hasn't caught up), it has no card:
    the queue lets it go at kickoff, and the pipeline stages none past it."""
    board = Board()
    board.at(KICK - timedelta(minutes=1), GAME)
    assert board.card(GAME) is not None
    assert board.at(KICK, GAME) == () and board.card(GAME) is None
    assert board.at(KICK + timedelta(minutes=10), GAME) == () and board.card(GAME) is None
    board.feeds.answer(dataclasses.replace(GAME, status=GameStatus.LIVE), KICKOFF, board.now)
    board.at(KICK + timedelta(minutes=11), dataclasses.replace(GAME, status=GameStatus.LIVE))
    assert board.card(GAME) is None  # live now: its live card's, once the delay clears


def test_a_card_the_queue_let_go_isn_t_staged_again_for_the_same_kickoff_but_is_for_a_new_one() -> None:
    """The queue drops an unaired card once less than its turn is left (and any at its expiry), wall clock or not.
    The pipeline stages it again only for a new kickoff."""
    board = Board()
    board.at(KICK - timedelta(seconds=30), GAME)
    board.clock.advance(timedelta(seconds=25))  # 5 s left: less than a turn
    assert [missed.card.dedupe_key.raw for missed in board.queue.prune(board.now)] == [KEY]
    assert board.at(KICK - timedelta(seconds=4), GAME) == () and board.card(GAME) is None
    moved = KICK + timedelta(minutes=15)
    assert board.at(KICK - timedelta(seconds=3), upcoming(kickoff=moved)) == (CardId(KEY),)
    card = board.card(GAME)
    assert card is not None and card.timing.expires_at == moved


# --- the records ---------------------------------------------------------------------------------------------------


def test_records_are_counted_afresh_until_the_window_opens_then_frozen_until_the_card_is_gone() -> None:
    board = Board(said=records(week=11))
    board.at(KICK - timedelta(hours=3), GAME)
    assert board.payload(GAME).records == records(week=11)
    board.records.said = records(week=12)  # a newer snapshot before the window opens
    assert board.at(KICK - timedelta(hours=2), GAME) == (CardId(KEY),)
    assert board.payload(GAME).records == records(week=12)
    board.at(KICK - LEAD, GAME)  # the window opens: frozen
    asked = len(board.records.asked)
    board.records.said = records(week=12, away=R(wins=7, losses=5))  # a correction after that
    assert board.at(KICK - timedelta(minutes=30), GAME) == ()
    assert board.payload(GAME).records == records(week=12) and len(board.records.asked) == asked


def test_a_card_whose_window_opened_without_records_takes_the_first_that_come_and_keeps_them() -> None:
    board = Board()
    board.at(KICK - timedelta(minutes=60), GAME)
    assert board.payload(GAME).records is None
    board.records.said = records()
    assert board.at(KICK - timedelta(minutes=50), GAME) == (CardId(KEY),)
    assert board.payload(GAME).records == records()
    board.records.said = None  # the snapshot can no longer verify them: the card keeps what it showed
    board.at(KICK - timedelta(minutes=40), GAME)
    assert board.payload(GAME).records == records()


def test_without_a_records_source_the_card_shows_its_kickoff_alone() -> None:
    board = Board(with_records=False)
    board.at(KICK - timedelta(minutes=60), GAME)
    assert board.payload(GAME).records is None


def test_the_policy_s_view_never_carries_the_pregame_s_records() -> None:
    """An upcoming game isn't in the policy's view, and a live one's records stay unknown, records source or not."""
    board = Board(said=records())
    assert board.pipeline.refresh((GAME,), at=board.now).policy.games == {}
    live = dataclasses.replace(GAME, status=GameStatus.LIVE)
    board.feeds.answer(live, KICKOFF, board.now)
    board.clock.advance(timedelta(seconds=45))
    facts = board.pipeline.refresh((live,), at=board.now).policy.games[live.id]
    assert facts.records is None
