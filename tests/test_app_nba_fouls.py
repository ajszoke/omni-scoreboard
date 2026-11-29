"""Each team's fouls this period, counted from the deriver's personal fouls: seeded by a first-period baseline,
unknown for a later period the board began watching midway, net of calls taken back, and never below zero."""

from __future__ import annotations

from omni.app.nba_fouls import FoulTally, TeamFouls
from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway
from omni.domain.basketball import BasketballGameState, BasketballPhase, BasketballSide, BySide, GameClock
from omni.domain.basketball_reads import LinesRead, PlayerKey, RosterLine, SlateRead
from omni.events.basketball_feed import FeedUpdate, FoulCall
from tests.basketball_fixtures import player

A, H = HomeAway.AWAY, HomeAway.HOME
AT = MonotonicTime(100.0)
NONE = FeedUpdate(at=AT)


def _lines(period: int, clock: int | None = 3000, fouls: tuple[int, int] = (0, 0)) -> LinesRead:
    """A lines read: one player a side, with the given fouls for the game."""
    rows = tuple(
        RosterLine(key=PlayerKey(key), side=side, line=player(name, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, pf))
        for key, side, name, pf in ((1, A, "S.Sharpe", fouls[0]), (2, H, "A.Edwards", fouls[1]))
    )
    return LinesRead(at=AT, period=period, clock=GameClock(clock) if clock is not None else None, lines=rows)


def _calls(*calls: tuple[HomeAway, int, bool]) -> FeedUpdate:
    return FeedUpdate(
        at=AT, fouls=tuple(FoulCall(side=side, period=period, taken_back=back) for side, period, back in calls)
    )


def test_a_first_period_baseline_seeds_the_period_from_its_own_lines() -> None:
    tally = FoulTally()
    fouls = tally.read(_lines(1, fouls=(2, 3)), NONE)
    assert fouls is not None and fouls.in_period(1) == BySide(2, 3)
    fouls = tally.read(_lines(1), _calls((A, 1, False), (H, 1, True)))
    assert fouls is not None and fouls.in_period(1) == BySide(3, 2)
    assert fouls.in_period(2) == BySide(0, 0)  # a period yet to see a foul has none


def test_a_later_period_read_midway_is_unknown_and_the_next_is_counted_whole() -> None:
    tally = FoulTally()
    fouls = tally.read(_lines(3, fouls=(5, 6)), NONE)
    assert fouls is not None and fouls.in_period(3) == BySide(None, None)
    fouls = tally.read(_lines(3), _calls((A, 3, False)))
    assert fouls is not None and fouls.in_period(3) == BySide(None, None)
    fouls = tally.read(_lines(4, 7000), _calls((H, 4, False), (H, 4, False)))
    assert fouls is not None and fouls.in_period(4) == BySide(0, 2)


def test_a_baseline_at_a_periods_full_clock_counts_that_period_whole() -> None:
    for period, full in ((3, 7200), (5, 3000)):
        fouls = FoulTally().read(_lines(period, full, fouls=(5, 6)), _calls((A, period, False)))
        assert fouls is not None and fouls.in_period(period) == BySide(1, 0)
    at_break = FoulTally().read(_lines(2, None, fouls=(5, 6)), NONE)  # the half: the second period is over
    assert at_break is not None and at_break.in_period(2) == BySide(None, None)
    assert at_break.in_period(3) == BySide(0, 0)


def test_a_call_taken_back_never_takes_a_count_below_zero() -> None:
    tally = FoulTally()
    tally.read(_lines(1), NONE)
    fouls = tally.read(_lines(2, 7200), _calls((A, 2, True), (A, 2, False)))  # a first-period foul taken back late
    assert fouls is not None and fouls.in_period(2) == BySide(1, 0)


def test_a_slate_read_tells_no_fouls() -> None:
    state = BasketballGameState(
        phase=BasketballPhase.LIVE, period=1, away=BasketballSide(score=0), home=BasketballSide(score=0)
    )
    assert FoulTally().read(SlateRead(at=AT, state=state), NONE) is None


def test_a_count_holds_each_period_it_saw() -> None:
    fouls = TeamFouls(whole_from=2, counts=((2, BySide(4, 1)), (3, BySide(0, 2))))
    assert [fouls.in_period(period) for period in (1, 2, 3, 4)] == [
        BySide(None, None),
        BySide(4, 1),
        BySide(0, 2),
        BySide(0, 0),
    ]
