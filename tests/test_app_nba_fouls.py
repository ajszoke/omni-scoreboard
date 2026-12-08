"""Each team's fouls this period, counted from the deriver's personal fouls: seeded by a first-period baseline,
unknown for a later period the board began watching midway, net of calls taken back, and never below zero. After a
gap, a kept count is taken up from the first lines read when that read agrees with it, the gap's fouls counted in the
read's period; when it doesn't, the read is a fresh baseline."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from omni.app.nba_fouls import RESUME_WITHIN, FoulTally, TallyState, TeamFouls
from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway
from omni.domain.basketball import BasketballGameState, BasketballPhase, BasketballSide, BySide, GameClock
from omni.domain.basketball_reads import LinesRead, PlayerKey, RosterLine, SlateRead
from omni.events.basketball_feed import FeedUpdate, FoulCall
from tests.basketball_fixtures import player

A, H = HomeAway.AWAY, HomeAway.HOME
AT = MonotonicTime(100.0)
NONE = FeedUpdate(at=AT)
T0 = datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)
S = timedelta(seconds=1)


def _lines(
    period: int, clock: int | None = 3000, fouls: tuple[int, int] = (0, 0), *more: tuple[int, HomeAway, int]
) -> LinesRead:
    """A lines read: one player a side (keys 1 and 2), with the given fouls for the game, then any ``more`` (key,
    side, fouls)."""
    players = ((1, A, fouls[0]), (2, H, fouls[1]), *more)
    rows = tuple(
        RosterLine(key=PlayerKey(key), side=side, line=player(f"P.{key}", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, pf))
        for key, side, pf in players
    )
    return LinesRead(at=AT, period=period, clock=GameClock(clock) if clock is not None else None, lines=rows)


def _calls(*calls: tuple[HomeAway, int, bool]) -> FeedUpdate:
    return FeedUpdate(
        at=AT, fouls=tuple(FoulCall(side=side, period=period, taken_back=back) for side, period, back in calls)
    )


def _read(tally: FoulTally, read: LinesRead, update: FeedUpdate = NONE, at: datetime = T0) -> TeamFouls:
    fouls = tally.read(read, update, arrived=at)
    assert fouls is not None
    return fouls


def test_a_first_period_baseline_seeds_the_period_from_its_own_lines() -> None:
    tally = FoulTally()
    assert _read(tally, _lines(1, fouls=(2, 3))).in_period(1) == BySide(2, 3)
    fouls = _read(tally, _lines(1), _calls((A, 1, False), (H, 1, True)))
    assert fouls.in_period(1) == BySide(3, 2)
    assert fouls.in_period(2) == BySide(0, 0)  # a period yet to see a foul has none


def test_a_later_period_read_midway_is_unknown_and_the_next_is_counted_whole() -> None:
    tally = FoulTally()
    assert _read(tally, _lines(3, fouls=(5, 6))).in_period(3) == BySide(None, None)
    assert _read(tally, _lines(3), _calls((A, 3, False))).in_period(3) == BySide(None, None)
    fouls = _read(tally, _lines(4, 7000), _calls((H, 4, False), (H, 4, False)))
    assert fouls.in_period(4) == BySide(0, 2)


def test_a_baseline_at_a_periods_full_clock_counts_that_period_whole() -> None:
    for period, full in ((3, 7200), (5, 3000)):
        fouls = _read(FoulTally(), _lines(period, full, fouls=(5, 6)), _calls((A, period, False)))
        assert fouls.in_period(period) == BySide(1, 0)
    at_break = _read(FoulTally(), _lines(2, None, fouls=(5, 6)))  # the half: the second period is over
    assert at_break.in_period(2) == BySide(None, None)
    assert at_break.in_period(3) == BySide(0, 0)


def test_a_call_taken_back_never_takes_a_count_below_zero() -> None:
    tally = FoulTally()
    _read(tally, _lines(1))
    fouls = _read(tally, _lines(2, 7200), _calls((A, 2, True), (A, 2, False)))  # a first-period foul taken back late
    assert fouls.in_period(2) == BySide(1, 0)


def test_a_slate_read_tells_no_fouls() -> None:
    state = BasketballGameState(
        phase=BasketballPhase.LIVE, period=1, away=BasketballSide(score=0), home=BasketballSide(score=0)
    )
    assert FoulTally().read(SlateRead(at=AT, state=state), NONE, arrived=T0) is None


def test_a_count_holds_each_period_it_saw() -> None:
    fouls = TeamFouls(whole_from=2, counts=((2, BySide(4, 1)), (3, BySide(0, 2))))
    assert [fouls.in_period(period) for period in (1, 2, 3, 4)] == [
        BySide(None, None),
        BySide(4, 1),
        BySide(0, 2),
        BySide(0, 0),
    ]


# --- what's kept for a gap ----------------------------------------------------------------------------------------


def _counting(period: int = 2, clock: int = 5000) -> FoulTally:
    """A count from the first period: 2 and 3 there, then 1 and 0 in ``period`` (a lines read at ``clock``)."""
    tally = FoulTally()
    _read(tally, _lines(1, 7000, (2, 3)))
    _read(tally, _lines(period, clock, (3, 3)), _calls((A, period, False)), at=T0 + 60 * S)
    return tally


def test_a_count_keeps_what_it_needs_to_be_taken_up_and_nothing_else() -> None:
    assert FoulTally().state() is None  # nothing read yet
    tally = FoulTally()
    _read(tally, _lines(1, 7000, (0, 2), (7, A, 1), (9, H, 0)))
    assert tally.state() == TallyState(
        whole_from=1,
        counts=((1, BySide(1, 2)),),
        fouls=((PlayerKey(2), 2), (PlayerKey(7), 1)),  # only the players with a foul
        period=1,
        clock=GameClock(7000),
        read_at=T0,
    )
    state = _counting().state()
    assert state is not None and (state.counts, state.period, state.read_at) == (
        ((1, BySide(2, 3)), (2, BySide(1, 0))),
        2,
        T0 + 60 * S,
    )


def test_a_restart_mid_period_takes_the_count_up_from_the_first_read_after_it() -> None:
    kept = _counting().state()
    tally = FoulTally(kept)
    assert tally.state() == kept  # handed on as it was until a lines read takes it up
    fouls = _read(tally, _lines(2, 4800, (3, 3)), at=T0 + 90 * S)
    assert fouls.in_period(2) == BySide(1, 0)
    assert fouls.in_period(1) == BySide(2, 3)
    fouls = _read(tally, _lines(2, 4700, (3, 4)), _calls((H, 2, False)), at=T0 + 95 * S)
    assert fouls.in_period(2) == BySide(1, 1)  # counting on from there


def test_fouls_during_the_gap_count_in_the_period_when_it_didn_t_change() -> None:
    tally = FoulTally(_counting().state())
    fouls = _read(tally, _lines(2, 4000, (5, 3), (5, H, 1)), at=T0 + 5 * 60 * S)  # two for one, a substitute's one
    assert fouls.in_period(2) == BySide(3, 1)
    at_the_half = FoulTally(_counting().state())  # the period ended in the gap: its read at the break is still it
    assert _read(at_the_half, _lines(2, None, (4, 3)), at=T0 + 3 * 60 * S).in_period(2) == BySide(2, 0)


def test_a_call_taken_back_in_the_gap_comes_off_after_the_gap_s_fouls() -> None:
    tally = FoulTally(_counting().state())
    fouls = _read(tally, _lines(2, 4000, (2, 3), (5, A, 1)), at=T0 + 2 * 60 * S)  # one called, one taken back
    assert fouls.in_period(2) == BySide(1, 0)
    kept = TallyState(whole_from=2, counts=(), fouls=((PlayerKey(1), 1),), period=2, clock=GameClock(5000), read_at=T0)
    fouls = _read(FoulTally(kept), _lines(2, 4000, (0, 0)), at=T0 + S)
    assert fouls.in_period(2) == BySide(0, 0)  # never below zero
    fouls = _read(FoulTally(kept), _lines(2, 4000, (0, 0), (5, A, 1)), at=T0 + S)
    assert fouls.in_period(2) == BySide(0, 0)  # the foul counted first, as the deriver tells them, then the call


def test_a_period_changed_in_the_gap_leaves_the_new_one_unknown() -> None:
    tally = FoulTally(_counting().state())
    fouls = _read(tally, _lines(3, 6000, (4, 4)), at=T0 + 4 * 60 * S)
    assert [fouls.in_period(period) for period in (2, 3, 4)] == [BySide(None, None), BySide(None, None), BySide(0, 0)]
    tally = FoulTally(_counting().state())
    fouls = _read(tally, _lines(3, 7200, (4, 4)), at=T0 + 4 * 60 * S)  # read at the new period's full clock
    assert (fouls.in_period(2), fouls.in_period(3)) == (BySide(None, None), BySide(0, 0))


def test_a_stale_kept_count_is_never_taken_up() -> None:
    for at in (T0 + 60 * S + RESUME_WITHIN + S, T0):  # too long after it, or before it (a clock set back)
        fouls = _read(FoulTally(_counting().state()), _lines(2, 4000, (4, 3)), at=at)
        assert fouls.in_period(2) == BySide(None, None)  # a fresh baseline midway through the period
    fouls = _read(FoulTally(_counting().state()), _lines(2, 4000, (4, 3)), at=T0 + 60 * S + RESUME_WITHIN)
    assert fouls.in_period(2) == BySide(2, 0)  # the window's last moment still takes it up


def test_a_read_that_disagrees_with_the_kept_count_is_a_fresh_baseline() -> None:
    later = T0 + 2 * 60 * S
    disagreeing = (
        _lines(2, 5100, (3, 3)),  # further back in the period: a stale answer
        _lines(2, 4000, (1, 3)),  # a player two fouls down
        LinesRead(at=AT, period=2, clock=GameClock(4000), lines=_lines(2, 4000, (3, 3)).lines[:1]),  # a player gone
    )
    for read in disagreeing:
        assert _read(FoulTally(_counting().state()), read, at=later).in_period(2) == BySide(None, None)
    first = FoulTally(_counting(period=1, clock=6000).state())
    assert _read(first, _lines(1, 6000, (1, 3)), at=later).in_period(1) == BySide(1, 3)  # seeded afresh, as at a start
    back = FoulTally(_counting(period=3).state())  # an earlier period than the one kept
    assert _read(back, _lines(2, 1000, (3, 3)), at=later).in_period(2) == BySide(None, None)


def test_a_slate_read_leaves_the_kept_count_waiting_for_a_lines_read() -> None:
    kept = _counting().state()
    tally = FoulTally(kept)
    state = BasketballGameState(
        phase=BasketballPhase.LIVE, period=2, away=BasketballSide(score=0), home=BasketballSide(score=0)
    )
    assert tally.read(SlateRead(at=AT, state=state), NONE, arrived=T0 + 70 * S) is None
    assert tally.state() == kept
    assert _read(tally, _lines(2, 4900, (3, 3)), at=T0 + 75 * S).in_period(2) == BySide(1, 0)


def test_a_kept_count_must_hold_together() -> None:
    def kept(**changes: object) -> TallyState:
        fields: dict[str, object] = {
            "whole_from": 1,
            "counts": ((1, BySide(1, 0)),),
            "fouls": ((PlayerKey(1), 1),),
            "period": 1,
            "clock": None,
            "read_at": T0,
        }
        fields.update(changes)
        return TallyState(**fields)  # type: ignore[arg-type]

    assert kept().recent(T0 + RESUME_WITHIN) and not kept().recent(T0 - S)
    broken = (
        {"whole_from": 0},
        {"period": 0},
        {"counts": ((2, BySide(0, 0)), (1, BySide(1, 0)))},
        {"counts": ((1, BySide(0, 0)), (1, BySide(1, 0)))},
        {"counts": ((0, BySide(0, 0)),)},
        {"counts": ((1, BySide(-1, 0)),)},
        {"counts": ((1, BySide(0, -1)),)},
        {"fouls": ((PlayerKey(2), 1), (PlayerKey(1), 1))},
        {"fouls": ((PlayerKey(1), 0),)},
        {"read_at": datetime(2026, 12, 7, 3, 0)},
    )
    for changes in broken:
        with pytest.raises(ValueError):
            kept(**changes)
