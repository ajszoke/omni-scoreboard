"""The board's recording of BALLDONTLIE's answers: the recorder's format, each night's folder, packing, and the key
kept out of every file."""

from __future__ import annotations

import gzip
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from omni.core.clock import FakeClock, MonotonicTime
from omni.providers.balldontlie import BalldontlieHttp, BdlAnswer, BdlQuery
from omni.providers.balldontlie_recording import (
    LinesSeen,
    NightFolders,
    RecordedRead,
    RecordingBdl,
    answer_record,
    instant_text,
    kept_headers,
    query_text,
    read_records,
    stat_views,
)
from omni.providers.rights import (
    RETENTION_FILE,
    Archive,
    DataSource,
    DueStatus,
    read_stamp,
    recordings_due,
    stamp_recording,
)

KEY = "bdl-test-key-7f3a"  # a stand-in: no real key is ever in a test
# 02:30 UTC on 2026-12-16 is 21:30 on 2026-12-15 in US Eastern: the night of the 15th.
NIGHT = datetime(2026, 12, 16, 2, 30, tzinfo=timezone.utc)
HEADERS = {
    "Date": "Wed, 16 Dec 2026 02:30:00 GMT",
    "X-RateLimit-Limit": "60",
    "x-ratelimit-remaining": "41",
    "x-ratelimit-reset": "1797388260",
    "CF-Cache-Status": "DYNAMIC",
    "Content-Type": "application/json",
}


def _row(game: int, day: str = "2026-12-15", **fields: Any) -> dict[str, Any]:
    return {"id": game, "date": day, "status": "3rd Qtr", "time": "Q3 6:07", **fields}


def _stat(row_id: int, game: int, pts: int, *, time: str = "Q3 6:07") -> dict[str, Any]:
    return {
        "id": row_id,
        "min": "21:35",
        "pts": pts,
        "player": {"id": row_id + 1000, "first_name": "Ann", "last_name": "Example", "team_id": 7},
        "team": {"id": 7, "abbreviation": "DEN"},
        "game": {"id": game, "period": 3, "time": time},
    }


def _body(rows: list[dict[str, Any]], **meta: Any) -> str:
    return json.dumps({"data": rows, "meta": {"per_page": 100, **meta}})


class _Feed:
    """BALLDONTLIE as a script: each request answers the next answer, and moves the clock by its time to answer."""

    def __init__(self, clock: FakeClock, *answers: BdlAnswer, took: float = 0.25) -> None:
        self._clock = clock
        self._answers = list(answers)
        self._took = timedelta(seconds=took)
        self.asked: list[tuple[str, BdlQuery]] = []

    def __call__(self, path: str, query: BdlQuery) -> BdlAnswer:
        self.asked.append((path, query))
        self._clock.advance(self._took)
        return self._answers.pop(0)


def _clock(at: datetime = NIGHT) -> FakeClock:
    return FakeClock(at, elapsed=MonotonicTime(5000.0))


def _recording(
    tmp_path: Path, *answers: BdlAnswer, clock: FakeClock | None = None
) -> tuple[RecordingBdl, NightFolders, FakeClock, list[str]]:
    clock = clock if clock is not None else _clock()
    said: list[str] = []
    folders = NightFolders(tmp_path, clock, log=said.append)
    return RecordingBdl(_Feed(clock, *answers), folders, clock), folders, clock, said


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


SLATE: BdlQuery = (("dates[]", "2026-12-15"), ("per_page", "100"))
LINES: BdlQuery = (("game_ids[]", "11"), ("game_ids[]", "12"), ("per_page", "100"))


# --- the format -------------------------------------------------------------------------------------------------


def test_a_record_keeps_the_answers_own_headers_and_never_a_credentials() -> None:
    headers = {
        **HEADERS,
        "Authorization": KEY,
        "WWW-Authenticate": "Bearer",
        "Set-Cookie": "session=1",
        "X-Api-Key-Echo": KEY,
        "X-Token-Date": KEY,  # a date header by name, but one that could carry a token
        "ETag": 'W/"200b"',
        "Age": "0",
    }
    assert kept_headers(headers) == {
        "date": "Wed, 16 Dec 2026 02:30:00 GMT",
        "x-ratelimit-limit": "60",
        "x-ratelimit-remaining": "41",
        "x-ratelimit-reset": "1797388260",
        "cf-cache-status": "DYNAMIC",
        "etag": 'W/"200b"',
        "age": "0",
    }


def test_a_record_starts_with_when_it_arrived_what_it_answered_and_its_status() -> None:
    record = answer_record(
        received=datetime(2026, 12, 16, 2, 30, 1, 234567, tzinfo=timezone.utc),
        monotonic=5000.123456,
        took=0.2504,
        status=200,
        headers=HEADERS,
        query=query_text("/v1/games", SLATE),
    )
    assert record == {
        "received_at": "2026-12-16T02:30:01.234Z",
        "monotonic": 5000.123,
        "took_s": 0.25,
        "status": 200,
        "headers": kept_headers(HEADERS),
        "query": "/v1/games?dates[]=2026-12-15&per_page=100",
    }
    assert query_text("/v1/teams", ()) == "/v1/teams"
    eastern = datetime(2026, 12, 15, 21, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert instant_text(eastern) == "2026-12-16T02:30:00.000Z"


@pytest.mark.parametrize(
    ("path", "query", "kind"),
    [
        ("/v1/games", SLATE, RecordedRead.SLATE),
        ("/v1/stats", LINES, RecordedRead.LINES),
        ("/v1/games", (("seasons[]", "2026"), ("postseason", "false")), RecordedRead.SEASON),
        ("/v1/games", (("per_page", "100"),), RecordedRead.OTHER),
        ("/v1/teams", (), RecordedRead.OTHER),
    ],
)
def test_each_read_has_its_file(path: str, query: BdlQuery, kind: RecordedRead) -> None:
    assert RecordedRead.of(path, query) is kind
    assert kind.file == f"{kind.value}.jsonl"


def test_a_pages_views_are_each_games_last_row_of_it_in_the_order_the_games_first_appear() -> None:
    rows = [_stat(1, 12, 4), _stat(2, 11, 6), _stat(3, 12, 8, time="Q3 6:01"), "not a row", {"id": 4, "game": 7}]
    assert stat_views(rows) == [{"id": 12, "period": 3, "time": "Q3 6:01"}, {"id": 11, "period": 3, "time": "Q3 6:07"}]


def test_a_row_changed_when_anything_but_its_game_did() -> None:
    seen = LinesSeen()
    first = [_stat(1, 11, 4), _stat(2, 11, 6), "not a row"]
    assert seen.changed(first) == first[:2]
    assert seen.changed([_stat(1, 11, 4, time="Q3 5:55"), _stat(2, 11, 6)]) == []  # the clock alone moved
    assert seen.changed([_stat(1, 11, 7), _stat(2, 11, 6)]) == [_stat(1, 11, 7)]


def test_a_folders_records_read_back_packed_then_being_packed_then_plain_a_torn_line_passed_over(
    tmp_path: Path,
) -> None:
    with gzip.open(tmp_path / "games.jsonl.gz", "wt") as packed:
        packed.write('{"n":1}\n')
    with gzip.open(tmp_path / "games.jsonl.gz", "at") as member:  # a second member, as a later pack adds
        member.write('{"n":2}\n')
    (tmp_path / "games.jsonl.packing").write_text('{"n":3}\n')
    (tmp_path / "games.jsonl").write_text('{"n":4}\n{"n":')
    assert [record["n"] for record in read_records(tmp_path, "games.jsonl")] == [1, 2, 3, 4]
    assert list(read_records(tmp_path, "stats.jsonl")) == []


# --- the night's folders -----------------------------------------------------------------------------------------


def test_a_record_goes_in_its_nights_folder_stamped_once_as_a_balldontlie_recording_to_keep(tmp_path: Path) -> None:
    clock = _clock()
    folders = NightFolders(tmp_path, clock, log=pytest.fail)
    assert folders.root == tmp_path and folders.recording
    assert folders.today() == date(2026, 12, 15)  # 21:30 Eastern: still the night of the 15th
    folders.append(date(2026, 12, 15), "games.jsonl", {"n": 1})
    stamp = read_stamp(tmp_path / "2026-12-15")
    assert stamp is not None and stamp.source is DataSource.BALLDONTLIE and stamp.archive is Archive.KEEP
    assert stamp.delete_by is None
    made = (tmp_path / "2026-12-15" / RETENTION_FILE).read_text()
    clock.advance(timedelta(hours=1))
    folders.append(date(2026, 12, 15), "games.jsonl", {"n": 2})
    assert (tmp_path / "2026-12-15" / RETENTION_FILE).read_text() == made
    assert _lines(tmp_path / "2026-12-15" / "games.jsonl") == [{"n": 1}, {"n": 2}]
    assert json.loads(made)["archive"] == "keep"


def test_the_sweep_finds_the_boards_nights_beside_the_recorders_and_keeps_them_all(tmp_path: Path) -> None:
    nba = tmp_path / "balldontlie" / "nba"
    stamp_recording(nba / "2026-12-15", DataSource.BALLDONTLIE, NIGHT)  # the recorder's night
    for night in (date(2026, 12, 14), date(2026, 12, 15)):
        NightFolders(nba / "board", _clock(), log=pytest.fail).append(night, "games.jsonl", {"n": 1})
    due = recordings_due(tmp_path, NIGHT + timedelta(days=400))
    assert [(str(each.path), each.status) for each in due] == [
        ("balldontlie/nba/2026-12-15", DueStatus.KEPT),
        ("balldontlie/nba/board/2026-12-14", DueStatus.KEPT),
        ("balldontlie/nba/board/2026-12-15", DueStatus.KEPT),
    ]


def test_a_folder_that_cant_be_written_turns_the_recording_off_for_the_run_said_once(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.write_text("a file where the folders go")
    said: list[str] = []
    folders = NightFolders(root, _clock(), log=said.append)
    folders.append(date(2026, 12, 15), "games.jsonl", {"n": 1})
    folders.append(date(2026, 12, 15), "games.jsonl", {"n": 2})
    folders.stop(RuntimeError("again"))
    assert not folders.recording
    assert len(said) == 1 and said[0].startswith("nba recording: off for the rest of the run (")


def test_a_folder_stamped_for_another_source_is_never_written_in(tmp_path: Path) -> None:
    stamp_recording(tmp_path / "2026-12-15", DataSource.NFLMETA, NIGHT)
    said: list[str] = []
    folders = NightFolders(tmp_path, _clock(), log=said.append)
    folders.append(date(2026, 12, 15), "games.jsonl", {"n": 1})
    assert not (tmp_path / "2026-12-15" / "games.jsonl").exists()
    assert not folders.recording and "ValueError" in said[0]


def test_a_stop_turns_the_recording_off_and_says_why(tmp_path: Path) -> None:
    said: list[str] = []
    folders = NightFolders(tmp_path, _clock(), log=said.append)
    folders.stop(RuntimeError("a bug"))
    folders.append(date(2026, 12, 15), "games.jsonl", {"n": 1})
    assert said == ["nba recording: off for the rest of the run (RuntimeError: a bug)"]
    assert list(tmp_path.iterdir()) == []


# --- packing -------------------------------------------------------------------------------------------------------


def _night(folders: NightFolders, day: date, *files: str) -> Path:
    for file in files:
        folders.append(day, file, {"day": day.isoformat(), "file": file})
    return folders.folder(day)


def test_a_night_two_days_past_is_packed_and_reads_back_as_it_was(tmp_path: Path) -> None:
    said: list[str] = []
    folders = NightFolders(tmp_path, _clock(), log=said.append)  # the night of 2026-12-15
    old = _night(folders, date(2026, 12, 13), "games.jsonl", "stats.jsonl", "shown.jsonl")
    _night(folders, date(2026, 12, 14), "games.jsonl")  # yesterday: a late game may still be read
    _night(folders, date(2026, 12, 15), "games.jsonl")
    before = {file: list(read_records(old, file)) for file in ("games.jsonl", "stats.jsonl", "shown.jsonl")}
    assert folders.pack() == (old,)
    assert sorted(path.name for path in old.iterdir()) == [
        RETENTION_FILE,
        "games.jsonl.gz",
        "shown.jsonl.gz",
        "stats.jsonl.gz",
    ]
    assert {file: list(read_records(old, file)) for file in before} == before
    assert said == [f"nba recording: packed {old} (3 files)"]
    assert (tmp_path / "2026-12-14" / "games.jsonl").is_file() and (tmp_path / "2026-12-15" / "games.jsonl").is_file()
    assert folders.pack() == ()  # nothing left to pack


def test_a_late_line_in_a_packed_night_is_added_to_it_at_the_next_pack(tmp_path: Path) -> None:
    folders = NightFolders(tmp_path, _clock(), log=lambda line: None)
    old = _night(folders, date(2026, 12, 13), "games.jsonl")
    folders.pack()
    folders.append(date(2026, 12, 13), "games.jsonl", {"late": True})
    assert [record.get("late") for record in read_records(old, "games.jsonl")] == [None, True]
    folders.pack()
    assert not (old / "games.jsonl").exists()
    assert [record.get("late") for record in read_records(old, "games.jsonl")] == [None, True]


def test_a_pack_cut_short_is_finished_first_its_lines_before_the_plain_files(tmp_path: Path) -> None:
    folders = NightFolders(tmp_path, _clock(), log=lambda line: None)
    old = _night(folders, date(2026, 12, 13), "games.jsonl")
    (old / "stats.jsonl.packing").write_text('{"n":1}\n')
    (old / "games.jsonl.packing").write_text('{"cut":"short"}\n')
    folders.pack()
    assert sorted(path.name for path in old.iterdir()) == [RETENTION_FILE, "games.jsonl.gz", "stats.jsonl.gz"]
    assert [list(record) for record in read_records(old, "games.jsonl")] == [["cut"], ["day", "file"]]
    assert list(read_records(old, "stats.jsonl")) == [{"n": 1}]


def test_packing_passes_over_whatever_isnt_a_night(tmp_path: Path) -> None:
    folders = NightFolders(tmp_path / "missing", _clock(), log=pytest.fail)
    assert folders.pack() == ()
    folders = NightFolders(tmp_path, _clock(), log=pytest.fail)
    for name in ("notes", "20261201", "2026-12-0x"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "games.jsonl").write_text("{}\n")
    (tmp_path / "2026-12-02").write_text("a file named like a night")
    (tmp_path / "2026-12-03").symlink_to(tmp_path / "notes")
    (tmp_path / "2026-12-04").mkdir()  # a night with nothing in it
    assert folders.pack() == ()
    assert (tmp_path / "notes" / "games.jsonl").is_file() and (tmp_path / "20261201" / "games.jsonl").is_file()


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_a_night_that_fails_to_pack_is_said_so_and_tried_again_at_the_next_pack(tmp_path: Path) -> None:
    said: list[str] = []
    folders = NightFolders(tmp_path, _clock(), log=said.append)
    stuck = _night(folders, date(2026, 12, 12), "games.jsonl")
    old = _night(folders, date(2026, 12, 13), "games.jsonl")
    stuck.chmod(0o500)
    try:
        assert folders.pack() == (old,)
    finally:
        stuck.chmod(0o700)
    assert said[0].startswith(f"nba recording: couldn't pack {stuck} (PermissionError")
    assert said[0].endswith("; the next pack tries again")
    assert folders.pack() == (stuck,)


# --- recording what the board reads --------------------------------------------------------------------------------


def test_a_slate_read_is_recorded_whole_in_the_folder_of_the_date_it_asked_for(tmp_path: Path) -> None:
    slate = BdlAnswer(200, _body([_row(11), _row(12)]), HEADERS)
    fetch, _, clock, _ = _recording(tmp_path, slate)
    assert fetch("/v1/games", SLATE) is slate
    [record] = _lines(tmp_path / "2026-12-15" / "games.jsonl")
    assert record == {
        "received_at": "2026-12-16T02:30:00.250Z",
        "monotonic": 5000.25,
        "took_s": 0.25,
        "status": 200,
        "headers": kept_headers(HEADERS),
        "query": "/v1/games?dates[]=2026-12-15&per_page=100",
        "body": json.loads(slate.body),
    }


def test_a_page_of_lines_keeps_what_changed_and_each_games_view_in_its_games_night(tmp_path: Path) -> None:
    # Past Eastern midnight, the night of the 15th's late game is still read: its lines stay in its night.
    clock = _clock(datetime(2026, 12, 16, 5, 30, tzinfo=timezone.utc))
    first = [_stat(1, 11, 4), _stat(2, 12, 6)]
    second = [_stat(1, 11, 4, time="Q3 5:40"), _stat(2, 12, 9, time="Q3 5:40")]
    fetch, _, _, _ = _recording(
        tmp_path,
        BdlAnswer(200, _body([_row(11), _row(12)]), HEADERS),
        BdlAnswer(200, _body(first, next_cursor=2), HEADERS),
        BdlAnswer(200, _body(second), HEADERS),
        clock=clock,
    )
    fetch("/v1/games", SLATE)
    fetch("/v1/stats", LINES)
    fetch("/v1/stats", (*LINES, ("cursor", "2")))
    pages = _lines(tmp_path / "2026-12-15" / "stats.jsonl")
    assert [page["query"] for page in pages] == [
        "/v1/stats?game_ids[]=11&game_ids[]=12&per_page=100",
        "/v1/stats?game_ids[]=11&game_ids[]=12&per_page=100&cursor=2",
    ]
    assert [(page["meta"], page["rows"], page["game_ids"]) for page in pages] == [
        ({"per_page": 100, "next_cursor": 2}, 2, [11, 12]),
        ({"per_page": 100}, 2, [11, 12]),
    ]
    assert pages[0]["changed"] == first and pages[1]["changed"] == [second[1]]
    assert pages[1]["views"] == [{"id": 11, "period": 3, "time": "Q3 5:40"}, {"id": 12, "period": 3, "time": "Q3 5:40"}]
    assert not (tmp_path / "2026-12-16").exists()


def test_lines_of_games_no_slate_has_filed_go_in_tonights_folder(tmp_path: Path) -> None:
    fetch, _, _, _ = _recording(
        tmp_path,
        BdlAnswer(200, _body([_row(11, day="not a date"), {"id": "12", "date": "2026-12-14"}]), HEADERS),
        BdlAnswer(200, _body([_stat(1, 11, 4)]), HEADERS),
    )
    fetch("/v1/games", SLATE)
    fetch("/v1/stats", LINES)
    [page] = _lines(tmp_path / "2026-12-15" / "stats.jsonl")
    assert page["changed"] == [_stat(1, 11, 4)]


def test_an_answer_that_isnt_a_page_is_recorded_as_it_came(tmp_path: Path) -> None:
    refused = BdlAnswer(401, '{"error":"Unauthorized"}', {})
    garbled = BdlAnswer(200, "<html>" + "x" * 500, HEADERS)
    fetch, _, _, _ = _recording(tmp_path, refused, garbled, BdlAnswer(200, '{"data":{"id":1}}', HEADERS))
    fetch("/v1/stats", LINES)
    fetch("/v1/stats", LINES)
    fetch("/v1/stats", LINES)
    pages = _lines(tmp_path / "2026-12-15" / "stats.jsonl")
    assert [(page["status"], page["meta"], page["rows"], page["changed"], page["views"]) for page in pages] == [
        (401, None, 0, [], []),
        (200, None, 0, [], []),
        (200, None, 0, [], []),
    ]


def test_a_season_page_and_anything_else_go_in_tonights_folder_whole(tmp_path: Path) -> None:
    season = BdlAnswer(200, _body([_row(1, day="2026-10-21")]), HEADERS)
    teams = BdlAnswer(200, "not json at all " * 40, HEADERS)
    unasked = BdlAnswer(200, _body([]), HEADERS)
    fetch, _, _, _ = _recording(tmp_path, season, teams, unasked)
    fetch("/v1/games", (("seasons[]", "2026"), ("postseason", "false"), ("per_page", "100")))
    fetch("/v1/teams", ())
    fetch("/v1/games", (("dates[]", "the 15th"),))
    night = tmp_path / "2026-12-15"
    assert [page["body"] for page in _lines(night / "season.jsonl")] == [json.loads(season.body)]
    assert [page["body"] for page in _lines(night / "other.jsonl")] == [teams.body[:400]]
    assert [page["query"] for page in _lines(night / "games.jsonl")] == ["/v1/games?dates[]=the+15th"]


def test_a_request_that_got_no_answer_raises_as_it_did_and_records_nothing(tmp_path: Path) -> None:
    clock = _clock()
    folders = NightFolders(tmp_path, clock, log=pytest.fail)

    def timed_out(path: str, query: BdlQuery) -> BdlAnswer:
        raise TimeoutError("timed out")

    with pytest.raises(TimeoutError):
        RecordingBdl(timed_out, folders, clock)("/v1/games", SLATE)
    assert list(tmp_path.iterdir()) == []


def test_a_recording_turned_off_hands_every_answer_on_and_writes_nothing(tmp_path: Path) -> None:
    slate = BdlAnswer(200, _body([_row(11)]), HEADERS)
    fetch, folders, _, _ = _recording(tmp_path, slate)
    folders.stop(OSError("disk full"))
    assert fetch("/v1/games", SLATE) is slate
    assert list(tmp_path.iterdir()) == []


class _Broken(NightFolders):
    def today(self) -> date:
        raise RuntimeError("a bug in the recording")


def test_a_recording_that_fails_is_off_for_the_run_and_the_board_keeps_its_answer(tmp_path: Path) -> None:
    clock = _clock()
    said: list[str] = []
    folders = _Broken(tmp_path, clock, log=said.append)
    slate = BdlAnswer(200, _body([_row(11)]), HEADERS)
    assert RecordingBdl(_Feed(clock, slate, slate), folders, clock)("/v1/games", SLATE) is slate
    assert said == ["nba recording: off for the rest of the run (RuntimeError: a bug in the recording)"]
    assert not folders.recording


class _Response:
    def __init__(self, status: int, body: bytes, headers: dict[str, str]) -> None:
        self.status, self._body, self.headers = status, body, headers

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def test_the_key_is_never_written_though_the_server_echo_it(tmp_path: Path) -> None:
    """The key goes in the request's ``Authorization`` header alone: no record keeps a request header, a header that
    could carry a credential is dropped, and an answer echoing the key has it withheld before anything sees it."""
    sent: list[Any] = []
    echoes = {**HEADERS, "Authorization": KEY, "X-Request-Echo": KEY, "Date": f"{KEY} Wed, 16 Dec 2026"}

    def opener(request: Any, timeout: float) -> _Response:
        sent.append(request)
        body = json.dumps({"data": [_row(11, note=f"key {KEY}")], "meta": {"echo": KEY}}).encode()
        return _Response(200, body, echoes)

    clock = _clock()
    folders = NightFolders(tmp_path, clock, log=pytest.fail)
    fetch = RecordingBdl(BalldontlieHttp(KEY, opener=opener), folders, clock)
    answer = fetch("/v1/games", SLATE)
    fetch("/v1/stats", LINES)
    assert sent[0].get_header("Authorization") == KEY  # it was sent, as the feed needs
    assert KEY not in answer.body and all(KEY not in value for value in answer.headers.values())
    written = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert {path.name for path in written} == {RETENTION_FILE, "games.jsonl", "stats.jsonl"}
    for path in written:
        assert KEY not in path.read_text()
    for path in (tmp_path / "2026-12-15" / "games.jsonl", tmp_path / "2026-12-15" / "stats.jsonl"):
        for record in _lines(path):
            assert not any("auth" in name for name in record["headers"])
            assert set(record["headers"]) <= {
                "date",
                "x-ratelimit-limit",
                "x-ratelimit-remaining",
                "x-ratelimit-reset",
            } | {"cf-cache-status"}


def test_the_standalone_recorder_writes_the_same_records_and_keeps_no_request_header() -> None:
    from tools import balldontlie_record as recorder

    received = datetime(2026, 12, 16, 2, 30, 1, 234000, tzinfo=timezone.utc)
    kept = recorder._kept({**HEADERS, "Authorization": KEY}.items())
    answer = recorder.Answer(200, {"data": []}, kept, received, 0.25, "/v1/games?dates[]=2026-12-15&per_page=100")
    record = answer.record(body=answer.body)
    board = answer_record(
        received=received, monotonic=record["monotonic"], took=0.25, status=200, headers=HEADERS, query=answer.query
    )
    assert record == {**board, "body": {"data": []}}
    assert "authorization" not in record["headers"] and KEY not in json.dumps(record)
    assert recorder._stamp(received) == instant_text(received)
