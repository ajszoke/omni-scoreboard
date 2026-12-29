"""A game's feed clock gives one verdict on each row (`ClockVerdict`), read alike by the provider, the plan and the
board's currency: where the row stands against the newest taken, and the epoch it's read in. A step back of the
clock, once a later row bears it out with the game as far on, starts a new epoch, and everything that counts by the
feed's times starts over from it: the board stays current and no play is lost. Old rows whose times run on can't roll
the game back, a row with no time renews nothing unless it moves the game on, and one late copy dims nothing.

The chain's runs go through the shared board's whole NFL chain (`tests.nfl_chain`) at a 45 s delay; the rest drive the
clock or the pipeline alone. Invented clubs, plays and times only."""

from __future__ import annotations

import copy
from collections.abc import Callable
from datetime import datetime, timedelta

import pytest

from omni.app.nfl_pipeline import NflCardPolicy
from omni.core.clock import MonotonicTime
from omni.providers.nflmeta import LATE_COPY_SPAN, ClockPlace, ClockVerdict, FeedClock, FeedNoteKind, GameMark
from tests.nfl_chain import GAME_ID, KICKOFF, S, Chain, Second, invented_clubs, line
from tests.test_app_nfl_pipeline import GAME, Board, T, drive, play

DELAY = 45


def _at(seconds: float) -> datetime:
    return KICKOFF + seconds * S


# --- the clock's verdict ---------------------------------------------------------------------------------------------


def test_the_clock_places_each_row_against_the_newest_taken_and_holds_those_it_can_t_take() -> None:
    clock = FeedClock()
    level, ahead = GameMark(1, 0, 0), GameMark(1, 7, 0)
    assert clock.place(None, level) == (ClockVerdict(ClockPlace.UNTIMED, 0), None)  # nothing to place it by yet
    first, _ = clock.place(_at(1000), level)
    assert first == ClockVerdict(ClockPlace.AHEAD, 0) and not first.held
    clock.take(first, _at(1000), ahead)
    assert clock.place(_at(1000), ahead)[0].place is ClockPlace.REPEAT
    assert clock.place(_at(1010), ahead)[0].place is ClockPlace.AHEAD
    untimed, note = clock.place(None, ahead)
    assert untimed == ClockVerdict(ClockPlace.NO_TIME, 0) and untimed.held
    assert note is not None and note.kind is FeedNoteKind.UNTIMED_ANSWER
    copied, note = clock.place(_at(1000) - LATE_COPY_SPAN, ahead)
    assert copied.place is ClockPlace.LATE_COPY and note is not None and note.kind is FeedNoteKind.OLDER_ANSWER


def test_a_step_back_is_taken_once_the_row_after_bears_it_out_with_its_game_as_far_on_and_starts_a_new_epoch() -> None:
    clock = FeedClock()
    newest = GameMark(2, 7, 3)
    clock.take(ClockVerdict(), _at(1000), newest)
    suspect, note = clock.place(_at(700), newest)
    assert suspect == ClockVerdict(ClockPlace.SUSPECT, 0) and suspect.held
    assert note is not None and note.told == (
        "suspect clock: observed 300 s before the newest taken: held until a later row bears it out"
    )
    behind, note = clock.place(_at(710), GameMark(2, 0, 3))  # its times run on, but its game is from before
    assert behind.place is ClockPlace.SUSPECT
    assert (
        note is not None
        and note.detail == "observed 290 s before the newest taken: its game is behind the newest's: held"
    )
    reset, note = clock.place(_at(720), GameMark(2, 7, 3))  # borne out, by the row after the last suspect
    assert reset == ClockVerdict(ClockPlace.RESET, 1) and note is None and not reset.held
    clock.take(reset, _at(720), newest)
    assert (clock.newest, clock.suspect, clock.epoch) == (_at(720), None, 1)
    assert clock.place(_at(730), newest)[0] == ClockVerdict(ClockPlace.AHEAD, 1)


@pytest.mark.parametrize(
    ("mark", "behind"),
    [
        (GameMark(1, 7, 3), True),  # an earlier period
        (GameMark(2, 6, 3), True),  # the away side's score lower
        (GameMark(2, 7, 2), True),  # the home side's
        (GameMark(2, 7, 3), False),
        (GameMark(3, 7, 3), False),
    ],
)
def test_a_game_mark_is_behind_another_by_its_period_or_either_score(mark: GameMark, behind: bool) -> None:
    assert mark.behind(GameMark(2, 7, 3)) is behind


def test_a_game_mark_before_kickoff_is_nowhere_yet() -> None:
    assert GameMark.of(None) == GameMark() and GameMark.of(drive(14, 10, period=4)) == GameMark(4, 14, 10)


# --- through the chain -----------------------------------------------------------------------------------------------


def _snaps(chain: Chain, at: int) -> None:
    """A new snap between each two reads, each 3 yards, and the game's clock running: invented."""
    feed = chain.feed
    if at == 0:
        feed.set(GAME_ID, phase="in", situation=line("AAA", 1, 10, "1st & 10", 75))
        feed.play(1, "Kickoff to the AAA end zone, touchback.", play_type="kickoff", offense="BBB")
    elif at % 10 == 5 and 0 < at < 150:
        n = at // 10 + 2
        feed.play(n, f"A.Aaa up the middle for 3 yards, run {n} (B.Bbb).", yards_gained=3)
        feed.set(GAME_ID, situation=line("AAA", 1 + n % 3, 10, "a down", 70), clock=f"{14 - at // 60:02d}:00")


def _shown(chain: Chain) -> list[Second]:
    """Each second from when the live card first went up."""
    up = chain.first(lambda second: second.card != "-")
    assert up is not None
    return [second for second in chain.seconds if second.at >= up]


def _never_dimmed(chain: Chain) -> bool:
    return all(second.card != "-" and second.stale == "None" for second in _shown(chain))


@pytest.mark.usefixtures(invented_clubs.__name__)
def test_a_feed_whose_clock_steps_back_stays_current_and_loses_no_play() -> None:
    def stamp(now: datetime) -> datetime:
        at = (now - KICKOFF) / S
        return _at(1000 - (50 - at)) if at < 60 else _at(700 + (at - 60))  # 1000 at s=50, then 700 at s=60, on

    chain = Chain(DELAY, stamp=stamp).run(200, _snaps)
    held = [second.at for second in chain.seconds if any("suspect clock" in each for each in second.warnings)]
    assert held == [61]  # the first row after the step was held, and the next bore it out
    assert _never_dimmed(chain)
    # Every play read reaches the board: each on the card, but for the one read with the row held at the step, which
    # the row bearing the step out brings with a newer one, so the newer one's line takes its place at once.
    for n in (*range(3, 7), *range(8, 16)):
        assert chain.first(lambda second: f"run {n} (" in second.card) is not None, n
    replaced = [each for second in chain.seconds for each in second.skipped if "#7" in each]
    assert replaced == [f"nfl:nflmeta:{GAME_ID}: routine play #7 unseen (a newer play took its place)"]
    assert not any("catch-up" in each for second in chain.seconds for each in second.skipped)


def _lagging(rows: int) -> Callable[[Chain, int], None]:
    """Rows from before the newest, ``rows`` reads of them, whose times run on from 300 s behind."""
    saved: dict[str, dict[str, object]] = {}

    def script(chain: Chain, at: int) -> None:
        feed = chain.feed
        if at == 0:
            feed.set(GAME_ID, phase="in")
            feed.play(1, "Kickoff to the AAA end zone, touchback.", play_type="kickoff", offense="BBB")
            saved["old"] = copy.deepcopy(feed.rows[GAME_ID])
        elif at == 30:
            feed.set(GAME_ID, away_team={"abbr": "AAA", "score": 7})
        elif at == 60:
            saved["current"], feed.rows[GAME_ID] = copy.deepcopy(feed.rows[GAME_ID]), copy.deepcopy(saved["old"])
        elif at == 60 + 10 * rows:
            feed.rows[GAME_ID] = saved["current"]

    return script


def _lagging_stamp(rows: int) -> Callable[[datetime], datetime]:
    def stamp(now: datetime) -> datetime:
        at = (now - KICKOFF) / S
        return _at(700 + (at - 60)) if 60 <= at < 60 + 10 * rows else _at(950 + at)

    return stamp


@pytest.mark.usefixtures(invented_clubs.__name__)
@pytest.mark.parametrize("rows", [1, 2, 4])
def test_old_rows_whose_times_run_on_never_roll_the_game_back(rows: int) -> None:
    chain = Chain(DELAY, stamp=_lagging_stamp(rows)).run(200, _lagging(rows))
    scored = chain.first(lambda second: "away_score=7" in second.card)
    assert scored is not None
    assert not any("away_score=0" in second.card for second in chain.seconds if second.at > scored)
    assert _never_dimmed(chain) is (rows <= 2)  # held rows are the newest again, a repeat's time at most


def _frozen(moving: bool) -> Callable[[Chain, int], None]:
    def script(chain: Chain, at: int) -> None:
        if at == 0:
            chain.feed.set(GAME_ID, phase="in")
            chain.feed.play(1, "Kickoff to the AAA end zone, touchback.", play_type="kickoff", offense="BBB")
        elif moving:
            _snaps(chain, at)

    return script


@pytest.mark.usefixtures(invented_clubs.__name__)
def test_a_feed_with_no_time_stays_current_only_while_it_moves_the_game_on() -> None:
    frozen = Chain(DELAY, stamp=lambda now: None).run(200, _frozen(False))
    shown = [second for second in frozen.seconds if second.card != "-"]
    assert shown and all(second.stale != "None" for second in shown)  # dimmed whenever it was up
    assert frozen.seconds[-1].card == "-"  # and down 2 minutes after it went stale
    moving = Chain(DELAY, stamp=lambda now: None).run(150, _frozen(True))
    assert _never_dimmed(moving)


@pytest.mark.usefixtures(invented_clubs.__name__)
@pytest.mark.parametrize("delay", [DELAY, 0])
def test_one_late_copy_dims_nothing(delay: int) -> None:
    def stamp(now: datetime) -> datetime:
        at = (now - KICKOFF) / S
        return now - 30 * S if at == 60 else now  # the read at s=60 is a copy from s=30

    chain = Chain(delay, stamp=stamp).run(160, _frozen(True))
    late = [each for second in chain.seconds for each in second.warnings if "older answer" in each]
    assert late == [f"nfl:nflmeta:{GAME_ID}: older answer: observed 20 s before the newest taken: that one stands"]
    assert _never_dimmed(chain)


# --- the board's currency --------------------------------------------------------------------------------------------

SPAN = timedelta(seconds=20)


def test_an_answer_with_no_time_renews_currency_only_when_it_moves_the_game_on() -> None:
    board = Board()
    answers = (
        (0, drive(clock=880), ()),
        (10, drive(clock=880), ()),  # the same again: nothing new
        (15, drive(clock=900), ()),  # more on the clock: a copy from before
        (18, drive(clock=880), (play("p1", T + 18 * S),)),  # a play: the game moved on
        (30, drive(clock=870), ()),  # the clock ran
        (40, drive(clock=870), ()),
    )
    for seconds, state, events in answers:
        board.to(seconds)
        board.answer(GAME, state, events=events, current_for=SPAN, untimed=True)
        assert board.refresh(GAME).stale == (), seconds
    assert board.at(49.9, GAME).stale == () and board.at(50, GAME).stale == (GAME.id,)  # a span after the last move


def test_an_answer_with_no_time_renews_currency_from_kickoff_and_not_from_the_pregame() -> None:
    board = Board()
    for seconds, state in ((0, None), (10, None), (15, drive())):
        board.to(seconds)
        board.answer(GAME, state, current_for=SPAN, untimed=True)
        board.refresh(GAME)
    assert board.at(34.9, GAME).stale == () and board.at(35, GAME).stale == (GAME.id,)


def test_a_new_epoch_starts_the_mark_over_and_a_stale_card_comes_back_by_arrival() -> None:
    board = Board(lag=0)
    board.answer(GAME, drive(), current_for=SPAN)
    board.refresh(GAME)
    assert board.at(25, GAME).stale == (GAME.id,)  # its feed went quiet
    behind = T + 25 * S - timedelta(minutes=5)  # back, with its clock gone back 5 minutes
    board.answer(GAME, drive(clock=590), observed=behind, current_for=SPAN, clock=ClockVerdict(ClockPlace.RESET, 1))
    assert board.at(26, GAME).stale == ()
    board.to(36)
    ahead = ClockVerdict(ClockPlace.AHEAD, 1)
    board.answer(GAME, drive(clock=580), observed=behind + 10 * S, current_for=SPAN, clock=ahead)
    assert board.at(36, GAME).stale == ()
    assert board.at(55.9, GAME).stale == () and board.at(56, GAME).stale == (GAME.id,)


def test_the_row_that_bears_out_a_step_back_holds_its_plays_the_full_delay() -> None:
    board = Board()
    board.answer(GAME, drive())
    board.at(1, GAME)
    board.to(10)
    written = board.now.utc - 8 * S  # credible by a clock that has just gone back, so not believed
    board.answer(GAME, drive(clock=870), events=(play("p1", written),), clock=ClockVerdict(ClockPlace.RESET, 1))
    board.at(10 + DELAY, GAME)
    staged = board.payload(GAME).caption
    assert board.caption(GAME) == "RUN +4" and staged is not None
    assert staged.latest_start == MonotonicTime(10 + DELAY) + NflCardPolicy().recent_line


def test_a_held_row_counts_as_the_newest_answer_again() -> None:
    board = Board()
    board.answer(GAME, drive(), current_for=SPAN)
    board.refresh(GAME)
    for seconds in (10, 20):
        board.to(seconds)
        board.answer(GAME, drive(), observed=T, current_for=SPAN, clock=ClockVerdict(ClockPlace.LATE_COPY))
        assert board.refresh(GAME).stale == ()
    assert board.at(39.9, GAME).stale == () and board.at(40, GAME).stale == (GAME.id,)  # as a repeat's would
