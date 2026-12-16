"""Keeping each live NBA game's foul count between runs: a small atomic file of the counts and the per-player fouls,
written at most every few seconds and at shutdown, holding only the live games and what the last run left while it
could still be taken up; an unreadable file is ignored."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from omni.app.nba_fouls import RESUME_WITHIN, TallyState
from omni.app.nba_fouls_store import FOULS_FILE, SAVE_EVERY, SCHEMA, FoulKeeper, FoulsFile
from omni.core.clock import FakeClock
from omni.core.enum import League
from omni.core.ids import LeagueScopedId
from omni.domain.basketball import BySide, GameClock
from omni.domain.basketball_reads import PlayerKey
from omni.providers.balldontlie import BALLDONTLIE_SOURCE

T0 = datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)
S = timedelta(seconds=1)


def _id(game: int) -> LeagueScopedId:
    return LeagueScopedId(League.NBA, BALLDONTLIE_SOURCE, str(game))


def _kept(at: datetime = T0, *, clock: int | None = 4123, fouls: int = 2) -> TallyState:
    return TallyState(
        whole_from=1,
        counts=((1, BySide(3, 4)), (2, BySide(fouls, 0))),
        fouls=((PlayerKey(115), 1), (PlayerKey(237), fouls)),
        period=2,
        clock=GameClock(clock) if clock is not None else None,
        read_at=at,
    )


def _file(tmp_path: Path, lines: list[str] | None = None) -> FoulsFile:
    return FoulsFile(tmp_path / FOULS_FILE, log=(lines if lines is not None else []).append)


def test_the_file_keeps_each_game_s_count_and_per_player_fouls_and_nothing_else(tmp_path: Path) -> None:
    store = _file(tmp_path / "state")  # a state directory made as it's first written
    assert store.load() == {}  # no file yet
    tallies = {_id(2): _kept(clock=None), _id(1): _kept()}
    assert store.save(tallies)
    document = json.loads(store.path.read_text())
    assert document == {
        "schema": SCHEMA,
        "games": [
            {
                "game": "nba:balldontlie:1",
                "read_at": "2026-12-07T03:00:00+00:00",
                "period": 2,
                "clock": 4123,
                "whole_from": 1,
                "counts": [[1, 3, 4], [2, 2, 0]],
                "fouls": [[115, 1], [237, 2]],
            },
            {
                "game": "nba:balldontlie:2",
                "read_at": "2026-12-07T03:00:00+00:00",
                "period": 2,
                "clock": None,
                "whole_from": 1,
                "counts": [[1, 3, 4], [2, 2, 0]],
                "fouls": [[115, 1], [237, 2]],
            },
        ],
    }
    assert store.load() == tallies
    assert sorted(path.name for path in store.path.parent.iterdir()) == [FOULS_FILE]  # no temporary file left


def _entry(**changes: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "game": "nba:balldontlie:1",
        "read_at": "2026-12-07T03:00:00+00:00",
        "period": 2,
        "clock": 4123,
        "whole_from": 1,
        "counts": [[1, 3, 4]],
        "fouls": [[115, 1]],
    }
    entry.update(changes)
    return entry


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        "\xff\xfe",
        json.dumps(["a list"]),
        json.dumps({"schema": "omni-nba-fouls/0", "games": []}),
        json.dumps({"schema": SCHEMA}),
        json.dumps({"schema": SCHEMA, "games": [{"game": "nba:balldontlie:1"}]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(game=7)]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(game="nba-1")]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(game="xfl:balldontlie:1")]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(period=True)]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(period=2.0)]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(clock=99999)]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(counts=[[1, -3, 4]])]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(counts=[[1, 3]])]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(fouls=[[0, 1]])]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(fouls=[[115, "1"]])]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(read_at="2026-12-07T03:00:00")]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(read_at="yesterday")]}),
        json.dumps({"schema": SCHEMA, "games": [_entry(read_at=None)]}),
    ],
)
def test_an_unreadable_file_is_ignored_and_said_so(tmp_path: Path, text: str) -> None:
    lines: list[str] = []
    store = _file(tmp_path, lines)
    store.path.write_text(text, encoding="latin-1")
    assert store.load() == {}
    assert len(lines) == 1 and lines[0].startswith(f"nba fouls: {store.path} is unreadable (")
    assert lines[0].endswith("); counting afresh")


def test_a_file_that_can_t_be_read_at_all_is_ignored_too(tmp_path: Path) -> None:
    lines: list[str] = []
    (tmp_path / FOULS_FILE).mkdir()  # a directory where the file should be
    assert _file(tmp_path, lines).load() == {} and len(lines) == 1


def test_a_failed_write_leaves_the_old_file_whole_and_is_said_once_until_one_works(tmp_path: Path) -> None:
    lines: list[str] = []
    store = _file(tmp_path, lines)
    assert store.save({_id(1): _kept()})
    before = store.path.read_text()
    failing = [True]

    def replace(written: str, path: Path) -> None:
        if failing[0]:
            raise OSError("power cut")
        Path(written).replace(path)

    flaky = FoulsFile(store.path, log=lines.append, replace=replace)
    assert not flaky.save({_id(1): _kept(fouls=3)})
    assert not flaky.save({_id(1): _kept(fouls=4)})
    assert store.path.read_text() == before
    assert sorted(path.name for path in tmp_path.iterdir()) == [FOULS_FILE]  # the half-done files are gone
    assert lines == [f"nba fouls: couldn't keep the counts in {store.path}: power cut"]  # once, not each try
    failing[0] = False
    assert flaky.save({_id(1): _kept(fouls=4)})
    failing[0] = True
    assert not flaky.save({_id(1): _kept(fouls=5)})
    assert len(lines) == 2  # a new run of failures is said again
    (tmp_path / "blocked").write_text("a file, not a directory")
    assert not FoulsFile(tmp_path / "blocked" / FOULS_FILE, log=lines.append).save({})  # no directory to write in
    assert len(lines) == 3


# --- the keeper ----------------------------------------------------------------------------------------------------


def test_the_keeper_writes_at_most_every_few_seconds_and_at_shutdown(tmp_path: Path) -> None:
    store, clock = _file(tmp_path), FakeClock(T0)
    keeper = FoulKeeper(store)
    keeper.keep({}, clock.read())
    assert not store.path.exists()  # nothing to keep, and no file: nothing written
    keeper.keep({_id(1): _kept()}, clock.read())
    assert store.load() == {_id(1): _kept()}  # the first change writes
    clock.advance(SAVE_EVERY - S)
    keeper.keep({_id(1): _kept(fouls=3)}, clock.read())
    assert store.load() == {_id(1): _kept()}  # not again within the wait
    clock.advance(S)
    keeper.keep({_id(1): _kept(fouls=3)}, clock.read())
    assert store.load() == {_id(1): _kept(fouls=3)}
    clock.advance(S)
    keeper.keep({_id(1): _kept(fouls=4)}, clock.read())
    keeper.flush(clock.read())
    assert store.load() == {_id(1): _kept(fouls=4)}  # shutdown writes whatever is new
    mtime = store.path.stat().st_mtime_ns
    clock.advance(SAVE_EVERY)
    keeper.keep({_id(1): _kept(fouls=4)}, clock.read())
    keeper.flush(clock.read())
    assert store.path.stat().st_mtime_ns == mtime  # nothing new: nothing written


def test_a_game_no_longer_live_is_dropped_from_the_file(tmp_path: Path) -> None:
    store, clock = _file(tmp_path), FakeClock(T0)
    keeper = FoulKeeper(store)
    keeper.keep({_id(1): _kept(), _id(2): _kept()}, clock.read())
    clock.advance(SAVE_EVERY)
    keeper.keep({_id(2): _kept()}, clock.read())  # the first is over, or off the slate
    assert store.load() == {_id(2): _kept()}


def test_what_the_last_run_left_is_handed_over_once_and_kept_only_while_it_could_be_taken_up(tmp_path: Path) -> None:
    store, clock = _file(tmp_path), FakeClock(T0 + 60 * S)
    store.save({_id(1): _kept(), _id(2): _kept(), _id(3): _kept()})
    keeper = FoulKeeper(store)
    assert keeper.take(_id(1)) == _kept()
    assert keeper.take(_id(1)) is None  # once
    assert keeper.take(_id(9)) is None  # nothing left for it
    keeper.keep({_id(1): _kept()}, clock.read())  # handed back as it was taken, until a lines read takes it up
    assert store.load() == {_id(1): _kept(), _id(2): _kept(), _id(3): _kept()}  # the others wait to be taken
    # Back-date the file, so a rewrite shows even when it lands in the same filesystem tick as the last one.
    os.utime(store.path, ns=(0, 0))
    clock.advance(SAVE_EVERY)
    keeper.keep({_id(1): _kept(T0 + 60 * S)}, clock.read())
    assert store.load() == {_id(1): _kept(T0 + 60 * S), _id(2): _kept(), _id(3): _kept()}
    assert store.path.stat().st_mtime_ns != 0
    assert keeper.take(_id(3)) == _kept()
    clock.advance(RESUME_WITHIN)  # the others are too old to take up now
    keeper.keep({_id(1): _kept(T0 + 60 * S), _id(3): _kept(T0 + RESUME_WITHIN)}, clock.read())
    assert store.load() == {_id(1): _kept(T0 + 60 * S), _id(3): _kept(T0 + RESUME_WITHIN)}
    assert keeper.take(_id(2)) is None


def test_a_failed_write_is_tried_again_once_the_wait_is_out(tmp_path: Path) -> None:
    attempts: list[str] = []

    def flaky(written: str, path: Path) -> None:
        attempts.append(written)
        if len(attempts) == 1:
            raise OSError("disk busy")
        Path(written).replace(path)

    lines: list[str] = []
    store = FoulsFile(tmp_path / FOULS_FILE, log=lines.append, replace=flaky)
    clock = FakeClock(T0)
    keeper = FoulKeeper(store)
    keeper.keep({_id(1): _kept()}, clock.read())
    assert len(attempts) == 1 and not store.path.exists()
    keeper.keep({_id(1): _kept()}, clock.read())
    assert len(attempts) == 1  # not at every pass
    keeper.flush(clock.read())
    assert len(attempts) == 2 and store.load() == {_id(1): _kept()}  # shutdown tries at once
