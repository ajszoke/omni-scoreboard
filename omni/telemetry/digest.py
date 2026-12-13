"""A day's digest: our own counts, pooled across what was mined for the day, guarded, and merged as more comes in.

NFLMeta's terms allow no standing copy, and the owner's rule (2026-12-13) holds that a durable, ordered trail that
could recover a game (its score, clock, spot, down, plays, timing or captions, in our words or the provider's, with
its ids or with ordinals) is such a copy. So what a miner keeps is counts alone: no team, game or play ids, no
times of day, no scores, nothing in order. A span (a break's length, a request's latency) is kept only as a count
in a bucket (`span_histogram`), and a quantity per read as one in a coarse bucket (`count_histogram`).

Each miner hands its counts to `pool`, which adds them to the day's digest of their kind,
``<root>/<kind>/<date>.json``, beside a short Markdown summary (`summary`). A day's digest pools every game and
every launch mined for that day, so no cell in it belongs to one game where the day had several. The folder mined
gets a marker (`MINED_FILE`) once its counts are in, so a folder the sweep couldn't delete isn't counted twice.

`check_digest` enforces the shape before anything is written: a schema, a kind, a date and a count of folders at
the top, and under ``counts`` only nested names the miner declared, with whole, non-negative counts at the leaves.
There is nowhere in a digest for a provider's words, an id, a time or a score to go. Its error names where the
offending entry sits, never the entry itself.
"""

from __future__ import annotations

import fcntl
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from enum import Enum
from pathlib import Path
from typing import Any

from omni.core.enum import StrEnumMixin

__all__ = [
    "BUCKETS",
    "MINED_FILE",
    "SCHEMA",
    "DigestKind",
    "DigestLeak",
    "check_digest",
    "count_histogram",
    "counted",
    "folder_day",
    "measures_of",
    "merge",
    "mined_into",
    "pool",
    "read_digest",
    "span_histogram",
    "summary",
]

SCHEMA = "omni-mined/2"
MINED_FILE = "MINED.json"  # in a folder mined: the digests its counts went into
_LOCK = ".lock"  # beside the kinds' folders: one miner at a time adds to a day
_TOP = frozenset({"schema", "kind", "date", "mined", "counts"})
_STATUS = re.compile(r"[1-5]\d{2}")  # an HTTP status, the one number a digest keeps as a name

# A span's buckets, in seconds: each holds the spans from its edge up to the next.
_SPAN_EDGES: tuple[tuple[float, str], ...] = (
    (0, "0-1s"),
    (1, "1-2s"),
    (2, "2-5s"),
    (5, "5-10s"),
    (10, "10-20s"),
    (20, "20-30s"),
    (30, "30-60s"),
    (60, "1-2m"),
    (120, "2-5m"),
    (300, "5-10m"),
    (600, "10-30m"),
    (1_800, "30-60m"),
    (3_600, "1h+"),
)
_EARLY = "minus "  # a span that runs backward (one thing came before the other) is bucketed by its size
# A count's buckets: each holds the counts from its edge up to the next.
_COUNT_EDGES: tuple[tuple[int, str], ...] = (
    (0, "0"),
    (1, "1"),
    (2, "2-4"),
    (5, "5-9"),
    (10, "10-24"),
    (25, "25-49"),
    (50, "50-99"),
    (100, "100+"),
)
BUCKETS = frozenset(
    {
        *(label for _, label in _SPAN_EDGES),
        *(_EARLY + label for _, label in _SPAN_EDGES),
        *(label for _, label in _COUNT_EDGES),
    }
)


class DigestKind(StrEnumMixin, str, Enum):
    """What a day's digest pools, by what it was mined from."""

    NFLMETA_RECORDINGS = "nflmeta recordings"
    NFL_RUNNER_LOGS = "nfl runner logs"
    SHARED_APP_LOGS = "shared app logs"

    @property
    def folder(self) -> str:
        """The folder its days' digests go in, under the telemetry root."""
        return _FOLDERS[self]


_FOLDERS = {
    DigestKind.NFLMETA_RECORDINGS: "nflmeta",
    DigestKind.NFL_RUNNER_LOGS: "nfl-runner",
    DigestKind.SHARED_APP_LOGS: "shared-app",
}


class DigestLeak(ValueError):
    """A digest holding something that isn't ours to keep: a name off its list, or anything but a count."""


# --- counting ----------------------------------------------------------------------------------------------------


def _bucket(value: float, edges: Sequence[tuple[float, str]]) -> str:
    return next(label for edge, label in reversed(edges) if value >= edge)


def span_histogram(spans: Iterable[float]) -> dict[str, int]:
    """Spans in seconds, counted by bucket; a negative span by its size, marked ``minus``."""
    counts = Counter((_EARLY if span < 0 else "") + _bucket(abs(span), _SPAN_EDGES) for span in spans)
    return dict(sorted(counts.items()))


def count_histogram(values: Iterable[int]) -> dict[str, int]:
    """Whole quantities (rows per read, say), counted by bucket."""
    return dict(sorted(Counter(_bucket(value, _COUNT_EDGES) for value in values).items()))


def counted(names: Iterable[str]) -> dict[str, int]:
    """How many times each name comes up, by name."""
    return dict(sorted(Counter(names).items()))


def merge(into: Mapping[str, Any], more: Mapping[str, Any]) -> dict[str, Any]:
    """Two tallies added up, name by name: counts summed, nested tallies merged."""
    merged: dict[str, Any] = dict(into)
    for name, value in more.items():
        if name not in merged:
            merged[name] = value
        elif isinstance(value, Mapping) and isinstance(merged[name], Mapping):
            merged[name] = merge(merged[name], value)
        elif isinstance(value, int) and isinstance(merged[name], int):
            merged[name] = merged[name] + value
        else:
            raise DigestLeak(f"{name} is a count on one side and a tally on the other")
    return dict(sorted(merged.items()))


def measures_of(*enums: type[Enum], names: Iterable[str] = ()) -> frozenset[str]:
    """The names a digest's counts may use: ``names``, the values of ``enums``, and the buckets."""
    declared = {*names, *BUCKETS}
    for enum in enums:
        declared.update(str(member.value) for member in enum)
    return frozenset(declared)


def folder_day(folder: Path, otherwise: date) -> date:
    """The day a folder is named for (``2026-11-19-NYJ-NE``, ``2026-12-13T200000Z``), or ``otherwise``."""
    try:
        return date.fromisoformat(folder.name[:10])
    except ValueError:
        return otherwise


# --- the guard ---------------------------------------------------------------------------------------------------


def check_digest(digest: Mapping[str, Any], *, measures: frozenset[str]) -> None:
    """Raise `DigestLeak` unless ``digest`` is a day's digest of counts under names from ``measures``."""
    if not isinstance(digest, Mapping) or set(digest) != _TOP:
        raise DigestLeak("a digest holds a schema, a kind, a date, a count of folders and its counts")
    if digest["schema"] != SCHEMA:
        raise DigestLeak("the digest's schema isn't this one")
    if digest["kind"] not in {kind.value for kind in DigestKind}:
        raise DigestLeak("the digest's kind isn't one of ours")
    if not isinstance(digest["date"], str) or not _is_date(digest["date"]):
        raise DigestLeak("the digest's date isn't a date")
    if not _is_count(digest["mined"]):
        raise DigestLeak("the digest's count of folders isn't a count")
    _check(digest["counts"], "counts", measures)


def _check(value: Any, where: str, measures: frozenset[str]) -> None:
    if not isinstance(value, Mapping):
        raise DigestLeak(f"{where} isn't a tally")
    for name, inner in value.items():
        if not isinstance(name, str) or (name not in measures and _STATUS.fullmatch(name) is None):
            raise DigestLeak(f"a name in {where} isn't a declared measure")
        if isinstance(inner, Mapping):
            _check(inner, f"{where}.{name}", measures)
        elif not _is_count(inner):
            raise DigestLeak(f"the value at {where}.{name} isn't a count")


def _is_count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _is_date(text: str) -> bool:
    try:
        return date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


# --- the day's digest --------------------------------------------------------------------------------------------


def read_digest(path: Path, *, measures: frozenset[str]) -> dict[str, Any]:
    """The digest at ``path``, checked; `DigestLeak` for one that isn't a digest of ours."""
    try:
        digest = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise DigestLeak("the digest isn't JSON") from None
    check_digest(digest, measures=measures)
    return dict(digest)


@contextmanager
def _locked(root: Path) -> Iterator[None]:
    """One miner at a time, across processes, adds to the digests under ``root``."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / _LOCK).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def mined_into(folder: Path, root: Path) -> list[Path] | None:
    """The digests ``folder``'s counts went into, by its marker; None when it hasn't been mined."""
    marker = folder / MINED_FILE
    if not marker.is_file():
        return None
    try:
        named = json.loads(marker.read_text(encoding="utf-8"))["digests"]
    except (ValueError, KeyError, TypeError):
        return []  # a marker, however garbled, says the counts are in
    return [root / name for name in named if isinstance(name, str)]


def pool(
    folder: Path,
    root: Path,
    tallies: Sequence[tuple[DigestKind, date, Mapping[str, Any]]],
    *,
    measures: frozenset[str],
) -> list[Path]:
    """Add each of ``folder``'s tallies to its day's digest under ``root``, then mark ``folder`` mined: the
    digests' paths. A folder already marked adds nothing again. Each tally is checked before any is added."""
    for kind, day, tally in tallies:
        check_digest(_digest(kind, day, 1, tally), measures=measures)
    with _locked(root):
        done = mined_into(folder, root)
        if done is not None:
            return done
        paths = [_add(root, kind, day, tally, measures) for kind, day, tally in tallies]
        names = sorted({path.relative_to(root).as_posix() for path in paths})
        (folder / MINED_FILE).write_text(json.dumps({"schema": SCHEMA, "digests": names}) + "\n", encoding="utf-8")
    return paths


def _digest(kind: DigestKind, day: date, mined: int, counts: Mapping[str, Any]) -> dict[str, Any]:
    return {"schema": SCHEMA, "kind": kind.value, "date": day.isoformat(), "mined": mined, "counts": dict(counts)}


def _add(root: Path, kind: DigestKind, day: date, tally: Mapping[str, Any], measures: frozenset[str]) -> Path:
    """Add ``tally`` to the day's digest of ``kind``, written whole: the summary, then the JSON through a temporary
    file, so a digest on disk always has its summary."""
    path = root / kind.folder / f"{day.isoformat()}.json"
    mined, counts = 1, dict(tally)
    if path.exists():
        kept = read_digest(path, measures=measures)
        if kept["kind"] != kind.value or kept["date"] != day.isoformat():
            raise DigestLeak("the day's digest is of another kind or day")
        mined, counts = kept["mined"] + 1, merge(kept["counts"], tally)
    digest = _digest(kind, day, mined, counts)
    check_digest(digest, measures=measures)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".md").write_text(summary(digest), encoding="utf-8")
    partial = path.with_suffix(".json.partial")
    partial.write_text(json.dumps(digest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    partial.replace(path)
    return path


# --- the summary -------------------------------------------------------------------------------------------------


def summary(digest: Mapping[str, Any]) -> str:
    """A short Markdown summary of a day's digest, for a person; it holds nothing the digest doesn't, in an order
    that doesn't depend on the digest's, so the summary can be checked against it."""
    lines = [
        f"# {digest['kind'].capitalize()}, {digest['date']}",
        "",
        f"Our own counts, pooled across the {digest['mined']} folders mined for the day: no ids, no times of day, no"
        " scores, nothing in order. A span is counted in its bucket.",
    ]
    for section, value in sorted(digest["counts"].items()):
        lines += ["", f"## {section}", ""]
        if isinstance(value, Mapping):
            lines += [f"- {name}: {_inline(inner)}" for name, inner in sorted(value.items())]
        else:
            lines.append(f"- {value}")
    return "\n".join(lines) + "\n"


def _inline(value: Any) -> str:
    if not isinstance(value, Mapping):
        return str(value)
    if not value:
        return "none"
    return ", ".join(f"{name} {_nested(inner)}" for name, inner in sorted(value.items()))


def _nested(value: Any) -> str:
    return f"({_inline(value)})" if isinstance(value, Mapping) else str(value)
