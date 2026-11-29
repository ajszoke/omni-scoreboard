"""NBA's records follow what the board has shown: a final counts toward the records by its own answer once that clears
the delay, a winner that answer corrects later moves each record once (after the final's window too), and a game the
board still holds counts in no record, however a season read has it. Every card that shows a record agrees, and so
does what the board's policy reads."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from omni.app.nba_pipeline import LiveBasketballPipeline
from omni.core.enum import GameStatus, HomeAway
from omni.core.time import DurationSeconds
from omni.domain.baseball import WinLossRecord
from omni.domain.basketball import BasketballPhase, BySide
from omni.domain.contest import TeamGame
from omni.providers.balldontlie import FeedStatus, Pregame, SlateGame
from omni.providers.base import ScopeReport
from omni.queue.delay_policy import DelayPolicy
from omni.queue.scheduler import InterleavedCardQueue
from tests.test_app_nba_pipeline import FINAL, S, T0, _Board, _game, _result, _season, _state, _under_way
from tests.test_planned_nba import TUESDAY, WEDNESDAY, _board, _et, _final, _scheduled, _tip

A, H = HomeAway.AWAY, HomeAway.HOME
GAME = _game()  # UTA at LAL
NEXT = _game(2, "UTA", "DEN", status=GameStatus.SCHEDULED)  # UTA's next game, upcoming
OTHER = _game(3, "BOS", "LAL")  # LAL's other game, under way


def _record(wins: int, losses: int) -> WinLossRecord:
    return WinLossRecord(wins=wins, losses=losses)


def _board_with_the_others() -> _Board:
    """A board whose season is read (no finals yet), with GAME under way and its card up, NEXT upcoming, and OTHER
    under way."""
    board = _Board()
    board.feeds.results = _season(at=board.clock.read())
    board.feeds.rows[NEXT.id] = SlateGame(
        game=NEXT,
        status=FeedStatus.SCHEDULED,
        phase=BasketballPhase.SCHEDULED,
        pregame=Pregame(phase=BasketballPhase.SCHEDULED, tip=T0 + timedelta(days=1)),
    )
    board.slate(_state(scores=(40, 40)), game=OTHER)
    _under_way(board)  # GAME's card up at 31 s
    return board


def _refresh(board: _Board, by: timedelta) -> Any:
    """A pass with NEXT and OTHER ahead of GAME, so their cards are surfaced before GAME's final is."""
    return board.refresh(by, NEXT, OTHER, GAME)


def _shown(board: _Board) -> dict[str, tuple[WinLossRecord | None, WinLossRecord | None]]:
    """UTA's and LAL's records, as each card and the policy show them."""
    shown: dict[str, tuple[WinLossRecord | None, WinLossRecord | None]] = {}
    pregame, other, final = board.card("pregame", NEXT), board.card("live", OTHER), board.card("final", GAME)
    assert pregame is not None and other is not None
    shown["pregame"] = (pregame.payload.records.away, None)  # UTA's
    shown["live"] = (None, other.payload.records.home)  # LAL's
    if final is not None:
        shown["final"] = (final.payload.records.away, final.payload.records.home)
    return shown


def _everywhere(board: _Board, result: Any, uta: WinLossRecord, lal: WinLossRecord) -> None:
    """Every card that shows UTA's or LAL's record, and the policy's matchup, agree on them."""
    shown = _shown(board)
    assert shown["pregame"] == (uta, None) and shown["live"] == (None, lal)
    if "final" in shown:
        assert shown["final"] == (uta, lal)
    facts = result.policy.facts(OTHER.id)
    assert facts is not None and facts.records is not None
    assert (facts.records.home.wins, facts.records.home.losses) == (lal.wins, lal.losses)


def test_a_winner_a_later_final_read_flips_inside_the_delay_counts_only_once_it_clears() -> None:
    board = _board_with_the_others()
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 100)))  # UTA wins, read at 31 s
    _refresh(board, timedelta(0))
    _refresh(board, 10 * S)
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 102)))  # read at 41 s: LAL won after all
    held = _refresh(board, timedelta(0))
    _everywhere(board, held, _record(0, 0), _record(0, 0))  # the board has shown neither yet
    revealed = _refresh(board, 20 * S)  # 61 s: the first final clears; the second is still in the delay
    assert board.card("final", GAME) is not None and [each.raw for each in revealed.finals] == [
        "nba:balldontlie:1:final"
    ]
    assert board.card("final", GAME).payload.state.home.score == 100  # type: ignore[union-attr]
    _everywhere(board, revealed, _record(1, 0), _record(0, 1))  # as the final the board shows has it
    corrected = _refresh(board, 10 * S)  # 71 s: the second clears
    assert [each.raw for each in corrected.corrections] == ["nba:balldontlie:1:final"]
    _everywhere(board, corrected, _record(0, 1), _record(1, 0))
    assert _refresh(board, S).corrections == ()
    _everywhere(board, _refresh(board, S), _record(0, 1), _record(1, 0))  # counted once


def test_a_winner_corrected_after_the_reveal_moves_each_record_once_and_after_the_window_too() -> None:
    board = _board_with_the_others()
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 100)))  # UTA wins, read at 31 s
    _refresh(board, timedelta(0))
    revealed = _refresh(board, 30 * S)  # 61 s: revealed
    _everywhere(board, revealed, _record(1, 0), _record(0, 1))
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 102)))  # read at 61 s: LAL won
    inside = _refresh(board, 29 * S)
    assert inside.corrections == ()
    _everywhere(board, inside, _record(1, 0), _record(0, 1))  # still in the delay
    corrected = _refresh(board, S)  # 91 s: it clears
    assert [each.raw for each in corrected.corrections] == ["nba:balldontlie:1:final"]
    assert board.card("final", GAME).payload.state.home.score == 102  # type: ignore[union-attr]
    _everywhere(board, corrected, _record(0, 1), _record(1, 0))
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 103)))  # the same winner, read again
    again = _refresh(board, 31 * S)
    _everywhere(board, again, _record(0, 1), _record(1, 0))  # nothing counted twice
    board.queue.remove("nba:balldontlie:1:final")  # its window is over
    board.slate(_state(FINAL, period=4, clock=None, scores=(104, 103)))  # and UTA won after all
    after = _refresh(board, S)
    _everywhere(board, after, _record(0, 1), _record(1, 0))  # in the delay
    after = _refresh(board, 30 * S)
    assert after.corrections == () and board.card("final", GAME) is None  # the card stays gone
    _everywhere(board, after, _record(1, 0), _record(0, 1))  # but the records follow what was released


def test_a_season_read_that_has_a_game_the_board_holds_counts_it_only_once_its_final_is_shown() -> None:
    board = _board_with_the_others()  # its season read has no finals; GAME's card up at 31 s
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 100)))  # read at 31 s
    _refresh(board, S)
    board.feeds.results = _season(_result(1, "UTA", "LAL", A), at=board.clock.read())  # a newer read has it final
    held = _refresh(board, S)
    _everywhere(board, held, _record(0, 0), _record(0, 0))  # held: counted in no record
    assert board.card().payload.records == BySide(_record(0, 0), _record(0, 0))  # type: ignore[union-attr]
    shown = _refresh(board, 28 * S)
    _everywhere(board, shown, _record(1, 0), _record(0, 1))  # shown: counted once


def _games_of(report: ScopeReport) -> list[TeamGame]:
    return [contest for each in report.observations for contest in each.contests if isinstance(contest, TeamGame)]


def test_a_cold_start_after_eastern_midnight_keeps_a_held_final_out_of_every_record() -> None:
    late = _final(5, "POR", "SAC", _tip(TUESDAY, 22, 30), day=TUESDAY)  # Tuesday's late game, final as the board starts
    tonight = _scheduled(6, "SAC", "LAL", _tip(WEDNESDAY, 22))  # SAC's next game, filed under Wednesday
    plan = _board(_et(WEDNESDAY, 0, 30), days={TUESDAY: [late], WEDNESDAY: [tonight]}, season=[late])
    queue = InterleavedCardQueue()
    pipeline = LiveBasketballPipeline(
        feeds=plan.nba, delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(45)), queue=queue
    )
    for second in range(50):
        report = plan.step(S if second else timedelta(0))
        assert plan.nba.season() is not None  # the season, read at once, has Tuesday's final in it
        pipeline.refresh(_games_of(report), at=plan.clock.read())
        final, pregame = queue.card("nba:balldontlie:5:final"), queue.card("nba:balldontlie:6:pregame")
        assert pregame is not None
        sac = pregame.payload.records.away
        if final is None:
            assert second < 45 and sac == _record(0, 0)  # held: SAC's record doesn't have it
        else:
            assert second >= 45 and sac == _record(0, 1) and final.payload.records.home == _record(0, 1)
