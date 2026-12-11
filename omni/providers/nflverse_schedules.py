"""nflverse's NFL schedules (Lee Sharpe's), from the official ``schedules`` release, for the pregame card's records.

The release (https://github.com/nflverse/nflverse-data/releases/tag/schedules) publishes the schedule as
``games.csv.gz``, beside ``timestamp.json`` with the time of its last update; nflverse rebuilds it whenever Lee
Sharpe's nfldata changes. It's CC BY 4.0, and `ATTRIBUTION` is its credit line wherever the records show.

A read (`read_release`) takes both files and keeps from the schedule only what the board needs: each game's season,
type, week, canonical game id, clubs and scheduled kickoff, whether it's played at the home team's site or a neutral
one (its ``location``, for the NFL win-probability model's support), and a completed regular-season game's score.
Betting lines, stadiums, officials, quarterbacks, coaches and every other column stay behind, and so do seasons before the
latest two (the latest, and the one before for its January and February postseason). The snapshot is pinned by what
it is: the SHA-256 of the file as fetched (`ScheduleSnapshot.revision`), the release's own timestamp, and when we
fetched it. `ScheduleCache` keeps the compact snapshot as JSON, so a restart starts from the last read.

nflverse dates a game by its ``gameday`` and ``gametime`` in US Eastern time; a kickoff here is that instant in UTC.
It spells the clubs its own way (``LA`` for the Rams, a relocated franchise by its old code in older seasons), and
each spelling is mapped to the board's canonical abbreviation (`franchise`). A row that can't be read is skipped and
counted.

Raw CSV and JSON stay in this module.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from enum import Enum
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from omni.core.enum import StrEnumMixin
from omni.core.ids import SourceRef
from omni.core.log_line import log_line
from omni.providers.base import ProviderError
from omni.providers.nfl_teams import canonical_abbreviation

__all__ = [
    "ATTRIBUTION",
    "GAMES_URL",
    "NFLVERSE_SOURCE",
    "SCHEDULE_TIMEZONE",
    "TIMESTAMP_URL",
    "NflGameType",
    "NflLocation",
    "NflverseHttp",
    "ReleaseGet",
    "ScheduleCache",
    "ScheduleGame",
    "ScheduleScore",
    "ScheduleSnapshot",
    "franchise",
    "parse_release",
    "read_release",
]

NFLVERSE_SOURCE = SourceRef("nflverse")
ATTRIBUTION = "NFL schedule data: Lee Sharpe / nflverse (CC BY 4.0). Regular-season records calculated by Omni"
_RELEASE = "https://github.com/nflverse/nflverse-data/releases/download/schedules/"
GAMES_URL = _RELEASE + "games.csv.gz"  # the release's schedule, gzipped
TIMESTAMP_URL = _RELEASE + "timestamp.json"  # when the release last changed
SCHEDULE_TIMEZONE = ZoneInfo("America/New_York")  # a game's gameday and gametime are Eastern
_SEASONS_KEPT = 2  # the latest season, and the one before for its postseason in January and February
_CACHE_VERSION = 2  # 2 keeps each game's location
_COLUMNS = (
    "game_id",
    "season",
    "game_type",
    "week",
    "gameday",
    "gametime",
    "away_team",
    "home_team",
    "away_score",
    "home_score",
)
# Relocated franchises, by the code nflverse files their older seasons under.
_RELOCATED = {"OAK": "LV", "SD": "LAC", "STL": "LAR"}

# How a read fetches one of the release's files: its URL, to the bytes.
ReleaseGet = Callable[[str], bytes]


class NflGameType(StrEnumMixin, str, Enum):
    """Which part of the season nflverse files a game under."""

    REGULAR = "REG"
    WILD_CARD = "WC"
    DIVISIONAL = "DIV"
    CONFERENCE = "CON"
    SUPER_BOWL = "SB"

    @property
    def postseason(self) -> bool:
        return self is not NflGameType.REGULAR


class NflLocation(StrEnumMixin, str, Enum):
    """Where nflverse says a game is played: at the home team's site, or a neutral one."""

    HOME = "Home"
    NEUTRAL = "Neutral"


@dataclass(frozen=True, slots=True)
class ScheduleScore:
    """A completed game's final score."""

    away: int
    home: int

    def __post_init__(self) -> None:
        if min(self.away, self.home) < 0:
            raise ValueError("a score can't be negative")


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduleGame:
    """One game as the schedule files it: its canonical id (``2026_13_KC_LA``), season, type and week, its clubs by
    the board's abbreviations, its scheduled kickoff (UTC), where it's played (None when the file doesn't say), and a
    completed regular-season game's score."""

    game_id: str
    season: int
    game_type: NflGameType
    week: int
    kickoff: datetime
    away: str
    home: str
    score: ScheduleScore | None = None
    location: NflLocation | None = None

    def __post_init__(self) -> None:
        if self.kickoff.tzinfo is None:
            raise ValueError("a kickoff must be timezone-aware")
        if self.week < 1:
            raise ValueError("a game is filed under a week of its season")
        if self.score is not None and self.game_type.postseason:
            raise ValueError("only a regular-season game's score is kept")


@dataclass(frozen=True, slots=True, kw_only=True)
class ScheduleSnapshot:
    """One read of the release: the games kept, the SHA-256 of the file as fetched (its ``revision``), the release's
    own timestamp (None when it couldn't be read), when we fetched it, and how many rows couldn't be read."""

    games: tuple[ScheduleGame, ...]
    revision: str
    published: datetime | None
    fetched: datetime
    skipped: int = 0

    def __post_init__(self) -> None:
        if self.fetched.tzinfo is None or (self.published is not None and self.published.tzinfo is None):
            raise ValueError("a snapshot's times must be timezone-aware")


def franchise(spelling: str) -> str:
    """The board's abbreviation for a club as nflverse spells it; `KeyError` for one it doesn't know."""
    code = spelling.strip().upper()
    return canonical_abbreviation(_RELOCATED.get(code, code))


def read_release(get: ReleaseGet, *, fetched: datetime) -> ScheduleSnapshot:
    """Fetch the release's timestamp and schedule through ``get`` and read them, as of ``fetched``. A failed fetch,
    or a schedule that can't be read at all, raises `ProviderError`; a timestamp that can't be fetched leaves the
    snapshot without one."""
    try:
        stamp: bytes | None = get(TIMESTAMP_URL)
    except Exception:
        stamp = None  # the schedule's own hash pins it; the release's time is only provenance
    try:
        games = get(GAMES_URL)
    except Exception as exc:
        raise ProviderError(f"nflverse's schedule couldn't be fetched: {type(exc).__name__}: {exc}") from exc
    return parse_release(games, stamp, fetched=fetched)


def parse_release(games: bytes, stamp: bytes | None, *, fetched: datetime) -> ScheduleSnapshot:
    """The snapshot ``games`` (the gzipped schedule) and ``stamp`` (the release's ``timestamp.json``) make."""
    try:
        text = gzip.decompress(games).decode("utf-8")
    except (OSError, EOFError, UnicodeDecodeError) as exc:
        raise ProviderError(f"nflverse's schedule isn't a gzipped CSV: {type(exc).__name__}") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    missing = [column for column in _COLUMNS if column not in (reader.fieldnames or ())]
    if missing:
        raise ProviderError(f"nflverse's schedule lacks {', '.join(missing)}")
    kept: list[ScheduleGame] = []
    skipped = 0
    for row in reader:
        try:
            kept.append(_game(row))
        except (KeyError, ValueError):
            skipped += 1
    latest = max((game.season for game in kept), default=0)
    recent = tuple(game for game in kept if game.season > latest - _SEASONS_KEPT)
    revision = hashlib.sha256(games).hexdigest()
    return ScheduleSnapshot(
        games=recent, revision=revision, published=_published(stamp), fetched=fetched, skipped=skipped
    )


def _game(row: Mapping[str, str]) -> ScheduleGame:
    game_type = NflGameType(row["game_type"])
    gameday = date.fromisoformat(row["gameday"])
    clock = time.fromisoformat(row["gametime"])
    kickoff = datetime.combine(gameday, clock, SCHEDULE_TIMEZONE).astimezone(timezone.utc)
    return ScheduleGame(
        game_id=row["game_id"],
        season=int(row["season"]),
        game_type=game_type,
        week=int(row["week"]),
        kickoff=kickoff,
        away=franchise(row["away_team"]),
        home=franchise(row["home_team"]),
        score=_score(row) if game_type is NflGameType.REGULAR else None,
        location=_location(row),
    )


def _location(row: Mapping[str, str]) -> NflLocation | None:
    """Where a game is played; None when the file has no location, or one it doesn't name."""
    try:
        return NflLocation((row.get("location") or "").strip())
    except ValueError:
        return None


def _score(row: Mapping[str, str]) -> ScheduleScore | None:
    """A completed game's score; None while either side's is blank."""
    away, home = row["away_score"].strip(), row["home_score"].strip()
    if not away or not home:
        return None
    return ScheduleScore(int(away), int(home))


def _published(stamp: bytes | None) -> datetime | None:
    """The release's ``last_updated`` (``2026-12-01 00:15:49 EST``) as a UTC instant; None when it can't be read."""
    if stamp is None:
        return None
    try:
        written = json.loads(stamp)["last_updated"]
        local = datetime.strptime(written.rsplit(" ", 1)[0], "%Y-%m-%d %H:%M:%S")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return local.replace(tzinfo=SCHEDULE_TIMEZONE).astimezone(timezone.utc)


class NflverseHttp:  # pragma: no cover - real network
    """Reads a release file from GitHub, following its redirect to the file's host."""

    def __init__(self, *, timeout: float = 30.0) -> None:
        self._timeout = timeout

    def get(self, url: str) -> bytes:
        from urllib.request import Request, urlopen

        with urlopen(Request(url, headers={"User-Agent": "omni-scoreboard"}), timeout=self._timeout) as response:
            body: bytes = response.read()
        return body


# --- the cache ----------------------------------------------------------------------------------------------------


class _Unreadable(Exception):
    """The cache isn't one this version can read."""


class ScheduleCache:
    """The last snapshot read, kept as compact JSON (the kept columns only, with the credit line), so a restart
    starts from it: read once at start, written atomically after each read."""

    def __init__(self, path: Path, *, log: Callable[[str], None] = log_line) -> None:
        self._path = path
        self._log = log

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> ScheduleSnapshot | None:
        """The snapshot the cache holds; None when there's none, or one it can't read (said once in the log)."""
        try:
            document = json.loads(self._path.read_text(encoding="utf-8"))
            return _from_document(document)
        except FileNotFoundError:
            return None
        except (OSError, _Unreadable, ValueError, KeyError, TypeError, AttributeError) as exc:
            self._log(f"nflverse: {self._path} is unreadable ({type(exc).__name__}: {exc}); reading the release anew")
            return None

    def save(self, snapshot: ScheduleSnapshot) -> bool:
        """Write ``snapshot``; whether it was written. A failure is logged and leaves the old file as it was."""
        written: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            handle, written = tempfile.mkstemp(dir=self._path.parent, prefix=f".{self._path.name}.", suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(_document(snapshot), out, separators=(",", ":"))
                out.write("\n")
            os.replace(written, self._path)
        except OSError as exc:
            self._log(f"nflverse: couldn't keep the schedule in {self._path}: {exc}")
            if written is not None:
                Path(written).unlink(missing_ok=True)
            return False
        return True


def _document(snapshot: ScheduleSnapshot) -> dict[str, Any]:
    return {
        "version": _CACHE_VERSION,
        "source": GAMES_URL,
        "attribution": ATTRIBUTION,
        "revision": snapshot.revision,
        "published": snapshot.published.isoformat() if snapshot.published is not None else None,
        "fetched": snapshot.fetched.isoformat(),
        "skipped": snapshot.skipped,
        "games": [
            [
                game.game_id,
                game.season,
                game.game_type.value,
                game.week,
                game.kickoff.isoformat(),
                game.away,
                game.home,
                *((game.score.away, game.score.home) if game.score is not None else (None, None)),
                game.location.value if game.location is not None else None,
            ]
            for game in snapshot.games
        ],
    }


def _from_document(document: Any) -> ScheduleSnapshot:
    if not isinstance(document, dict) or document.get("version") != _CACHE_VERSION:
        raise _Unreadable("not a schedule cache this version reads")
    published = document["published"]
    games = []
    for game_id, season, game_type, week, kickoff, away, home, away_score, home_score, location in document["games"]:
        score = ScheduleScore(away_score, home_score) if away_score is not None else None
        games.append(
            ScheduleGame(
                game_id=game_id,
                season=season,
                game_type=NflGameType(game_type),
                week=week,
                kickoff=datetime.fromisoformat(kickoff),
                away=away,
                home=home,
                score=score,
                location=NflLocation(location) if location is not None else None,
            )
        )
    return ScheduleSnapshot(
        games=tuple(games),
        revision=document["revision"],
        published=datetime.fromisoformat(published) if published is not None else None,
        fetched=datetime.fromisoformat(document["fetched"]),
        skipped=document["skipped"],
    )
