"""A host's gap (a stall or a suspend) while NFL finals are in the delay: what the pipeline held from before it is
history. A final not yet shown reveals only from an answer after the gap, its full delay later, and still airs in the
order its game ended; one already shown stands, and a correction, or a deciding play the drain brought, still in the
delay at the gap is dropped. The pipeline asks its feeds to read each such game again, and no final airs twice.

Every test drives `LiveFootballPipeline.refresh` over the fake `NflFeeds` (`tests.test_app_nfl_pipeline`) with its
45 s delay.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from omni.app.nfl_pipeline import LiveFootballPipeline
from omni.app.pipeline import PipelineResult
from omni.cards.base import CardId, EndBasis, GameEnd
from omni.core.time import DurationSeconds
from omni.domain.contest import TeamGame
from omni.domain.football import FootballInterval
from omni.providers.nflmeta import NflPhase
from omni.queue.delay_policy import DelayPolicy
from omni.queue.scheduler import InterleavedCardQueue
from omni.tower.interruption import Interruption, InterruptionReason
from tests.test_app_nfl_final_drain import _drained, _final_up, _kick
from tests.test_app_nfl_pipeline import FINAL_STATE, GAME, T, Board, _live_at_45, drive
from tests.test_planned_nfl import PIT_CIN, SUNDAY, _end, _et, _row
from tests.test_planned_nfl import _board as _plan

S = timedelta(seconds=1)
FINAL_ID = CardId(f"{GAME.id}:final")
STALL, SUSPEND = InterruptionReason.PROCESS_STALL, InterruptionReason.HOST_SUSPEND
GAPS = [(STALL, timedelta(minutes=1)), (SUSPEND, timedelta(minutes=10))]
CORRECTED = drive(17, 13, period=4, interval=FootballInterval.FINAL)


def _gap(board: Board, reason: InterruptionReason, lasting: timedelta) -> None:
    """The host stalls (its monotonic clock runs on) or sleeps (it stands still) for ``lasting``, and the pipeline is
    told, as the loop tells it, before the next pass."""
    before = board.now
    if reason is SUSPEND:
        board.clock.suspend(lasting)
    else:
        board.clock.advance(lasting)
    board.pipeline.interrupted(Interruption(serial=1, reason=reason, before=before, after=board.now))


def _run(board: Board, seconds: int) -> list[PipelineResult]:
    results = []
    for _ in range(seconds):
        board.clock.advance(S)
        results.append(board.refresh(GAME))
    return results


def _finals(results: list[PipelineResult]) -> list[CardId]:
    return [each for result in results for each in result.finals]


def _held(board: Board) -> None:
    """GAME's final answered at 60 s, held to 105 s; at 61 s, the gap."""
    _live_at_45(board)
    board.to(60)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    assert board.at(61, GAME).held == (GAME.id,)


@pytest.mark.parametrize(("reason", "lasting"), GAPS)
def test_a_final_held_at_the_gap_never_reveals_without_an_answer_after_it(
    reason: InterruptionReason, lasting: timedelta
) -> None:
    board = Board()
    _held(board)
    _gap(board, reason, lasting)
    assert board.feeds.again == [GAME.id]  # asked to be read again
    results = _run(board, 5 * 60)
    assert _finals(results) == [] and board.card(GAME, "final") is None
    assert results[0].stale == (GAME.id,) and board.card(GAME) is None  # its live card, from before the gap, came down
    assert all(result.corrections == () and result.ends == () for result in results)


@pytest.mark.parametrize(("reason", "lasting"), GAPS)
def test_a_final_held_at_the_gap_reveals_its_full_delay_after_an_answer_after_it_and_airs_once(
    reason: InterruptionReason, lasting: timedelta
) -> None:
    board = Board()
    _held(board)
    _gap(board, reason, lasting)
    results = _run(board, 5)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)  # answered 5 s after the gap
    results += _run(board, 44)
    assert _finals(results) == [] and board.card(GAME, "final") is None  # 44 s on: still in the delay
    results += _run(board, 1)
    assert _finals(results) == [FINAL_ID] and board.payload(GAME, "final").state == FINAL_STATE
    assert results[-1].ends == ((FINAL_ID, GameEnd(T + 60 * S, EndBasis.FIRST_SEEN)),)  # ended when first answered
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)  # the same final, answered again
    results += _run(board, 60)
    assert _finals(results) == [FINAL_ID]  # once


@pytest.mark.parametrize(("reason", "lasting"), GAPS)
def test_a_shown_final_stands_and_a_correction_pending_at_the_gap_is_dropped(
    reason: InterruptionReason, lasting: timedelta
) -> None:
    board = Board()
    _live_at_45(board)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)  # at 45 s, shown at 90 s
    assert board.at(90, GAME).finals == (FINAL_ID,)
    board.to(91)
    board.answer(GAME, CORRECTED, phase=NflPhase.POST)  # a different result, held to 136 s
    board.at(92, GAME)
    _gap(board, reason, lasting)
    assert board.feeds.again == [GAME.id]  # its correction is dropped: read it again
    results = _run(board, 2 * 60)
    assert board.payload(GAME, "final").state == FINAL_STATE  # as shown before the gap
    assert all(result.corrections == () and result.finals == () and result.ends == () for result in results)
    board.answer(GAME, CORRECTED, phase=NflPhase.POST)  # answered again after the gap
    results = _run(board, 45)
    assert [each for result in results for each in result.corrections] == [FINAL_ID]  # its full delay later
    assert board.payload(GAME, "final").state == CORRECTED and _finals(results) == []


@pytest.mark.parametrize(("reason", "lasting"), GAPS)
def test_a_deciding_play_the_drain_brought_before_the_gap_never_updates_the_shown_final(
    reason: InterruptionReason, lasting: timedelta
) -> None:
    board = Board()
    _final_up(board)  # shown at 105 s
    board.to(110)
    _drained(board, _kick(board))  # its deciding kick, out at 153 s, the answer after it at 155 s
    board.at(120, GAME)
    _gap(board, reason, lasting)
    results = _run(board, 2 * 60)
    payload = board.payload(GAME, "final")
    assert payload.decided_by is None and payload.last_play is None and payload.caption is None
    assert all(result.ingested == () and result.finals == () for result in results)


@pytest.mark.parametrize(("reason", "lasting"), GAPS)
def test_a_shown_final_with_nothing_pending_stands_through_the_gap_and_isn_t_read_again(
    reason: InterruptionReason, lasting: timedelta
) -> None:
    board = Board()
    _live_at_45(board)
    board.answer(GAME, FINAL_STATE, phase=NflPhase.POST)
    board.at(90, GAME)
    shown = board.card(GAME, "final")
    _gap(board, reason, lasting)
    assert board.feeds.again == []
    results = _run(board, 60)
    assert board.card(GAME, "final") == shown
    assert all(result.finals == () and result.ends == () and result.corrections == () for result in results)


def test_on_the_board_s_plan_another_game_s_final_held_at_a_gap_is_read_again_and_reveals_after_it() -> None:
    plan = _plan(_et(SUNDAY, 13, 59, 55))  # Free, with CAR the favorite: PIT@CIN is read with the others
    plan.nflmeta.rows[102] = _row(*PIT_CIN, phase="in", period=4)
    queue = InterleavedCardQueue()
    pipeline = LiveFootballPipeline(
        feeds=plan.planned, delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(45)), queue=queue
    )

    def refresh(by: timedelta) -> PipelineResult:
        plan.clock.advance(by)
        plan.step()
        games = [contest for contest in plan.store.contests if isinstance(contest, TeamGame)]
        return pipeline.refresh(games, at=plan.clock.read())

    results = [refresh(timedelta(0))] + [refresh(5 * S) for _ in range(13)]  # its live card up
    assert queue.card("nfl:nflmeta:102:live") is not None
    _end(plan, 102)
    while not plan.nflmeta.asked(game_id=102):  # the others' read leaves it out: its final is read, once
        results.append(refresh(S))
    results += [refresh(S) for _ in range(10)]
    assert len(plan.nflmeta.asked(game_id=102)) == 1 and _finals(results) == []  # held
    before = plan.clock.read()
    plan.clock.advance(timedelta(minutes=1))  # a stall past the end of its hold
    gap = Interruption(serial=1, reason=STALL, before=before, after=plan.clock.read())
    contests = [contest.id for contest in plan.store.contests]
    plan.planned.interrupted(gap, held=plan.store.scopes, contests=contests)  # the sources, then the pipelines
    pipeline.interrupted(gap)
    results += [refresh(timedelta(0))]
    assert plan.nflmeta.asked(game_id=102)[1:] == [gap.after.utc]  # read again at once, though it had settled
    results += [refresh(S) for _ in range(44)]
    assert _finals(results) == []  # nothing from before the gap shows
    results += [refresh(S)]
    assert _finals(results) == [CardId("nfl:nflmeta:102:final")]
    results += [refresh(S) for _ in range(120)]
    assert _finals(results) == [CardId("nfl:nflmeta:102:final")] and len(plan.nflmeta.asked(game_id=102)) == 2
