"""BALLDONTLIE's answers as they're recorded: one format for the standalone recorder (`tools/balldontlie_record.py`)
and the shared board's own recording, so the same replay reads either.

**A record** is one answer, one JSON line (`answer_record`): when it arrived (``received_at``, UTC to the millisecond,
and ``monotonic``, the reader's monotonic clock in seconds), how long it took (``took_s``), its ``status``, its
``headers`` (`kept_headers`: the answer's own date, rate-limit, cache and tag headers; never a request's, so never
the key), and the ``query`` it answered (the path and query as asked, a page's cursor included). Then, by what it
read (`RecordedRead`):

- **a slate** (``/v1/games?dates[]=``, ``games.jsonl``): ``body``, the answer as sent;
- **a page of the players' lines** (``/v1/stats``, ``stats.jsonl``): the page's ``meta``, how many ``rows`` it held,
  the rows ``changed`` since the reader last saw them (in any field but the ``game``; each row as sent), the
  ``game_ids`` asked for, and ``views``, each game's ``game`` object as the page's last row of it had it: the period
  and clock the lines are read at, kept even when no counter moved;
- **a page of a season's games** (``/v1/games?seasons[]=``, ``season.jsonl``, the board's alone): ``body``;
- anything else (``other.jsonl``): ``body``.

A body that isn't JSON is kept as its first 400 characters.

**The board's recording** (`RecordingBdl`, through `NightFolders`): the shared app records every answer its NBA source
gets from BALLDONTLIE as it arrives, and asks nothing more. It writes a folder a night under its root, named for the
US Eastern date BALLDONTLIE files the games under, as the recorder's folders are, so a game that runs past midnight
stays in its night. A slate goes in its date's folder, a page of lines in its games' (the earliest of their dates, as
the slate filed them), and a season's page in today's. The board's root sits beside the recorder's nights, so the two
can record the same night without touching each other's files. Each folder is stamped as a BALLDONTLIE recording when
it's made (`omni.providers.rights.stamp_recording`): its terms allow keeping it.

**Packing.** Once a night's date is two days past, nothing reads it again: `NightFolders.pack` gzips each of its files
(``games.jsonl`` to ``games.jsonl.gz``), adding a member to a file already packed, so a late line is never lost.
`read_records` reads one file of a folder, packed, plain or both, in the order it was written.

**Failures.** A recording that fails to write (a full disk, a folder it can't make) is off for the rest of the run,
and says so once. The board keeps every answer it got; recording never costs it a read.
"""

from __future__ import annotations

import gzip
import json
import shutil
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from omni.core.clock import Clock
from omni.core.enum import StrEnumMixin
from omni.core.log_line import log_line
from omni.core.time import local_date
from omni.providers.balldontlie import BdlAnswer, BdlFetch, BdlQuery
from omni.providers.rights import DataSource, stamp_recording

__all__ = [
    "KEPT_HEADERS",
    "LinesSeen",
    "NightFolders",
    "RecordedRead",
    "RecordingBdl",
    "answer_record",
    "instant_text",
    "kept_headers",
    "query_text",
    "read_records",
    "stat_views",
]

_EASTERN = ZoneInfo("America/New_York")  # BALLDONTLIE files each game under its US Eastern date
# The answer's headers a record keeps: its date, its rate-limit window, what a cache said, and its tag.
KEPT_HEADERS = ("ratelimit", "rate-limit", "retry-after", "cache", "age", "date", "etag", "last-modified", "cf-ray")
_NEVER_KEPT = ("auth", "cookie", "key", "token")  # a header that could carry a credential, whatever else it names
_TEXT_KEPT = 400  # a body that isn't JSON keeps this many characters
_PACKED = ".gz"
_PACKING = ".packing"  # a plain file being packed: its lines go into the packed file next
_DONE_AFTER = timedelta(days=1)  # a night is read up to the day after its date (a late game, its lines)


class RecordedRead(StrEnumMixin, str, Enum):
    """What an answer read, which names the night's file it's recorded in."""

    SLATE = "games"
    LINES = "stats"
    SEASON = "season"
    OTHER = "other"

    @property
    def file(self) -> str:
        return f"{self.value}.jsonl"

    @classmethod
    def of(cls, path: str, query: BdlQuery) -> RecordedRead:
        names = {name for name, _ in query}
        if path == "/v1/stats":
            return cls.LINES
        if path == "/v1/games" and "seasons[]" in names:
            return cls.SEASON
        if path == "/v1/games" and "dates[]" in names:
            return cls.SLATE
        return cls.OTHER


def kept_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """The headers of an answer a record keeps, names lowercased: never one whose name could carry a credential."""
    kept: dict[str, str] = {}
    for name, value in headers.items():
        lowered = name.lower()
        if any(part in lowered for part in _NEVER_KEPT):
            continue
        if any(part in lowered for part in KEPT_HEADERS):
            kept[lowered] = value
    return kept


def instant_text(moment: datetime) -> str:
    """An instant as a record writes it: UTC to the millisecond, ``2026-11-19T01:23:47.698Z``."""
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def query_text(path: str, query: BdlQuery) -> str:
    """A request as a record names it: its path and query, ``/v1/games?dates[]=2026-11-18&per_page=100``."""
    return f"{path}?{urlencode(query, safe='[]')}" if query else path


def answer_record(
    *, received: datetime, monotonic: float, took: float, status: int, headers: Mapping[str, str], query: str
) -> dict[str, Any]:
    """The fields every record starts with: when the answer arrived, how long it took, its status, the headers it
    keeps, and what it answered."""
    return {
        "received_at": instant_text(received),
        "monotonic": round(monotonic, 3),
        "took_s": round(took, 3),
        "status": status,
        "headers": kept_headers(headers),
        "query": query,
    }


def stat_views(rows: Iterable[Any]) -> list[Any]:
    """Each game's ``game`` object in a page of lines, as the page's last row of it had it, in the order the games
    first appear."""
    views: dict[Any, Any] = {}
    for row in rows:
        game = row.get("game") if isinstance(row, dict) else None
        if isinstance(game, dict):
            views[game.get("id")] = game
    return list(views.values())


class LinesSeen:
    """The stat rows a reader has written, by each row's ``id``, to tell which of a page's rows changed since: a row
    changed when any field but its ``game`` differs from the last written."""

    def __init__(self) -> None:
        self._rows: dict[Any, dict[str, Any]] = {}

    def changed(self, rows: Iterable[Any]) -> list[Any]:
        """The rows that changed, each as sent, noting them as written."""
        changed: list[Any] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            comparable = {name: value for name, value in row.items() if name != "game"}
            if self._rows.get(row.get("id")) == comparable:
                continue
            self._rows[row.get("id")] = comparable
            changed.append(row)
        return changed


def read_records(folder: Path, file: str) -> Iterator[dict[str, Any]]:
    """One file's records in a recording folder, in the order they were written: its packed lines, then any being
    packed, then its plain ones. A line torn by a crash mid-write is passed over."""
    for path in (folder / f"{file}{_PACKED}", folder / f"{file}{_PACKING}", folder / file):
        if not path.is_file():
            continue
        with (
            gzip.open(path, "rt", encoding="utf-8") if path.suffix == _PACKED else path.open(encoding="utf-8")
        ) as lines:
            for line in lines:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue


class NightFolders:
    """The board's recording: a folder a night under ``root``, named for the US Eastern date, each stamped as a
    BALLDONTLIE recording when it's made. Safe from any thread: each record is one line, appended whole."""

    def __init__(self, root: Path, clock: Clock, *, log: Callable[[str], None] = log_line) -> None:
        self._root = root
        self._clock = clock
        self._log = log
        self._lock = threading.Lock()
        self._stamped: set[date] = set()
        self._off = False

    @property
    def root(self) -> Path:
        return self._root

    @property
    def recording(self) -> bool:
        """Whether records are still written: until one fails to."""
        return not self._off

    def today(self) -> date:
        """The US Eastern date now, the night a read with no date of its own goes in."""
        return local_date(self._clock.now(), _EASTERN)

    def folder(self, day: date) -> Path:
        return self._root / day.isoformat()

    def append(self, day: date, file: str, record: Mapping[str, Any]) -> None:
        """Write ``record`` as a line of ``file`` in ``day``'s folder, making and stamping the folder first."""
        line = json.dumps(record, separators=(",", ":")) + "\n"
        with self._lock:
            if self._off:
                return
            try:
                folder = self.folder(day)
                if day not in self._stamped:
                    stamp_recording(folder, DataSource.BALLDONTLIE, self._clock.now())
                    self._stamped.add(day)
                with (folder / file).open("a", encoding="utf-8") as handle:
                    handle.write(line)
            except (OSError, ValueError) as exc:
                self._stop(exc)

    def stop(self, exc: BaseException) -> None:
        """Turn the recording off for the rest of the run, after a failure, saying so once."""
        with self._lock:
            self._stop(exc)

    def _stop(self, exc: BaseException) -> None:
        if not self._off:
            self._off = True
            self._log(f"nba recording: off for the rest of the run ({type(exc).__name__}: {exc})")

    def pack(self) -> tuple[Path, ...]:
        """Gzip every file of each night whose date is two days past, and say which nights; the folders packed. A
        night that fails to pack is said so, and tried again at the next pack."""
        if not self._root.is_dir():
            return ()
        done_before = self.today() - _DONE_AFTER
        packed: list[Path] = []
        for folder in sorted(self._root.iterdir()):
            day = _night(folder)
            if day is None or day >= done_before:
                continue
            try:
                files = self._pack(folder)
            except OSError as exc:
                self._log(
                    f"nba recording: couldn't pack {folder} ({type(exc).__name__}: {exc}); the next pack tries again"
                )
                continue
            if files:
                packed.append(folder)
                self._log(f"nba recording: packed {folder} ({files} files)")
        return tuple(packed)

    def _pack(self, folder: Path) -> int:
        """Pack one night's files, each plain file's lines added to its packed one; how many files it packed."""
        names = {path.name.removesuffix(_PACKING) for path in folder.glob(f"*.jsonl{_PACKING}")}
        names |= {path.name for path in folder.glob("*.jsonl")}
        for name in sorted(names):
            plain, packing = folder / name, folder / f"{name}{_PACKING}"
            if packing.is_file():  # left by a pack cut short: its lines come before the plain file's
                _gzip_into(packing, folder / f"{name}{_PACKED}")
            with self._lock:  # a line written now goes to a fresh plain file, for the next pack
                if not plain.is_file():
                    continue
                plain.rename(packing)
            _gzip_into(packing, folder / f"{name}{_PACKED}")
        return len(names)


def _gzip_into(source: Path, packed: Path) -> None:
    """Add ``source``'s lines to ``packed`` as a gzip member of its own, then remove ``source``. The packed file is
    replaced whole, so a crash leaves it as it was; one in the instant between the two steps leaves ``source`` to be
    packed again, its lines then in twice."""
    partial = packed.with_name(f"{packed.name}.tmp")
    with partial.open("wb") as out:
        if packed.is_file():
            with packed.open("rb") as before:
                shutil.copyfileobj(before, out)
        with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as member, source.open("rb") as lines:
            shutil.copyfileobj(lines, member)
    partial.replace(packed)
    source.unlink()


def _night(folder: Path) -> date | None:
    """The date a night's folder is named for; None for anything else."""
    if not folder.is_dir() or folder.is_symlink():
        return None
    try:
        day = date.fromisoformat(folder.name)
    except ValueError:
        return None
    return day if day.isoformat() == folder.name else None


class RecordingBdl:
    """BALLDONTLIE's fetch, each answer it gets recorded in its night's folder as it arrives (`NightFolders`), in the
    recorder's format. A request that got no answer raises as it did, and records nothing. The answer is handed on
    as it came, whatever the recording made of it."""

    def __init__(self, fetch: BdlFetch, folders: NightFolders, clock: Clock) -> None:
        self._fetch = fetch
        self._folders = folders
        self._clock = clock
        self._lock = threading.Lock()  # the lines seen and the games' dates, shared by the poller's workers
        self._seen = LinesSeen()
        self._dates: dict[int, date] = {}  # each game's date, as a slate filed it

    def __call__(self, path: str, query: BdlQuery) -> BdlAnswer:
        started = self._clock.monotonic()
        answer = self._fetch(path, query)
        arrived = self._clock.read()
        if self._folders.recording:
            try:
                self._record(path, query, answer, arrived.utc, arrived.monotonic.seconds, started.seconds)
            except Exception as exc:  # recording never costs the board an answer
                self._folders.stop(exc)
        return answer

    def _record(
        self, path: str, query: BdlQuery, answer: BdlAnswer, received: datetime, monotonic: float, started: float
    ) -> None:
        kind = RecordedRead.of(path, query)
        body = _parsed(answer.body)
        record = answer_record(
            received=received,
            monotonic=monotonic,
            took=monotonic - started,
            status=answer.status,
            headers=answer.headers,
            query=query_text(path, query),
        )
        rows = _rows(body) if answer.status == 200 else []
        with self._lock:
            day = self._folders.today()
            if kind is RecordedRead.LINES:
                games = [int(value) for name, value in query if name == "game_ids[]" and value.isdigit()]
                day = min((self._dates[game] for game in games if game in self._dates), default=day)
                record["meta"] = body.get("meta") if isinstance(body, dict) else None
                record["rows"] = len(rows)
                record["changed"] = self._seen.changed(rows)
                record["game_ids"] = games
                record["views"] = stat_views(rows)
            else:
                if kind is RecordedRead.SLATE:
                    day = _asked_date(query) or day
                    self._dates.update(_filed(rows))
                record["body"] = body
            self._folders.append(day, kind.file, record)


def _parsed(text: str) -> Any:
    """A body as JSON, or, when it isn't, its first characters."""
    try:
        return json.loads(text)
    except ValueError:
        return text[:_TEXT_KEPT]


def _rows(body: Any) -> list[dict[str, Any]]:
    """The rows of an answer's ``data``."""
    data = body.get("data") if isinstance(body, dict) else None
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def _asked_date(query: BdlQuery) -> date | None:
    """The date a slate read asked for."""
    asked = dict(query).get("dates[]", "")
    try:
        return date.fromisoformat(asked)
    except ValueError:
        return None


def _filed(rows: Iterable[Mapping[str, Any]]) -> dict[int, date]:
    """Each game's date, as its slate row files it."""
    filed: dict[int, date] = {}
    for row in rows:
        game, day = row.get("id"), row.get("date")
        if isinstance(game, int) and isinstance(day, str):
            try:
                filed[game] = date.fromisoformat(day[:10])
            except ValueError:
                continue
    return filed
