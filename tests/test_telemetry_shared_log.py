"""Mining the shared app's log: each line counted by its first words, and what it says counted in our own vocabulary
alone, so no id, card, time of day, score or provider word reaches the day's digest.

The synthetic log follows the formats in `omni.app.trace` and the app's other loggers; every free-text part carries
`PHRASE`, and NFLMeta's ids are numbers no count could be. A run of the real tracer over the MLB slate checks that the
miner knows every line it writes.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from omni.app.app_log import APP_LOG_FILE
from omni.app.loop import Painted, Refresh
from omni.app.trace import DecisionTracer, RunEnd
from omni.core.enum import PanelProfile
from omni.providers.rights import DataSource, stamp_recording
from omni.replay.harness import _drive, replay_versions
from omni.telemetry.digest import MINED_FILE, read_digest
from omni.telemetry.shared_log_mine import MEASURES, mine_app_log, mine_lines
from omni.tower.board import BoardPolicy
from tests.mlb_slate import END, FAVORITES, LAG, slate
from tests.nflmeta_recording import PHRASE

GAME = "nfl:nflmeta:40217"
LOG = [
    "omni.app: this log is /srv/x/build/logs/shared/2026-12-13T200000Z/app.log, deleted by 2026-12-20",
    "versions: policy omni-board-policy/4 | config omni-config/1 abc123 | rules r | models none | source s | migrations"
    " none",
    "config abc123: delay=45s;favorites=nfl:CAR",
    "refresh 20:00:00 in 0.4s: source fresh | next 20:00:10",
    f"refresh 20:00:10 in 12.5s: source stale ({PHRASE}) | held 1 | next 20:00:20",
    "refresh 20:00:20 in 0.1s: source weird | next -",
    "refresh 20:00:30 in no time",
    f"  nfl quota: NFLMeta Builder spent {PHRASE}",
    f"  dropped: {GAME}: late play x2: routine play #57; {PHRASE}",
    f"  dropped: {GAME}: matched play missing: routine play #12",
    f"  dropped: {GAME}: older answer",
    f"  dropped: {GAME}: stale: {PHRASE}",
    f"  dropped: {GAME}: late playground {PHRASE}",
    f"  dropped: {PHRASE}",
    f"  unseen: {GAME}:bigplay:57 (too late to start)",
    f"  unseen: {PHRASE}",
    f"  final: {GAME}:final ended 23:10:00 (feed)",
    f"  corrected: {GAME}:final",
    f"  unconfirmed: {GAME} (final on the schedule; its feed hasn't said so)",
    f"refresh failed: ValueError: {PHRASE}",
    "note 20:01:00: no base card for the recovery turn",
    f"note 20:01:01: {PHRASE}",
    f"paint failed: {PHRASE}",
    "paint recovered",
    f"stale 20:02:00: {GAME}:live",
    "interrupted 20:03:00: host suspend 3 (120.0s) | session 1->2 | last swap 20:01:00 | 0 in flight",
    f"interrupted 20:03:01: {PHRASE} 4",
    "resumed 20:04:00: the first frame since host suspend 3 | unknown display 0.0s so far",
    "frame 20:05:00: idle (nothing eligible)",
    "frame 20:05:01: sparkle (x)",
    f"up 20:06:00: {GAME}:live (rotation) | away base tile meter #C4CED4 | home base bar #000000 meter #FFFFFF",
    "up 20:06:01: mlb:mlb_statsapi:745123:live",
    "up 20:06:02: xfl:7:live (pity)",
    f"up 20:06:03: {PHRASE}",
    f"down 20:06:12: {GAME}:live (ran its time, 12.0s)",
    f"down 20:06:13: {GAME}:live (cleared)",
    f"drop 20:06:14: {GAME}:bigplay:57 (too late to start)",
    f"base 20:07:00 omni-board-policy/4: {GAME}:live (weighted) | G 0.620 proxy | why: {PHRASE}",
    "base 20:07:01 omni-board-policy/4: odd",
    f"promotion 20:08:00 omni-board-policy/4: {GAME}:bigplay:57 (major) | why: {PHRASE}",
    "wait 20:08:01: key r1 (set_aside)",
    f"unspent 20:08:02: {GAME}:bigplay:57 (not_in_view)",
    f"lease 20:09:00: opened {GAME} nfl team timeout @ q2 | 30.0s left | 1 guest",
    f"lease 20:09:01: vanished {GAME}",
    "lease 20:09:02: ",
    f"guest 20:09:03: admitted {GAME}:live in x",
    f"yield 20:09:04: {GAME}:live (its host's break closed 20:09:30)",
    f"card 20:09:05 omni-board-policy/4: {GAME}:live (base) | why: {PHRASE}",
    "cap 20:09:06: the non-base cap is reached; refused takeover",
    "rz 20:09:07 omni-board-policy/5: W 36.9% -> 46.3%",
    "clamp 20:09:08: nfl league debt +40.00s held at +30.00s",
    "shadow omni-board-policy/5 over omni-board-policy/4: beside the board, for the trace alone",
    f"shadow up 20:10:00 omni-board-policy/5: {GAME}:live",
    f"shadow base 20:10:00 omni-board-policy/5: {GAME}:live (weighted)",
    f"expiry under /srv/x/build/logs/shared: 2026-12-05T200000Z  nflmeta  deleted: {PHRASE}",
    "display: starting ssh omni-board sudo python3 omni/board_frame_sink.py",
    f"quota: couldn't save the usage to /x: {PHRASE}",
    f"nflverse: /x is unreadable ({PHRASE})",
    f"nba fouls: couldn't keep the counts in /x: {PHRASE}",
    "Traceback (most recent call last):",
    f'  File "{PHRASE}.py", line 1, in <module>',
    "up 20:11:00 nonsense",
    "zzz 20:00:00: x",
    "",
    PHRASE,
]


def test_each_line_is_counted_by_its_kind() -> None:
    counts = mine_lines(LOG)
    assert counts["lines"] == {
        "base": 2,
        "cap": 1,
        "card": 1,
        "clamp": 1,
        "config": 1,
        "corrected": 1,
        "display": 1,
        "down": 2,
        "drop": 1,
        "dropped": 6,
        "expiry": 1,
        "final": 1,
        "frame": 2,
        "guest": 1,
        "interrupted": 2,
        "league quota": 1,
        "lease": 3,
        "nba fouls": 1,
        "nflverse": 1,
        "note": 2,
        "omni.app": 1,
        "other": 4,  # the line after the traceback's, an unknown word, a blank line and the phrase
        "paint failed": 1,
        "paint recovered": 1,
        "promotion": 1,
        "quota": 1,
        "refresh": 4,
        "refresh failed": 1,
        "resumed": 1,
        "rz": 1,
        "shadow": 3,
        "stale": 1,
        "traceback": 1,
        "unconfirmed": 1,
        "unseen": 2,
        "unspent": 1,
        "up": 5,  # two of them too garbled to say any more
        "versions": 1,
        "wait": 1,
        "yield": 1,
    }
    assert sum(counts["lines"].values()) == len(LOG)


def test_cards_decisions_refreshes_and_feed_notes_are_counted_in_our_own_words() -> None:
    counts = mine_lines(LOG)
    assert counts["cards"] == {
        "up_by_league": {"nfl": 1, "mlb": 1, "other": 1},
        "up_by_reason": {"rotation": 1, "none": 1, "other": 1},
        "down_by_reason": {"ran its time": 1, "cleared": 1},
        "dropped_by_reason": {"too late to start": 1},
        "aired": {"10-20s": 1},
    }
    assert counts["decisions"] == {
        "base_by_reason": {"weighted": 1},
        "leases": {"opened": 1, "other": 1},
        "frames": {"idle": 1, "other": 1},
        "interruptions": {"host suspend": 1, "other": 1},
        "notes": {"no base card for the recovery turn": 1, "other": 1},
        "unseen": {"too late to start": 1, "none": 1},
        "shadow": {"up": 1, "base": 1, "other": 1},
    }
    assert counts["refreshes"] == {
        "health": {"fresh": 1, "stale": 1, "other": 1},
        "took": {"0-1s": 2, "10-20s": 1},
    }
    assert counts["feed_notes"] == {"late play": 2, "matched play missing": 1, "older answer": 1, "dropped_other": 3}
    written = json.dumps(counts)
    for named in (PHRASE, "40217", "20:0", "CAR", "C4CED4", "abc123", "pity"):
        assert named not in written


def test_a_time_with_its_date_and_offset_reads_as_the_time_alone() -> None:
    dated = [re.sub(r"^([a-z]+) (\d{2}:\d{2}:\d{2})([: ])", r"\1 2026-12-13 \2-07:00\3", line) for line in LOG]
    assert sum(new != old for new, old in zip(dated, LOG)) > 10
    assert mine_lines(dated) == mine_lines(LOG)


def test_the_tracer_s_own_lines_are_all_known(tmp_path: Path) -> None:
    lines: list[str] = []
    tracer = DecisionTracer(lines.append, timezone=timezone.utc)
    quad = PanelProfile.QUAD_128X64
    tracer.versions(replay_versions(quad, broadcast_lag=LAG, favorites=FAVORITES))

    def observe(at: datetime, refresh: Refresh, painted: Painted) -> None:
        tracer.refreshed(refresh, took=timedelta(0), next_at=None)
        tracer.painted(painted)

    _drive(slate(), quad, END, LAG, FAVORITES, BoardPolicy(), observe, every=None, draw=True)
    tracer.ended(RunEnd.STOPPED, END)
    counts = mine_lines(lines)
    assert "other" not in counts["lines"] and counts["lines"]["up"] > 0 and counts["lines"]["refresh"] > 0
    assert counts["lines"]["ended"] == 1
    assert sum(counts["cards"]["up_by_league"].values()) == counts["lines"]["up"]
    assert set(counts["cards"]["up_by_league"]) == {"mlb"}


def _folder(root: Path, created: datetime) -> Path:
    folder = root / f"{created:%Y-%m-%dT%H%M%SZ}"
    stamp_recording(folder, DataSource.NFLMETA, created)
    log = folder / APP_LOG_FILE
    log.write_text("\n".join(LOG) + "\n")
    written = (created + timedelta(hours=26, minutes=59)).timestamp()
    os.utime(log, (written, written))
    return folder


def test_a_log_folder_adds_its_bytes_hours_and_counts_to_the_day_it_opened(tmp_path: Path) -> None:
    created = datetime(2026, 12, 13, 20, 0, tzinfo=timezone.utc)
    folder = _folder(tmp_path / "shared", created)
    stamp = stamp_recording(folder, DataSource.NFLMETA, created)
    path = mine_app_log(folder, tmp_path / "telemetry", stamp)
    assert path == tmp_path / "telemetry" / "shared-app" / "2026-12-13.json"
    digest = read_digest(path, measures=MEASURES)
    counts = digest["counts"]
    assert (digest["mined"], counts["bytes"], counts["hours"]) == (1, (folder / APP_LOG_FILE).stat().st_size, 26)
    assert counts["lines"]["up"] == 5
    for text in (path.read_text(), path.with_suffix(".md").read_text()):
        for named in (PHRASE, "40217", "20:0", "2026-12-13T200000Z"):
            assert named not in text
    assert (folder / MINED_FILE).is_file()
    assert mine_app_log(folder, tmp_path / "telemetry", stamp) == path  # not counted again
    assert read_digest(path, measures=MEASURES)["mined"] == 1


def test_a_log_written_before_its_stamp_ran_no_hours_and_an_unnamed_folder_takes_its_stamp_s_day(
    tmp_path: Path,
) -> None:
    created = datetime(2026, 12, 13, 20, 0, tzinfo=timezone.utc)
    folder = tmp_path / "shared" / "a-folder"
    stamp = stamp_recording(folder, DataSource.NFLMETA, created)
    log = folder / APP_LOG_FILE
    log.write_text("")
    os.utime(log, (created.timestamp() - 60, created.timestamp() - 60))
    path = mine_app_log(folder, tmp_path / "telemetry", stamp)
    assert path is not None and path.name == "2026-12-13.json"
    assert read_digest(path, measures=MEASURES)["counts"]["hours"] == 0


def test_a_garbled_mark_mines_nothing(tmp_path: Path) -> None:
    created = datetime(2026, 12, 13, 20, 0, tzinfo=timezone.utc)
    folder = _folder(tmp_path / "shared", created)
    (folder / MINED_FILE).write_text("{")
    stamp = stamp_recording(folder, DataSource.NFLMETA, created)
    assert mine_app_log(folder, tmp_path / "telemetry", stamp) is None


def test_field_lines_are_counted_by_their_typed_reasons_alone() -> None:
    lines = [
        f"  field: {GAME}:live taken",
        f"  field: {GAME}:live taken (no spot) | spot from kick",
        f"  field: {GAME}:live unreadable (no spot, no down) | kickoff (score)",
        f"  field: {GAME}:live left behind (touchdown) | try (kick)",
        f"  field: {GAME}:live absent | try (unknown)",
        f"  field: {GAME}:live absent | after kickoff",
        f"  field: {GAME}:live absent | kickoff set aside (rekick)",
        f"  field: {GAME}:live left behind ({PHRASE}) | kickoff ({PHRASE})",
        f"  field: {GAME}:live {PHRASE}!",
    ]
    counts = mine_lines(lines)
    assert counts["lines"] == {"field": 9}
    assert counts["fields"] == {
        "by_line": {"absent": 3, "left behind": 2, "none": 1, "taken": 2, "unreadable": 1},
        "gaps": {"no down": 1, "no spot": 2},
        "left_by": {"other": 1, "touchdown": 1},
        "by_plays": {"after kickoff": 1, "kickoff": 2, "kickoff set aside": 1, "spot from kick": 1, "try": 2},
        "kickoffs": {"other": 1, "score": 1},
        "set_aside": {"rekick": 1},
        "tries": {"kick": 1, "unknown": 1},
    }
    assert {"fields", "by_line", "by_plays", "tries", "no spot", "left behind", "rekick", "after kickoff"} <= MEASURES
    written = json.dumps(counts)
    for named in (PHRASE, "40217", "22920"):
        assert named not in written


def _each(classes: dict[str, str], times: int = 1) -> dict[str, dict[str, int]]:
    """Each part's class, counted ``times``: one try's ``tries_with``, or its ``answers`` when its one line was seen
    ``times`` times."""
    return {part: {said: times} for part, said in classes.items()}


def test_try_lines_are_counted_by_the_kind_each_try_turned_out_to_be_and_the_classes_seen_while_owed() -> None:
    quokka = PHRASE.lower()
    lines = [
        f"  try: {GAME}:live kick (plays) | left behind x2; "
        "taken: ball scorer, down given, distance neither, spot kick, words down x1",
        f"  try: {GAME}:live kick (points) | absent x3; left behind x1",
        f"  try: {GAME}:live two (plays) | unreadable: ball scorer, down none, distance none, spot two, words two x2",
        f"  try: {GAME}:live unsettled | none",
        f"  try: {GAME}:live quokka (velvet) | {quokka}: ball parade, quokka kick, words down x4; {PHRASE}",
        f"  try: {GAME}:live!",
    ]
    counts = mine_lines(lines)
    assert counts["lines"] == {"try": 6}
    two = {"line": "unreadable", "ball": "scorer", "down": "none", "distance": "none", "spot": "two", "words": "two"}
    other = {"line": "other", "ball": "other", "down": "none", "distance": "none", "spot": "none", "words": "down"}
    assert counts["try_lines"] == {
        "kick": {
            "tries": 2,
            "told": {"plays": 1, "points": 1},
            "answers": {
                "ball": {"none": 6, "scorer": 1},
                "distance": {"neither": 1, "none": 6},
                "down": {"given": 1, "none": 6},
                "line": {"absent": 3, "left behind": 3, "taken": 1},
                "spot": {"kick": 1, "none": 6},
                "words": {"down": 1, "none": 6},
            },
            "tries_with": {
                "ball": {"none": 2, "scorer": 1},
                "distance": {"neither": 1, "none": 2},
                "down": {"given": 1, "none": 2},
                "line": {"absent": 1, "left behind": 2, "taken": 1},
                "spot": {"kick": 1, "none": 2},
                "words": {"down": 1, "none": 2},
            },
        },
        "none": {"tries": 1, "told": {}, "answers": {}, "tries_with": {}},  # a line too garbled to read
        "other": {
            "tries": 1,
            "told": {"other": 1},
            "answers": _each(other, 4),
            "tries_with": _each(other),
        },
        "two": {
            "tries": 1,
            "told": {"plays": 1},
            "answers": _each(two, 2),
            "tries_with": _each(two),
        },
        "unsettled": {"tries": 1, "told": {}, "answers": {}, "tries_with": {}},
    }
    assert {"try_lines", "told", "answers", "tries_with", "line", "unsettled", "scorer", "given", "neither"} <= MEASURES
    written = json.dumps(counts)
    for named in (PHRASE, "velvet", "quokka", "parade", "40217", "22920"):
        assert named not in written


def test_a_day_s_try_lines_add_up_across_its_folders(tmp_path: Path) -> None:
    path = None
    for hour in (20, 22):
        opened = datetime(2026, 12, 13, hour, 0, tzinfo=timezone.utc)
        folder = tmp_path / "shared" / f"{opened:%Y-%m-%dT%H%M%SZ}"
        stamp = stamp_recording(folder, DataSource.NFLMETA, opened)
        (folder / APP_LOG_FILE).write_text(f"  try: {GAME}:live kick (plays) | absent x2\n")
        path = mine_app_log(folder, tmp_path / "telemetry", stamp)
    assert path is not None
    digest = read_digest(path, measures=MEASURES)
    seen = {"line": "absent", "ball": "none", "down": "none", "distance": "none", "spot": "none", "words": "none"}
    kick = {"tries": 2, "told": {"plays": 2}, "answers": _each(seen, 4), "tries_with": _each(seen, 2)}
    assert (digest["mined"], digest["counts"]["try_lines"]) == (2, {"kick": kick})
