"""An NFLMeta scoreboard answer older than the newest one taken for its game never moves the field.

A cached copy can reach the board after a newer answer. The provider answers that row as if its poll hadn't happened:
with the last answer, no events, and a note (`FeedNoteKind.OLDER_ANSWER`). The row feeds none of the provider's own
reckoning: the down line the feed left behind, halftime's and the final's timing, the play feed and its place in it,
and the score backstop. A row as old as the newest is a repeat, and one with no time isn't checked. One further
behind than `LATE_COPY_SPAN` is the feed's clock gone back: it's taken, and is the newest from then on.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from omni.app.nfl_feeds import NflReading
from omni.app.pipeline import PipelineResult
from omni.domain.coverage import FieldCoverage
from omni.domain.football import FootballField, FootballGameState, SetPiece
from omni.providers.nflmeta import (
    FINAL_DRAIN,
    LATE_COPY_SPAN,
    SCORE_BACKSTOP,
    FeedNoteKind,
    NflLiveSnapshot,
    NflPhase,
    PlayFeedPace,
)
from tests.test_app_nfl_pipeline import LONG, Board, T
from tests.test_planned_nfl import CAR_ATL, EARLY, PIT_CIN, SUNDAY, _board, _et, _game, _start, _sunday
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
    held = shared.field(65)  # the older poll's answer has cleared the delay too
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
    assert board.planned.latest(pit) is older
    board.nflmeta.set(102, observed_at=_iso(EARLY + 170 * S), away_team={"abbr": "PIT", "score": 7}, clock="12:00")
    board.run(_et(SUNDAY, 13, 3, 10))  # at 185 s
    [fresh] = board.planned.take(pit)
    assert fresh.snapshot.notes == () and fresh.snapshot.state is not None
    assert (fresh.snapshot.state.away_score, fresh.snapshot.state.clock_seconds) == (7, 720)


# --- which rows are checked ------------------------------------------------------------------------------------------


def test_a_row_as_old_as_the_newest_is_a_repeat_read_as_usual() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_seen(10)), _scores(_seen(10, clock="12:40", status_detail="12:40 - 2nd"))]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    repeat = provider.poll(GAME, _at(T0 + 10 * S))
    assert repeat.notes == () and repeat.state is not None and repeat.state.clock_seconds == 760


def test_a_row_with_no_time_isn_t_checked_and_the_newest_time_taken_stands_past_it() -> None:
    feed = FakeFeed()
    feed.scores = [
        _scores(_seen(10)),
        _scores(_row(observed_at=None, clock="12:40", status_detail="12:40 - 2nd")),
        _scores(_seen(5, clock="13:00", status_detail="13:00 - 2nd")),
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    unchecked = provider.poll(GAME, _at(T0 + 10 * S))
    assert unchecked.notes == () and unchecked.observed_at is None
    assert unchecked.state is not None and unchecked.state.clock_seconds == 760
    older = provider.poll(GAME, _at(T0 + 20 * S))  # older than the row before the one with no time
    assert [note.kind for note in older.notes] == [FeedNoteKind.OLDER_ANSWER] and older.state == unchecked.state


def test_a_row_as_far_behind_as_a_late_copy_can_be_is_still_one() -> None:
    feed = FakeFeed()
    span = LATE_COPY_SPAN.total_seconds()
    feed.scores = [_scores(_seen(200)), _scores(_seen(200 - span, clock="12:40", status_detail="12:40 - 2nd"))]
    provider = _provider(feed)
    newest = provider.poll(GAME, _at(T0))
    copy = provider.poll(GAME, _at(T0 + 10 * S))
    assert _notes(copy) == [(FeedNoteKind.OLDER_ANSWER, "observed 120 s before the newest taken: that one stands")]
    assert copy.state == newest.state


def test_a_row_further_behind_is_the_feed_s_clock_gone_back_taken_and_the_newest_from_then_on() -> None:
    feed = FakeFeed()
    span = LATE_COPY_SPAN.total_seconds()
    feed.scores = [
        _scores(_seen(200)),
        _scores(_seen(199 - span, clock="12:40", status_detail="12:40 - 2nd")),  # the feed's clock went back
        _scores(_seen(209 - span, clock="12:30", status_detail="12:30 - 2nd")),  # and goes on from there
        _scores(_seen(204 - span, clock="13:00", status_detail="13:00 - 2nd")),  # a late copy, by the new clock
    ]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    stepped = provider.poll(GAME, _at(T0 + 10 * S))
    assert stepped.notes == () and stepped.observed_at == T0 + (199 - span) * S
    assert stepped.state is not None and stepped.state.clock_seconds == 760
    onward = provider.poll(GAME, _at(T0 + 20 * S))
    assert onward.notes == () and onward.state is not None and onward.state.clock_seconds == 750
    copy = provider.poll(GAME, _at(T0 + 30 * S))
    assert [note.kind for note in copy.notes] == [FeedNoteKind.OLDER_ANSWER] and copy.state == onward.state
