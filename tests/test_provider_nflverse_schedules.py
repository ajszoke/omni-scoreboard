"""nflverse's schedules release, read into a pinned snapshot: what's kept, how kickoffs are dated, and the cache.

The fixture is a cut of the release (CC BY 4.0, Lee Sharpe / nflverse); `tests/fixtures/providers/nflverse/README.md`
says what it holds.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from omni.providers.base import ProviderError
from omni.providers.nflverse_schedules import (
    ATTRIBUTION,
    GAMES_URL,
    TIMESTAMP_URL,
    NflGameType,
    NflLocation,
    ScheduleCache,
    ScheduleGame,
    ScheduleScore,
    ScheduleSnapshot,
    franchise,
    parse_release,
    read_release,
)

EXCERPT = Path(__file__).parent / "fixtures" / "providers" / "nflverse" / "schedules-2026-excerpt.csv"
STAMP = b'{"last_updated":"2026-12-01 00:15:49 EST"}'
FETCHED = datetime(2026, 12, 1, 5, 23, tzinfo=timezone.utc)
_HEADER = "game_id,season,game_type,week,gameday,gametime,away_team,away_score,home_team,home_score"


def _gz(text: str) -> bytes:
    return gzip.compress(text.encode("utf-8"), mtime=0)


def _excerpt() -> bytes:
    return _gz(EXCERPT.read_text(encoding="utf-8"))


def _snapshot() -> ScheduleSnapshot:
    return parse_release(_excerpt(), STAMP, fetched=FETCHED)


def _game(snapshot: ScheduleSnapshot, game_id: str) -> ScheduleGame:
    [game] = [game for game in snapshot.games if game.game_id == game_id]
    return game


# --- reading the release --------------------------------------------------------------------------------------------


def test_a_read_keeps_the_latest_two_seasons_and_pins_the_file_by_its_hash_and_the_release_s_time() -> None:
    data = _excerpt()
    snapshot = parse_release(data, STAMP, fetched=FETCHED)
    assert snapshot.revision == hashlib.sha256(data).hexdigest()
    assert snapshot.published == datetime(2026, 12, 1, 5, 15, 49, tzinfo=timezone.utc)  # EST is UTC-5
    assert snapshot.fetched == FETCHED and snapshot.skipped == 0
    assert {game.season for game in snapshot.games} == {2025, 2026}  # 2024's row is left behind
    assert len(snapshot.games) == 46


def test_a_game_keeps_only_its_identity_clubs_kickoff_location_and_a_completed_regular_season_score() -> None:
    snapshot = _snapshot()
    assert _game(snapshot, "2026_12_CAR_TB") == ScheduleGame(
        game_id="2026_12_CAR_TB",
        season=2026,
        game_type=NflGameType.REGULAR,
        week=12,
        kickoff=datetime(2026, 12, 1, 1, 15, tzinfo=timezone.utc),  # 8:15 PM Eastern, Monday night
        away="CAR",
        home="TB",
        score=ScheduleScore(38, 20),
        location=NflLocation.HOME,
    )
    assert _game(snapshot, "2026_13_CAR_MIN").score is None  # not played yet
    playoff = _game(snapshot, "2025_19_LA_CAR")
    assert playoff.game_type is NflGameType.WILD_CARD and playoff.score is None  # only the regular season's scores
    assert (playoff.away, playoff.home) == ("LAR", "CAR")  # nflverse's LA is the board's LAR
    assert not hasattr(playoff, "stadium")


@pytest.mark.parametrize(
    "game_id, kickoff",
    [
        ("2026_01_CHI_CAR", datetime(2026, 9, 13, 17, 0, tzinfo=timezone.utc)),  # 1:00 PM EDT
        ("2026_13_SF_NYG", datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)),  # 1:00 PM EST
        ("2026_01_SF_LA", datetime(2026, 9, 11, 0, 35, tzinfo=timezone.utc)),  # Melbourne, filed at 8:35 PM Eastern
    ],
)
def test_a_kickoff_is_the_eastern_gameday_and_gametime_on_either_side_of_daylight_time(
    game_id: str, kickoff: datetime
) -> None:
    assert _game(_snapshot(), game_id).kickoff == kickoff


@pytest.mark.parametrize(
    "game_id, location",
    [
        ("2026_12_CAR_TB", NflLocation.HOME),
        ("2026_01_SF_LA", NflLocation.NEUTRAL),  # Melbourne
        ("2026_11_MIN_SF", NflLocation.NEUTRAL),  # Mexico City
    ],
)
def test_a_game_s_location_is_the_home_team_s_site_or_a_neutral_one(game_id: str, location: NflLocation) -> None:
    assert _game(_snapshot(), game_id).location is location


def test_a_location_the_file_leaves_out_or_doesn_t_name_is_unknown() -> None:
    text = "\n".join(
        [
            _HEADER + ",location",
            "2026_13_KC_LA,2026,REG,13,2026-12-03,20:15,KC,,LA,,Home",
            "2026_13_SF_NYG,2026,REG,13,2026-12-06,13:00,SF,,NYG,,",
            "2026_13_CAR_MIN,2026,REG,13,2026-12-06,13:00,CAR,,MIN,,Away",
        ]
    )
    snapshot = parse_release(_gz(text), None, fetched=FETCHED)
    assert [game.location for game in snapshot.games] == [NflLocation.HOME, None, None]
    row = "2026_13_KC_LA,2026,REG,13,2026-12-03,20:15,KC,,LA,"
    without = parse_release(_gz(f"{_HEADER}\n{row}"), None, fetched=FETCHED)
    assert without.games[0].location is None  # a schedule without the column: nothing says


def test_rows_it_cant_read_are_skipped_and_counted() -> None:
    text = "\n".join(
        [
            _HEADER,
            "2026_13_KC_LA,2026,REG,13,2026-12-03,20:15,KC,,LA,,",
            "2026_13_KC_XX,2026,REG,13,2026-12-03,20:15,KC,,XX,,",  # a club it doesn't know
            "2026_13_KC_LA,2026,PRE,3,2026-08-20,20:15,KC,,LA,,",  # a type it doesn't know
            "2026_13_KC_LA,2026,REG,13,2026-12-03,,KC,,LA,,",  # no time
            "2026_13_KC_LA,2026,REG,x,2026-12-03,20:15,KC,,LA,,",  # no week
            "2026_13_KC_LA,2026,REG,13,2026-12-03,20:15,KC,-3,LA,7,",  # a score that can't be
        ]
    )
    snapshot = parse_release(_gz(text), None, fetched=FETCHED)
    assert [game.game_id for game in snapshot.games] == ["2026_13_KC_LA"] and snapshot.skipped == 5
    assert snapshot.published is None


def test_a_schedule_with_a_column_missing_or_not_gzipped_is_no_read() -> None:
    with pytest.raises(ProviderError, match="lacks gametime"):
        parse_release(_gz(_HEADER.replace(",gametime", "")), STAMP, fetched=FETCHED)
    with pytest.raises(ProviderError, match="isn't a gzipped CSV"):
        parse_release(b"game_id,season", STAMP, fetched=FETCHED)
    with pytest.raises(ProviderError, match="isn't a gzipped CSV"):
        parse_release(gzip.compress(b"\xff\xfe"), STAMP, fetched=FETCHED)


def test_an_empty_schedule_lacks_every_column() -> None:
    with pytest.raises(ProviderError, match="lacks game_id"):
        parse_release(_gz(""), STAMP, fetched=FETCHED)


@pytest.mark.parametrize("stamp", [b"not json", b"{}", b'{"last_updated": 7}', b'{"last_updated": "yesterday"}'])
def test_a_release_time_it_cant_read_leaves_the_snapshot_without_one(stamp: bytes) -> None:
    assert parse_release(_excerpt(), stamp, fetched=FETCHED).published is None


def test_a_header_only_schedule_keeps_nothing() -> None:
    snapshot = parse_release(_gz(_HEADER + "\n"), STAMP, fetched=FETCHED)
    assert snapshot.games == () and snapshot.skipped == 0


@pytest.mark.parametrize(
    "spelling, club", [("LA", "LAR"), ("la", "LAR"), ("OAK", "LV"), ("SD", "LAC"), ("STL", "LAR"), ("WAS", "WAS")]
)
def test_each_spelling_is_the_franchise_the_board_names(spelling: str, club: str) -> None:
    assert franchise(spelling) == club


def test_an_unknown_club_is_no_franchise() -> None:
    with pytest.raises(KeyError):
        franchise("XX")


def test_a_read_fetches_the_release_s_time_then_its_schedule() -> None:
    asked: list[str] = []

    def get(url: str) -> bytes:
        asked.append(url)
        return STAMP if url == TIMESTAMP_URL else _excerpt()

    snapshot = read_release(get, fetched=FETCHED)
    assert asked == [TIMESTAMP_URL, GAMES_URL] and snapshot.published is not None
    assert GAMES_URL.startswith("https://github.com/nflverse/nflverse-data/releases/download/schedules/")


def test_a_release_time_that_fails_to_fetch_is_left_out_but_a_schedule_that_fails_is_no_read() -> None:
    def no_stamp(url: str) -> bytes:
        if url == TIMESTAMP_URL:
            raise OSError("404")
        return _excerpt()

    assert read_release(no_stamp, fetched=FETCHED).published is None

    def down(url: str) -> bytes:
        raise TimeoutError("timed out")

    with pytest.raises(ProviderError, match="couldn't be fetched: TimeoutError"):
        read_release(down, fetched=FETCHED)


# --- the typed values ----------------------------------------------------------------------------------------------


def test_the_typed_values_refuse_what_the_schedule_cant_say() -> None:
    kickoff = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)
    game = dict(
        game_id="g", season=2026, game_type=NflGameType.REGULAR, week=13, kickoff=kickoff, away="SF", home="NYG"
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        ScheduleGame(**{**game, "kickoff": kickoff.replace(tzinfo=None)})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="a week"):
        ScheduleGame(**{**game, "week": 0})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="regular-season"):
        ScheduleGame(**{**game, "game_type": NflGameType.SUPER_BOWL, "score": ScheduleScore(1, 2)})  # type: ignore
    with pytest.raises(ValueError, match="negative"):
        ScheduleScore(-1, 3)
    with pytest.raises(ValueError, match="timezone-aware"):
        ScheduleSnapshot(games=(), revision="r", published=None, fetched=FETCHED.replace(tzinfo=None))
    with pytest.raises(ValueError, match="timezone-aware"):
        ScheduleSnapshot(games=(), revision="r", published=FETCHED.replace(tzinfo=None), fetched=FETCHED)
    assert [kind.postseason for kind in NflGameType] == [False, True, True, True, True]


# --- the cache ------------------------------------------------------------------------------------------------------


def test_the_cache_keeps_the_snapshot_whole_with_its_credit_line(tmp_path: Path) -> None:
    cache = ScheduleCache(tmp_path / "state" / "nflverse-schedules.json", log=pytest.fail)
    snapshot = _snapshot()
    assert cache.load() is None  # nothing kept yet
    assert cache.save(snapshot)
    assert cache.load() == snapshot
    document = json.loads(cache.path.read_text(encoding="utf-8"))
    assert document["attribution"] == ATTRIBUTION and document["source"] == GAMES_URL
    assert ATTRIBUTION == (
        "NFL schedule data: Lee Sharpe / nflverse (CC BY 4.0). Regular-season records calculated by Omni"
    )
    assert [path.name for path in cache.path.parent.iterdir()] == ["nflverse-schedules.json"]  # no temp file left
    unstamped = ScheduleSnapshot(games=(), revision="r", published=None, fetched=FETCHED)
    assert cache.save(unstamped) and cache.load() == unstamped


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"version": 3}',
        "[]",
        '{"version": 2}',
        '{"version": 2, "published": null, "games": [[1]]}',
        '{"version": 1, "published": null, "games": []}',  # before locations were kept: read anew to have them
    ],
)
def test_a_cache_it_cant_read_is_said_once_and_read_anew(tmp_path: Path, content: str) -> None:
    lines: list[str] = []
    path = tmp_path / "nflverse-schedules.json"
    path.write_text(content, encoding="utf-8")
    assert ScheduleCache(path, log=lines.append).load() is None
    assert len(lines) == 1 and "unreadable" in lines[0] and "reading the release anew" in lines[0]


def test_a_cache_that_cant_be_written_says_so_and_leaves_nothing_behind(tmp_path: Path) -> None:
    lines: list[str] = []
    blocked = tmp_path / "file"
    blocked.write_text("", encoding="utf-8")
    assert not ScheduleCache(blocked / "nflverse-schedules.json", log=lines.append).save(_snapshot())  # no folder
    assert "couldn't keep the schedule" in lines[-1]
    folder = tmp_path / "taken"
    (folder / "nflverse-schedules.json").mkdir(parents=True)  # a folder where the file goes: the move fails
    assert not ScheduleCache(folder / "nflverse-schedules.json", log=lines.append).save(_snapshot())
    assert [path.name for path in folder.iterdir()] == ["nflverse-schedules.json"]  # its temp file is gone
