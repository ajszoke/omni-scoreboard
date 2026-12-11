"""Keeping each live NBA game's foul count between runs, so a restart doesn't blank the lanes' fouls for the period.

`FoulsFile` is a small JSON file under the board's state directory (`--state-dir`, beside the quota usage): for each
game, what its count needs to be taken up again (`omni.app.nba_fouls.TallyState`), the per-player fouls it counts
against and nothing else from the feed. BALLDONTLIE's terms allow keeping it.

- **Writes are atomic:** the new file is written beside the old one and moved over it, so a crash mid-write leaves
  the old file whole. `FoulKeeper` writes at most once every `SAVE_EVERY`, and at shutdown. A count a few seconds
  behind loses nothing: the read after the restart is checked against it, and the fouls since counted from there.
- **Bounded:** only the games the pipeline holds live, each dropped once it's over or off the slate; and what the last
  run left, each game's until the pipeline takes it or it's past `RESUME_WITHIN`, when it could no longer be taken up.
- **An unreadable file** is ignored with a line in the log, every game's count starting afresh as it would without
  one; the next write replaces it.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from omni.app.nba_fouls import RESUME_WITHIN, TallyState
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import League
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.log_line import log_line
from omni.domain.basketball import BySide, GameClock
from omni.domain.basketball_reads import PlayerKey

__all__ = ["FOULS_FILE", "SAVE_EVERY", "SCHEMA", "FoulKeeper", "FoulsFile"]

SCHEMA = "omni-nba-fouls/1"
FOULS_FILE = "nba-fouls.json"
SAVE_EVERY = timedelta(seconds=5)  # the counts are written at most this often, and at shutdown


class _Unreadable(ValueError):
    """The file isn't one this version can read."""


class FoulsFile:
    """The kept counts' file: read once at start, written atomically after."""

    def __init__(
        self,
        path: Path,
        *,
        log: Callable[[str], None] = log_line,
        replace: Callable[[str, Path], None] = os.replace,
    ) -> None:
        self._path = path
        self._log = log
        self._replace = replace  # moves the written file over the old one
        self._failing = False  # the last write failed: said once, until one works again

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> dict[LeagueScopedId, TallyState]:
        """Each game's kept count; nothing when there's no file, or one that can't be read (said in the log)."""
        try:
            return _tallies(json.loads(self._path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            self._log(f"nba fouls: {self._path} is unreadable ({type(exc).__name__}: {exc}); counting afresh")
            return {}

    def save(self, tallies: Mapping[LeagueScopedId, TallyState]) -> bool:
        """Write ``tallies``; whether it was written. A failure leaves the old file as it was, and is logged unless the
        write before it failed too."""
        written: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            handle, written = tempfile.mkstemp(dir=self._path.parent, prefix=f".{self._path.name}.", suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(_document(tallies), out, separators=(",", ":"))
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
            self._replace(written, self._path)
        except OSError as exc:
            if not self._failing:
                self._log(f"nba fouls: couldn't keep the counts in {self._path}: {exc}")
            self._failing = True
            if written is not None:
                Path(written).unlink(missing_ok=True)
            return False
        self._failing = False
        return True


class FoulKeeper:
    """Each live NBA game's foul count, kept in a `FoulsFile` for the next run: the pipeline takes a game's kept count
    as it starts carding it, and hands every live game's back after each pass. Safe from any thread: the pipeline
    keeps from its refresh, and the app flushes from its own as it stops."""

    def __init__(
        self, file: FoulsFile, *, save_every: timedelta = SAVE_EVERY, within: timedelta = RESUME_WITHIN
    ) -> None:
        self._file = file
        self._save_every = save_every
        self._within = within
        self._lock = threading.Lock()
        self._left = file.load()  # what the last run left: each game's until it's taken, or too old to take up
        self._kept: dict[LeagueScopedId, TallyState] = {}  # the live games' counts, as last handed over
        self._written = dict(self._left)  # what the file holds
        self._saved_at: MonotonicTime | None = None

    def take(self, game: LeagueScopedId) -> TallyState | None:
        """The count the last run left for ``game``, if any: handed over once."""
        with self._lock:
            return self._left.pop(game, None)

    def keep(self, tallies: Mapping[LeagueScopedId, TallyState], at: ClockReading) -> None:
        """Every live game's count as of ``at``, in place of the last; written if the file's would change, at most once
        every `save_every`."""
        with self._lock:
            self._kept = dict(tallies)
            self._save(at, force=False)

    def flush(self, at: ClockReading) -> None:
        """At shutdown: write the counts last handed over now, if the file's would change."""
        with self._lock:
            self._save(at, force=True)

    def _save(self, at: ClockReading, *, force: bool) -> None:
        self._left = {game: kept for game, kept in self._left.items() if kept.recent(at.utc, self._within)}
        tallies = {**self._left, **self._kept}
        due = self._saved_at is None or at.monotonic.since(self._saved_at) >= self._save_every
        if tallies == self._written or not (force or due):
            return
        self._saved_at = at.monotonic  # a failed write is tried again once the wait is out, not at every pass
        if self._file.save(tallies):
            self._written = tallies


def _document(tallies: Mapping[LeagueScopedId, TallyState]) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "games": [
            {
                "game": str(game),
                "read_at": kept.read_at.isoformat(),
                "period": kept.period,
                "clock": kept.clock.tenths if kept.clock is not None else None,
                "whole_from": kept.whole_from,
                "counts": [[period, fouls.away, fouls.home] for period, fouls in kept.counts],
                "fouls": [[player.value, fouls] for player, fouls in kept.fouls],
            }
            for game, kept in sorted(tallies.items(), key=lambda item: str(item[0]))
        ],
    }


def _tallies(document: Any) -> dict[LeagueScopedId, TallyState]:
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        raise _Unreadable(f"not a {SCHEMA} file")
    tallies: dict[LeagueScopedId, TallyState] = {}
    for entry in document["games"]:
        clock = entry["clock"]
        tallies[_game(entry["game"])] = TallyState(
            whole_from=_count(entry["whole_from"]),
            counts=tuple(
                (_count(period), BySide(_count(away), _count(home))) for period, away, home in entry["counts"]
            ),
            fouls=tuple((PlayerKey(_count(player)), _count(fouls)) for player, fouls in entry["fouls"]),
            period=_count(entry["period"]),
            clock=GameClock(_count(clock)) if clock is not None else None,
            read_at=datetime.fromisoformat(entry["read_at"]),
        )
    return tallies


def _game(text: Any) -> LeagueScopedId:
    """A game's id from its written form, ``league:source:raw``."""
    if not isinstance(text, str):
        raise TypeError("a game is named by its id")
    league, source, raw = text.split(":", 2)
    return LeagueScopedId(League(league), SourceRef(source), raw)


def _count(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("a count is a whole number")
    return value
