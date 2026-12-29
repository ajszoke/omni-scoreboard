"""An NFLMeta scoreboard answer the game's feed clock can't place at or after the newest one taken never moves the
field, and never keeps its card current.

A cached copy can reach the board after a newer answer. The provider answers that row as if its poll hadn't happened:
with the last answer, no events, and a note (`FeedNoteKind.OLDER_ANSWER`). The row feeds none of the provider's own
reckoning: the down line the feed left behind, halftime's and the final's timing, the play feed and its place in it,
and the score backstop. A row as old as the newest is a repeat, and is taken. One with no time is held too, once one
with a time has been taken (`UNTIMED_ANSWER`). One further behind than `LATE_COPY_SPAN` is held as a suspected step back
of the feed's clock (`SUSPECT_CLOCK`) until the row after it bears that out, and a row back on the newest's clock ends
the suspicion.

On the shared board a held row is handed over for its note alone: it never becomes the game's newest answer, never
keeps its card current, and never brings a stale card back. A card counts as current from the arrival of the answer
that first brought the newest time its feed observed the game at, so a feed stuck on one time goes stale on schedule.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from omni.app.nfl_feeds import NflReading
from omni.app.nfl_pipeline import LiveFootballPipeline, NflCardPolicy
from omni.app.pipeline import PipelineResult
from omni.cards.football import LiveFootballCardPayload
from omni.core.time import DurationSeconds
from omni.domain.coverage import FieldCoverage
from omni.domain.football import FootballField, FootballGameState, FootballInterval, SetPiece
from omni.providers.nflmeta import (
    FINAL_DRAIN,
    LATE_COPY_SPAN,
    SCORE_BACKSTOP,
    FeedNoteKind,
    NflLiveSnapshot,
    NflPhase,
    PlayFeedPace,
)
from omni.queue.delay_policy import DelayPolicy
from omni.queue.scheduler import InterleavedCardQueue
from tests.test_app_nfl_pipeline import GAME as GAME_401
from tests.test_app_nfl_pipeline import LONG, Board, T, drive
from tests.test_planned_nfl import CAR, CAR_ATL, EARLY, PIT_CIN, SUNDAY, _board, _et, _game, _start, _sunday
from tests.test_nflmeta import (
    GAME,
    T0,
    FakeFeed,
    _at,
    _change,
    _final_row,
    _headlines,
    _page,
    _provider,
    _reads,
    _row,
    _scores,
    _synced,
)

S = timedelta(seconds=1)
_RUN = "C.Brown up the middle for 4 yards."


def _iso(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def _seen(seconds: float, *, start: datetime = T0, **changes: Any) -> dict[str, Any]:
    """A scoreboard row observed ``seconds`` past ``start``."""
    return _row(observed_at=_iso(start + seconds * S), **changes)


def _notes(snapshot: NflLiveSnapshot) -> list[tuple[FeedNoteKind, str | None]]:
    return [(note.kind, note.detail) for note in snapshot.notes]


# --- through the shared pipeline -------------------------------------------------------------------------------------


class _Shared:
    """The provider reading the game over a fake feed, and the shared pipeline its answers go to, as on the board."""

    def __init__(self, feed: FakeFeed) -> None:
        self.provider = _provider(feed)
        self.board = Board()
        self.answers: list[NflLiveSnapshot] = []

    def read(self, seconds: float) -> PipelineResult:
        """A poll at ``seconds`` past ``T``, handed to the pipeline as it arrived: the pass that took it."""
        reading = self.board.to(seconds)
        snapshot = self.provider.poll(GAME, reading)
        self.answers.append(snapshot)
        answer = NflReading(snapshot, reading, LONG)
        self.board.feeds.waiting[snapshot.game.id].append(answer)
        self.board.feeds.newest[snapshot.game.id] = answer
        return self.board.refresh(snapshot.game)

    def field(self, seconds: float) -> FootballGameState:
        """The live card's field at ``seconds`` past ``T``."""
        game = self.answers[-1].game
        self.board.at(seconds, game)
        return self.board.payload(game).state


_SCORED = {"status": "matched", "last_play_id": "p1"}  # the scoreboard names the touchdown's play
_TOUCHDOWN = _change(
    "p1",
    1,
    "R.Wilson pass short left to G.Pickens for 9 yards, TOUCHDOWN. The extra point is GOOD.",
    play_type="pass_reception",
    posteam_abbr="PIT",
    touchdown=True,
    extra_point_result="good",
)
_FIRST_DOWN = {"possession_abbr": "CIN", "down": 1, "distance": 10, "text": "1st & 10", "yardline_100": 75}
_SECOND_DOWN = {"possession_abbr": "CIN", "down": 2, "distance": 4, "text": "2nd & 4", "yardline_100": 69}


@pytest.mark.parametrize(
    "older",
    [
        # Between the touchdown and its try: no down, so the plays (the try is in) would put PIT's kickoff up.
        pytest.param({"away_team": {"abbr": "PIT", "score": 6}, "situation": None}, id="before-the-try"),
        pytest.param(
            {"away_team": {"abbr": "PIT", "score": 0}, "period": 1, "clock": "2:00", "status_detail": "2:00 - 1st"},
            id="the-first-quarter",
        ),
    ],
)
def test_an_older_answer_leaves_the_field_on_the_newer_one_with_a_note_and_the_next_fresh_one_moves_on(
    older: dict[str, Any],
) -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_seen(0, start=T)),
        _scores(_seen(10, start=T, away_team={"abbr": "PIT", "score": 7}, situation=_FIRST_DOWN, play_sync=_SCORED)),
        _scores(_seen(5, start=T, play_sync=_SCORED, **older)),  # a copy from before the newer answer
        _scores(_seen(30, start=T, away_team={"abbr": "PIT", "score": 7}, situation=_SECOND_DOWN)),
    ]
    feed.plays = [_page(), _page(_TOUCHDOWN)]
    shared = _Shared(feed)
    shared.read(0)
    shared.read(10)
    newer = shared.answers[-1].state
    assert newer is not None and (newer.away_score, newer.down, newer.set_piece) == (7, 1, None)
    taken = shared.read(20)
    assert shared.answers[-1].events == () and shared.answers[-1].observed_at == T + 10 * S
    assert taken.warnings == (
        f"nfl:nflmeta:{GAME}: older answer: observed 5 s before the newest taken: that one stands",
    )
    shared.read(30)
    assert shared.field(55) == newer
    held = shared.field(65)  # the older poll's answer was never held in the delay: the field stands
    assert held == newer and held.set_piece is not SetPiece.KICKOFF and (held.period, held.away_score) == (2, 7)
    assert shared.field(75).down == 2  # the next fresh answer moves on


# --- what an older row doesn't feed ----------------------------------------------------------------------------------


def test_an_older_row_reads_no_plays_and_the_next_poll_reads_on_from_where_the_last_left_off() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_seen(0)), _scores(_seen(10)), _scores(_seen(5)), _scores(_seen(30))]
    feed.plays = [
        _page(_change("p1", 100, _RUN), cursor="c1"),
        _page(cursor="c2"),
        _page(_change("p2", 200, "C.Brown up the middle for 6 yards."), cursor="c3"),
    ]
    provider = _provider(feed, play_feed=PlayFeedPace.EVERY_POLL)
    provider.poll(GAME, _at(T0))
    provider.poll(GAME, _at(T0 + 10 * S))
    reads = len(_reads(feed))
    older = provider.poll(GAME, _at(T0 + 20 * S))
    assert older.events == () and len(_reads(feed)) == reads  # its poll didn't read the play feed
    assert _notes(older) == [(FeedNoteKind.OLDER_ANSWER, "observed 5 s before the newest taken: that one stands")]
    fresh = provider.poll(GAME, _at(T0 + 30 * S))
    assert _reads(feed)[-1] == {"limit": 100, "cursor": "c2"}
    assert [event.label.play for event in fresh.events] == [200]


def test_an_older_halftime_row_never_starts_the_hold() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_synced("p0", period=3, clock="14:55", status_detail="14:55 - 3rd", observed_at=_iso(T0))),
        _scores(_synced("p0", status_detail="Halftime", clock="0:00", observed_at=_iso(T0 - 60 * S))),
    ]
    feed.plays = [_page(_change("p0", 100, "A.Rodgers kneels to PIT 21 for -1 yards."))]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    older = provider.poll(GAME, _at(T0 + 10 * S))
    assert older.state is not None and older.state.period == 3 and older.break_ends_at is None
    assert provider.hold_ends(GAME) is None and not provider.holding(GAME, _at(T0 + 20 * S))


def test_an_older_row_is_never_the_final_drain_s_last_read() -> None:
    feed = FakeFeed()
    live = _synced("p1", period=4, clock="0:05", status_detail="0:05 - 4th", observed_at=_iso(T0 - 30 * S))
    feed.scores = [
        _scores(_final_row(observed_at=_iso(T0))),
        _scores(live),
        _scores(_final_row(observed_at=_iso(T0 + FINAL_DRAIN + 10 * S))),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    older = provider.poll(GAME, _at(T0 + FINAL_DRAIN))  # the drain's last read is due
    assert older.phase is NflPhase.POST and not older.settled
    assert provider.poll(GAME, _at(T0 + FINAL_DRAIN + 10 * S)).settled  # the next fresh read is the last


def test_an_older_row_doesn_t_restart_the_score_backstop() -> None:
    feed = FakeFeed()
    scored = {"abbr": "PIT", "score": 3}  # a field goal no play explains yet
    seconds = [0, 10, 20, *range(30, 170, 10)]
    rows = {0: _seen(0), 10: _seen(10, away_team=scored), 20: _seen(5)}  # the poll at 20 brings an older copy
    feed.scores = [_scores(rows.get(at, _seen(at, away_team=scored))) for at in seconds]
    feed.plays = [_page(_change("p1", 100, _RUN))]
    provider = _provider(feed)
    shown = {at: _headlines(provider.poll(GAME, _at(T0 + at * S))) for at in seconds}
    due = int((10 * S + SCORE_BACKSTOP).total_seconds())  # from when the newer row opened the gap
    assert {at: headlines for at, headlines in shown.items() if headlines} == {due: ["PIT +3"]}


def test_a_down_line_the_feed_left_behind_is_still_caught_past_an_older_row() -> None:
    feed = FakeFeed()
    fourth_down = {"possession_abbr": "PIT", "down": 4, "distance": 5, "text": "4th & 5", "yardline_100": 30}
    feed.scores = [
        _scores(_seen(0)),
        _scores(_seen(10, away_team={"abbr": "PIT", "score": 3}, situation=_FIRST_DOWN)),
        _scores(_seen(5, situation=fourth_down)),  # older: before the field goal
        _scores(_seen(30, away_team={"abbr": "PIT", "score": 10}, situation=_FIRST_DOWN)),  # scored; the line stayed
    ]
    provider = _provider(feed)
    for at in (0, 10, 20):
        provider.poll(GAME, _at(T0 + at * S))
    state = provider.poll(GAME, _at(T0 + 30 * S)).state
    assert state is not None and (state.away_score, state.down, state.possession) == (10, None, None)
    assert state.coverage[FootballField.DOWN_DISTANCE] is FieldCoverage.UNAVAILABLE


# --- read with the others, on the shared board ----------------------------------------------------------------------


def test_read_with_the_others_an_older_copy_keeps_the_newest_with_a_note_and_a_fresher_answer_moves_on() -> None:
    board = _board(_et(SUNDAY, 13))  # on Free, a game that isn't a favorite is read with the others every 45 s
    _sunday(board, CAR_ATL, PIT_CIN)
    _start(board, 101, 102)
    board.nflmeta.set(102, observed_at=_iso(EARLY))
    board.run(_et(SUNDAY, 13, 0, 55))  # the day's list at 0 s, the others' read at 5 and 50 s
    pit = _game(board, 102)
    board.planned.take(pit)
    board.nflmeta.set(102, observed_at=_iso(EARLY + 60 * S), away_team={"abbr": "PIT", "score": 7})
    board.run(_et(SUNDAY, 13, 1, 40))  # the others' read at 95 s
    [newer] = board.planned.take(pit)
    board.nflmeta.set(102, observed_at=_iso(EARLY + 30 * S), away_team={"abbr": "PIT", "score": 0})  # from before it
    board.run(_et(SUNDAY, 13, 2, 25))  # at 140 s
    [older] = board.planned.take(pit)
    assert older.snapshot.state == newer.snapshot.state and older.snapshot.observed_at == EARLY + 60 * S
    assert _notes(older.snapshot) == [
        (FeedNoteKind.OLDER_ANSWER, "observed 30 s before the newest taken: that one stands")
    ]
    assert older.snapshot.rejected and board.planned.latest(pit) is newer  # handed over for its note alone
    board.nflmeta.set(102, observed_at=_iso(EARLY + 170 * S), away_team={"abbr": "PIT", "score": 7}, clock="12:00")
    board.run(_et(SUNDAY, 13, 3, 10))  # at 185 s
    [fresh] = board.planned.take(pit)
    assert fresh.snapshot.notes == () and fresh.snapshot.state is not None
    assert (fresh.snapshot.state.away_score, fresh.snapshot.state.clock_seconds) == (7, 720)


# --- which rows are held ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("behind", "held"),
    [
        (0, None),  # a repeat: as old as the newest, and taken
        (1, (FeedNoteKind.OLDER_ANSWER, "observed 1 s before the newest taken: that one stands")),
        (119, (FeedNoteKind.OLDER_ANSWER, "observed 119 s before the newest taken: that one stands")),
        (120, (FeedNoteKind.OLDER_ANSWER, "observed 120 s before the newest taken: that one stands")),
        (
            121,
            (FeedNoteKind.SUSPECT_CLOCK, "observed 121 s before the newest taken: held until a later row bears it out"),
        ),
    ],
)
def test_a_row_behind_the_newest_is_a_late_copy_up_to_the_span_and_past_it_a_suspect_clock(
    behind: float, held: tuple[FeedNoteKind, str] | None
) -> None:
    assert LATE_COPY_SPAN == 120 * S
    feed = FakeFeed()
    feed.scores = [_scores(_seen(200)), _scores(_seen(200 - behind, clock="12:40", status_detail="12:40 - 2nd"))]
    provider = _provider(feed)
    newest = provider.poll(GAME, _at(T0))
    answer = provider.poll(GAME, _at(T0 + 10 * S))
    if held is None:
        assert answer.notes == () and not answer.rejected
        assert answer.state is not None and answer.state.clock_seconds == 760
    else:
        assert _notes(answer) == [held] and answer.rejected and answer.events == ()
        assert answer.state == newest.state and answer.observed_at == T0 + 200 * S


def test_a_row_with_no_time_is_held_once_one_with_a_time_was_taken_and_a_feed_that_gives_none_is_read_as_it_comes() -> (
    None
):
    feed = FakeFeed()
    feed.scores = [
        _scores(_row(observed_at=None)),
        _scores(_row(observed_at=None, clock="12:40", status_detail="12:40 - 2nd")),  # nothing to place it against yet
        _scores(_seen(10, clock="12:30", status_detail="12:30 - 2nd")),
        _scores(_row(observed_at=None, clock="13:00", status_detail="13:00 - 2nd")),
        _scores(_seen(20, clock="12:20", status_detail="12:20 - 2nd")),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    unplaced = provider.poll(GAME, _at(T0 + 10 * S))
    assert unplaced.notes == () and unplaced.state is not None and unplaced.state.clock_seconds == 760
    timed = provider.poll(GAME, _at(T0 + 20 * S))
    assert timed.notes == () and timed.state is not None and timed.state.clock_seconds == 750
    untimed = provider.poll(GAME, _at(T0 + 30 * S))
    assert _notes(untimed) == [(FeedNoteKind.UNTIMED_ANSWER, "no time to place it by: the newest taken stands")]
    assert untimed.rejected and untimed.state == timed.state and untimed.observed_at == T0 + 10 * S
    onward = provider.poll(GAME, _at(T0 + 40 * S))
    assert onward.notes == () and onward.state is not None and onward.state.clock_seconds == 740


@pytest.mark.parametrize("back", [131, 600])  # the row after the suspect, 10 s on, is still past a late copy
def test_a_suspect_clock_is_taken_once_the_row_after_it_bears_it_out_and_the_clock_runs_on_from_there(
    back: float,
) -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_seen(700)),
        _scores(_seen(700 - back, clock="12:40", status_detail="12:40 - 2nd")),  # the feed's clock went back?
        _scores(_seen(710 - back, clock="12:30", status_detail="12:30 - 2nd")),  # it did: the next row runs on from it
        _scores(_seen(705 - back, clock="13:00", status_detail="13:00 - 2nd")),  # a late copy, by the new clock
    ]
    provider = _provider(feed)
    newest = provider.poll(GAME, _at(T0))
    suspect = provider.poll(GAME, _at(T0 + 10 * S))
    assert [note.kind for note in suspect.notes] == [FeedNoteKind.SUSPECT_CLOCK]
    assert suspect.state == newest.state and suspect.events == ()
    onward = provider.poll(GAME, _at(T0 + 20 * S))
    assert onward.notes == () and onward.observed_at == T0 + (710 - back) * S
    assert onward.state is not None and onward.state.clock_seconds == 750
    copy = provider.poll(GAME, _at(T0 + 30 * S))
    assert [note.kind for note in copy.notes] == [FeedNoteKind.OLDER_ANSWER] and copy.state == onward.state


@pytest.mark.parametrize(
    "after",
    [
        pytest.param(0, id="the-same-cached-row-again"),
        pytest.param(-10, id="from-before-it"),
        pytest.param(LATE_COPY_SPAN.total_seconds() + 1, id="too-far-past-it"),
    ],
)
def test_a_row_that_doesn_t_bear_out_a_suspect_is_held_as_one_and_the_row_after_it_may(after: float) -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_seen(600)),
        _scores(_seen(300)),
        _scores(_seen(300 + after, clock="12:40", status_detail="12:40 - 2nd")),
        _scores(_seen(310 + after, clock="12:30", status_detail="12:30 - 2nd")),
    ]
    provider = _provider(feed)
    newest = provider.poll(GAME, _at(T0))
    provider.poll(GAME, _at(T0 + 10 * S))
    still = provider.poll(GAME, _at(T0 + 20 * S))
    assert [note.kind for note in still.notes] == [FeedNoteKind.SUSPECT_CLOCK] and still.state == newest.state
    borne = provider.poll(GAME, _at(T0 + 30 * S))
    assert borne.notes == () and borne.state is not None and borne.state.clock_seconds == 750


def test_rows_alternating_with_the_newest_s_own_clock_never_roll_the_field_back() -> None:
    def seen(seconds: float, clock: str) -> dict[str, Any]:
        return _seen(seconds, clock=clock, status_detail=f"{clock} - 2nd")

    feed = FakeFeed()
    feed.scores = [
        _scores(seen(600, "10:00")),
        _scores(seen(300, "13:00")),  # far behind: a suspect
        _scores(seen(610, "9:50")),  # back on the newest's clock: the suspicion is over
        _scores(seen(310, "12:50")),  # would have borne out the first: a suspect of its own
        _scores(seen(605, "9:55")),  # a late copy on the newest's clock: over again
        _scores(seen(320, "12:40")),  # would have borne out the last: a suspect of its own
        _scores(seen(620, "9:40")),
    ]
    provider = _provider(feed)
    answers = [provider.poll(GAME, _at(T0 + at * S)) for at in range(0, 70, 10)]
    clocks = [answer.state.clock_seconds if answer.state is not None else None for answer in answers]
    assert clocks == [600, 600, 590, 590, 590, 590, 580]
    suspect, older = [FeedNoteKind.SUSPECT_CLOCK], [FeedNoteKind.OLDER_ANSWER]
    assert [[note.kind for note in answer.notes] for answer in answers] == [
        [],
        suspect,
        [],
        suspect,
        older,
        suspect,
        [],
    ]


@pytest.mark.parametrize(
    ("at", "behind"),
    [
        pytest.param(60, 135, id="while-the-gap-is-open"),
        pytest.param(140, 125, id="once-it-was-shown"),
    ],
)
def test_a_suspect_row_from_before_a_score_never_restarts_the_score_backstop(at: int, behind: int) -> None:
    feed = FakeFeed()
    scored = {"abbr": "PIT", "score": 3}  # a field goal no play explains yet
    seconds = list(range(0, 400, 10))
    rows = {0: _seen(0), 10: _seen(10, away_team=scored), at: _seen(at - 10 - behind)}  # one cached row from before it
    feed.scores = [_scores(rows.get(second, _seen(second, away_team=scored))) for second in seconds]
    feed.plays = [_page(_change("p1", 100, _RUN))]
    provider = _provider(feed)
    shown = {second: _headlines(provider.poll(GAME, _at(T0 + second * S))) for second in seconds}
    due = int((10 * S + SCORE_BACKSTOP).total_seconds())  # from when the newer row opened the gap
    assert {second: headlines for second, headlines in shown.items() if headlines} == {due: ["PIT +3"]}


# --- how current a card is, by the feed's own clock -------------------------------------------------------------------


class _Followed:
    """CAR's game read on its own every 10 s on the shared plan, each answer current for 20 s, and the shared pipeline
    over it with no delay."""

    def __init__(self) -> None:
        self.board = _board(_et(SUNDAY, 13))
        _sunday(self.board, CAR_ATL)
        _start(self.board, 101)
        self.queue = InterleavedCardQueue()
        self.pipeline = LiveFootballPipeline(
            feeds=self.board.planned,
            delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(0)),
            queue=self.queue,
            favorites=CAR,
            policy=NflCardPolicy(),
        )
        self.warnings: list[str] = []

    def run(self, until: float, *, observing: bool = True) -> None:
        """A pass every 5 s until ``until`` s past kickoff. While ``observing``, the feed observes the game as each pass
        begins; otherwise its row stands as last set."""
        while self.board.clock.now() < EARLY + until * S:
            if observing:
                self.board.nflmeta.set(101, observed_at=_iso(self.board.clock.now()))
            self.board.step()
            self.warnings += self.pipeline.refresh((self.game,), at=self.board.clock.read()).warnings
            self.board.clock.advance(5 * S)

    @property
    def game(self) -> Any:
        return _game(self.board, 101)

    def card(self) -> LiveFootballCardPayload:
        card = self.queue.card("nfl:nflmeta:101:live")
        assert card is not None and isinstance(card.payload, LiveFootballCardPayload)
        return card.payload

    def stale(self) -> bool:
        card = self.queue.card("nfl:nflmeta:101:live")
        assert card is not None
        return card.stale_since is not None


def test_held_rows_never_keep_a_card_current_longer_than_a_repeat_or_become_its_game_s_newest_answer() -> None:
    followed = _Followed()
    followed.board.nflmeta.set(101, away_team={"abbr": "CAR", "score": 7})
    followed.run(70)
    newest = followed.board.planned.latest(followed.game)
    assert newest is not None and not followed.stale() and followed.card().state.away_score == 7
    # From now on the feed hands back a copy from before the newest: each is held, the newest answer again, and counts
    # as a repeat of its time would. So one late copy dims nothing, and a feed stuck on them dims on a repeat's time.
    followed.board.nflmeta.set(101, observed_at=_iso(EARLY + 30 * S), away_team={"abbr": "CAR", "score": 0})
    followed.run(105, observing=False)
    assert not followed.stale()
    followed.run(110, observing=False)
    assert followed.stale() and followed.card().state.away_score == 7
    assert followed.board.planned.latest(followed.game) is newest
    assert sum("older answer" in warning for warning in followed.warnings) >= 3


def test_a_stale_card_never_brightens_on_a_held_row_and_does_on_the_feed_observing_again() -> None:
    followed = _Followed()
    followed.board.nflmeta.set(101, away_team={"abbr": "CAR", "score": 7})
    followed.run(70)
    followed.board.nflmeta.down = True
    followed.run(110, observing=False)
    assert followed.stale()
    followed.board.nflmeta.down = False
    followed.board.nflmeta.set(101, observed_at=_iso(EARLY + 30 * S), away_team={"abbr": "CAR", "score": 0})
    followed.run(130, observing=False)  # it answers again, with copies from before the outage
    assert followed.stale() and followed.card().state.away_score == 7
    followed.board.nflmeta.set(101, away_team={"abbr": "CAR", "score": 14})
    followed.run(150)
    assert not followed.stale() and followed.card().state.away_score == 14


def test_a_feed_stuck_on_one_time_goes_stale_on_schedule_however_often_it_answers() -> None:
    board = Board()
    for at in (0, 10, 20, 30):
        board.to(at)
        board.answer(GAME_401, drive(), observed=T, current_for=20 * S)  # the feed's row never moves on
        assert board.refresh(GAME_401).stale == ()
    # The answers at 10 and 20 repeat the time within an answer's span of its first arrival, and count from their own
    # arrival; the one at 30 doesn't.
    assert board.at(39.9, GAME_401).stale == ()
    stale = board.at(40, GAME_401)
    assert stale.stale == (GAME_401.id,)
    assert stale.warnings == (f"{GAME_401.id}: stale: its feed's newest answer is out of date",)


@pytest.mark.parametrize("observed", [None, T - 5 * S], ids=["no-time", "older"])
def test_an_answer_that_can_t_be_placed_after_the_newest_time_counts_for_nothing(observed: datetime | None) -> None:
    board = Board()
    board.answer(GAME_401, drive(), current_for=20 * S)  # observed at 0
    board.refresh(GAME_401)
    board.to(10)
    board.answer(GAME_401, drive(clock=590), current_for=60 * S)
    waiting = board.feeds.waiting[GAME_401.id]
    waiting[-1] = replace(waiting[-1], snapshot=replace(waiting[-1].snapshot, observed_at=observed))
    board.refresh(GAME_401)
    assert board.at(19.9, GAME_401).stale == () and board.at(20, GAME_401).stale == (GAME_401.id,)


def test_a_stale_card_comes_back_only_on_a_state_its_feed_observed_after_it_went_stale() -> None:
    board = Board()
    board.answer(GAME_401, drive(), current_for=20 * S)  # observed at 0
    board.at(45, GAME_401)
    assert board.at(50, GAME_401).stale == (GAME_401.id,)  # since 20
    board.to(60)
    board.answer(GAME_401, drive(), observed=T, current_for=20 * S)  # a repeat of what it had: it counts for nothing
    assert board.refresh(GAME_401).stale == (GAME_401.id,)
    board.to(70)
    board.answer(GAME_401, drive(clock=500), current_for=60 * S)  # observed at 70: the feed is current again
    board.refresh(GAME_401)
    assert board.at(105, GAME_401).stale == (GAME_401.id,)  # the repeat cleared the delay: nothing new
    card = board.card(GAME_401)
    assert card is not None and card.stale_since is not None and card.payload.state == drive()
    recovered = board.at(115, GAME_401)
    card = board.card(GAME_401)
    assert recovered.stale == () and card is not None and card.stale_since is None
    assert card.payload.state == drive(clock=500)


def test_a_halftime_hold_keeps_the_card_current_through_the_break_though_the_feed_s_clock_stands_still() -> None:
    board = Board(lag=0)
    halftime = drive(7, 3, period=2, interval=FootballInterval.HALFTIME)
    board.answer(GAME_401, halftime, current_for=20 * S)  # the half is over, observed at 0
    board.at(0, GAME_401)
    board.to(30)
    ends = T + timedelta(minutes=13)
    board.answer(GAME_401, halftime, observed=T, break_ends_at=ends, current_for=20 * S)  # the hold begins
    board.refresh(GAME_401)
    assert board.at(13 * 60 + 19.9, GAME_401).stale == ()
    assert board.at(13 * 60 + 20, GAME_401).stale == (GAME_401.id,)
