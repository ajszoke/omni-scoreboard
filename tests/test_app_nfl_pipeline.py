"""Tests for LiveFootballPipeline: NFL's answers into delay-safe cards on the shared board's queue.

Every test drives `LiveFootballPipeline.refresh` over a fake `NflFeeds` on a `FakeClock`, with a 45 s NFL delay
unless it says otherwise. Plays and states are synthetic.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection
import dataclasses
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from omni.app.football_board import METER_LAG, METER_MAX_AGE
from omni.app.nfl_feeds import NflReading
from omni.app.nfl_pipeline import LiveFootballPipeline, NflCardPolicy
from omni.app.nfl_red_zone import RedZoneLens
from omni.app.pipeline import MeterReading, PipelineResult
from omni.cards.base import CardId, CardKind, DedupeKey, EndBasis, GameEnd, ScoreboardCard
from omni.cards.football import LiveFootballCardPayload, StripPanel
from omni.core.clock import ClockReading, FakeClock, MonotonicTime
from omni.core.enum import DisplayPriority, GameStatus, HomeAway, League, PanelProfile
from omni.core.ids import LeagueScopedId
from omni.core.time import DurationSeconds
from omni.domain.baseball import WinProbability
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState, FootballInterval, PlaySummary, PlayTone, SetPiece
from omni.domain.football_basis import (
    FieldBasis,
    KickoffReason,
    LineBasis,
    LineGap,
    PlaysBasis,
    SettledTry,
    TryLine,
    TryOutcome,
    TryTold,
)
from omni.domain.basketball import BySide
from omni.domain.football_box import FootballBox, PlayerGameLine, TeamGameStats
from omni.domain.football_records import FootballRecord, RegularSeasonRecords
from omni.events.football import EntryLabel, FootballEvent, FootballEventKind
from omni.models.states import HalfReceiver
from omni.preferences.favorites import Favorites
from omni.providers.nfl_teams import NflTeamRegistry
from omni.providers.nflmeta import (
    NFLMETA_SOURCE,
    ClockPlace,
    ClockVerdict,
    FeedNote,
    FeedNoteKind,
    NflLiveSnapshot,
    NflPhase,
)
from omni.queue.delay_policy import DelayPolicy
from omni.queue.scheduler import InterleavedCardQueue
from omni.tower.interruption import Interruption, InterruptionReason

T = datetime(2026, 11, 22, 18, 0, tzinfo=timezone.utc)
LAG = 45
LATE_COPY = ClockVerdict(ClockPlace.LATE_COPY)  # a held row's verdict: a copy from before the newest
LONG = timedelta(minutes=10)  # how long a test's answer is current unless the test is about staleness
_TEAMS = NflTeamRegistry.default(source=NFLMETA_SOURCE)


def nfl_game(raw: str = "401", away: str = "DAL", home: str = "PHI", status: GameStatus = GameStatus.LIVE) -> TeamGame:
    return TeamGame(
        id=LeagueScopedId(League.NFL, NFLMETA_SOURCE, raw),
        league=League.NFL,
        status=status,
        scheduled_start=T,
        away=_TEAMS.resolve(away),
        home=_TEAMS.resolve(home),
    )


def drive(
    away: int = 0,
    home: int = 0,
    *,
    period: int = 1,
    clock: int = 600,
    down: int = 1,
    to_go: int = 60,
    interval: FootballInterval | None = None,
) -> FootballGameState:
    """A moment of a game: AWAY's ball, ``down`` and 10 at ``to_go`` yards from the goal, or a break."""
    if interval is not None:
        return FootballGameState(period=period, clock_seconds=0, away_score=away, home_score=home, interval=interval)
    return FootballGameState(
        period=period,
        clock_seconds=clock,
        away_score=away,
        home_score=home,
        possession=HomeAway.AWAY,
        down=down,
        distance=10,
        yards_to_goal=to_go,
    )


KICKOFF = FootballGameState(
    period=1,
    clock_seconds=900,
    away_score=0,
    home_score=0,
    possession=HomeAway.HOME,
    yards_to_goal=65,
    set_piece=SetPiece.KICKOFF,
)


def play(key: str, written: datetime, *, major: bool = False, headline: str = "RUN +4") -> FootballEvent:
    """A synthetic play: a score is major, a run routine."""
    tone = PlayTone.SCORE if major else PlayTone.STANDARD
    return FootballEvent(
        key=key,
        kind=FootballEventKind.PLAY,
        summary=PlaySummary(tone=tone, headline=headline, detail="A synthetic play."),
        written_at=written,
    )


class FakeNflFeeds:
    """NFL feeds a test hands answers to: each taken once, oldest first; the newest stays readable. The market's
    readings, as they arrived, are read as of a moment."""

    def __init__(self) -> None:
        self.waiting: dict[LeagueScopedId, list[NflReading]] = defaultdict(list)
        self.newest: dict[LeagueScopedId, NflReading] = {}
        self.taken: list[LeagueScopedId] = []
        self.market: list[MeterReading] = []
        self.again: list[LeagueScopedId] = []  # each game the pipeline asked to be read again

    def answer(
        self,
        game: TeamGame,
        state: FootballGameState | None,
        arrived: ClockReading,
        *,
        events: tuple[FootballEvent, ...] = (),
        phase: NflPhase | None = None,
        observed: datetime | None = None,
        break_ends_at: datetime | None = None,
        current_for: timedelta | None = LONG,
        poll_every: int = 10,
        notes: tuple[FeedNote, ...] = (),
        receiver: HalfReceiver | None = None,
        basis: FieldBasis | None = None,
        box: FootballBox | None = None,
        tries: tuple[SettledTry, ...] = (),
        clock: ClockVerdict = ClockVerdict(),
        untimed: bool = False,
    ) -> None:
        snapshot = NflLiveSnapshot(
            game=game,
            phase=phase if phase is not None else (NflPhase.IN if state is not None else NflPhase.PRE),
            state=state,
            events=events,
            caught_up=True,
            break_ends_at=break_ends_at,
            observed_at=None if untimed else observed if observed is not None else arrived.utc,
            poll_every=DurationSeconds(poll_every),
            notes=notes,
            receiver=receiver,
            basis=basis,
            box=box,
            tries=tries,
            clock=clock,
        )
        reading = NflReading(snapshot, arrived, current_for)
        self.waiting[game.id].append(reading)
        self.newest[game.id] = reading

    def take(self, game: TeamGame) -> list[NflReading]:
        self.taken.append(game.id)
        return self.waiting.pop(game.id, [])

    def latest(self, game: TeamGame) -> NflReading | None:
        return self.newest.get(game.id)

    def read_again(self, games: Collection[LeagueScopedId]) -> None:
        self.again.extend(games)

    def win_probability(self, game: TeamGame, as_of: ClockReading) -> MeterReading | None:
        arrived = [reading for reading in self.market if reading.received.monotonic <= as_of.monotonic]
        return arrived[-1] if arrived else None


class FakeRecords:
    """A records source that says ``said`` for any game, and notes when it was asked."""

    def __init__(self, said: RegularSeasonRecords | None) -> None:
        self.said = said
        self.asked: list[datetime] = []

    def records(self, game: TeamGame, as_of: datetime) -> RegularSeasonRecords | None:
        self.asked.append(as_of)
        return self.said


class Board:
    """The pipeline, its feeds and its queue on a fake clock that starts at ``T``, with a records source if given."""

    def __init__(
        self,
        *,
        favorites: Favorites = Favorites(),
        lag: int = LAG,
        policy: NflCardPolicy = NflCardPolicy(),
        red_zone: RedZoneLens | None = None,
        records: FakeRecords | None = None,
    ) -> None:
        self.clock = FakeClock(T)
        self.feeds = FakeNflFeeds()
        self.queue = InterleavedCardQueue()
        self.pipeline = LiveFootballPipeline(
            feeds=self.feeds,
            delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(lag)),
            queue=self.queue,
            favorites=favorites,
            policy=policy,
            red_zone=red_zone,
            records=records,
        )

    @property
    def now(self) -> ClockReading:
        return self.clock.read()

    def to(self, seconds: float) -> ClockReading:
        """Move the clock on to ``seconds`` past ``T``."""
        self.clock.advance(T + timedelta(seconds=seconds) - self.clock.now())
        return self.clock.read()

    def answer(self, game: TeamGame, state: FootballGameState | None, **kwargs: Any) -> None:
        self.feeds.answer(game, state, self.clock.read(), **kwargs)

    def refresh(self, *games: TeamGame) -> PipelineResult:
        return self.pipeline.refresh(games, at=self.clock.read())

    def at(self, seconds: float, *games: TeamGame) -> PipelineResult:
        """Move on to ``seconds`` and refresh."""
        self.to(seconds)
        return self.refresh(*games)

    def card(self, game: TeamGame, kind: str = "live") -> ScoreboardCard[Any] | None:
        return self.queue.card(f"{game.id}:{kind}")

    def payload(self, game: TeamGame, kind: str = "live") -> LiveFootballCardPayload:
        card = self.card(game, kind)
        assert card is not None
        assert isinstance(card.payload, LiveFootballCardPayload)
        return card.payload

    def show(self, game: TeamGame, kind: str = "live", *, occurrence: int = 1) -> None:
        """The display's word that a frame of the game's card, as it's staged now, was shown now, in the card's turn
        ``occurrence`` on the board."""
        card = self.card(game, kind)
        assert card is not None
        self.pipeline.presented(card, self.now, occurrence=occurrence)

    def caption(self, game: TeamGame) -> str | None:
        last = self.payload(game).last_play
        return last.headline if last is not None else None


def _seconds(instant: MonotonicTime | None) -> float | None:
    return instant.seconds if instant is not None else None


GAME = nfl_game()
LIVE_KEY = "nfl:nflmeta:401:live"
FINAL_KEY = "nfl:nflmeta:401:final"


# --- release ---------------------------------------------------------------------------------------------------------


def test_a_live_state_is_carded_once_it_clears_the_nfl_delay_and_not_before() -> None:
    board = Board()
    board.answer(GAME, KICKOFF)
    first = board.refresh(GAME)
    assert board.card(GAME) is None
    assert first.held == (GAME.id,) and first.releases == ((GAME.id, MonotonicTime(LAG)),)
    assert _seconds(board.pipeline.next_deadline(board.now)) == LAG
    assert board.at(44.9, GAME).ingested == () and board.card(GAME) is None
    released = board.at(45, GAME)
    assert released.ingested == (CardId(LIVE_KEY),) and released.held == ()
    card = board.card(GAME)
    assert card is not None and card.kind is CardKind.LIVE_GAME and card.contest == GAME
    assert all(card.layout_support.supports(profile) for profile in PanelProfile)
    assert card.payload == LiveFootballCardPayload(state=KICKOFF)  # no caption, no meter
    assert card.priority.band is DisplayPriority.NORMAL


def test_the_card_shows_the_newest_state_to_have_cleared_and_isn_t_restaged_when_nothing_changed() -> None:
    board = Board()
    board.answer(GAME, KICKOFF)
    board.at(10)
    board.answer(GAME, drive(clock=880))
    board.at(20)
    board.answer(GAME, drive(clock=870))
    board.at(60, GAME)
    assert board.payload(GAME).state == drive(clock=880)  # the answer at 20 s is still in the delay
    board.answer(GAME, drive(clock=870))  # the same state again
    assert board.at(65, GAME).ingested == (CardId(LIVE_KEY),)
    assert board.payload(GAME).state == drive(clock=870)
    assert board.at(105, GAME).ingested == ()  # its repeat cleared, but nothing on the card changed


@pytest.mark.parametrize(
    ("written", "release"),
    [
        (-10, 35),  # written 10 s before the answer that brought it: released 10 s sooner
        (-180, 45),  # written longer ago than a play reaches a board: its time isn't believed
        (30, 45),  # written after the answer that brought it: one of the clocks is off
    ],
)
def test_a_play_s_own_write_time_shortens_its_hold_only_when_credible(written: int, release: float) -> None:
    board = Board()
    board.answer(GAME, KICKOFF)
    board.at(45, GAME)
    board.to(50)
    board.answer(GAME, drive(clock=880), events=(play("p1", board.now.utc + timedelta(seconds=written)),))
    board.at(50 + LAG - 0.1, GAME)
    assert board.caption(GAME) is None  # however soon the play clears, its answer's field is still in the delay
    board.at(50 + LAG, GAME)
    assert board.caption(GAME) == "RUN +4"
    staged = board.payload(GAME).caption
    assert staged is not None
    assert _seconds(staged.latest_start) == 50 + release + NflCardPolicy().recent_line.total_seconds()


def test_the_first_answer_s_plays_are_from_before_the_board_tuned_in_and_never_caption_it() -> None:
    board = Board()
    board.answer(GAME, drive(), events=(play("old", T, major=True),))
    board.at(1, GAME)
    board.answer(GAME, drive(), events=(play("old", T, major=True), play("new", board.now.utc)))
    board.at(46, GAME)
    assert board.caption(GAME) == "RUN +4"
    assert board.payload(GAME).last_play == play("new", T).summary


def test_an_older_play_released_after_a_newer_one_never_takes_its_place() -> None:
    board = Board()
    board.answer(GAME, drive())
    board.at(10, GAME)
    late = play("older", T - timedelta(minutes=5), headline="OLDER")  # not credible: the full delay
    fresh = play("newer", T + timedelta(seconds=8), headline="NEWER")  # credible: 2 s sooner
    board.answer(GAME, drive(), events=(late, fresh))
    board.at(53, GAME)
    assert board.caption(GAME) is None  # the newer play has cleared, but not the field its answer brought
    board.at(55, GAME)
    assert board.caption(GAME) == "NEWER"  # and the older one, clearing with it, never takes its place


# --- the line's lifetime ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("major", [False, True])
def test_a_line_stays_on_the_card_from_its_release_until_its_hard_end_routine_or_major(major: bool) -> None:
    board = Board()
    board.answer(GAME, drive())
    board.at(5, GAME)
    board.answer(GAME, drive(clock=590), events=(play("p", board.now.utc, major=major),))
    board.at(50, GAME)
    assert board.caption(GAME) == "RUN +4"
    assert _seconds(board.pipeline.next_deadline(board.now)) == 50 + 330  # 5 minutes, then a turn of its card
    board.at(50 + 330 - 0.1, GAME)
    assert board.caption(GAME) == "RUN +4"
    gone = board.at(50 + 330, GAME)  # no frame ever carried it: the log says it went unseen
    weight = "major" if major else "routine"
    assert gone.ingested == (CardId(LIVE_KEY),) and gone.skipped == (
        f"{GAME.id}: {weight} play unseen (too late to start)",
    )
    assert board.caption(GAME) is None


def test_a_line_released_while_the_feed_is_quiet_shows_once_it_s_current_again_within_its_bounds() -> None:
    board = Board(policy=NflCardPolicy(stale_for=timedelta(minutes=10)))  # a quiet card stays up, dimmed
    board.answer(GAME, drive(), current_for=timedelta(seconds=20))
    board.at(5, GAME)
    board.answer(GAME, drive(), events=(play("p", board.now.utc),), current_for=timedelta(seconds=20))
    board.at(50, GAME)  # released, but the feed went quiet at 25 s: the card is dimmed, the field alone
    assert board.caption(GAME) is None and board.pipeline.next_deadline(board.now) == MonotonicTime(380)
    board.at(250, GAME)
    board.answer(GAME, drive(), current_for=LONG)  # the feed answers again
    assert board.at(294.9, GAME).stale == (GAME.id,) and board.caption(GAME) is None
    current = board.at(295, GAME)  # current again once that answer clears the delay, 4:05 after the line's release
    assert current.stale == () and current.skipped == () and board.caption(GAME) == "RUN +4"
    board.show(GAME)  # the game's next turn shows it
    assert board.at(380, GAME).skipped == () and board.caption(GAME) is None  # its hard end


def test_a_caption_goes_once_a_newer_answer_s_field_moves_on_and_stays_while_only_the_clock_runs() -> None:
    board = Board()
    board.answer(GAME, drive())
    board.at(10, GAME)
    board.answer(GAME, drive(down=2, to_go=56), events=(play("p", board.now.utc),))
    board.at(20, GAME)
    board.answer(GAME, drive(down=2, to_go=56, clock=560))  # the clock alone ran
    board.at(30, GAME)
    board.answer(GAME, drive(down=3, to_go=50))  # the next snap, its play not in yet
    board.at(55, GAME)
    assert board.caption(GAME) == "RUN +4"
    board.at(65, GAME)
    assert board.caption(GAME) == "RUN +4"
    board.at(75, GAME)
    assert board.caption(GAME) is None and board.payload(GAME).state == drive(down=3, to_go=50)


def test_in_a_break_the_card_shows_the_field_alone_and_halftime_counts_down_on_the_viewer_s_clock() -> None:
    board = Board()
    board.answer(GAME, drive(period=2, clock=20))
    board.at(10, GAME)
    ends = board.now.utc + timedelta(minutes=13)
    halftime = drive(7, 3, period=2, interval=FootballInterval.HALFTIME)
    board.answer(GAME, halftime, events=(play("p", board.now.utc),), break_ends_at=ends)
    board.at(55, GAME)
    payload = board.payload(GAME)
    assert payload.state == halftime and payload.last_play is None
    assert payload.break_ends_at == ends + timedelta(seconds=LAG)


# --- the final ----------------------------------------------------------------------------------------------------


def _live_at_45(board: Board, game: TeamGame = GAME) -> None:
    board.answer(game, drive(14, 10, period=4))
    board.at(45, game)
    assert board.card(game) is not None


FINAL_STATE = drive(17, 10, period=4, interval=FootballInterval.FINAL)


def test_a_final_in_the_delay_is_reported_held_as_one_more_live_state_would_be() -> None:
    board = Board()
    board.answer(GAME, drive(clock=880))
    board.to(10)
    board.answer(GAME, drive(clock=870))
    board.to(20)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    for seconds, held in ((30, 45), (45, None), (50, 55), (56, None), (60, 20 + LAG)):
        result = board.at(seconds, GAME)  # held on a pass that clears nothing, by the earliest release waiting
        releases = ((GAME.id, MonotonicTime(held)),) if held is not None else ()
        assert (result.held, result.releases) == (((GAME.id,), releases) if held else ((), ())), seconds
    assert board.at(20 + LAG, GAME).finals == (CardId(FINAL_KEY),)


def test_a_final_reveals_from_the_feed_s_own_answer_after_the_delay_and_replaces_the_live_card() -> None:
    board = Board()
    _live_at_45(board)
    board.to(60)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    held = board.refresh(GAME)
    assert board.card(GAME, "final") is None and held.held == (GAME.id,)
    assert held.releases == ((GAME.id, MonotonicTime(105)),)
    assert board.at(104.9, GAME).finals == () and board.card(GAME) is not None  # the live card holds meanwhile
    revealed = board.at(105, GAME)
    ended = GameEnd(T + timedelta(seconds=60), EndBasis.FIRST_SEEN)
    assert revealed.finals == (CardId(FINAL_KEY),) and revealed.ends == ((CardId(FINAL_KEY), ended),)
    assert revealed.removed == (GAME.id,) and board.card(GAME) is None
    final = board.card(GAME, "final")
    assert final is not None and final.kind is CardKind.FINAL
    assert final.replaces == DedupeKey(LIVE_KEY) and final.ended == ended
    assert final.payload == LiveFootballCardPayload(state=FINAL_STATE)
    assert final.timing.available_at == T + timedelta(seconds=105)
    assert final.timing.expires_at == T + timedelta(seconds=105, minutes=30)  # the post-game window


# --- the strip's panels ----------------------------------------------------------------------------------------------

_PASSER = PlayerGameLine(name="A.Passer", side=HomeAway.AWAY, completions=12, attempts=18, passing_yards=140)
BOX = FootballBox(
    line_score=BySide((7, 0), (3, 0)),
    teams=BySide(TeamGameStats(passing_yards=140), TeamGameStats(rushing_yards=60)),
    passers=BySide(_PASSER, None),
)


def test_a_live_card_s_strip_turns_through_its_panels_a_turn_each_from_its_first_confirmed_frame() -> None:
    board = Board()
    board.answer(GAME, drive(7, 3, period=2), box=BOX)
    board.at(45, GAME)
    assert board.payload(GAME).box == BOX and board.payload(GAME).panel is StripPanel.LINE_SCORE
    assert _seconds(board.pipeline.next_deadline(board.now)) == 600  # nothing up yet: no turn to end, only staleness
    board.at(50, GAME)
    board.show(GAME)
    board.at(51, GAME)
    assert _seconds(board.pipeline.next_deadline(board.now)) == 62  # the line score's turn
    assert board.at(61.9, GAME).ingested == () and board.payload(GAME).panel is StripPanel.LINE_SCORE
    assert board.at(62, GAME).ingested == (CardId(LIVE_KEY),)
    assert board.payload(GAME).panel is StripPanel.TEAM_STATS


def test_a_strip_s_numbers_come_with_the_field_they_were_counted_beside() -> None:
    board = Board()
    board.answer(GAME, drive(7, 3, period=2))  # the plays not read through: no numbers yet
    board.at(5, GAME)
    board.answer(GAME, drive(7, 3, period=2, clock=580), box=BOX)
    board.at(45, GAME)
    assert board.payload(GAME).box is None and board.payload(GAME).panel is None
    board.at(50, GAME)
    assert board.payload(GAME).box == BOX and board.payload(GAME).panel is StripPanel.LINE_SCORE


def test_a_frame_from_before_a_host_s_gap_starts_no_panel_after_it() -> None:
    board = Board()
    board.answer(GAME, drive(7, 3, period=2), box=BOX)
    board.at(45, GAME)
    board.show(GAME)
    before = board.now
    board.to(46)
    board.pipeline.interrupted(
        Interruption(serial=1, reason=InterruptionReason.PROCESS_STALL, before=before, after=board.now)
    )
    board.answer(GAME, drive(7, 3, period=2, clock=580), box=BOX)
    board.at(91, GAME)
    assert board.payload(GAME).panel is StripPanel.LINE_SCORE  # its turn never started
    assert _seconds(board.pipeline.next_deadline(board.now)) == 46 + 600  # the answer's staleness, no turn's end


def test_only_a_live_card_of_a_game_the_pipeline_follows_times_its_strip() -> None:
    board = Board()
    board.answer(GAME, drive(7, 3, period=2), box=BOX)
    board.at(45, GAME)
    card = board.card(GAME)
    assert card is not None
    elsewhere = replace(card, contest=nfl_game("402", "MIN", "GB"))
    board.pipeline.presented(elsewhere, board.now, occurrence=1)
    board.pipeline.presented(replace(card, payload=object()), board.now, occurrence=1)
    board.refresh(GAME)
    assert _seconds(board.pipeline.next_deadline(board.now)) == 600


def test_a_final_s_strip_starts_with_its_line_score_and_a_correction_keeps_its_place() -> None:
    board = Board()
    _live_at_45(board)
    final_box = FootballBox(line_score=BySide((7, 3, 0, 7), (0, 7, 3, 0)))
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST, box=final_box)
    board.to(46)
    newer = drive(17, 13, period=4, interval=FootballInterval.FINAL)
    corrected = FootballBox(line_score=BySide((7, 3, 0, 7), (0, 7, 3, 3)))
    board.answer(GAME, newer, phase=NflPhase.POST, box=corrected)
    board.at(90, GAME)
    final = board.payload(GAME, "final")
    assert (final.box, final.panel) == (final_box, StripPanel.LINE_SCORE)
    board.show(GAME, "final")
    board.at(91, GAME)
    final = board.payload(GAME, "final")
    assert (final.state, final.box, final.panel) == (newer, corrected, StripPanel.LINE_SCORE)


FINAL_BOX = dataclasses.replace(BOX, line_score=BySide((7, 0, 3, 7), (3, 0, 7, 0)))


def _final_at_105(board: Board) -> None:
    _live_at_45(board)
    board.to(60)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST, box=FINAL_BOX)
    assert board.at(105, GAME).finals == (CardId(FINAL_KEY),)


def test_a_final_s_strip_turns_through_the_same_panels_a_whole_turn_of_its_own_each() -> None:
    board = Board()
    _final_at_105(board)
    assert board.payload(GAME, "final").panel is StripPanel.LINE_SCORE  # the final score above it stays as it was
    assert board.pipeline.next_deadline(board.now) is None  # nothing up yet: no turn to end
    board.show(GAME, "final")
    assert _seconds(board.pipeline.next_deadline(board.now)) is None  # taken in by the next pass
    board.at(106, GAME)
    assert _seconds(board.pipeline.next_deadline(board.now)) == 113  # its own turn: 8 s
    assert board.at(112.9, GAME).ingested == ()
    assert board.at(113, GAME).ingested == (CardId(FINAL_KEY),)
    assert board.payload(GAME, "final").panel is StripPanel.TEAM_STATS
    board.to(400)
    board.show(GAME, "final", occurrence=2)  # a repeat: the next panel has its turn
    assert board.at(408, GAME).ingested == (CardId(FINAL_KEY),)
    assert board.payload(GAME, "final").panel is StripPanel.PASSERS
    assert board.at(409, GAME).ingested == ()  # not up yet: it waits for the final's next turn


def test_a_final_s_caption_takes_its_strip_and_starts_no_panel() -> None:
    board = Board()
    _final_at_105(board)
    card = board.card(GAME, "final")
    assert card is not None
    decisive = PlaySummary(tone=PlayTone.SCORE, headline="TOUCHDOWN DAL")
    board.pipeline.presented(replace(card, payload=replace(card.payload, last_play=decisive)), board.now, occurrence=1)
    board.at(106, GAME)
    assert board.pipeline.next_deadline(board.now) is None


def test_after_a_host_s_gap_a_final_s_panel_starts_its_turn_again() -> None:
    board = Board()
    _final_at_105(board)
    board.show(GAME, "final")
    board.at(106, GAME)
    before = board.now
    board.to(107)
    board.pipeline.interrupted(
        Interruption(serial=1, reason=InterruptionReason.PROCESS_STALL, before=before, after=board.now)
    )
    board.at(120, GAME)
    assert board.payload(GAME, "final").panel is StripPanel.LINE_SCORE
    assert board.pipeline.next_deadline(board.now) is None


_TIED_REGULATION = drive(10, 10, period=4, interval=FootballInterval.END_OF_QUARTER)


@pytest.mark.parametrize(
    ("state", "first", "second"),
    [
        pytest.param(drive(7, 3, period=1, interval=FootballInterval.END_OF_QUARTER), "line_score", "team_stats",
                     id="end of Q1"),
        pytest.param(drive(7, 3, period=3, interval=FootballInterval.END_OF_QUARTER), "line_score", "team_stats",
                     id="end of Q3"),
        pytest.param(_TIED_REGULATION, "next", "line_score", id="end of regulation"),
        pytest.param(drive(13, 13, period=5, interval=FootballInterval.END_OF_QUARTER), "line_score", "team_stats",
                     id="overtime intermission"),
    ],
)  # fmt: skip
def test_a_live_card_at_a_break_turns_through_its_panels_as_between_plays(
    state: FootballGameState, first: str, second: str
) -> None:
    board = Board()
    board.answer(GAME, state, box=BOX)
    board.at(45, GAME)
    assert board.payload(GAME).panel is StripPanel(first)
    board.show(GAME)
    board.at(57, GAME)
    assert board.payload(GAME).panel is StripPanel(second)


def test_a_second_final_answer_before_the_reveal_waits_its_own_delay_then_corrects_the_card() -> None:
    board = Board()
    _live_at_45(board)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    board.to(46)
    newer = drive(17, 13, period=4, interval=FootballInterval.FINAL)
    board.answer(GAME, newer, phase=NflPhase.POST)
    assert board.at(90, GAME).finals == (CardId(FINAL_KEY),)
    assert board.payload(GAME, "final").state == FINAL_STATE  # the newer answer is still in the delay
    assert board.at(91, GAME).corrections == (CardId(FINAL_KEY),)
    assert board.payload(GAME, "final").state == newer


@pytest.mark.parametrize(
    ("lag", "checks"),
    [
        (10, ((59.9, False, False), (60, True, False), (79.9, True, False), (80, True, True))),  # 30 s to agree
        (LAG, ((94.9, False, False), (95, True, True))),  # and no sooner than the schedule's word clears the delay
    ],
)
def test_the_schedule_calling_a_game_final_reveals_nothing_until_its_feed_does(
    lag: int, checks: tuple[tuple[float, bool, bool], ...]
) -> None:
    board = Board(lag=lag)
    _live_at_45(board)
    over = nfl_game(status=GameStatus.FINAL)
    board.answer(over, drive(14, 10, period=4, clock=5))
    result = board.at(50, over)
    assert result.unconfirmed == () and result.finals == () and board.card(over, "final") is None
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(min(50 + lag, 45 + lag))
    for seconds, said, dimmed in checks:
        result = board.at(seconds, over)
        assert (result.unconfirmed == (over.id,), result.stale == (over.id,)) == (said, dimmed), seconds
    assert "stale: the schedule says final" in result.warnings[0]
    card = board.card(over)
    assert card is not None and card.stale_since == T + timedelta(seconds=checks[-1][0])
    board.answer(over, FINAL_STATE, phase=NflPhase.POST)
    agreed = board.at(checks[-1][0] + 5, over)
    assert agreed.unconfirmed == () and agreed.stale == () and agreed.finals == ()
    assert board.at(checks[-1][0] + lag, over).finals == (CardId(FINAL_KEY),)


def test_a_final_by_the_schedule_with_no_answer_at_all_is_unfed_and_shows_nothing() -> None:
    board = Board()
    over = nfl_game(status=GameStatus.FINAL)
    result = board.at(0, over)
    assert result.skipped == (f"{over.id}: no answer yet",) and result.stale == (over.id,)
    assert board.card(over) is None and board.card(over, "final") is None


def test_finals_are_ordered_by_when_their_games_ended() -> None:
    board = Board()
    later, sooner = nfl_game("402", "MIN", "GB"), nfl_game("403", "SF", "SEA")
    board.answer(later, drive(period=4))
    board.answer(sooner, drive(period=4))
    board.at(45, later, sooner)
    board.answer(sooner, FINAL_STATE, phase=NflPhase.POST)
    board.to(50)
    board.answer(later, FINAL_STATE, phase=NflPhase.POST)
    revealed = board.at(95, later, sooner)
    assert revealed.ends == (
        (CardId("nfl:nflmeta:402:final"), GameEnd(T + timedelta(seconds=50), EndBasis.FIRST_SEEN)),
        (CardId("nfl:nflmeta:403:final"), GameEnd(T + timedelta(seconds=45), EndBasis.FIRST_SEEN)),
    )
    view = board.queue.publish()
    pick = board.queue.peek(board.now, PanelProfile.QUAD_128X64, view=view)
    assert pick is not None and pick.card.id == CardId("nfl:nflmeta:403:final")  # the game that ended first


_WEEK_13 = RegularSeasonRecords(
    away=FootballRecord(wins=6, losses=5),
    home=FootballRecord(wins=8, losses=3),
    season=2026,
    through_week=12,
    snapshot="r",
    game_week=13,
)


def test_a_final_carries_each_club_s_record_with_its_result_and_a_correction_counts_the_new_one() -> None:
    source = FakeRecords(_WEEK_13)
    board = Board(records=source)
    _live_at_45(board)
    assert board.payload(GAME).records is None and source.asked == []  # a live card carries none
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)  # PIT 17, CIN 10
    board.at(105, GAME)
    records = board.payload(GAME, "final").records
    assert records == BySide(FootballRecord(wins=7, losses=5), FootballRecord(wins=8, losses=4))
    assert source.asked == [board.now.utc]  # counted once, when it revealed
    board.answer(GAME, drive(13, 17, period=4, interval=FootballInterval.FINAL), phase=NflPhase.POST)
    board.at(150, GAME)
    corrected = board.payload(GAME, "final").records
    assert corrected == BySide(FootballRecord(wins=6, losses=6), FootballRecord(wins=9, losses=3))
    assert len(source.asked) == 1


def test_a_final_with_no_records_source_or_none_counted_carries_none() -> None:
    for board in (Board(), Board(records=FakeRecords(None))):
        _live_at_45(board)
        board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
        board.at(105, GAME)
        assert board.payload(GAME, "final").records is None


def test_a_later_final_answer_with_a_different_result_corrects_the_card_after_its_own_delay() -> None:
    board = Board()
    _live_at_45(board)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    board.at(105, GAME)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)  # the same result again
    board.answer(GAME, drive(20, 10, period=4))  # and a live answer, which a final never takes
    assert board.at(150, GAME).corrections == ()
    corrected = drive(17, 13, period=4, interval=FootballInterval.FINAL)
    board.answer(GAME, corrected, phase=NflPhase.POST)
    assert board.at(194.9, GAME).corrections == () and board.payload(GAME, "final").state == FINAL_STATE
    before = board.card(GAME, "final")
    assert board.at(195, GAME).corrections == (CardId(FINAL_KEY),)
    after = board.card(GAME, "final")
    assert after is not None and before is not None and after.payload.state == corrected
    assert after.timing == before.timing  # corrected in place: its window runs on


def test_a_final_whose_window_is_over_stays_gone_whatever_comes_later() -> None:
    board = Board()
    _live_at_45(board)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    board.at(105, GAME)
    board.to(105 + 1800)
    board.queue.prune(board.now)
    board.answer(GAME, drive(20, 13, period=4, interval=FootballInterval.FINAL), phase=NflPhase.POST)
    later = board.at(105 + 1900, GAME)
    assert later.corrections == () and later.finals == () and board.card(GAME, "final") is None


def test_a_live_game_whose_feed_says_it_s_over_reveals_its_final_though_the_schedule_still_says_live() -> None:
    board = Board()
    _live_at_45(board)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    board.at(50, GAME)
    board.answer(GAME, drive(14, 10, period=4, clock=1))  # a live answer after the final changes nothing
    assert board.at(95, GAME).finals == (CardId(FINAL_KEY),)
    assert board.at(140, GAME).ingested == () and board.card(GAME) is None


def test_the_live_card_carries_on_through_the_final_s_embargo_from_states_already_in_the_delay() -> None:
    board = Board()
    _live_at_45(board)
    board.answer(GAME, drive(17, 10, period=4, clock=2))
    board.to(50)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    board.at(60, GAME)
    assert board.payload(GAME).state == drive(14, 10, period=4)
    board.at(90, GAME)
    assert board.payload(GAME).state == drive(17, 10, period=4, clock=2)  # cleared while the final is held
    assert board.at(95, GAME).finals == (CardId(FINAL_KEY),)


def test_a_final_with_its_live_card_already_down_replaces_nothing() -> None:
    board = Board()
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    board.at(45, GAME)
    final = board.card(GAME, "final")
    assert final is not None and final.replaces is None


# --- staleness and health -----------------------------------------------------------------------------------------


def test_a_live_card_dims_two_cadences_after_its_last_answer_and_comes_down_two_minutes_later() -> None:
    board = Board(lag=0)
    board.answer(GAME, drive(), current_for=None, poll_every=10)
    assert board.at(0, GAME).ingested == (CardId(LIVE_KEY),)
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(20)
    stale = board.at(20, GAME)
    assert stale.stale == (GAME.id,) and stale.warnings == (
        f"{GAME.id}: stale: its feed's newest answer is out of date",
    )
    card = board.card(GAME)
    assert card is not None and card.stale_since == T + timedelta(seconds=20)
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(140)
    assert board.at(139.9, GAME).removed == () and board.card(GAME) is not None
    board.at(140, GAME)
    assert board.card(GAME) is None
    board.answer(GAME, drive(clock=500), current_for=None)
    back = board.at(150, GAME)
    assert back.stale == () and board.payload(GAME).state == drive(clock=500)
    card = board.card(GAME)
    assert card is not None and card.stale_since is None


def test_an_answer_that_says_how_long_it_s_current_is_taken_at_its_word() -> None:
    board = Board(lag=0)
    board.answer(GAME, drive(), current_for=timedelta(seconds=90), poll_every=10)
    board.at(0, GAME)
    assert board.at(89.9, GAME).stale == ()
    assert board.at(90, GAME).stale == (GAME.id,)


def test_a_dimmed_card_brightens_once_a_newer_state_clears_the_delay() -> None:
    board = Board()
    board.answer(GAME, drive(), current_for=timedelta(seconds=60))
    board.at(45, GAME)
    board.at(70, GAME)
    dimmed = board.card(GAME)
    assert dimmed is not None and dimmed.stale_since == T + timedelta(seconds=60)
    board.answer(GAME, drive())  # the same field, current again
    board.refresh(GAME)
    card = board.card(GAME)
    assert card is not None and card.stale_since is not None  # what's on it is still the old answer's
    board.at(115, GAME)
    card = board.card(GAME)
    assert card is not None and card.stale_since is None


def test_a_halftime_hold_keeps_the_card_current_until_the_break_it_names_is_over() -> None:
    board = Board(lag=0)
    ends = T + timedelta(minutes=13)
    halftime = drive(7, 3, period=2, interval=FootballInterval.HALFTIME)
    board.answer(GAME, halftime, break_ends_at=ends, current_for=None, poll_every=10)
    board.at(0, GAME)
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(13 * 60 + 20)
    assert board.at(13 * 60 + 19.9, GAME).stale == ()
    assert board.at(13 * 60 + 20, GAME).stale == (GAME.id,)


def test_a_live_game_with_no_answer_at_all_is_unfed_at_once() -> None:
    board = Board()
    result = board.at(0, GAME)
    assert result.skipped == (f"{GAME.id}: no answer yet",) and result.stale == (GAME.id,)
    assert result.held == () and board.card(GAME) is None


def test_a_feed_s_notes_are_passed_on_as_warnings_in_our_own_words_alone_a_line_a_kind() -> None:
    board = Board()
    notes = (
        FeedNote(FeedNoteKind.PLAY_READ_FAILED, quoting="the feed's own message"),
        FeedNote(FeedNoteKind.LATE_PLAY, entry=EntryLabel(FootballEventKind.PLAY, False, 12), quoting="RUN | words"),
        FeedNote(FeedNoteKind.LATE_PLAY, entry=EntryLabel(FootballEventKind.INJURY, False), quoting="INJURY | words"),
        FeedNote(FeedNoteKind.PLAY_MISSING, "not in the feed yet: reading again next poll"),
    )
    board.answer(GAME, drive(), notes=notes)
    assert board.at(0, GAME).warnings == (  # of the feed alone: told at once
        f"{GAME.id}: play read failed",
        f"{GAME.id}: matched play missing: not in the feed yet: reading again next poll",
    )
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(LAG)
    assert board.at(LAG - 0.1, GAME).warnings == ()
    late = board.at(LAG, GAME)  # of the game itself: told once their answer clears the delay, as its state does
    assert late.warnings == (f"{GAME.id}: late play x2: routine play #12; routine injury",)


# --- priority, phases and teardown ------------------------------------------------------------------------------


def test_a_favorite_s_game_is_in_the_favorite_band_and_an_mlb_favorite_s_namesake_is_not() -> None:
    board = Board(favorites=Favorites({League.MLB: ("MIN",), League.NFL: ("GB", "CAR")}))
    vikings, packers = nfl_game("402", "MIN", "CHI"), nfl_game("403", "CAR", "GB")
    board.answer(vikings, drive())
    board.answer(packers, drive())
    board.at(45, vikings, packers)
    favorite, namesake = board.card(packers), board.card(vikings)
    assert favorite is not None and namesake is not None
    assert favorite.priority.band is DisplayPriority.FAVORITE and favorite.priority.reasons == ("favorite #1 GB",)
    assert namesake.priority.band is DisplayPriority.NORMAL


def test_an_upcoming_game_gets_no_card_and_its_answers_wait_until_the_slate_says_it_s_live() -> None:
    board = Board()
    upcoming = nfl_game(status=GameStatus.SCHEDULED)
    board.answer(upcoming, None)
    board.answer(upcoming, KICKOFF)  # the feed has it under way before the slate does
    result = board.at(30, upcoming)
    assert board.feeds.taken == [] and len(board.feeds.waiting[upcoming.id]) == 2
    assert result.ingested == () and result.held == () and result.stale == () and len(board.queue) == 0
    board.at(31, GAME)
    assert board.at(45, GAME).ingested == (CardId(LIVE_KEY),)  # from its first answer, released as it would be
    assert board.payload(GAME).state == KICKOFF


def test_a_game_that_leaves_the_live_phase_loses_its_live_card() -> None:
    board = Board()
    _live_at_45(board)
    gone = board.at(50)
    assert gone.removed == (GAME.id,) and board.card(GAME) is None and len(board.queue) == 0


def test_a_game_that_leaves_the_slate_loses_its_final_revealed_or_not() -> None:
    board = Board()
    _live_at_45(board)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    board.at(90, GAME)
    assert board.card(GAME, "final") is not None
    board.at(100)
    assert board.card(GAME, "final") is None and board.pipeline.next_deadline(board.now) is None
    held = Board()
    _live_at_45(held)
    held.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    held.at(50, GAME)
    held.at(60)  # gone while its result was still in the delay
    assert held.at(90).finals == () and len(held.queue) == 0 and held.pipeline.next_deadline(held.now) is None


def test_a_game_off_the_slate_before_its_feed_agrees_is_forgotten_and_held_for_nothing() -> None:
    board = Board()
    _live_at_45(board)
    over = nfl_game(status=GameStatus.FINAL)
    board.at(50, over)
    assert board.at(95, over).stale == (over.id,)  # unconfirmed, and its card dimmed
    gone = board.at(100)
    assert gone.removed == (over.id,) and gone.stale == () and gone.unconfirmed == ()
    assert board.pipeline.next_deadline(board.now) is None and len(board.queue) == 0


def test_a_live_game_whose_answer_has_no_state_yet_gets_no_card() -> None:
    board = Board()
    board.answer(GAME, None)
    result = board.at(60, GAME)
    assert result.ingested == () and result.held == () and result.stale == () and board.card(GAME) is None


def test_the_card_policy_s_defaults_are_the_documented_bounds() -> None:
    policy = NflCardPolicy()
    assert policy.caption_bounds(False) == (timedelta(seconds=60), timedelta(seconds=90))
    assert policy.caption_bounds(True) == (timedelta(seconds=120), timedelta(seconds=150))
    assert policy.postgame_window == timedelta(minutes=30) and policy.stale_for == timedelta(minutes=2)


# --- the meter -------------------------------------------------------------------------------------------------------

EVEN = WinProbability(home=50.0, away=50.0)
HOME_UP = WinProbability(home=70.0, away=30.0)


def _quote(board: Board, value: WinProbability) -> None:
    """The market's reading of the game, arriving now."""
    board.feeds.market.append(MeterReading(value, board.now))


def test_the_meter_s_lag_and_max_age_are_the_nfl_runner_s() -> None:
    policy = NflCardPolicy()
    assert (policy.meter_lag, policy.meter_max_age) == (METER_LAG, METER_MAX_AGE)
    assert (METER_LAG, METER_MAX_AGE) == (timedelta(seconds=15), timedelta(seconds=60))


def test_the_meter_shows_the_market_as_it_stood_fifteen_seconds_before_the_answer_on_the_card() -> None:
    board = Board()
    _quote(board, EVEN)
    board.to(10)
    _quote(board, HOME_UP)
    board.to(20)
    board.answer(GAME, KICKOFF)  # the reading at 10 is newer than 5 s: it may know of a play this answer doesn't
    board.to(24.9)
    board.answer(GAME, drive(clock=890))  # 9.9 s: still too new
    board.to(25)
    board.answer(GAME, drive(clock=880))  # 10 s: the reading at 10 is old enough
    board.at(65, GAME)
    assert board.payload(GAME) == LiveFootballCardPayload(state=KICKOFF, win_probability=EVEN)
    board.at(69.9, GAME)
    assert board.payload(GAME) == LiveFootballCardPayload(state=drive(clock=890), win_probability=EVEN)
    board.at(70, GAME)
    assert board.payload(GAME) == LiveFootballCardPayload(state=drive(clock=880), win_probability=HOME_UP)


def test_the_meter_goes_once_its_reading_is_a_minute_older_than_its_lag_on_the_broadcast_s_clock() -> None:
    board = Board()
    _quote(board, HOME_UP)
    board.to(20)
    board.answer(GAME, KICKOFF)
    board.at(65, GAME)
    assert board.payload(GAME).win_probability == HOME_UP
    assert board.at(119.9, GAME).ingested == ()  # the delay, the lag and a minute: 120 s past its arrival
    assert board.at(120, GAME).ingested == (CardId(LIVE_KEY),)
    card = board.card(GAME)
    assert card is not None and card.stale_since is None and card.payload.win_probability is None


def test_a_card_that_goes_stale_loses_its_meter_until_it_s_current_again() -> None:
    board = Board()
    _quote(board, HOME_UP)
    board.to(20)
    board.answer(GAME, KICKOFF, current_for=timedelta(seconds=60))  # out of date from 80
    board.at(65, GAME)
    assert board.payload(GAME).win_probability == HOME_UP
    board.at(80, GAME)
    card = board.card(GAME)
    assert card is not None and card.stale_since == T + timedelta(seconds=80) and card.payload.win_probability is None
    _quote(board, EVEN)
    board.to(95)
    board.answer(GAME, drive(clock=880))
    board.at(139.9, GAME)
    assert board.payload(GAME).win_probability is None  # still the stale field
    board.at(140, GAME)
    card = board.card(GAME)
    assert card is not None and card.stale_since is None
    assert card.payload == LiveFootballCardPayload(state=drive(clock=880), win_probability=EVEN)


def test_after_a_host_s_gap_the_meter_s_reading_from_before_it_is_gone() -> None:
    board = Board()
    _quote(board, HOME_UP)
    board.to(20)
    board.answer(GAME, KICKOFF)
    board.at(65, GAME)
    assert board.payload(GAME).win_probability == HOME_UP
    before = board.now
    board.to(70)
    board.pipeline.interrupted(
        Interruption(serial=1, reason=InterruptionReason.PROCESS_STALL, before=before, after=board.now)
    )
    board.feeds.market.clear()  # the source drops its readings from before the gap too
    board.answer(GAME, drive(clock=880))
    board.at(115, GAME)
    card = board.card(GAME)
    assert card is not None and card.stale_since is None
    assert card.payload == LiveFootballCardPayload(state=drive(clock=880))  # 115 s old: it would still have stood


def test_a_final_carries_no_meter() -> None:
    board = Board()
    _quote(board, HOME_UP)
    board.to(20)
    board.answer(GAME, KICKOFF)
    board.at(65, GAME)
    assert board.payload(GAME).win_probability == HOME_UP
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    board.at(110, GAME)
    assert board.payload(GAME, "final").win_probability is None


def test_a_fields_basis_is_told_when_an_answer_changes_it_and_only_then() -> None:
    board = Board()
    game = nfl_game()
    taken = FieldBasis(line=LineBasis.TAKEN)
    no_spot = FieldBasis(line=LineBasis.TAKEN, gaps=(LineGap.SPOT,))
    kicking = FieldBasis(line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF, why=KickoffReason.SCORE)
    live = CardId("nfl:nflmeta:401:live")
    board.answer(game, None)  # before kickoff: nothing to tell
    board.answer(game, drive(), basis=taken)
    assert board.at(0, game).fields == ()  # held with its answer, through the delay
    board.to(10)
    board.answer(game, drive(clock=590), basis=taken)
    board.at(10, game)
    board.to(20)
    board.answer(game, drive(clock=580), basis=no_spot)
    board.answer(game, KICKOFF, basis=kicking)
    held = (FeedNote(FeedNoteKind.OLDER_ANSWER),)
    board.answer(game, drive(), basis=taken, notes=held, clock=LATE_COPY)  # a held row: the newest answer again
    assert board.at(20, game).fields == () and board.at(LAG - 0.1, game).fields == ()
    assert board.at(LAG, game).fields == ((live, taken),)
    assert board.at(10 + LAG, game).fields == ()  # the same again
    assert board.at(20 + LAG, game).fields == ((live, no_spot), (live, kicking))  # each answer's, in one pass


def test_each_settled_try_is_told_once_by_the_live_card_live_or_draining() -> None:
    board = Board()
    game = nfl_game()
    live = CardId("nfl:nflmeta:401:live")
    kick = SettledTry(kind=TryOutcome.KICK, told_by=TryTold.PLAYS, lines=((TryLine(line=LineBasis.ABSENT), 2),))
    unsettled = SettledTry(kind=TryOutcome.UNSETTLED)
    board.answer(game, drive(), tries=(kick,))
    held = (FeedNote(FeedNoteKind.OLDER_ANSWER),)
    board.answer(game, drive(), tries=(kick,), notes=held, clock=LATE_COPY)  # a held row: the newest answer again
    assert board.at(0, game).tries == ()  # held with its answer, through the delay
    assert board.at(LAG, game).tries == ((live, kick),)
    assert board.at(LAG + 10, game).tries == ()
    board.answer(game, FINAL_STATE, phase=NflPhase.POST)
    board.at(110, game)
    assert board.card(game, "final") is not None  # revealed: its feed drains from here
    board.answer(game, FINAL_STATE, phase=NflPhase.POST, tries=(unsettled,))
    assert board.at(120, game).tries == ()
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(110 + LAG)
    assert board.at(110 + LAG, game).tries == ((live, unsettled),)
