"""A host's gap (a stall or a suspend) while NBA finals are in the delay: what the pipeline held from before it is
history. A final not yet shown reveals only from a read after the gap, its full delay later, and still airs in the
order its game ended; one already shown stands, with its credit in the records, and a correction (or newer lines)
still in the delay at the gap is dropped. The pipeline asks its feeds to read each such game again, and no final airs
twice."""

from __future__ import annotations

from datetime import timedelta

import pytest

from omni.app.nba_pipeline import LiveBasketballPipeline
from omni.app.pipeline import PipelineResult
from omni.cards.base import CardId, EndBasis, GameEnd
from omni.core.enum import HomeAway
from omni.core.time import DurationSeconds
from omni.domain.baseball import WinLossRecord
from omni.domain.contest import TeamGame
from omni.queue.delay_policy import DelayPolicy
from omni.queue.scheduler import InterleavedCardQueue
from omni.tower.interruption import Interruption, InterruptionReason
from tests.test_app_nba_pipeline import FINAL, S, T0, _Board, _game, _line, _season, _state, _under_way
from tests.test_planned_nba import TUESDAY, WEDNESDAY, _et, _scheduled, _tip
from tests.test_planned_nba import _board as _plan
from tests.test_planned_nba import _final as _final_row

A, H = HomeAway.AWAY, HomeAway.HOME
GAME = _game()  # UTA at LAL
FINAL_ID = CardId("nba:balldontlie:1:final")
STALL, SUSPEND = InterruptionReason.PROCESS_STALL, InterruptionReason.HOST_SUSPEND
GAPS = [(STALL, timedelta(minutes=1)), (SUSPEND, timedelta(minutes=10))]


def _gap(board: _Board, reason: InterruptionReason, lasting: timedelta) -> None:
    """The host stalls (its monotonic clock runs on) or sleeps (it stands still) for ``lasting``, and the pipeline is
    told, as the loop tells it, before the next pass."""
    before = board.clock.read()
    if reason is SUSPEND:
        board.clock.suspend(lasting)
    else:
        board.clock.advance(lasting)
    board.pipeline.interrupted(Interruption(serial=1, reason=reason, before=before, after=board.clock.read()))


def _held(board: _Board) -> None:
    """GAME's final read at 31 s, held to 61 s; at 51 s, 10 s of its hold left."""
    board.feeds.results = _season(at=board.clock.read())
    _under_way(board)  # its live card up at 31 s
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 100)))
    assert board.refresh(20 * S).held == (GAME.id,)


def _run(board: _Board, seconds: int) -> list[PipelineResult]:
    return [board.refresh(S) for _ in range(seconds)]


def _finals(results: list[PipelineResult]) -> list[CardId]:
    return [each for result in results for each in result.finals]


@pytest.mark.parametrize(("reason", "lasting"), GAPS)
def test_a_final_held_at_the_gap_never_reveals_without_a_read_after_it(
    reason: InterruptionReason, lasting: timedelta
) -> None:
    board = _Board()
    _held(board)
    _gap(board, reason, lasting)
    assert board.feeds.again == [GAME.id]  # asked to be read again
    results = _run(board, 5 * 60)
    assert _finals(results) == [] and board.card("final") is None
    assert results[0].stale == (GAME.id,) and board.card() is None  # its live card, from before the gap, came down
    assert all(result.corrections == () and result.ends == () for result in results)


@pytest.mark.parametrize(("reason", "lasting"), GAPS)
def test_a_final_held_at_the_gap_reveals_its_full_delay_after_a_read_after_it_and_airs_once(
    reason: InterruptionReason, lasting: timedelta
) -> None:
    board = _Board()
    _held(board)
    _gap(board, reason, lasting)
    results = _run(board, 5)
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 100)))  # read 5 s after the gap
    results += _run(board, 29)
    assert _finals(results) == [] and board.card("final") is None  # 29 s on: still in the delay
    results += _run(board, 1)
    card = board.card("final")
    assert _finals(results) == [FINAL_ID] and card is not None
    assert results[-1].ends == ((FINAL_ID, GameEnd(T0 + 31 * S, EndBasis.FIRST_SEEN)),)  # ended when first read
    assert card.payload.records.away == WinLossRecord(wins=1, losses=0)
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 100)))  # the same final, read again
    results += _run(board, 60)
    assert _finals(results) == [FINAL_ID]  # once
    assert board.card("final").payload.records.away == WinLossRecord(wins=1, losses=0)  # type: ignore[union-attr]


@pytest.mark.parametrize(("reason", "lasting"), GAPS)
def test_a_shown_final_stands_and_a_correction_pending_at_the_gap_is_dropped(
    reason: InterruptionReason, lasting: timedelta
) -> None:
    board = _Board()
    board.feeds.results = _season(at=board.clock.read())
    _under_way(board)
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 100)))  # UTA wins, read at 31 s
    assert board.refresh(30 * S).finals == (FINAL_ID,)  # shown at 61 s
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 102)))  # read at 61 s: LAL won after all
    board.players((4, H, _line("H.Star", 9, plus_minus=12)))  # and lines naming LAL's best player
    board.refresh(S)
    _gap(board, reason, lasting)
    assert board.feeds.again == [GAME.id]  # its correction is dropped: read it again
    results = _run(board, 2 * 60)
    card = board.card("final")
    assert card is not None and card.payload.state.home.score == 100  # as shown before the gap
    assert card.payload.records.away == WinLossRecord(wins=1, losses=0)  # its credit stands
    best = card.payload.best.players.home if card.payload.best is not None else None
    assert best is not None and best.name == "H.Home"  # the lines read before the gap never reach it
    assert all(result.corrections == () and result.finals == () and result.ends == () for result in results)
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 102)))  # read again after the gap
    results = _run(board, 30)
    assert [each for result in results for each in result.corrections] == [FINAL_ID]  # its full delay later
    card = board.card("final")
    assert card is not None and card.payload.state.home.score == 102
    assert card.payload.records.away == WinLossRecord(wins=0, losses=1)  # the corrected winner, once
    assert _finals(results) == []


@pytest.mark.parametrize(("reason", "lasting"), GAPS)
def test_a_shown_final_with_nothing_pending_stands_through_the_gap_and_isn_t_read_again(
    reason: InterruptionReason, lasting: timedelta
) -> None:
    board = _Board()
    board.feeds.results = _season(at=board.clock.read())
    _under_way(board)
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 100)))
    board.refresh(30 * S)
    shown = board.card("final")
    _gap(board, reason, lasting)
    assert board.feeds.again == []
    results = _run(board, 60)
    assert board.card("final") == shown
    assert all(result.finals == () and result.ends == () and result.corrections == () for result in results)


def test_on_the_board_s_plan_a_final_held_at_a_gap_reveals_its_full_delay_after_its_date_is_read_again() -> None:
    late = _final_row(5, "POR", "SAC", _tip(TUESDAY, 22, 30), day=TUESDAY)  # Tuesday's late game, final
    tonight = _scheduled(6, "SAC", "LAL", _tip(WEDNESDAY, 22))  # SAC's next game
    plan = _plan(_et(WEDNESDAY, 0, 30), days={TUESDAY: [late], WEDNESDAY: [tonight]}, season=[late])
    queue = InterleavedCardQueue()
    pipeline = LiveBasketballPipeline(
        feeds=plan.nba, delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(45)), queue=queue
    )

    def tuesday() -> int:
        return len([each for each in plan.bdl.reads("slate") if each["dates[]"] == [TUESDAY.isoformat()]])

    def refresh(by: timedelta) -> PipelineResult:
        report = plan.step(by)
        games = [contest for each in report.observations for contest in each.contests if isinstance(contest, TeamGame)]
        return pipeline.refresh(games, at=plan.clock.read())

    def sac() -> WinLossRecord | None:
        pregame = queue.card("nba:balldontlie:6:pregame")
        assert pregame is not None
        record: WinLossRecord | None = pregame.payload.records.away
        return record

    results = [refresh(timedelta(0))]  # Tuesday's final read at 00:30:00, held to 00:30:45
    results += [refresh(S) for _ in range(10)]
    before = plan.clock.read()
    plan.clock.advance(timedelta(minutes=1))  # a stall past the end of its hold
    gap = Interruption(serial=1, reason=STALL, before=before, after=plan.clock.read())
    plan.nba.interrupted(gap, held=(), contests=())  # as the loop tells them: the sources, then the pipelines
    pipeline.interrupted(gap)
    read = tuesday()
    results += [refresh(timedelta(0))]
    assert tuesday() == read + 1  # read again at once, though its only game is over
    results += [refresh(S) for _ in range(44)]
    assert _finals(results) == [] and sac() == WinLossRecord(wins=0, losses=0)  # nothing from before the gap shows
    results += [refresh(S)]
    assert _finals(results) == [CardId("nba:balldontlie:5:final")] and sac() == WinLossRecord(wins=0, losses=1)
    results += [refresh(S) for _ in range(120)]
    assert _finals(results) == [CardId("nba:balldontlie:5:final")] and tuesday() == read + 1
