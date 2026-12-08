"""A live NBA game's foul count across a restart and a host's gap: kept while the game is live, taken up again from
the first lines read after the gap when that read agrees with it (the gap's fouls counted in its period), unknown for
a period begun in the gap, as before, and dropped from the file once the game is over or off the slate."""

from __future__ import annotations

from pathlib import Path

from omni.app.nba_fouls_store import FOULS_FILE, SAVE_EVERY, FoulKeeper, FoulsFile
from omni.domain.basketball import BySide
from omni.tower.interruption import Interruption, InterruptionReason
from tests.test_app_nba_pipeline import FINAL, A, H, S, _Board, _fouls, _game, _line, _state


def _file(tmp_path: Path) -> FoulsFile:
    return FoulsFile(tmp_path / FOULS_FILE, log=lambda line: None)


def _second_quarter(board: _Board) -> None:
    """The second quarter from its start: the baseline at its full clock, so it's counted whole, then an away foul at
    10:00, each through the delay."""
    board.slate(_state(period=2, clock=7200))
    board.players((1, A, _line("A.Shooter", 0, fouls=3)), (2, H, _line("H.Home", 0, fouls=2)), period=2, clock=7200)
    board.refresh(31 * S)
    board.players((1, A, _line("A.Shooter", 0, fouls=4)), period=2, clock=6000)
    board.refresh(31 * S)
    assert _fouls(board) == BySide(1, 0)


def _restarted(tmp_path: Path, period: int, clock: int, *, kept: bool = True) -> _Board:
    """A board whose last run (`_second_quarter`) stopped 40 s before it started; its first reads are at ``period``
    and ``clock``, where the home side has fouled twice since, once by a player who has just come in."""
    keeper = FoulKeeper(_file(tmp_path))
    last = _Board(fouls=keeper)
    _second_quarter(last)
    keeper.flush(last.clock.read())  # the app stops
    board = _Board(fouls=FoulKeeper(_file(tmp_path)) if kept else None, start=last.clock.now() + 40 * S)
    board.slate(_state(period=period, clock=clock))
    board.players(
        (1, A, _line("A.Shooter", 0, fouls=4)),
        (2, H, _line("H.Home", 0, fouls=3)),
        (3, H, _line("H.Bench", 0, fouls=1)),
        period=period,
        clock=clock,
    )
    board.refresh(31 * S)
    return board


def test_a_restart_mid_period_takes_the_count_up_with_the_gap_s_fouls(tmp_path: Path) -> None:
    board = _restarted(tmp_path, 2, 5000)
    assert _fouls(board) == BySide(1, 2)
    board.players((2, H, _line("H.Home", 0, fouls=4)), period=2, clock=4500)
    board.refresh(31 * S)
    assert _fouls(board) == BySide(1, 3)  # and counting on from there
    assert _fouls(_restarted(tmp_path / "none", 2, 5000, kept=False)) == BySide(None, None)  # as it was without


def test_a_period_begun_in_the_gap_stays_unknown_and_the_next_is_counted_whole(tmp_path: Path) -> None:
    board = _restarted(tmp_path, 3, 6500)
    assert _fouls(board) == BySide(None, None)
    board.slate(_state(period=4, clock=7000, scores=(30, 28)))
    board.players((1, A, _line("A.Shooter", 0, fouls=5)), period=4, clock=7000)
    board.refresh(31 * S)
    assert _fouls(board) == BySide(1, 0)


def test_a_host_s_gap_in_the_same_period_keeps_the_count_with_the_gap_s_fouls() -> None:
    board = _Board()
    _second_quarter(board)
    before = board.clock.read()
    board.clock.advance(120 * S)
    board.pipeline.interrupted(
        Interruption(serial=1, reason=InterruptionReason.PROCESS_STALL, before=before, after=board.clock.read())
    )
    board.slate(_state(period=2, clock=5000))
    board.players((2, H, _line("H.Home", 0, fouls=3)), period=2, clock=5000)
    board.refresh(31 * S)
    assert _fouls(board) == BySide(1, 1)


def test_only_live_games_with_lines_are_kept_each_until_it_s_over_or_off_the_slate(tmp_path: Path) -> None:
    store = _file(tmp_path)
    board = _Board(fouls=FoulKeeper(store))
    other, quiet = _game(2, "BOS", "NYK"), _game(3, "MIA", "ORL")
    for game in (_game(), other):
        board.slate(_state(), game)
        board.players((1, A, _line("A.Shooter", 0, fouls=1)), (2, H, _line("H.Home", 0)), game=game)
    board.slate(_state(), quiet)  # no lines read yet: nothing to keep
    board.refresh(S, _game(), other, quiet)
    assert set(store.load()) == {_game().id, other.id}
    board.slate(_state(FINAL, period=4, clock=None, scores=(101, 99)))
    board.refresh(SAVE_EVERY, _game(), other, quiet)
    assert set(store.load()) == {other.id}  # the first is over by its slate
    board.refresh(SAVE_EVERY, _game(), quiet)
    assert store.load() == {}  # the second is off the slate
