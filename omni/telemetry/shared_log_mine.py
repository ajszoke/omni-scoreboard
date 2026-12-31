"""Mine the shared app's log into our own counts, a tally per day, keeping none of its lines.

The shared app (``python -m omni.app``) logs every refresh and every change on the board, one line each, and its
lines name NFLMeta's games and plays by NFLMeta's ids, with the time of day: read in order, they retell a game.
Under the owner's rule that's a copy of NFLMeta's data, so the log lives only in a folder stamped to expire with
NFLMeta's recordings (`omni.app.app_log`), and what outlives it is counts.

`mine_app_log` reads each line by its first words alone and counts:
- **lines** by kind (`AppLineKind`), the log's bytes, and the whole hours it ran;
- **cards** put up, by league and by why the queue chose them; taken down and dropped, by why; and how long each
  aired, in buckets;
- **decisions**: base turns by why, leases by event, frames by kind, interruptions by why, board notes by kind,
  cards that left unseen by why, and the shadow's lines by kind;
- **refreshes** by the source's health, and how long each took, in buckets;
- **feed notes** among a refresh's dropped lines, by kind, and the rest of those lines;
- **fields**: a live football card's field basis changing, by what became of the scoreboard's down line, the checks
  it failed and the score that left it behind; and by what the plays inferred (a kickoff, set aside or not, the snap
  after a kickoff, a spot from a kick, a try), the kickoffs by reason and the tries by kind
  (`omni.domain.football_basis`);
- **try lines**: each touchdown's try once it settled, under the kind it turned out to be (`TryOutcome`): how many,
  what told their kinds (`TryTold`), and the down lines the scoreboard showed while they were owed, part by part (what
  became of the line, `LineBasis`, then each `TryPart`), by class: in how many answers (``answers``), and in how many
  of the tries at all (``tries_with``).

Every name it keeps is one of our enums' values or a word of its own; nothing of a line is copied, so no id, card,
time of day, score or provider word reaches the day's digest (`build/telemetry/shared-app/<date>.json`, the day its
folder opened, pooled across every folder opened that day: `omni.telemetry.digest`).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from omni.app.app_log import APP_LOG_FILE
from omni.core.enum import League, StrEnumMixin
from omni.domain.football_basis import (
    KickoffReason,
    LineBasis,
    LineGap,
    PlaysBasis,
    ScorePosting,
    TryBall,
    TryDown,
    TryKind,
    TryOutcome,
    TryPart,
    TryTold,
    TryWords,
    TryYards,
)
from omni.providers.nflmeta import FeedNoteKind
from omni.providers.rights import RetentionStamp
from omni.queue.scheduler import MissReason, SelectionReason
from omni.telemetry.digest import DigestKind, folder_day, measures_of, mined_into, pool, span_histogram
from omni.tower.board import BoardNote, FrameKind, SourceHealth
from omni.tower.decisions import BaseReason, LeaseEvent
from omni.tower.interruption import InterruptionReason
from omni.tower.lane import EndReason

__all__ = ["MEASURES", "AppLineKind", "mine_app_log", "mine_lines"]


class AppLineKind(StrEnumMixin, str, Enum):
    """What a line of the shared app's log is, by its first words."""

    VERSIONS = "versions"
    CONFIG = "config"
    REFRESH = "refresh"
    REFRESH_FAILED = "refresh failed"
    LEAGUE_QUOTA = "league quota"
    DROPPED = "dropped"
    UNSEEN = "unseen"
    FINAL = "final"
    CORRECTED = "corrected"
    UNCONFIRMED = "unconfirmed"
    FIELD = "field"
    TRY = "try"
    NOTE = "note"
    PAINT_FAILED = "paint failed"
    PAINT_RECOVERED = "paint recovered"
    STALE = "stale"
    INTERRUPTED = "interrupted"
    RESUMED = "resumed"
    ENDED = "ended"
    FRAME = "frame"
    UP = "up"
    DOWN = "down"
    DROP = "drop"
    BASE = "base"
    PROMOTION = "promotion"
    WAIT = "wait"
    UNSPENT = "unspent"
    LEASE = "lease"
    GUEST = "guest"
    YIELD = "yield"
    CARD = "card"
    CAP = "cap"
    RZ = "rz"
    CLAMP = "clamp"
    SHADOW = "shadow"
    APP = "omni.app"
    EXPIRY = "expiry"
    DISPLAY = "display"
    QUOTA = "quota"
    NFLVERSE = "nflverse"
    NBA_FOULS = "nba fouls"
    TRACEBACK = "traceback"
    OTHER = "other"


# A trace line's time: its date, time of day and offset from UTC (`omni.core.log_line.log_time`), or the time of day
# alone in a log written before lines were dated.
_CLOCK = r"(?:\d{4}-\d{2}-\d{2} )?\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2})?"
# A trace line: its word, its time, then the rest (the time is read past, never kept).
_STAMPED = re.compile(rf"(?P<word>[a-z]+) {_CLOCK}(?P<rest>[: ].*)")
_WORDS = {
    kind.value: kind
    for kind in (
        AppLineKind.REFRESH,
        AppLineKind.NOTE,
        AppLineKind.STALE,
        AppLineKind.INTERRUPTED,
        AppLineKind.RESUMED,
        AppLineKind.ENDED,
        AppLineKind.FRAME,
        AppLineKind.UP,
        AppLineKind.DOWN,
        AppLineKind.DROP,
        AppLineKind.BASE,
        AppLineKind.PROMOTION,
        AppLineKind.WAIT,
        AppLineKind.UNSPENT,
        AppLineKind.LEASE,
        AppLineKind.GUEST,
        AppLineKind.YIELD,
        AppLineKind.CARD,
        AppLineKind.CAP,
        AppLineKind.RZ,
        AppLineKind.CLAMP,
    )
}
# Lines known by how they start, in the order they're tried.
_PREFIXES = (
    ("versions: ", AppLineKind.VERSIONS),
    ("config ", AppLineKind.CONFIG),
    ("refresh failed: ", AppLineKind.REFRESH_FAILED),
    ("  dropped: ", AppLineKind.DROPPED),
    ("  unseen: ", AppLineKind.UNSEEN),
    ("  final: ", AppLineKind.FINAL),
    ("  corrected: ", AppLineKind.CORRECTED),
    ("  unconfirmed: ", AppLineKind.UNCONFIRMED),
    ("  field: ", AppLineKind.FIELD),
    ("  try: ", AppLineKind.TRY),
    ("shadow ", AppLineKind.SHADOW),
    ("omni.app: ", AppLineKind.APP),
    ("expiry", AppLineKind.EXPIRY),
    ("display: ", AppLineKind.DISPLAY),
    ("quota: ", AppLineKind.QUOTA),
    ("nflverse: ", AppLineKind.NFLVERSE),
    ("nba fouls: ", AppLineKind.NBA_FOULS),
    ("paint failed", AppLineKind.PAINT_FAILED),
    ("paint recovered", AppLineKind.PAINT_RECOVERED),
    ("Traceback (most recent call last):", AppLineKind.TRACEBACK),
)
_LEAGUE_QUOTA = re.compile(r"  [a-z]+ quota: .*")
_REFRESH = re.compile(r" in (?P<took>\d+(?:\.\d+)?)s: source (?P<health>[a-z]+)\b.*")
_CARD = re.compile(r": (?P<card>\S+)(?: \((?P<why>[^,()]*)(?:, (?P<aired>\d+(?:\.\d+)?)s)?\))?(?: \|.*)?")
_BASE = re.compile(r" \S+: \S+ \((?P<why>[^()]*)\).*")
_FIRST = re.compile(r": (?P<first>[a-z_]+)\b.*")  # a lease's event, a frame's kind
_UNSEEN = re.compile(r"  unseen: \S+ \((?P<why>[^()]*)\)")
_NOTED = re.compile(r"  dropped: \S+: (?P<rest>.*)")
_TIMES = re.compile(r" x(?P<times>\d+)(?::.*)?")
# A field line: the card, what became of its down line (and why), then what the plays inferred (and why).
_FIELD = re.compile(
    r"  field: \S+ (?P<line>[a-z ]+?)(?: \((?P<why>[^()]*)\))?(?: \| (?P<plays>[a-z ]+?)(?: \((?P<reason>[^()]*)\))?)?"
)
# What a plays part's reason counts under, by what the plays inferred.
_REASONS: dict[str, tuple[str, type[Enum]]] = {
    PlaysBasis.KICKOFF.value: ("kickoffs", KickoffReason),
    PlaysBasis.KICKOFF_SET_ASIDE.value: ("set_aside", KickoffReason),
    PlaysBasis.TRY.value: ("tries", TryKind),
}
# A try line: the card, the kind the try turned out to be (and what told it), then each down line seen while it was
# owed, with how many answers showed it: ``left behind x2; taken: ball scorer, down given, ... words down x1``.
_TRY = re.compile(r"  try: \S+ (?P<kind>[a-z]+)(?: \((?P<told>[a-z]+)\))? \| (?P<seen>.+)")
_SEEN_LINE = re.compile(r"(?P<line>[a-z ]+?)(?:: (?P<parts>[a-z ,]+))? x(?P<times>\d+)")
_LINE = "line"  # what became of a down line seen while a try was owed
# What each part of such a line counts under: what became of it, then the parts it gives.
_TRY_PARTS: dict[str, type[Enum]] = {
    _LINE: LineBasis,
    TryPart.BALL.value: TryBall,
    TryPart.DOWN.value: TryDown,
    TryPart.DISTANCE.value: TryYards,
    TryPart.SPOT.value: TryYards,
    TryPart.WORDS.value: TryWords,
}
_NONE = "none"  # a card with no league, or a line with no reason
_OTHER = "other"  # a reason, or a word, of no kind we know

MEASURES = measures_of(
    AppLineKind,
    BaseReason,
    BoardNote,
    EndReason,
    FeedNoteKind,
    FrameKind,
    InterruptionReason,
    KickoffReason,
    League,
    LeaseEvent,
    LineBasis,
    LineGap,
    MissReason,
    PlaysBasis,
    ScorePosting,
    SelectionReason,
    SourceHealth,
    TryBall,
    TryDown,
    TryKind,
    TryOutcome,
    TryPart,
    TryTold,
    TryWords,
    TryYards,
    names=(
        _NONE,
        _OTHER,
        "lines",
        "bytes",
        "hours",
        "cards",
        "up_by_league",
        "up_by_reason",
        "down_by_reason",
        "dropped_by_reason",
        "aired",
        "decisions",
        "base_by_reason",
        "leases",
        "frames",
        "interruptions",
        "notes",
        "unseen",
        "shadow",
        "refreshes",
        "health",
        "took",
        "feed_notes",
        "dropped_other",
        "fields",
        "by_line",
        "gaps",
        "left_by",
        "by_plays",
        "kickoffs",
        "set_aside",
        "tries",
        "try_lines",
        "told",
        "answers",
        "tries_with",
        _LINE,
    ),
)


def _named(value: str | None, enum: type[Enum]) -> str:
    """``value`` as our enum's value, when it is one; else ``none`` or ``other``, never the text itself."""
    if value is None:
        return _NONE
    return value if value in {str(member.value) for member in enum} else _OTHER


def _kind(line: str) -> tuple[AppLineKind, str]:
    """A line's kind, and what follows a trace line's time (empty for any other line)."""
    stamped = _STAMPED.fullmatch(line)
    if stamped is not None and stamped["word"] in _WORDS:
        return _WORDS[stamped["word"]], stamped["rest"]
    if _LEAGUE_QUOTA.fullmatch(line) is not None:
        return AppLineKind.LEAGUE_QUOTA, ""
    return next((kind for prefix, kind in _PREFIXES if line.startswith(prefix)), AppLineKind.OTHER), ""


def _league(card: str) -> str:
    return _named(card.split(":", 1)[0], League)


def _feed_note(line: str) -> tuple[str, int] | None:
    """A refresh's dropped line that's a feed note (``  dropped: <game>: late play x2: ...``): its kind, and how many
    it stands for; None for any other dropped line."""
    noted = _NOTED.fullmatch(line)
    said = noted["rest"] if noted is not None else ""
    for kind in FeedNoteKind:
        after = said.removeprefix(kind.value)
        if after == said:
            continue
        if not after or after.startswith(": "):
            return kind.value, 1
        if (times := _TIMES.fullmatch(after)) is not None:
            return kind.value, int(times["times"])
    return None


def _field(line: str, fields: dict[str, Counter[str]]) -> None:
    """Count a field line: its down line's fate and why, and what the plays inferred and why, each as our enums'
    values."""
    found = _FIELD.fullmatch(line)
    if found is None:
        fields["by_line"][_NONE] += 1
        return
    basis = _named(found["line"], LineBasis)
    fields["by_line"][basis] += 1
    whys = found["why"].split(", ") if found["why"] is not None else []
    for why in whys:
        if basis == LineBasis.LEFT_BEHIND.value:
            fields["left_by"][_named(why, ScorePosting)] += 1
        else:
            fields["gaps"][_named(why, LineGap)] += 1
    if found["plays"] is None:
        return
    plays = _named(found["plays"], PlaysBasis)
    fields["by_plays"][plays] += 1
    if plays in _REASONS and found["reason"] is not None:
        name, enum = _REASONS[plays]
        fields[name][_named(found["reason"], enum)] += 1


@dataclass(slots=True)
class _TryTally:
    """What the try lines of one kind add up to: the tries, what told their kind, and each part of the down lines seen
    while they were owed, by class: in how many answers, and in how many of the tries."""

    tries: int = 0
    told: Counter[str] = field(default_factory=Counter)
    answers: defaultdict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    tries_with: defaultdict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))

    def counts(self) -> dict[str, Any]:
        return {
            "tries": self.tries,
            "told": dict(sorted(self.told.items())),
            "answers": {part: dict(sorted(tally.items())) for part, tally in sorted(self.answers.items())},
            "tries_with": {part: dict(sorted(tally.items())) for part, tally in sorted(self.tries_with.items())},
        }


def _try(line: str, tallies: dict[str, _TryTally]) -> None:
    """Count a try line under the kind the try turned out to be, each word as our enums' value: what told its kind,
    and each part of each down line seen while it was owed. A line that gives none of its parts gives each as none."""
    found = _TRY.fullmatch(line)
    tally = tallies.setdefault(_named(found["kind"] if found is not None else None, TryOutcome), _TryTally())
    tally.tries += 1
    if found is None:
        return
    if found["told"] is not None:
        tally.told[_named(found["told"], TryTold)] += 1
    seen: set[tuple[str, str]] = set()
    for said in found["seen"].split("; "):
        parsed = _SEEN_LINE.fullmatch(said)
        if parsed is None:
            continue  # no line seen (``none``), or one too garbled to place
        classes = dict.fromkeys(_TRY_PARTS, _NONE) | {_LINE: _named(parsed["line"], LineBasis)}
        for part in parsed["parts"].split(", ") if parsed["parts"] is not None else ():
            name, _, value = part.partition(" ")
            if name in classes and name != _LINE:
                classes[name] = _named(value, _TRY_PARTS[name])
        for name, value in classes.items():
            tally.answers[name][value] += int(parsed["times"])
            seen.add((name, value))
    for name, value in seen:
        tally.tries_with[name][value] += 1


def mine_lines(lines: Iterable[str]) -> dict[str, Any]:
    """The counts of the shared app's log ``lines``: by kind, and what each kind says in our own vocabulary."""
    kinds: Counter[str] = Counter()
    cards: dict[str, Counter[str]] = {
        name: Counter() for name in ("up_by_league", "up_by_reason", "down_by_reason", "dropped_by_reason")
    }
    decisions: dict[str, Counter[str]] = {
        name: Counter() for name in ("base_by_reason", "leases", "frames", "interruptions", "notes", "unseen", "shadow")
    }
    aired: list[float] = []
    took: list[float] = []
    health: Counter[str] = Counter()
    notes: Counter[str] = Counter()
    dropped_other = 0
    fields: dict[str, Counter[str]] = {
        name: Counter() for name in ("by_line", "gaps", "left_by", "by_plays", "kickoffs", "set_aside", "tries")
    }
    tries: dict[str, _TryTally] = {}
    for line in lines:
        kind, rest = _kind(line)
        kinds[kind.value] += 1
        if kind is AppLineKind.REFRESH and (refresh := _REFRESH.fullmatch(rest)) is not None:
            took.append(float(refresh["took"]))
            health[_named(refresh["health"], SourceHealth)] += 1
        elif kind in (AppLineKind.UP, AppLineKind.DOWN, AppLineKind.DROP) and (card := _CARD.fullmatch(rest)):
            if kind is AppLineKind.UP:
                cards["up_by_league"][_league(card["card"])] += 1
                cards["up_by_reason"][_named(card["why"], SelectionReason)] += 1
            elif kind is AppLineKind.DOWN:
                cards["down_by_reason"][_named(card["why"], EndReason)] += 1
                if card["aired"] is not None:
                    aired.append(float(card["aired"]))
            else:
                cards["dropped_by_reason"][_named(card["why"], EndReason)] += 1
        elif kind is AppLineKind.BASE and (base := _BASE.fullmatch(rest)) is not None:
            decisions["base_by_reason"][_named(base["why"], BaseReason)] += 1
        elif kind in (AppLineKind.LEASE, AppLineKind.FRAME) and (first := _FIRST.fullmatch(rest)) is not None:
            which = ("leases", LeaseEvent) if kind is AppLineKind.LEASE else ("frames", FrameKind)
            decisions[which[0]][_named(first["first"], which[1])] += 1
        elif kind is AppLineKind.INTERRUPTED:
            said = rest.removeprefix(": ")
            reason = next((r.value for r in InterruptionReason if said.startswith(f"{r.value} ")), _OTHER)
            decisions["interruptions"][reason] += 1
        elif kind is AppLineKind.NOTE:
            decisions["notes"][_named(rest.removeprefix(": "), BoardNote)] += 1
        elif kind is AppLineKind.UNSEEN:
            unseen = _UNSEEN.fullmatch(line)
            decisions["unseen"][_named(unseen["why"] if unseen else None, MissReason)] += 1
        elif kind is AppLineKind.SHADOW:
            word = line.removeprefix("shadow ").split(" ", 1)[0]
            decisions["shadow"][word if word in _WORDS else _OTHER] += 1
        elif kind is AppLineKind.FIELD:
            _field(line, fields)
        elif kind is AppLineKind.TRY:
            _try(line, tries)
        elif kind is AppLineKind.DROPPED:
            noted = _feed_note(line)
            if noted is None:
                dropped_other += 1
            else:
                notes[noted[0]] += noted[1]
    return {
        "lines": dict(sorted(kinds.items())),
        "cards": {name: dict(sorted(tally.items())) for name, tally in cards.items()}
        | {"aired": span_histogram(aired)},
        "decisions": {name: dict(sorted(tally.items())) for name, tally in decisions.items()},
        "refreshes": {"health": dict(sorted(health.items())), "took": span_histogram(took)},
        "feed_notes": dict(sorted(notes.items())) | {"dropped_other": dropped_other},
        "fields": {name: dict(sorted(tally.items())) for name, tally in fields.items()},
        "try_lines": {kind: tally.counts() for kind, tally in sorted(tries.items())},
    }


def mine_app_log(folder: Path, root: Path, stamp: RetentionStamp) -> Path | None:
    """Add the counts of the shared app's log in ``folder`` (its ``app.log``) to the day's digest under
    ``root`` (``shared-app/<date>.json``, and ``.md``): the digest's path.

    The log's bytes and lines are counted, and the whole hours from the folder's stamp to the log's last write. A
    folder already mined (`omni.telemetry.digest.MINED_FILE`) adds nothing again, and its digest's path is returned.
    """
    done = mined_into(folder, root)
    if done is None:
        log = folder / APP_LOG_FILE
        data = log.read_bytes()
        last = datetime.fromtimestamp(log.stat().st_mtime, tz=timezone.utc)
        counts = mine_lines(data.decode("utf-8", errors="replace").splitlines())
        ran = max(0, int((last - stamp.created).total_seconds() // 3_600))
        tally = {"bytes": len(data), "hours": ran, **counts}
        day = folder_day(folder, stamp.created.date())  # the day its folder opened
        done = pool(folder, root, [(DigestKind.SHARED_APP_LOGS, day, tally)], measures=MEASURES)
    return done[0] if done else None
