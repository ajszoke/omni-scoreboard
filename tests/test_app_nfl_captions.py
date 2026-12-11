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
from omni.app.pipeline import LiveBaseballPipeline
from omni.cards.factory import CardFactory
from omni.cards.football import LiveFootballCardPayload, PlayRef, StagedCaption
from omni.core.clock import FakeClock, MonotonicTime
from omni.core.enum import PanelProfile
from omni.core.time import DurationSeconds
from omni.domain.football import FootballGameState, PlaySummary, PlayTone
from omni.events.football import FieldGoalResult, FootballEvent, FootballEventKind, FootballPlay, FootballPlayType
from omni.events.football_ledger import PlayLedger
from omni.policy.settings import PolicySettings
from omni.providers.nflmeta import NflPhase
from omni.queue.delay_policy import DelayPolicy
from omni.queue.priority import PriorityScorer
from omni.queue.scheduler import InterleavedCardQueue
from omni.tower.decisions import BaseTurnNote
from tests.test_app_loop_nfl import _Board, _mlb_feed, nfl_slate
from tests.test_app_nfl_final_drain import TIED, WON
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


def _rotation(release: int) -> dict[int, set[str | None]]:
    """`AppLoop` under `omni-board-policy/3`, with no delay: DAL@PHI and MIN@GB share the board in 12 s turns, and
    DAL@PHI's play clears at ``release``, and after it only its clock runs. Each of DAL@PHI's turns by its first
    second, with the lines its frames drew."""
    other = nfl_game("402", "MIN", "GB")
    clock = FakeClock(T)
    feeds = FakeNflFeeds()
    queue = InterleavedCardQueue()
    drawn = _Drawn()
    loop = AppLoop(
        schedules=(nfl_slate(GAME, other),),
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
        football=LiveFootballPipeline(
            feeds=feeds, delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(0)), queue=queue
        ),
        settings=PolicySettings(),
    )
    turns: dict[int, set[str | None]] = {}
    turn: int | None = None
    for second in range(400):
        at = clock.read()
        if second == 0:
            feeds.answer(GAME, drive(), at)
            feeds.answer(other, drive(), at)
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


def test_a_score_or_a_turnover_is_must_show_and_a_ruling_a_try_or_a_routine_play_is_not() -> None:
    def event(kind: FootballEventKind, tone: PlayTone, *, flagged: bool = False) -> FootballEvent:
        summary = PlaySummary(tone=tone, headline="X")
        return FootballEvent(key="1", kind=kind, summary=summary, scored_or_turned_over=flagged)

    play_, score = FootballEventKind.PLAY, FootballEventKind.SCORE
    assert event(play_, PlayTone.SCORE).must_show and event(play_, PlayTone.TURNOVER).must_show
    assert event(play_, PlayTone.ALERT, flagged=True).must_show  # a ruling's words, on a play that scored
    assert event(score, PlayTone.SCORE).must_show  # points no play accounts for
    assert not event(FootballEventKind.REVIEW, PlayTone.ALERT).must_show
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
    assert board.at(53, GAME).skipped == () and board.caption(GAME) == headline
    board.show(GAME)  # a frame carried the newer play's line
    out_of_order = board.at(55, GAME)
    assert out_of_order.skipped == (f"{GAME.id}: {label} unseen (a newer play cleared the delay first)",)
    assert board.caption(GAME) == headline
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
