"""Mining the NFL runner's log: each night's runs, strip, feed, display and clock, counted without their words.

The logs here are synthetic, written line for line in the shapes the runner printed on each night: the first
night's (`omni/app/football.py` and `football_board.py` at 176fd69), the second's (the same files with
`football_feed.py` and `frame_stream.py` at bfd123a), and the 2026-11-19 runner's (d76a7eb, whose lines are
today's: `NOV_19` builds them with the code's own formats). Every free-text part carries `PHRASE`, or in `NOV_19` a
fake player and description, and NFLMeta's ids are numbers no other part of a line has.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from omni.app import football
from omni.app.run_log import RUN_LOG_FILE
from omni.app.quota import ProviderAccount, QuotaLedger, account_limits, usage_line
from omni.app.versions import SourceRevision
from omni.core.clock import FakeClock
from omni.events.football import EntryLabel, FootballEventKind
from omni.providers.nflmeta import FeedNote, FeedNoteKind
from omni.telemetry.digest import MINED_FILE, read_digest
from omni.telemetry.runner_log_mine import MEASURES, mine_log, mine_runner_log, read_line
from tests.nflmeta_recording import PHRASE

FIRST = date(2026, 11, 15)
DISPLAY = "ssh omni-board sudo python3 omni/board_frame_sink.py"

NIGHT_ONE = [
    f"a line before any run: {PHRASE}",
    "omni.app.football: PIT @ CIN (game 22920), quad_128x64, delay 0s",
    f"display: starting {DISPLAY}",
    "18:20:00  PIT @ CIN: pre",
    "18:25:10  PIT @ CIN 0-0 Q1 15:00 [in] | away ball, 1&10, 75 to go | TO 3-3 CH 2-2 | meter 40-60",
    f"18:25:10    > KICKOFF | {PHRASE} kicks 65 yards",
    f"18:25:11    = KICKOFF | {PHRASE} kicks 65 yards",
    "18:26:00  PIT @ CIN 0-0 Q1 14:30 [in] | away ball, 2&6, 71 to go | TO 3-3 CH 2-2",
    "18:26:00    > TIMEOUT CIN | CIN #1 at 14:30",
    "18:26:01    = TIMEOUT CIN | CIN #1 at 14:30",
    "18:28:00    > TV TIMEOUT",
    "18:28:01    = TV TIMEOUT",
    f"18:30:00    ! late play: 4 YARD RUN | {PHRASE}",
    f"18:31:00  feed: NFLMeta fetch failed for /api/v1/games/22920/play-changes: HTTP Error 503: {PHRASE}",
    f"18:31:30  market: {PHRASE}",
    "18:35:00  PIT @ CIN 0-0 Q1 0:00 [in] | end_of_quarter | TO 3-3 CH 2-2",
    f"18:35:00    - 4 YARD RUN | {PHRASE} (J.Doe) (unseen: the break began)",
    "18:38:00  PIT @ CIN 7-0 Q2 0:00 [in] | halftime",
    f"18:38:00    - XP GOOD | {PHRASE} (unseen: during a break)",
    "18:38:31  halftime: holding off the feed",
    "18:51:31  halftime hold over: polling again",
    "18:51:31  PIT @ CIN 7-0 Q3 15:00 [in] | kickoff, 65 to go",
    "display: lost the display process; restarting shortly",
    f"display: starting {DISPLAY}",
    "Traceback (most recent call last):",
    f'  File "{PHRASE}.py", line 1, in <module>',
    "KeyboardInterrupt",
    "omni.app.football: PIT @ CIN (game 22920), quad_128x64, delay 0s",
    f"display: starting {DISPLAY}",
    "19:05:00  PIT @ CIN 7-0 Q3 10:00 [in]",
    "19:06:00  PIT @ CIN 7-3 Q4 0:00 [post] | final",
    "19:08:00  final: no more polling",
]
NIGHT_TWO = [
    "omni.app.football: LAC @ BAL (game 22921), stack_64x64, delay 30s",
    f"18:10:00  display: starting {DISPLAY}",
    "18:10:02  LAC @ BAL: pre",
    "18:15:00  LAC @ BAL 0-0 Q1 15:00 [in]",
    "18:15:00    > KICKOFF",
    "18:15:01    = KICKOFF (unconfirmed)",
    "18:15:01  display: no frame acknowledgements; showing frames unconfirmed (update board_frame_sink.py on the board)",
    "18:16:00    > TIMEOUT BLT | BLT #1 at 14:00",
    "18:16:00    = TIMEOUT BLT | BLT #1 at 14:00",
    "18:16:20  display: the display process ended; restarting shortly",
    f"18:16:25  display: starting {DISPLAY}",
    "18:16:26    ~ TIMEOUT BLT | BLT #1 at 14:00 (blanked: the display went away)",
    "18:16:27    = TIMEOUT BLT | BLT #1 at 14:00 (again, on the new display)",
    f"18:17:00    > 3 YARD RUN | {PHRASE}",
    f"18:17:01    = 3 YARD RUN | {PHRASE}",
    f"18:17:30    x 3 YARD RUN | {PHRASE} (cleared: the field moved on without its play)",
    f"18:18:00    > LAC CHALLENGE: STANDS | {PHRASE}",
    f"18:18:00    - LAC CHALLENGE: STANDS | {PHRASE} (unseen: too late to start)",
    "18:18:30    > LAC +7 | Score update; play not reported",
    "18:18:31    = LAC +7 | Score update; play not reported",
    "18:19:00  feed stale: no answer; dimming the card until it answers",
    "18:19:00    x LAC +7 | Score update; play not reported (cleared: its source went stale)",
    "18:20:10  feed answering again",
    "18:20:10  LAC @ BAL 7-0 Q1 10:00 [in]",
    "18:20:20  feed: quota: NFLMeta 20 of 20 a minute used, focus waiting",
    "18:20:30  feed: NFLMeta no longer lists game 22921",
    f"18:20:31  feed: NFLMeta sent an unreadable game 22921: {PHRASE}",
    f"18:20:32  feed: TimeoutError: {PHRASE}",
    f"18:20:33  feed: NFLMeta fetch failed for /api/v1/live-scores: <urlopen error {PHRASE}>",
    f"18:21:00  paint failed: ValueError: {PHRASE}",
    "18:21:01  paint recovered",
    f"18:21:02  strip: a caption failed to draw: ValueError: {PHRASE}",
    f"step failed: RuntimeError: {PHRASE}",
    f"18:21:05  display: couldn't start it (OSError: {PHRASE}); trying again shortly",
    f"18:21:06  display: a frame write failed: BrokenPipeError: {PHRASE}",
    "18:22:00    ! matched play missing: not in the feed yet: reading again next poll",
    f"18:22:01    ! a note a later runner adds: {PHRASE}",
    f"18:22:02    ! final plays incomplete: {PHRASE}",
    f"18:22:03    > INJURY BAL | {PHRASE}, questionable to return",
    f"18:22:04    > XP NO GOOD | {PHRASE}",
    "18:22:05    > TWO-MINUTE WARNING",
    f"18:22:06    > REVIEW: REVERSED | {PHRASE}",
    f"18:22:07    - FLAG BAL: HOLDING | {PHRASE} (unseen: {PHRASE})",
    "18:22:07    ~ TIMEOUT BLT",
    f"18:22:08    - 2-PT FAILS | {PHRASE}",
    "18:30:00  LAC @ BAL 7-0 Q1 9:00 [in]",  # nearly eight minutes with nothing logged, mid-game
    "18:29:00  LAC @ BAL 7-0 Q1 8:30 [in]",  # the wall clock stepped back a minute
    "18:31:00  LAC @ BAL 7-0 Q4 0:00 [post] | final",
    "18:33:00  final: no more polling",
]
NIGHT_THREE = [  # a run across midnight
    "omni.app.football: CAR @ ATL (game 3), single_64x32, delay 0s",
    "23:59:00  CAR @ ATL: pre",
    "23:59:30  halftime: holding off the feed",
    "00:00:30  halftime hold over: polling again",
]

# The 2026-11-19 runner's lines, made with the code that writes them today.
NOV_19_DATE = date(2026, 11, 19)
GAME_ID = 987654
PLAY_IDS = (55501, 55502, 55503)
PLAYER = "Zebedee Quillfeather"
DESCRIPTION = f"{PLAYER} up the middle to NE 31 for 7 yards (Ignatius Brambleworth)"
FULL_LOG = "/srv/someone/build/logs/nflmeta/2026-11-19-NYJ-NE/runner.log"
VERSIONS = football._versions(
    football._parse_args(["--profile", "quad_128x64", "--teams", "NYJ,NE", "--emulated"]), SourceRevision("d76a7eb")
)
TIMEOUT_LABEL = EntryLabel(FootballEventKind.TIMEOUT, major=False, play=PLAY_IDS[0])
SCORE_LABEL = EntryLabel(FootballEventKind.SCORE, major=True)
LATE = FeedNote(
    FeedNoteKind.LATE_PLAY,
    entry=EntryLabel(FootballEventKind.PLAY, major=False, play=PLAY_IDS[2]),
    quoting=f"7 YARD RUN | {DESCRIPTION}",
)
MISSING = FeedNote(
    FeedNoteKind.PLAY_MISSING,
    "not in the feed yet: reading again next poll",
    entry=EntryLabel(FootballEventKind.PLAY, major=False, play=PLAY_IDS[1]),
)


def usage(requests: int, rows: int) -> str:
    """The month's NFLMeta usage line, as the runner logs it at start and at exit."""
    clock = FakeClock(datetime(2026, 11, 19, 23, 0, tzinfo=timezone.utc))
    ledger = QuotaLedger(account_limits())
    ledger.charge(ProviderAccount.NFLMETA, at=clock.read(), requests=requests, rows=rows)
    return usage_line(ledger, ProviderAccount.NFLMETA, clock.read())


def opening(*, stamp: str) -> list[str]:
    """A run's opening lines: its game, where its full log is, and what it decides with."""
    return [
        f"omni.app.football: NYJ @ NE (game {GAME_ID}), quad_128x64, delay 0s",
        f"omni.app.football: the full log is {FULL_LOG}, deleted by 2026-11-26",
        f"{stamp}  {VERSIONS.line()}",
        f"{stamp}  {VERSIONS.config.line()}",
    ]


NOV_19 = [
    usage(2_875, 12_369),  # the month so far, just before the run's opening line
    *opening(stamp="20:10:00"),
    f"20:10:01  display: starting {DISPLAY}",
    "20:10:02  NYJ @ NE: pre",
    "20:15:00  NYJ @ NE 0-0 Q1 15:00 [in] | kickoff, 65 to go | TO 3-3 CH 2-2",
    f"20:15:00    > KICKOFF | {PLAYER} kicks 65 yards from NYJ 35 to end zone, Touchback.",
    f"20:15:01    = KICKOFF | {PLAYER} kicks 65 yards from NYJ 35 to end zone, Touchback. (unconfirmed)",
    f"20:16:00    > {TIMEOUT_LABEL}",  # stdout names an entry by its label, where the full log quotes its words
    f"20:16:01    = {TIMEOUT_LABEL}",
    f"20:16:30    ! {LATE.quoted}",
    f"20:16:31    ! {MISSING.quoted}",  # nothing quoted: the note in our own words
    f"20:17:00    x {TIMEOUT_LABEL} (cleared: past its hard end)",
    "20:17:01    - an entry (unseen: the field moved on)",
    f"20:17:02    > {SCORE_LABEL}",
    "20:18:00  clock: the wall clock jumped +12m against the monotonic clock (the host slept?)",
    f"20:18:00    - {SCORE_LABEL} (unseen: its source went stale)",
    "20:18:00  woke: dimming the card until an answer from after the sleep is up",
    "20:18:05  woke: an answer from after the sleep is up",
    f"20:19:00  feed: NFLMeta no longer lists game {GAME_ID}",
    f"20:19:01  feed: NFLMeta fetch failed for /api/v1/games/{GAME_ID}/play-changes: HTTP Error 429: {DESCRIPTION}",
    "20:19:02  feed stale: no answer (quota: NFLMeta 20 of 20 a minute used, focus waiting); dimming the card until"
    " it answers",
    "20:19:30  feed: the ask failed",
    "20:19:31  market: the ask failed",
    f"{PLAYER} was helped off the field.",  # the feed's words across a line break: unstamped, and unplaced
    "22:40:00  NYJ @ NE 13-27 Q4 0:00 [post] | final",
    "22:42:00  final: no more polling",
    usage(3_100, 13_000),  # at exit
    usage(3_100, 13_000),  # the restart's
    *opening(stamp="22:50:00"),
    f"22:50:01    ! {LATE.quoted}",
    f"22:50:02    - {LATE.entry} (unseen: arrived late)",
    "22:50:05  final: no more polling",
    usage(3_104, 13_010),
]


@pytest.fixture
def nights() -> list[tuple[date, dict[str, Any]]]:
    return mine_log(NIGHT_ONE + NIGHT_TWO + NIGHT_THREE, FIRST)


def test_runs_are_grouped_into_nights_and_dated_from_the_first(nights: list[tuple[date, dict[str, Any]]]) -> None:
    assert [(day.isoformat(), night["runs"]) for day, night in nights] == [
        ("2026-11-15", 2),
        ("2026-11-16", 1),
        ("2026-11-17", 1),
    ]
    assert [night["formats"] for _, night in nights] == [
        {"nfl runner 2026-11-15": 2},
        {"nfl runner 2026-11-16": 1},
        {"nfl runner 2026-11-15": 1},
    ]
    (_, one), (_, two), _ = nights
    assert (one["profiles"], one["delay"], one["run_wall"]) == (
        {"quad_128x64": 2},
        {"0-1s": 2},
        {"2-5m": 1, "30-60m": 1},  # 180 s and 1,891 s
    )
    assert one["lines"] == {"parsed": 28, "unparsed": 4}  # the line before any run, and a traceback
    assert (two["profiles"], two["delay"], two["run_wall"]) == ({"stack_64x64": 1}, {"30-60s": 1}, {"10-30m": 1})
    assert two["lines"] == {"parsed": len(NIGHT_TWO), "unparsed": 0}


def test_the_first_nights_strip_feed_and_halftime(nights: list[tuple[date, dict[str, Any]]]) -> None:
    one = nights[0][1]
    assert one["strip"] == {
        "arrived": {"official_timeout": 1, "play": 1, "timeout": 1},
        "shown": {"official_timeout": 1, "play": 1, "timeout": 1},
        "shown_again": {},
        "dropped": {"conversion": {"during a break": 1}, "play": {"the break began": 1}},
        "cleared": {},
        "blanked": {},
    }
    assert one["frames"] == {"shown_confirmed": 3, "shown_unconfirmed": 0, "unconfirmed_notes": 0}
    assert one["feed"] == {
        "answer_lines": 8,
        "answer_gap": {"30-60s": 1, "1-2m": 1, "2-5m": 1, "5-10m": 2, "10-30m": 1},  # 50 s to 811 s
        "errors": {"fetch failed": {"play-changes": {"503": 1}}},
        "refusals": 0,
        "notes": {"late play": 1},
        "other_notes": 0,
        "stale_spells": 0,
        "stale": {},
        "market_errors": 1,
    }
    assert one["display"] == {"starts": 3, "start_failures": 0, "drops": 1, "write_failures": 0}
    assert one["halftime"] == {"holds": 1, "hold_length": {"10-30m": 1}}  # 780 s, and never when
    assert one["clock"] == {"backward_steps": 0, "backward": {}, "silences": 0, "silence": {}}
    assert one["final"] == {"parked": 1, "drain": {"2-5m": 1}}  # 120 s
    assert one["failures"] == {"step": 0, "paint": 0, "paint_recovered": 0, "caption": 0}


def test_the_second_nights_acknowledgements_clears_failures_and_clock(
    nights: list[tuple[date, dict[str, Any]]],
) -> None:
    two = nights[1][1]
    assert two["strip"] == {
        "arrived": {
            "conversion": 1,
            "injury": 1,
            "play": 2,
            "review": 2,
            "score": 1,
            "timeout": 1,
            "two_minute_warning": 1,
        },
        "shown": {"play": 2, "score": 1, "timeout": 1},
        "shown_again": {"timeout": 1},
        "dropped": {"conversion": {"other": 1}, "play": {"other": 1}, "review": {"too late to start": 1}},
        "cleared": {"play": {"the field moved on without its play": 1}, "score": {"its source went stale": 1}},
        "blanked": {"timeout": 2},
    }
    assert two["frames"] == {"shown_confirmed": 4, "shown_unconfirmed": 1, "unconfirmed_notes": 1}
    feed = two["feed"]
    assert feed["answer_lines"] == 6
    assert feed["answer_gap"] == {"2-5m": 2, "5-10m": 2}  # a step back isn't a gap
    assert feed["errors"] == {
        "fetch failed": {"live-scores": {"none": 1}},
        "game not listed": {"none": {"none": 1}},
        "other": {"none": {"none": 1}},
        "refused by the quota": {"none": {"none": 1}},
        "unreadable game": {"none": {"none": 1}},
    }
    assert feed["refusals"] == 1
    assert feed["notes"] == {"final plays incomplete": 1, "matched play missing": 1}
    assert feed["other_notes"] == 1
    assert (feed["stale_spells"], feed["stale"]) == (1, {"1-2m": 1})  # 70 s
    assert two["display"] == {"starts": 2, "start_failures": 1, "drops": 1, "write_failures": 1}
    assert two["halftime"] == {"holds": 0, "hold_length": {}}
    assert two["clock"] == {
        "backward_steps": 1,
        "backward": {"1-2m": 1},  # 60 s
        "silences": 1,
        "silence": {"5-10m": 1},  # 472 s
    }
    assert two["final"] == {"parked": 1, "drain": {"2-5m": 1}}
    assert two["failures"] == {"step": 1, "paint": 1, "paint_recovered": 1, "caption": 1}


def test_a_run_across_midnight_keeps_its_hold_whole(nights: list[tuple[date, dict[str, Any]]]) -> None:
    three = nights[2][1]
    assert three["halftime"] == {"holds": 1, "hold_length": {"1-2m": 1}}  # 60 s, across midnight
    assert three["run_wall"] == {"1-2m": 1}  # 90 s
    assert three["clock"]["backward_steps"] == 0


def test_a_restart_of_the_same_game_the_next_evening_is_the_next_night() -> None:
    log = [
        "omni.app.football: PIT @ CIN (game 1), quad_128x64, delay 0s",
        "20:00:00  PIT @ CIN: pre",
        "omni.app.football: PIT @ CIN (game 1), quad_128x64, delay 0s",
        "20:30:00  PIT @ CIN: pre",
        "omni.app.football: PIT @ CIN (game 1), quad_128x64, delay 0s",
        "19:00:00  PIT @ CIN: pre",
    ]
    assert [(day.isoformat(), night["runs"]) for day, night in mine_log(log, FIRST)] == [
        ("2026-11-15", 2),
        ("2026-11-16", 1),
    ]


def test_a_start_line_naming_no_panel_counts_it_as_other() -> None:
    log = ["omni.app.football: XYZ @ CIN (game 1), giant, delay 5s", "20:00:00  XYZ @ CIN: pre"]
    ((_, night),) = mine_log(log, FIRST)
    assert (night["profiles"], night["delay"], night["run_wall"]) == ({"other": 1}, {"5-10s": 1}, {})


def test_a_log_with_no_run_is_one_night_of_unread_lines() -> None:
    ((_, night),) = mine_log([f"{PHRASE}", "12:00:00  something else"], FIRST)
    assert (night["runs"], night["lines"]) == (0, {"parsed": 0, "unparsed": 2})


def _run_folder(root: Path, lines: list[str]) -> Path:
    folder = root / "2026-11-15-PIT-CIN"
    folder.mkdir(parents=True)
    (folder / RUN_LOG_FILE).write_text("\n".join(lines) + "\n")
    return folder


def test_no_log_words_clubs_or_times_reach_a_digest_or_its_summary(tmp_path: Path) -> None:
    folder = _run_folder(tmp_path, NIGHT_ONE + NIGHT_TWO)
    paths = mine_runner_log(folder, tmp_path / "out", FIRST)
    assert paths == [
        tmp_path / "out" / "nfl-runner" / "2026-11-15.json",
        tmp_path / "out" / "nfl-runner" / "2026-11-16.json",
    ]
    for path in paths:
        written = path.read_text()
        words = path.with_suffix(".md").read_text()
        for text in (written, words):
            for named in (PHRASE, "Quokka", DISPLAY, "J.Doe", "PIT", "CIN", "LAC", "BAL", "22920", "18:", "67111"):
                assert named not in text
        assert read_digest(path, measures=MEASURES)["kind"] == "nfl runner logs"
    assert "- holds: 1" in paths[0].with_suffix(".md").read_text()
    assert json.loads((folder / MINED_FILE).read_text())["digests"] == [
        "nfl-runner/2026-11-15.json",
        "nfl-runner/2026-11-16.json",
    ]


def test_a_run_already_mined_is_not_counted_again(tmp_path: Path) -> None:
    folder = _run_folder(tmp_path, NIGHT_ONE)
    (path,) = mine_runner_log(folder, tmp_path / "out", FIRST)
    assert mine_runner_log(folder, tmp_path / "out", FIRST) == [path]
    assert read_digest(path, measures=MEASURES)["mined"] == 1


def test_an_empty_run_log_adds_nothing(tmp_path: Path) -> None:
    folder = _run_folder(tmp_path, [])
    (folder / RUN_LOG_FILE).write_text("")
    assert mine_runner_log(folder, tmp_path / "out", FIRST) == []
    assert not (folder / MINED_FILE).exists()


def test_a_long_drain_after_the_final_is_measured_as_the_drain_not_a_silence() -> None:
    log = [
        "omni.app.football: LAC @ BAL (game 1), quad_128x64, delay 0s",
        "21:00:00  LAC @ BAL 20-17 Q4 0:05 [in]",
        "21:01:00  LAC @ BAL 20-17 Q4 0:00 [post] | final",
        "21:16:00  final: no more polling",
    ]
    ((_, night),) = mine_log(log, FIRST)
    assert night["clock"]["silences"] == 0
    assert night["final"]["drain"] == {"10-30m": 1}  # 900 s


def test_the_2026_11_19_runner_s_own_lines_are_read_and_its_usage_is_the_run_s() -> None:
    ((_, night),) = mine_log(NOV_19, NOV_19_DATE)
    assert night["formats"] == {"nfl runner 2026-11-19": 2}
    assert night["lines"] == {"parsed": len(NOV_19) - 1, "unparsed": 1}  # the feed's words on a line of their own
    assert night["quota"] == {"lines": 4, "requests": 229, "rows": 641}
    assert night["strip"]["arrived"] == {"play": 1, "score": 1, "timeout": 1}
    assert night["strip"]["cleared"] == {"timeout": {"past its hard end": 1}}
    assert night["strip"]["dropped"] == {
        "play": {"arrived late": 1, "the field moved on": 1},
        "score": {"its source went stale": 1},
    }
    assert night["feed"]["errors"] == {
        "fetch failed": {"play-changes": {"429": 1}},
        "game not listed": {"none": {"none": 1}},
        "other": {"none": {"none": 1}},
    }
    assert night["feed"]["notes"] == {"late play": 2, "matched play missing": 1}
    assert (night["feed"]["stale_spells"], night["feed"]["market_errors"]) == (1, 1)


def test_the_month_s_usage_lines_before_a_log_s_first_run_open_it_and_a_month_s_turn_rises_nothing() -> None:
    log = [
        "quota: NFLMeta in 2026-11: 4,990 of 5,000 requests, 24,000 of 25,000 rows, 20 a minute",
        "omni.app.football: NYJ @ NE (game 1), quad_128x64, delay 0s",
        "23:59:00  NYJ @ NE: pre",
        "quota: NFLMeta in 2026-12: 3 requests (no limit), 9 rows (no limit)",
    ]
    ((_, night),) = mine_log(log, NOV_19_DATE)
    assert night["lines"] == {"parsed": 4, "unparsed": 0}
    assert night["quota"] == {"lines": 2}
    ((_, alone),) = mine_log([log[0]], NOV_19_DATE)  # a usage line and no run: the log's first night, all the same
    assert alone["runs"] == 0 and alone["quota"] == {"lines": 1}


def test_a_night_without_a_usage_line_has_no_quota_figures(nights: list[tuple[date, dict[str, Any]]]) -> None:
    assert nights[0][1]["quota"] == {"lines": 0}


@pytest.mark.parametrize(
    "line",
    [
        "versions: policy omni-nfl-solo/1 | config omni-config/1 | rules x | models none",  # short of its parts
        "config: delay=0s",
        "clock: the wall clock jumped a lot against the monotonic clock",
        "quota: BALLDONTLIE in 2026-11: 1 requests (no limit), 2 rows (no limit)",  # not the runner's account
        "omni.app.football: the full log is somewhere",
    ],
)
def test_a_line_only_like_the_2026_11_19_runner_s_own_is_not_placed(line: str) -> None:
    assert read_line(line).kind.value == "unparsed"


@pytest.mark.parametrize("headline", ["INJURY", "INJURY BAL", "INJURY OFF", "INJURY OFF BAL"])
def test_an_injury_and_a_return_from_one_both_read_as_injuries(headline: str) -> None:
    assert read_line(f"18:22:03    > {headline} | {PHRASE}, returned").event is FootballEventKind.INJURY


def _dated(lines: list[str]) -> list[str]:
    """``lines`` as the runner writes them since each stamp carries its date and offset from UTC."""
    return [re.sub(r"^(\d{2}:\d{2}:\d{2})  ", r"2026-11-15 \1-07:00  ", line) for line in lines]


def test_a_stamp_with_its_date_and_offset_reads_as_its_time_of_day_alone() -> None:
    logs = NIGHT_ONE + NIGHT_TWO + NIGHT_THREE
    assert _dated(logs) != logs and _dated(NOV_19) != NOV_19
    assert mine_log(_dated(logs), FIRST) == mine_log(logs, FIRST)
    assert mine_log(_dated(NOV_19), NOV_19_DATE) == mine_log(NOV_19, NOV_19_DATE)
