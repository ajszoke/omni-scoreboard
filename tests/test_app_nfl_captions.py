"""NFL's line on the shared board: staged with its entry and bounds, recent for 5 minutes from its release with no
confirmed frame needed, never history, and only beside a field that agrees with it; on each of its game's turns while
it's recent, held to the turn's end; and a stale card current again only once a state sent after the outage clears
the delay. A final's caption, by contrast, is started by a confirmed frame the board took.

Most tests drive `LiveFootballPipeline.refresh` (and `presented`, the display's word that a frame was shown) over a
fake `NflFeeds` (`tests.test_app_nfl_pipeline`) on a fake clock, with a 45 s NFL delay unless they say otherwise; the
board's own run through `AppLoop` has none.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from omni.app.contest_store import ContestStore
from omni.app.display import RecordingDisplaySink
from omni.app.loop import AppLoop
from omni.app.nfl_pipeline import LiveFootballPipeline
from omni.app.pipeline import LiveBaseballPipeline, PipelineResult
from omni.cards.base import ScoreboardCard
from omni.cards.factory import CardFactory
from omni.cards.football import LiveFootballCardPayload, PlayRef, StagedCaption
from omni.core.clock import ClockReading, FakeClock, MonotonicTime
from omni.core.enum import PanelProfile
from omni.core.time import DurationSeconds
from omni.domain.football import FootballGameState, PlaySummary, PlayTone
from omni.events.football import (
    ConversionResult,
    FieldGoalResult,
    FootballEvent,
    FootballEventKind,
    FootballPlay,
    FootballPlayType,
)
from omni.events.football_ledger import PlayLedger
from omni.policy.settings import PolicySettings
from omni.providers.nflmeta import NflPhase
from omni.queue.delay_policy import DelayPolicy
from omni.queue.priority import PriorityScorer
from omni.queue.scheduler import InterleavedCardQueue
from omni.tower.decisions import BaseTurnNote
from tests.test_app_loop_nfl import _Board, _mlb_feed, nfl_slate
from tests.test_app_nfl_final_drain import TIED, WON
from tests.football_fixtures import invented_game
from tests.test_app_nfl_pipeline import Board, FakeNflFeeds, T, drive, nfl_game, play
from tests.test_app_nfl_play_cards import _Drawn

GAME = nfl_game()
S = timedelta(seconds=1)


def _staged(board: Board, release: float, *, major: bool = False) -> None:
    """A play written as its answer arrives at ``release`` - 45, so it clears the delay at ``release``."""
    board.answer(GAME, drive())
    board.at(release - 50, GAME)
    board.to(release - 45)
    board.answer(GAME, drive(clock=590), events=(play("p", board.now.utc, major=major),))
    board.at(release, GAME)


# --- the line's bounds ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("major", [False, True])
def test_a_line_is_staged_with_its_entry_and_one_set_of_bounds_and_needs_no_confirmed_frame(major: bool) -> None:
    board = Board()
    _staged(board, 50, major=major)
    assert board.payload(GAME).caption == StagedCaption(
        play=PlayRef("p", "p", 0), latest_start=MonotonicTime(350), hard_end=MonotonicTime(380)
    )  # it may first go up until 5 minutes after its release, and a turn of its card later it's gone
    board.to(55)
    board.show(GAME)  # the display's word that a frame carried it changes nothing: it has no start to miss
    board.refresh(GAME)
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(380)
    assert board.at(350, GAME).skipped == () and board.caption(GAME) == "RUN +4"  # its latest start: still carried


def test_the_board_s_confirmed_frames_start_the_final_s_caption_they_carried() -> None:
    """`AppLoop.paint` tells the pipeline what each frame the display took carried: the final's deciding play, shown
    before its latest start, stays past it."""
    board = _Board(nfl_slate(GAME))  # no delay
    at = board.to(0)
    board.loop.refresh(at)
    assert board.loop.paint(at).frame is not None  # nothing to show yet: an explicit frame
    board.feeds.answer(GAME, TIED, at)
    board.loop.refresh(at)
    board.loop.paint(at)
    at = board.to(5)
    board.feeds.answer(GAME, WON, at, phase=NflPhase.POST)  # the scoreboard says final before the kick is in
    board.loop.refresh(at)
    board.loop.paint(at)
    at = board.to(10)
    kick = play("kick", at.utc - 2 * S, major=True, headline="FIELD GOAL")  # the play that decided it
    board.feeds.answer(GAME, WON, at, phase=NflPhase.POST, events=(kick,))
    board.loop.refresh(at)
    board.loop.paint(at)  # the final on the panel, with its deciding play
    at = board.to(140)
    assert board.loop.refresh(at).pipeline.skipped == ()
    card = board.queue.card(f"{GAME.id}:final")
    assert card is not None and card.payload.last_play is not None  # past its latest start (130): it had started


# --- on the shared board -----------------------------------------------------------------------------------------------


class _Credited(LiveFootballPipeline):
    """NFL's pipeline, noting when a confirmed frame first carried each line, by its entry."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.credited: dict[str, MonotonicTime] = {}

    def presented(self, card: ScoreboardCard[Any], at: ClockReading, *, occurrence: int) -> None:
        payload = card.payload
        if isinstance(payload, LiveFootballCardPayload) and payload.caption is not None:
            self.credited.setdefault(payload.caption.play.entry, at.monotonic)
        super().presented(card, at, occurrence=occurrence)


_OTHER = nfl_game("402", "MIN", "GB")


def _shared(feeds: FakeNflFeeds, drawn: _Drawn, *, promotions: bool = True) -> tuple[AppLoop, _Credited]:
    """`AppLoop` under `omni-board-policy/3`, with no delay: DAL@PHI and MIN@GB share the board in 12 s turns,
    DAL@PHI's first. Its NFL pipeline notes each line's first confirmed frame."""
    queue = InterleavedCardQueue()
    football = _Credited(feeds=feeds, delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(0)), queue=queue)
    loop = AppLoop(
        schedules=(nfl_slate(GAME, _OTHER),),
        store=ContestStore(),
        pipeline=LiveBaseballPipeline(
            scorer=PriorityScorer(),
            delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(0)),
            factory=CardFactory(),
            queue=queue,
        ),
        queue=queue,
        registry=drawn,
        sink=RecordingDisplaySink(PanelProfile.QUAD_128X64),
        fetch_feed=_mlb_feed,
        football=football,
        settings=PolicySettings(promotions=promotions),
    )
    return loop, football


def _rotation(release: int) -> dict[int, set[str | None]]:
    """The shared board (`_shared`), DAL@PHI's play clearing at ``release``, and after it only its clock running.
    Each of DAL@PHI's turns by its first second, with the lines its frames drew."""
    clock = FakeClock(T)
    feeds = FakeNflFeeds()
    drawn = _Drawn()
    loop, _ = _shared(feeds, drawn)
    turns: dict[int, set[str | None]] = {}
    turn: int | None = None
    for second in range(400):
        at = clock.read()
        if second == 0:
            feeds.answer(GAME, drive(), at)
            feeds.answer(_OTHER, drive(), at)
        elif second == release:
            feeds.answer(GAME, drive(clock=590), at, events=(play("p", at.utc),))
        elif second > release and second % 5 == 0:  # only the clock runs: the card is drawn anew, its field the same
            feeds.answer(GAME, drive(clock=590 - second // 5), at)
        loop.refresh(at)
        painted = loop.paint(at)
        for note in painted.decisions:
            if isinstance(note, BaseTurnNote):
                turn = second if note.contest == GAME.id else None
        card = drawn.card
        if turn is not None and card is not None and isinstance(card.payload, LiveFootballCardPayload):
            line = card.payload.last_play
            turns.setdefault(turn, set()).add(line.headline if line is not None else None)
        clock.advance(timedelta(seconds=1))
    return turns


@pytest.mark.parametrize(
    "release",
    [
        11,  # its turns start at 3:49, 4:13 and 4:37 after it, then at 5:01
        17,  # its turn at 4:55 holds it to that turn's last frame, at 5:06; its next, at 5:19, doesn't start it
    ],
)
def test_the_shared_board_shows_a_game_s_line_on_each_of_its_turns_until_it_s_5_minutes_old(release: int) -> None:
    # Every other turn is DAL@PHI's. One that starts after the release and before the line is 5 minutes old draws it
    # on every frame; one before the release (or with too little of it left when the play cleared), or after, none.
    expected = {start: {"RUN +4"} if release < start < release + 300 else {None} for start in range(0, 400, 24)}
    assert _rotation(release) == expected


def test_a_must_show_clearing_with_a_second_of_its_game_s_turn_left_waits_unspent_for_the_game_s_next_turn() -> None:
    """A run clears at 1 and goes up in DAL@PHI's turn; a touchdown clears at 11, with 1 s of the turn left. The run
    stays up beside the touchdown's field to the turn's end, so no frame carries the touchdown until the game's next
    turn opens with it: a must-show isn't spent on a moment's flash. No cut-ins, so it airs only as the line."""
    clock = FakeClock(T)
    feeds = FakeNflFeeds()
    drawn = _Drawn()
    loop, football = _shared(feeds, drawn, promotions=False)
    turns: list[int] = []  # DAL@PHI's, by their first second
    frames: dict[int, tuple[str | None, int]] = {}  # its frames, by second: the line, and the away score beside it
    for second in range(48):
        at = clock.read()
        if second == 0:
            feeds.answer(GAME, drive(), at)
            feeds.answer(_OTHER, drive(), at)
        elif second == 1:
            feeds.answer(GAME, drive(clock=590), at, events=(play("run", at.utc),))
        elif second == 11:
            touchdown = play("td", at.utc, major=True, headline="TOUCHDOWN")
            feeds.answer(GAME, drive(7, clock=580), at, events=(touchdown,))
        elif second > 11 and second % 5 == 0:  # only the clock runs
            feeds.answer(GAME, drive(7, clock=580 - second // 5), at)
        loop.refresh(at)
        painted = loop.paint(at)
        turns += [second for note in painted.decisions if isinstance(note, BaseTurnNote) and note.contest == GAME.id]
        card = drawn.card
        if card is not None and card.contest.id == GAME.id and isinstance(card.payload, LiveFootballCardPayload):
            line = card.payload.last_play
            frames[second] = (line.headline if line is not None else None, card.payload.state.away_score)
        clock.advance(S)
    first, following = turns
    assert first == 0 and following > 12  # 12 s turns: the touchdown cleared in the first's last second
    assert (frames[0], frames[10], frames[11]) == ((None, 0), ("RUN +4", 0), ("RUN +4", 7))  # the field moves at once
    assert {frames[second] for second in range(following, following + 12)} == {("TOUCHDOWN", 7)}
    assert football.credited == {"run": MonotonicTime(1), "td": MonotonicTime(following)}


# --- history is never a current caption ------------------------------------------------------------------------------


def test_what_an_outage_s_catch_up_brings_never_captions_the_card_nor_is_offered() -> None:
    board = Board()
    board.answer(GAME, drive(10, 14, period=4, clock=300), current_for=20 * S)
    board.at(45, GAME)
    board.at(50, GAME)  # stale since 20
    board.to(60)
    touchdown = play("td", board.now.utc - 2 * S, major=True, headline="TOUCHDOWN")
    board.answer(GAME, drive(17, 14, period=4, clock=250), events=(touchdown,))
    board.refresh(GAME)  # the outage's catch-up
    released = board.at(103, GAME)
    assert released.skipped == (f"{GAME.id}: 1 from an outage's catch-up set aside",)
    assert board.at(105, GAME).policy.offers == () and board.caption(GAME) is None
    assert board.at(200, GAME).policy.offers == () and board.caption(GAME) is None


# --- a coherent field -------------------------------------------------------------------------------------------------


def test_a_caption_airs_only_beside_a_field_whose_score_agrees_with_its_own_answer() -> None:
    board = Board()
    board.answer(GAME, drive())
    board.to(10)
    touchdown = play("td", board.now.utc - 2 * S, major=True, headline="TOUCHDOWN")
    board.answer(GAME, drive(away=7), events=(touchdown,))
    board.at(53, GAME)  # the play has cleared the delay; the field it left hasn't
    assert board.payload(GAME).state.away_score == 0 and board.caption(GAME) is None
    board.at(55, GAME)
    assert board.payload(GAME).state.away_score == 7 and board.caption(GAME) == "TOUCHDOWN"


def test_a_stale_card_is_current_again_only_once_a_state_sent_after_it_went_stale_clears_the_delay() -> None:
    board = Board()
    board.answer(GAME, drive(), current_for=20 * S)
    board.at(45, GAME)
    assert board.at(50, GAME).stale == (GAME.id,)  # stale since 20
    board.to(60)
    board.answer(GAME, drive(clock=500))  # the feed answers again, inside the delay
    answering = board.refresh(GAME)
    facts = answering.policy.facts(GAME.id)
    assert answering.stale == (GAME.id,) and facts is not None and not facts.fresh
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(105)
    assert board.at(104.9, GAME).stale == (GAME.id,)
    recovered = board.at(105, GAME)
    facts = recovered.policy.facts(GAME.id)
    assert recovered.stale == () and facts is not None and facts.fresh
    card = board.card(GAME)
    assert card is not None and card.stale_since is None and card.payload.state == drive(clock=500)


def test_a_stale_card_whose_feed_goes_quiet_again_before_it_recovers_stays_stale_from_the_first() -> None:
    board = Board()
    board.answer(GAME, drive(), current_for=20 * S)
    board.at(45, GAME)
    board.to(60)
    board.answer(GAME, drive(clock=500), current_for=10 * S)
    board.refresh(GAME)  # answering, until 70
    still = board.at(80, GAME)  # quiet again, before the state from 60 cleared the delay
    assert still.stale == (GAME.id,) and still.warnings == ()
    card = board.card(GAME)
    assert card is not None and card.stale_since is not None
    assert board.at(105, GAME).stale == (GAME.id,)  # what cleared is from before it went quiet again


# --- a score or a turnover holds the line until it's been shown --------------------------------------------------------


def _row(key: str, at: float, tone: PlayTone = PlayTone.STANDARD, headline: str = "RUN +4") -> FootballEvent:
    """A play written at ``at`` past ``T``: with a 45 s delay, it clears at ``at`` + 45."""
    summary = PlaySummary(tone=tone, headline=headline, detail="A synthetic play.")
    return FootballEvent(key=key, kind=FootballEventKind.PLAY, summary=summary, written_at=T + at * S)


def _fed(number: int, at: float | None, play_type: FootballPlayType, **flags: Any) -> FootballEvent:
    """Play ``number`` as the feed's row reads through the ledger, written at ``at`` past ``T``, so it clears at ``at``
    + 45; undated (None), it waits the full delay from its receipt."""
    row = FootballPlay(number=number, revision=1, play_type=play_type, quarter=1, description="D", **flags)
    (event,) = PlayLedger(GAME.away, GAME.home).absorb([row])
    return replace(event, written_at=T + at * S if at is not None else None)


def _read(board: Board, at: float, state: FootballGameState, *events: FootballEvent) -> None:
    """An answer arriving at ``at``, its state and its plays clearing at ``at`` + 45."""
    board.to(at)
    board.answer(GAME, state, events=events)
    board.refresh(GAME)


def _off_air(board: Board) -> None:
    """The first look at 0, then an interception written at 10 and a routine snap at 40, while the game's card is off
    the air: the interception clears at 55, the snap at 85."""
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), _row("int", 10, PlayTone.TURNOVER, "INTERCEPTION"))
    _read(board, 40, drive(down=2, to_go=66), _row("run", 40))


def test_a_score_or_a_turnover_is_must_show_and_so_is_a_ruling_that_leaves_one_but_a_try_or_a_routine_play_is_not() -> (
    None
):
    def event(kind: FootballEventKind, tone: PlayTone, *, flagged: bool = False) -> FootballEvent:
        summary = PlaySummary(tone=tone, headline="X")
        return FootballEvent(key="1", kind=kind, summary=summary, scored_or_turned_over=flagged)

    play_, score = FootballEventKind.PLAY, FootballEventKind.SCORE
    assert event(play_, PlayTone.SCORE).must_show and event(play_, PlayTone.TURNOVER).must_show
    assert event(play_, PlayTone.ALERT, flagged=True).must_show  # a ruling's words, on a play that scored
    assert event(score, PlayTone.SCORE).must_show  # points no play accounts for
    assert not event(FootballEventKind.REVIEW, PlayTone.ALERT).must_show
    assert event(
        FootballEventKind.REVIEW, PlayTone.ALERT, flagged=True
    ).must_show  # its play still scored or turned over
    assert not event(FootballEventKind.CONVERSION, PlayTone.SCORE).must_show
    assert not event(play_, PlayTone.STANDARD).must_show and not event(play_, PlayTone.ALERT).must_show
    assert not event(FootballEventKind.TIMEOUT, PlayTone.ALERT).must_show


@pytest.mark.parametrize(
    ("tone", "headline", "away"), [(PlayTone.TURNOVER, "INTERCEPTION", 0), (PlayTone.SCORE, "TD", 7)]
)
def test_a_must_show_released_off_the_air_holds_the_line_until_a_turn_shows_it_then_the_newer_play(
    tone: PlayTone, headline: str, away: int
) -> None:
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(away, down=1, to_go=70), _row("big", 10, tone, headline))
    _read(board, 40, drive(away, down=2, to_go=66), _row("run", 40))
    assert board.at(55, GAME).skipped == () and board.caption(GAME) == headline
    assert board.at(85, GAME).skipped == () and board.caption(GAME) == headline  # the snap waits behind it
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(355)  # its 5 minutes
    board.at(90, GAME)
    board.show(GAME)  # the game's next turn: a frame carried it
    board.refresh(GAME)
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(120)  # a turn of its card from then
    assert board.at(119.9, GAME).skipped == () and board.caption(GAME) == headline
    assert board.at(120, GAME).skipped == () and board.caption(GAME) == "RUN +4"


def test_two_must_shows_in_a_row_go_up_oldest_first_then_the_line_catches_up_to_the_newest() -> None:
    board = Board()
    _off_air(board)
    _read(board, 70, drive(7, down=1, to_go=75), _row("td", 70, PlayTone.SCORE, "TD"))
    _read(board, 100, drive(7, down=2, to_go=70), _row("pass", 100, headline="PASS +5"))
    released = board.at(145, GAME)  # the touchdown took the snap's place behind it, unseen
    assert released.skipped == (f"{GAME.id}: routine play unseen (a newer play took its place)",)
    assert board.caption(GAME) == "INTERCEPTION"  # beside a newer score
    board.show(GAME)
    board.at(174.9, GAME)
    assert board.caption(GAME) == "INTERCEPTION"
    board.at(175, GAME)
    assert board.caption(GAME) == "TD"
    board.show(GAME)
    assert board.at(204.9, GAME).skipped == () and board.caption(GAME) == "TD"
    assert board.at(205, GAME).skipped == () and board.caption(GAME) == "PASS +5"


def test_a_must_show_never_shown_gives_way_to_the_newest_play_once_its_5_minutes_are_over() -> None:
    board = Board()
    _off_air(board)
    board.at(85, GAME)
    assert board.at(354.9, GAME).skipped == () and board.caption(GAME) == "INTERCEPTION"
    board.at(355, GAME)
    assert board.caption(GAME) == "RUN +4"
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(415)  # the snap's own hard end


def test_routine_plays_alone_take_the_line_from_each_other_at_once() -> None:
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), _row("run", 10))
    _read(board, 40, drive(down=2, to_go=66), _row("pass", 40, headline="PASS +5"))
    assert board.at(55, GAME).skipped == () and board.caption(GAME) == "RUN +4"
    replaced = board.at(85, GAME)  # the card was off the air: the run went unseen, and the log says so
    assert replaced.skipped == (f"{GAME.id}: routine play unseen (a newer play took its place)",)
    assert board.caption(GAME) == "PASS +5" and board.pipeline.next_deadline(board.now) == MonotonicTime(415)


def test_a_must_show_holds_past_a_field_that_moved_on_until_it_s_had_its_turn() -> None:
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), _row("int", 10, PlayTone.TURNOVER, "INTERCEPTION"))
    _read(board, 20, drive(down=2, to_go=64))  # the next snap, its play not in yet
    assert board.at(65, GAME).skipped == () and board.caption(GAME) == "INTERCEPTION"
    board.show(GAME)
    board.refresh(GAME)
    assert board.pipeline.next_deadline(board.now) == MonotonicTime(95)  # then the field it no longer describes
    assert board.at(94.9, GAME).skipped == () and board.caption(GAME) == "INTERCEPTION"
    board.at(95, GAME)
    assert board.caption(GAME) is None and board.payload(GAME).state == drive(down=2, to_go=64)


def test_a_line_that_goes_unseen_is_named_by_its_label_and_why_never_by_the_feed_s_words() -> None:
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), _row("run", 10))
    _read(board, 20, drive(down=2, to_go=66))  # the next snap, its play not in yet
    _read(board, 30, drive(down=2, to_go=66), _row("pass", 30, headline="PASS +5"))
    _read(board, 40, drive(down=3, to_go=60), _row("sack", 40, headline="SACK"))
    assert board.at(55, GAME).skipped == () and board.caption(GAME) == "RUN +4"
    moved = board.at(65, GAME)
    assert moved.skipped == (f"{GAME.id}: routine play unseen (the field moved on)",) and board.caption(GAME) is None
    assert board.at(75, GAME).skipped == () and board.caption(GAME) == "PASS +5"
    board.show(GAME)  # a frame carried it: nothing to say when it goes
    assert board.at(85, GAME).skipped == () and board.caption(GAME) == "SACK"


@pytest.mark.parametrize("kick", [FootballPlayType.KICKOFF, FootballPlayType.PUNT])
def test_a_kickoff_or_a_punt_never_holds_the_line_and_a_play_released_behind_it_replaces_it(
    kick: FootballPlayType,
) -> None:
    kicked = _fed(7, 10, kick)
    assert not kicked.must_show
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), kicked)
    _read(board, 40, drive(down=2, to_go=66), _row("run", 40))
    assert board.at(55, GAME).skipped == () and board.caption(GAME) == kick.name
    replaced = board.at(85, GAME)  # the card was off the air: it went unseen, and the run took its place at once
    assert replaced.skipped == (f"{GAME.id}: routine play #7 unseen (a newer play took its place)",)
    assert board.caption(GAME) == "RUN +4"


# --- the line never goes back in the game ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "newer",
    [_fed(6, 8, FootballPlayType.PASS_RECEPTION, yards_gained=5), _fed(6, 8, FootballPlayType.RUSH, fumble_lost=True)],
)
@pytest.mark.parametrize(
    ("older", "label"),
    [
        (_fed(5, None, FootballPlayType.PASS_INTERCEPTION_RETURN, interception=True), "major play #5"),
        (_fed(5, None, FootballPlayType.RUSH, yards_gained=4), "routine play #5"),
    ],
)
def test_an_older_play_released_after_a_newer_one_never_captions_the_card_must_show_or_not(
    older: FootballEvent, label: str, newer: FootballEvent
) -> None:
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), older)  # undated: it waits the full delay from its receipt, to 55
    _read(board, 12, drive(down=2, to_go=66), newer)  # written at 8: it clears first, at 53
    headline = newer.summary.headline
    assert board.at(53, GAME).skipped == () and board.caption(GAME) is None  # its answer's field is still held
    out_of_order = board.at(55, GAME)
    assert out_of_order.skipped == (f"{GAME.id}: {label} unseen (a newer play cleared the delay first)",)
    assert board.caption(GAME) is None
    assert board.at(57, GAME).skipped == () and board.caption(GAME) == headline  # its answer's field has cleared
    board.show(GAME)  # a frame carried the newer play's line
    assert board.at(80, GAME).skipped == () and board.caption(GAME) == headline


# --- a held line gives way once the game has moved past it -------------------------------------------------------------


def _interception(number: int, at: float) -> FootballEvent:
    return _fed(number, at, FootballPlayType.PASS_INTERCEPTION_RETURN, interception=True)


@pytest.mark.parametrize(
    "over",
    [
        _fed(9, 40, FootballPlayType.PUNT),  # the drive the interception began ends in a punt
        _fed(9, 40, FootballPlayType.RUSH, fumble_lost=True),  # or in another turnover
    ],
)
def test_a_held_turnover_gives_way_once_the_ball_has_changed_hands_again(over: FootballEvent) -> None:
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), _interception(5, 10))
    _read(board, 40, drive(down=1, to_go=80), over)
    assert board.at(55, GAME).skipped == () and board.caption(GAME) == "INTERCEPTION"
    gone = board.at(85, GAME)  # the card was off the air all along: it went unseen, and the log says why
    assert gone.skipped == (f"{GAME.id}: major play #5 unseen (superseded: the ball changed hands again)",)
    assert board.caption(GAME) == over.summary.headline


def test_a_kickoff_after_a_score_ends_a_held_turnover_while_the_score_holds_until_a_newer_one() -> None:
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), _interception(5, 10))
    _read(board, 20, drive(6, down=1, to_go=75), _fed(6, 20, FootballPlayType.RUSHING_TOUCHDOWN, touchdown=True))
    try_ = FootballEvent(
        key="6:conversion",
        kind=FootballEventKind.CONVERSION,
        summary=PlaySummary(tone=PlayTone.SCORE, headline="XP GOOD"),
        play=6,
        written_at=T + 30 * S,
    )
    _read(board, 30, drive(7, down=1, to_go=75), try_)
    _read(board, 40, drive(7, down=1, to_go=75), _fed(7, 40, FootballPlayType.KICKOFF))
    assert board.at(55, GAME).skipped == () and board.caption(GAME) == "INTERCEPTION"
    assert board.at(65, GAME).skipped == () and board.caption(GAME) == "INTERCEPTION"  # the touchdown waits behind it
    field_goal = _fed(9, 70, FootballPlayType.FIELD_GOAL_GOOD, field_goal=FieldGoalResult.MADE)
    _read(board, 70, drive(7, 3, down=1, to_go=75), field_goal)
    assert board.at(75, GAME).skipped == () and board.caption(GAME) == "INTERCEPTION"  # its own try is no newer score
    assert board.at(85, GAME).skipped == (
        f"{GAME.id}: major play #5 unseen (superseded: the ball changed hands again)",
        f"{GAME.id}: major conversion #6 unseen (a newer play took its place)",
    )
    assert board.caption(GAME) == "TOUCHDOWN"  # the kickoff ended the turnover's hold, not the score's
    assert board.at(115, GAME).skipped == (
        f"{GAME.id}: major play #6 unseen (superseded: a newer score)",
        f"{GAME.id}: routine play #7 unseen (a newer play took its place)",
    )
    assert board.caption(GAME) == "FIELD GOAL GOOD"


def test_a_defense_s_touchdown_holds_as_a_score_through_the_kickoff_after_it() -> None:
    board = Board()
    _read(board, 0, drive())
    pick_six = _fed(5, 10, FootballPlayType.INTERCEPTION_RETURN_TOUCHDOWN, touchdown=True, interception=True)
    _read(board, 10, drive(0, 6, down=1, to_go=75), pick_six)
    _read(board, 40, drive(0, 7, down=1, to_go=75), _fed(6, 40, FootballPlayType.KICKOFF))
    assert board.at(55, GAME).skipped == () and board.caption(GAME) == "PICK SIX"
    assert board.at(85, GAME).skipped == () and board.caption(GAME) == "PICK SIX"  # the field still shows its points


def test_a_held_line_a_frame_carried_gives_way_to_a_newer_score_without_a_word() -> None:
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(7, down=1, to_go=75), _fed(5, 10, FootballPlayType.RUSHING_TOUCHDOWN, touchdown=True))
    field_goal = _fed(8, 70, FootballPlayType.FIELD_GOAL_GOOD, field_goal=FieldGoalResult.MADE)
    _read(board, 70, drive(7, 3, down=1, to_go=75), field_goal)
    board.at(100, GAME)
    board.show(GAME)  # carried at 100: it would hold its place to 130
    assert board.at(115, GAME).skipped == () and board.caption(GAME) == "FIELD GOAL GOOD"


# --- a field that took points back ------------------------------------------------------------------------------

_INVENTED = invented_game("9001", start=T)  # AAA at BBB, both made up


def _touchdown_then(field: FootballGameState, *, shown: bool) -> tuple[Board, PipelineResult]:
    """With no delay: AAA's touchdown answered at 1 beside 7-0 (a frame carrying it at 2 when ``shown``), and at 5 an
    answer with ``field``, no newer play and no ruling."""
    board = Board(lag=0)
    board.answer(_INVENTED, drive())
    board.at(0, _INVENTED)
    board.to(1)
    board.answer(_INVENTED, drive(7, to_go=75), events=(play("td", T + S, major=True, headline="TOUCHDOWN AAA"),))
    board.refresh(_INVENTED)
    if shown:
        board.to(2)
        board.show(_INVENTED)
        board.refresh(_INVENTED)
    board.to(5)
    board.answer(_INVENTED, field)
    return board, board.refresh(_INVENTED)


@pytest.mark.parametrize("shown", [True, False], ids=["shown", "never-shown"])
def test_a_line_beside_a_field_that_took_back_its_points_goes_at_once_held_or_not(shown: bool) -> None:
    taken_back = drive(to_go=75)  # 0-0: a correction took the points away, and no ruling has said so yet
    board, result = _touchdown_then(taken_back, shown=shown)
    assert board.caption(_INVENTED) is None and board.payload(_INVENTED).state == taken_back  # the field alone
    unseen = f"{_INVENTED.id}: major play unseen (taken back: the score fell below its play's)"
    assert result.skipped == (() if shown else (unseen,))


def test_a_held_line_beside_a_newer_field_that_keeps_its_score_holds_its_place() -> None:
    board, result = _touchdown_then(drive(7, down=2, to_go=70), shown=False)  # the next snap, still 7-0
    assert result.skipped == () and board.caption(_INVENTED) == "TOUCHDOWN AAA"


# --- a ruling on a held play -------------------------------------------------------------------------------------------

_INTERCEPTED = (
    "J.Burrow pass short left intended for J.Chase INTERCEPTED by T.Watt at PIT 30. T.Watt to PIT 30 for no gain"
)
_INCOMPLETE = "J.Burrow pass incomplete short left to J.Chase"
_PICK_SIX = (
    "J.Burrow pass short left intended for J.Chase INTERCEPTED by T.Watt at PIT 30. T.Watt for 70 yards, TOUCHDOWN"
)
_PICKED_SHORT = (
    "J.Burrow pass short left intended for J.Chase INTERCEPTED by T.Watt at PIT 30. T.Watt to DAL 1 for 69 yards"
)
_RAN_IN = "J.Mixon up the middle for 4 yards, TOUCHDOWN"
_RAN_SHORT = "J.Mixon up the middle to PIT 1 for 3 yards"
_PUNTED = "B.Johnson punts 45 yards to PHI 20, Center-J.Smith. C.Jones to PHI 25 for 5 yards (P.Harris)."
_KICKED = "B.Johnson kicks 65 yards from DAL 35 to end zone, Touchback."
_Row = tuple[FootballPlayType, str, dict[str, Any]]
_INT: _Row = (FootballPlayType.PASS_INTERCEPTION_RETURN, _INTERCEPTED, {"interception": True})
_TD: _Row = (FootballPlayType.RUSHING_TOUCHDOWN, _RAN_IN, {"touchdown": True})


def _reversed(first: _Row, kind: FootballPlayType, standing: str, ruled: str = "on-field", **flags: Any) -> _Row:
    """``first`` as the booth reversed it: its text, the ruling, then the play as it now stands."""
    ruling = f"The Replay Official reviewed the {ruled} ruling, and the play was REVERSED."
    return kind, f"{first[1]}. {ruling} {standing}", flags


def _upheld(first: _Row) -> _Row:
    kind, text, flags = first
    return kind, f"{text}. The Replay Official reviewed the on-field ruling, and the play was Upheld.", flags


def _reviewed(first: _Row, second: _Row) -> tuple[FootballEvent, FootballEvent]:
    """Play 5 as the ledger first announces it, written at 10, and the ruling on it, written at 30."""
    ledger = PlayLedger(GAME.away, GAME.home)
    rows = [
        FootballPlay(number=5, revision=revision, play_type=kind, quarter=1, description=text, **flags)
        for revision, (kind, text, flags) in enumerate((first, second), start=1)
    ]
    (original,) = ledger.absorb(rows[:1])
    (ruling,) = ledger.absorb(rows[1:])
    assert ruling.kind is FootballEventKind.REVIEW
    return replace(original, written_at=T + 10 * S), replace(ruling, written_at=T + 30 * S)


def _ruled_on(board: Board, original: FootballEvent, ruling: FootballEvent, before: int, after: int) -> None:
    """The first look at 0, ``original`` written at 10 beside a field with ``before`` points, the ruling on it at 30
    beside one with ``after`` points, and a routine snap at 40: they clear at 55, 75 and 85."""
    _read(board, 0, drive())
    _read(board, 10, drive(before, down=1, to_go=70), original)
    _read(board, 30, drive(after, down=2, to_go=60), ruling)
    _read(board, 40, drive(after, down=3, to_go=56), _row("run", 40))


_RULED_OUT = f"{GAME.id}: major play #5 unseen (ruled out: a ruling changed the call)"


@pytest.mark.parametrize(
    ("first", "second", "before"),
    [
        pytest.param(_INT, _reversed(_INT, FootballPlayType.PASS_INCOMPLETION, _INCOMPLETE), 0, id="interception"),
        pytest.param(_TD, _reversed(_TD, FootballPlayType.RUSH, _RAN_SHORT, yards_gained=3), 6, id="touchdown"),
    ],
)
def test_a_ruling_that_reverses_a_held_turnover_or_score_rules_it_out_and_takes_the_line_at_once(
    first: _Row, second: _Row, before: int
) -> None:
    original, ruling = _reviewed(first, second)
    assert original.must_show and not ruling.must_show and not ruling.scored and not ruling.changes_hands
    board = Board()
    _ruled_on(board, original, ruling, before, 0)
    assert board.at(55, GAME).skipped == () and board.caption(GAME) == original.summary.headline
    reversal = board.at(75, GAME)
    assert reversal.skipped == (_RULED_OUT,)  # never shown: the log says so, in our own words
    assert board.caption(GAME) == "REVIEW: REVERSED" and board.payload(GAME).state == drive(down=2, to_go=60)
    board.show(GAME)
    assert board.at(85, GAME).skipped == () and board.caption(GAME) == "RUN +4"  # the call never aired: it's routine


def test_a_held_line_a_frame_carried_gives_way_to_a_reversal_at_once_without_a_word() -> None:
    original, ruling = _reviewed(_INT, _reversed(_INT, FootballPlayType.PASS_INCOMPLETION, _INCOMPLETE))
    board = Board()
    _ruled_on(board, original, ruling, 0, 0)
    board.at(60, GAME)
    board.show(GAME)  # carried at 60: it would hold its place to 90
    assert board.at(75, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"


@pytest.mark.parametrize(("first", "points"), [pytest.param(_INT, 0, id="interception"), pytest.param(_TD, 6, id="td")])
def test_a_ruling_that_upholds_a_held_call_leaves_it_holding_and_airs_behind_it(first: _Row, points: int) -> None:
    original, ruling = _reviewed(first, _upheld(first))
    assert ruling.summary.headline == "REVIEW: STANDS" and ruling.must_show  # it leaves a turnover or a score
    assert (ruling.scored, ruling.changes_hands) == (original.scored, original.changes_hands)
    board = Board()
    _ruled_on(board, original, ruling, points, points)
    assert board.at(75, GAME).skipped == () and board.caption(GAME) == original.summary.headline
    assert board.at(85, GAME).skipped == () and board.caption(GAME) == original.summary.headline  # the snap waits
    board.at(90, GAME)
    board.show(GAME)
    assert board.at(119.9, GAME).skipped == () and board.caption(GAME) == original.summary.headline
    assert board.at(120, GAME).skipped == () and board.caption(GAME) == "REVIEW: STANDS"
    board.show(GAME)
    assert board.at(150, GAME).skipped == () and board.caption(GAME) == "RUN +4"


@pytest.mark.parametrize(
    ("first", "second", "points", "gone"),
    [
        pytest.param(
            (FootballPlayType.PASS_INCOMPLETION, _INCOMPLETE, {}),
            (
                FootballPlayType.PASS_INTERCEPTION_RETURN,
                f"{_INCOMPLETE}. PIT challenged the incomplete pass ruling, and the play was REVERSED. {_INTERCEPTED}",
                {"interception": True},
            ),
            0,
            f"{GAME.id}: routine play #5 unseen (a newer play took its place)",
            id="incomplete-to-interception",
        ),
        pytest.param(
            (FootballPlayType.INTERCEPTION_RETURN_TOUCHDOWN, _PICK_SIX, {"touchdown": True, "interception": True}),
            _reversed(
                (FootballPlayType.INTERCEPTION_RETURN_TOUCHDOWN, _PICK_SIX, {}),
                FootballPlayType.PASS_INTERCEPTION_RETURN,
                _PICKED_SHORT,
                interception=True,
            ),
            6,
            _RULED_OUT,
            id="defense-s-score-to-interception",
        ),
    ],
)
def test_a_ruling_that_leaves_its_play_a_turnover_or_a_score_is_must_show_so_the_correction_airs(
    first: _Row, second: _Row, points: int, gone: str
) -> None:
    original, ruling = _reviewed(first, second)
    assert ruling.must_show and ruling.changes_hands and not ruling.scored
    board = Board()
    _ruled_on(board, original, ruling, points, 0)
    assert board.at(75, GAME).skipped == (gone,) and board.caption(GAME) == ruling.summary.headline
    assert board.at(85, GAME).skipped == () and board.caption(GAME) == ruling.summary.headline  # the snap waits
    board.show(GAME)
    assert board.at(114.9, GAME).skipped == () and board.caption(GAME) == ruling.summary.headline
    assert board.at(115, GAME).skipped == () and board.caption(GAME) == "RUN +4"


@pytest.mark.parametrize(
    "kick", [(FootballPlayType.PUNT, _PUNTED, {}), (FootballPlayType.KICKOFF, _KICKED, {})], ids=["punt", "kickoff"]
)
def test_a_ruling_on_a_kick_or_a_punt_is_routine_and_never_holds_the_line(kick: _Row) -> None:
    original, ruling = _reviewed(kick, _upheld(kick))
    assert not original.must_show and not ruling.must_show and ruling.changes_hands
    board = Board()
    _ruled_on(board, original, ruling, 0, 0)
    assert board.at(75, GAME).skipped == (f"{GAME.id}: routine play #5 unseen (a newer play took its place)",)
    assert board.caption(GAME) == "REVIEW: STANDS"
    assert board.at(85, GAME).skipped == (f"{GAME.id}: major review #5 r1 unseen (a newer play took its place)",)
    assert board.caption(GAME) == "RUN +4"


def test_a_try_shares_its_touchdown_s_play_and_revision_and_never_rules_it_out() -> None:
    ledger = PlayLedger(GAME.away, GAME.home)
    row = FootballPlay(
        number=5,
        revision=1,
        play_type=FootballPlayType.RUSHING_TOUCHDOWN,
        quarter=1,
        description=_RAN_IN,
        touchdown=True,
    )
    (touchdown,) = ledger.absorb([row])
    converted = replace(row, revision=2, description=f"{_RAN_IN}. B.McManus extra point is GOOD.")
    (try_,) = ledger.absorb([replace(converted, extra_point=ConversionResult.GOOD)])
    assert try_.kind is FootballEventKind.CONVERSION and not try_.scored
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(6, down=1, to_go=75), replace(touchdown, written_at=T + 10 * S))
    _read(board, 20, drive(7, down=1, to_go=75), replace(try_, written_at=T + 20 * S))
    _read(board, 30, drive(7, down=1, to_go=70), _row("run", 30))
    for at in (55, 65):  # the try waits behind its touchdown, which it never rules out
        assert board.at(at, GAME).skipped == () and board.caption(GAME) == touchdown.summary.headline
    assert board.at(75, GAME).skipped == (f"{GAME.id}: major conversion #5 unseen (a newer play took its place)",)
    assert board.caption(GAME) == touchdown.summary.headline
    board.show(GAME)
    assert board.at(104.9, GAME).skipped == () and board.caption(GAME) == touchdown.summary.headline
    assert board.at(105, GAME).skipped == () and board.caption(GAME) == "RUN +4"


def test_a_frame_confirmed_just_before_a_reversal_cleared_counts_and_the_held_line_goes_without_a_word() -> None:
    original, ruling = _reviewed(_INT, _reversed(_INT, FootballPlayType.PASS_INCOMPLETION, _INCOMPLETE))
    board = Board()
    _ruled_on(board, original, ruling, 0, 0)
    board.at(55, GAME)
    board.to(74)
    board.show(GAME)  # the display confirmed a frame carrying the interception; no pass has taken it in yet
    assert board.at(75, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"


def test_a_late_confirmation_of_the_ruled_out_line_never_credits_the_ruling_that_took_its_place() -> None:
    original, ruling = _reviewed(_INT, _reversed(_INT, FootballPlayType.PASS_INCOMPLETION, _INCOMPLETE))
    board = Board()
    _ruled_on(board, original, ruling, 0, 0)
    board.at(55, GAME)
    carried = board.card(GAME)  # a frame carrying the interception, revision 0
    assert carried is not None and carried.payload.caption.play == PlayRef("5:play", "5", 0)
    assert board.at(75, GAME).skipped == (_RULED_OUT,)
    board.pipeline.presented(carried, board.now, occurrence=1)  # its confirmation arrives late
    assert board.at(76, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"
    assert board.at(85, GAME).skipped == (f"{GAME.id}: major review #5 r1 unseen (a newer play took its place)",)


# --- a ruling that overturns a call the panel showed -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "before"),
    [
        pytest.param(_INT, _reversed(_INT, FootballPlayType.PASS_INCOMPLETION, _INCOMPLETE), 0, id="interception"),
        pytest.param(_TD, _reversed(_TD, FootballPlayType.RUSH, _RAN_SHORT, yards_gained=3), 6, id="touchdown"),
    ],
)
def test_a_reversal_of_a_call_the_panel_showed_holds_the_line_until_it_airs_too(
    first: _Row, second: _Row, before: int
) -> None:
    original, ruling = _reviewed(first, second)
    assert not ruling.must_show  # it leaves neither a score nor a turnover
    board = Board()
    _ruled_on(board, original, ruling, before, 0)
    board.at(60, GAME)
    board.show(GAME)  # the panel showed the call
    assert board.at(75, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"
    assert board.at(85, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"  # the snap waits behind it
    board.at(90, GAME)
    board.show(GAME)
    assert board.at(119.9, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"
    assert board.at(120, GAME).skipped == () and board.caption(GAME) == "RUN +4"


def test_a_reversal_holds_though_the_call_it_overturns_has_already_left_the_line() -> None:
    original, ruling = _reviewed(_INT, _reversed(_INT, FootballPlayType.PASS_INCOMPLETION, _INCOMPLETE))
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), original)
    _read(board, 20, drive(down=1, to_go=66), _row("run", 20))
    _read(board, 50, drive(down=2, to_go=60), replace(ruling, written_at=T + 50 * S))
    _read(board, 60, drive(down=3, to_go=56), _row("pass", 60, headline="PASS +5"))
    board.at(60, GAME)
    board.show(GAME)  # the interception aired, and holds to 90
    assert board.at(90, GAME).skipped == () and board.caption(GAME) == "RUN +4"  # its turn is over
    reversal = board.at(95, GAME)
    assert reversal.skipped == (f"{GAME.id}: routine play unseen (a newer play took its place)",)
    assert board.caption(GAME) == "REVIEW: REVERSED"
    assert board.at(105, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"  # the pass waits behind it


def test_a_try_the_panel_showed_never_hides_that_its_touchdown_aired() -> None:
    ledger = PlayLedger(GAME.away, GAME.home)
    row = FootballPlay(
        number=5,
        revision=1,
        play_type=FootballPlayType.RUSHING_TOUCHDOWN,
        quarter=1,
        description=_RAN_IN,
        touchdown=True,
    )
    (touchdown,) = ledger.absorb([row])
    kicked = f"{_RAN_IN}. B.McManus extra point is GOOD."
    (try_,) = ledger.absorb([replace(row, revision=2, description=kicked, extra_point=ConversionResult.GOOD)])
    ruled = _reversed((row.play_type, kicked, {}), FootballPlayType.RUSH, _RAN_SHORT)
    (ruling,) = ledger.absorb([replace(row, revision=3, play_type=ruled[0], description=ruled[1], touchdown=False)])
    assert ruling.kind is FootballEventKind.REVIEW and not ruling.must_show
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(6, down=1, to_go=75), replace(touchdown, written_at=T + 10 * S))
    _read(board, 20, drive(7, down=1, to_go=75), replace(try_, written_at=T + 20 * S))
    _read(board, 50, drive(0, down=2, to_go=1), replace(ruling, written_at=T + 50 * S))
    board.at(55, GAME)
    board.show(GAME)  # the touchdown aired, and holds to 85
    _read(board, 60, drive(0, down=3, to_go=1), _row("run", 60))
    assert board.at(85, GAME).skipped == () and board.caption(GAME) == try_.summary.headline
    board.show(GAME)  # and then its try
    assert board.at(95, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"
    assert board.at(105, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"  # the run waits behind it


@pytest.mark.parametrize(
    ("newer", "points", "why"),
    [
        pytest.param(
            _fed(6, 40, FootballPlayType.RUSHING_TOUCHDOWN, touchdown=True), 6, "superseded: a newer score", id="score"
        ),
        pytest.param(_fed(6, 40, FootballPlayType.PUNT), 0, "superseded: the ball changed hands again", id="punt"),
    ],
)
def test_a_reversal_still_waiting_for_its_first_frame_gives_way_once_the_game_moves_past_it(
    newer: FootballEvent, points: int, why: str
) -> None:
    original, ruling = _reviewed(_INT, _reversed(_INT, FootballPlayType.PASS_INCOMPLETION, _INCOMPLETE))
    board = Board()
    _read(board, 0, drive())
    _read(board, 10, drive(down=1, to_go=70), original)
    _read(board, 30, drive(down=2, to_go=60), ruling)
    _read(board, 40, drive(points, down=1, to_go=75), newer)
    board.at(60, GAME)
    board.show(GAME)  # the interception aired
    assert board.at(75, GAME).skipped == () and board.caption(GAME) == "REVIEW: REVERSED"
    gone = board.at(85, GAME)  # no frame has carried the reversal yet
    assert gone.skipped == (f"{GAME.id}: major review #5 r1 unseen ({why})",)
    assert board.caption(GAME) == newer.summary.headline
