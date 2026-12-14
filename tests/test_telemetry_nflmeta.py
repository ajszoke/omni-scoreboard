"""Mining an NFLMeta recording: our own counts about the feed and its breaks, and none of its words or its game."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from omni.providers.rights import DataSource, stamp_recording
from omni.telemetry.digest import MINED_FILE, DigestLeak, check_digest, read_digest
from omni.telemetry.nflmeta_mine import MEASURES, mine, mine_recording, recording_day
from tests.nflmeta_recording import PHRASE, Recording, change, game_row, injury

FOLDER = "2026-11-15-PIT-CIN"
NOW = datetime(2026, 11, 17, 21, 0, tzinfo=timezone.utc)


C = {
    1: change(1, 100, written=100, quarter=1, play_type="kickoff"),
    2: change(2, 110, written=130, quarter=1),
    3: change(
        3, 120, written=140, quarter=1, play_type="timeout", offense="CIN", description=f"Timeout #1 by CIN. {PHRASE}"
    ),
    4: change(4, 110, written=200, quarter=1, revision=2, yards_gained=5),
    5: change(5, 130, written=230, quarter=1, play_type="pass_reception"),
    6: change(6, 140, written=250, quarter=1, play_type="official_timeout"),
    7: change(7, 150, written=420, quarter=1),
    8: change(8, 155, written=425, quarter=1),
    9: change(9, 160, written=430, quarter=1, play_type="end_period"),
    10: change(10, 170, written=530, quarter=2, play_type="pass_reception"),
    11: change(11, 180, written=600, quarter=2, play_type="passing_touchdown", touchdown=True),
    12: change(
        12,
        180,
        written=640,
        quarter=2,
        play_type="passing_touchdown",
        revision=2,
        touchdown=True,
        extra_point_result="good",
    ),
    13: change(13, 190, written=700, quarter=2, play_type="kickoff", offense="CIN"),
    14: change(14, 200, written=800, quarter=2, play_type="two_minute_warning"),
    15: change(15, 210, written=900, quarter=2, play_type="pass_reception", offense="CIN"),
    16: change(
        16,
        210,
        written=960,
        quarter=2,
        play_type="pass_incompletion",
        offense="CIN",
        revision=2,
        description=f"The Replay Official reviewed the pass completion ruling, and the play was REVERSED. {PHRASE}",
    ),
    17: change(17, 220, written=1000, quarter=2, offense="CIN"),
    18: change(18, 230, written=1010, quarter=2, play_type="end_of_half"),
    19: change(19, 240, written=1800, quarter=3, play_type="kickoff"),
    20: change(20, 260, written=1860, quarter=3, play_type="pass_reception"),
    21: change(21, 250, written=1870, quarter=3),  # written into the feed after 260: late
    22: change(22, 270, written=1900, quarter=3, play_type="end_period"),
    23: change(23, 280, written=2000, quarter=4),
    24: change(24, 290, written=2100, quarter=4),
    25: change(25, 300, written=2200, quarter=4, play_type="end_of_game"),
}


def _game(root: Path) -> Path:
    """A whole (short) game, recorded as the board does: a scoreboard, then the play feed half a second later.

    Its facts, in seconds from the recording's start: each play row arrives 6.5 s after it was written, but for
    the 155 (1.5 s) and the touchdown (16.5 s, ten after the scoreboard showed it). A team timeout, an official
    timeout, the two-minute warning and a review's ruling each come 6.5 s after they were written, then the next
    snap 90, 170, 100 and 40 s later. The quarter breaks and halftime reach us 5 s after the scoreboard row was
    written. The board restarts over halftime and reads the whole feed again, which has lost the 155.
    """
    rec = Recording(root / FOLDER)

    def beat(at: float, *rows: dict[str, Any], billed: str = "1", **row: Any) -> None:
        rec.scoreboard(at, game_row(**row), billed=billed)
        rec.plays(at + 0.5, *rows)

    rec.scoreboard(0, game_row(phase="pre", period=0))
    rec.plays(0.5, cursor=None)  # the board's first read, from the feed's start
    beat(106, C[1])
    beat(136, C[2], clock="14:30")
    beat(146, C[3], clock="14:00")
    beat(206, C[4], clock="13:00")
    beat(236, C[5], clock="12:30")
    beat(256, C[6], clock="12:00")
    beat(426, C[7], C[8], clock="11:00")
    beat(436, C[9], clock="0:00", detail=f"End of 1st {PHRASE}", changed=431)
    beat(536, C[10], period=2)
    beat(606, period=2, clock="13:00", scores=(6, 0))
    beat(616, C[11], period=2, clock="13:00", scores=(6, 0))
    beat(646, C[12], period=2, clock="13:00", scores=(6, 0))
    beat(656, period=2, clock="13:00", scores=(7, 0))
    beat(706, C[13], period=2, clock="12:50", scores=(7, 0))
    beat(806, C[14], period=2, clock="2:00", scores=(7, 0))
    beat(906, C[15], period=2, clock="1:30", scores=(7, 0))
    beat(966, C[16], period=2, clock="1:30", scores=(7, 0))
    beat(1006, C[17], period=2, clock="1:00", scores=(7, 0))
    halftime: dict[str, Any] = {"period": 2, "clock": "0:00", "scores": (7, 0), "detail": f"Halftime {PHRASE}"}
    halftime["situation"] = False
    beat(1016, C[18], changed=1011, **halftime)
    # A restart over halftime: an unfiltered read to find the game, then the whole feed again, in two pages.
    rec.scoreboard(1100, game_row(game_id=999, away="DAL", home="NYG"), game_row(**halftime), billed="2", query={})
    rec.scoreboard(1100.2, game_row(**halftime))
    page_two = f"{PHRASE} page two"
    rec.plays(1100.5, C[1], C[4], C[3], C[5], C[6], C[7], C[9], cursor=None, more=True, next_cursor=page_two)
    rec.plays(1100.8, C[10], C[12], C[13], C[14], C[16], C[17], C[18], cursor=page_two)
    beat(1806, C[19], period=3, scores=(7, 0))
    beat(1866, C[20], period=3, clock="14:00", scores=(7, 0))
    beat(1876, C[21], period=3, clock="13:30", scores=(7, 0))
    beat(1906, C[22], period=3, clock="0:00", scores=(7, 0), detail=f"End of 3rd {PHRASE}", changed=1901)
    beat(2006, C[23], period=4, scores=(7, 0))
    # The recorder tool's lines carry no query.
    rec.scoreboard(2016, game_row(period=4, scores=(7, 0), injuries=(injury(2010),)), billed="2", recorder=True)
    rec.plays(2016.5, recorder=True)
    beat(2106, C[24], period=4, clock="13:00", scores=(7, 0), injuries=(injury(2010),), billed="2")
    final: dict[str, Any] = {"phase": "post", "period": 4, "clock": "0:00", "scores": (7, 0), "detail": PHRASE}
    beat(2206, C[25], **final)
    beat(2336, **final)
    return root / FOLDER


@pytest.fixture
def counts(tmp_path: Path) -> dict[str, Any]:
    return mine(_game(tmp_path))


def test_a_recording_is_counted_without_its_game(counts: dict[str, Any]) -> None:
    assert counts["replay"] == {"scoreboards": 31, "looks_failed": 0, "unreadable_lines": 0, "unreadable_rows": 0}
    assert recording_day(Path(FOLDER)).isoformat() == "2026-11-15"
    written = json.dumps(counts)
    for named in ("PIT", "CIN", FOLDER, "2026-11-15", '"quarter"', "score_rows", "scoring", "touchdown", "halves"):
        assert named not in written


def test_each_break_s_spans_are_counted_by_bucket_from_its_onset_to_its_receipt_and_the_next_snap(
    counts: dict[str, Any],
) -> None:
    def kind(count: int, onset: str | None, residual: str | None, receipt: str) -> dict[str, Any]:
        return {
            "count": count,
            "onsets_observed": 0,
            "onset_to_receipt": {onset: count} if onset else {},
            "onset_to_next_action": {residual: count} if residual else {},
            "receipt_to_next_action_receipt": {receipt: count},
        }

    assert counts["breaks"] == {
        "nfl halftime": kind(1, "5-10s", "10-30m", "10-30m"),  # 5 s, 789 s, 790.5 s
        "nfl injury timeout": kind(1, None, None, "1-2m"),  # a report: no onset, and the next snap 90.5 s after it
        "nfl official timeout": kind(1, "5-10s", "2-5m", "2-5m"),  # 6.5 s, then 170 s
        "nfl quarter break": kind(2, "5-10s", "1-2m", "1-2m"),  # 5 s, 99 s and 100.5 s, twice
        "nfl review": kind(1, "5-10s", "30-60s", "30-60s"),  # from the ruling's own write: 6.5 s, then 40 s
        "nfl team timeout": kind(1, "5-10s", "1-2m", "1-2m"),  # 6.5 s, then 90 s
        "nfl two-minute warning": kind(1, "5-10s", "1-2m", "1-2m"),  # 6.5 s, then 100 s
    }


def test_feed_latency_and_whether_the_scoreboard_moved_before_its_play(counts: dict[str, Any]) -> None:
    assert counts["latency"] == {
        "plays": 22,
        "write_to_receipt": {"1-2s": 1, "5-10s": 20, "10-20s": 1},  # 1.5 s, 6.5 s for most, and 16.5 s
        "score_moves": 2,
        "scoreboard_first": 1,  # the touchdown: its row came 10.5 s after the scoreboard showed it
        "plays_first": 1,  # the extra point: its revision came 9.5 s before the scoreboard
        "together": 0,
        "never_explained": 0,
        "scoreboard_lead": {"minus 5-10s": 1, "10-20s": 1},
    }


def test_late_plays_revisions_and_a_play_gone_from_a_later_whole_read(counts: dict[str, Any]) -> None:
    assert counts["order"] == {
        "late_plays": 1,
        "late_lag": {"10-20s": 1},  # 10 s
        "revised_plays": 3,
        "revisions": 3,
        "revision_delay": {"30-60s": 1, "1-2m": 2},  # 40, 60 and 70 s
        "history_reads": 2,
        "vanished_plays": 1,
        "returned_plays": 0,
    }


def test_cadence_pools_the_snap_gaps_and_the_quarters_walls(counts: dict[str, Any]) -> None:
    assert counts["cadence"] == {
        "snap_gap": {"5-10s": 1, "10-20s": 1, "30-60s": 1, "1-2m": 6, "2-5m": 2},  # eleven gaps, every quarter's
        "quarter_wall": {"1-2m": 1, "2-5m": 1, "5-10m": 2},  # 330, 480, 100 and 200 s
    }


def test_the_event_mix_and_notes_by_kind_alone(counts: dict[str, Any]) -> None:
    assert counts["events"] == {
        "conversion": 1,
        "injury": 1,
        "official_timeout": 1,
        "play": 14,  # the late play is held back
        "review": 1,
        "timeout": 1,
        "two_minute_warning": 1,
    }
    assert counts["notes"] == {"late play": 1, "try kind unknown": 1}  # no fresh line placed the touchdown's try


def test_billing_and_polling_per_endpoint(counts: dict[str, Any]) -> None:
    gaps = {"0-1s": 1, "10-20s": 7, "20-30s": 1, "30-60s": 6, "1-2m": 12, "2-5m": 2, "10-30m": 1}
    assert counts["billing"] == {
        "live-scores": {
            "requests": 31,
            "billed_rows": 34,
            "billed_per_read": {"1": 28, "2-4": 3},
            "rows_per_read": {"1": 30, "2-4": 1},
            "empty_reads": 0,
            "answer_gap": gaps,
        },
        "play-changes": {
            "requests": 31,
            "billed_rows": 39,
            "billed_per_read": {"0": 5, "1": 23, "2-4": 1, "5-9": 2},
            "rows_per_read": {"0": 5, "1": 23, "2-4": 1, "5-9": 2},
            "empty_reads": 5,
            "answer_gap": gaps,
        },
    }
    assert counts["recommended_pace"] == {"10-20s": 31}


def test_coverage_counts_every_snapshot_with_a_state(counts: dict[str, Any]) -> None:
    coverage = counts["coverage"]
    assert coverage["snapshots"] == 30  # all but the pregame look
    assert coverage["period"] == {"reported": 30}


def test_no_provider_words_or_game_reach_the_day_s_digest_or_its_summary(tmp_path: Path) -> None:
    folder = _game(tmp_path)
    path = mine_recording(folder, tmp_path / "out")
    assert path == tmp_path / "out" / "nflmeta" / "2026-11-15.json"
    written = path.read_text()
    words = path.with_suffix(".md").read_text()
    for text in (written, words):
        for named in (PHRASE, "Velvet", "Quokka", "PIT", "CIN", FOLDER):
            assert named not in text
    assert "## breaks" in words and "nfl team timeout" in words
    digest = read_digest(path, measures=MEASURES)
    assert (digest["kind"], digest["date"], digest["mined"]) == ("nflmeta recordings", "2026-11-15", 1)
    assert json.loads((folder / MINED_FILE).read_text())["digests"] == ["nflmeta/2026-11-15.json"]


def test_a_mined_folder_is_not_counted_again_and_another_game_that_day_pools_with_it(tmp_path: Path) -> None:
    folder = _game(tmp_path)
    path = mine_recording(folder, tmp_path / "out")
    assert path is not None and mine_recording(folder, tmp_path / "out") == path
    assert read_digest(path, measures=MEASURES)["mined"] == 1
    other = _game(tmp_path / "another")  # the same day's other game
    assert mine_recording(other, tmp_path / "out") == path
    pooled = read_digest(path, measures=MEASURES)
    assert pooled["mined"] == 2 and pooled["counts"]["latency"]["plays"] == 44
    assert pooled["counts"]["breaks"]["nfl quarter break"]["count"] == 4


def test_only_an_nflmeta_recording_is_mined(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert mine_recording(tmp_path / "missing", out) is None
    empty = tmp_path / "2026-11-15-PIT-CIN"
    empty.mkdir()
    assert mine_recording(empty, out) is None  # no scoreboards recorded
    other = Recording(tmp_path / "2026-11-16-LAL-BOS")
    other.scoreboard(0, game_row())
    stamp_recording(other.folder, DataSource.BALLDONTLIE, NOW)
    assert mine_recording(other.folder, out) is None
    assert not out.exists()


def test_a_stamped_recording_is_mined_and_an_unreadable_stamp_is_judged_by_its_files(tmp_path: Path) -> None:
    stamped = _game(tmp_path / "stamped")
    stamp_recording(stamped, DataSource.NFLMETA, NOW)
    assert mine_recording(stamped, tmp_path / "out1") is not None
    garbled = _game(tmp_path / "garbled")
    (garbled / "RETENTION.json").write_text("{")
    assert mine_recording(garbled, tmp_path / "out2") is not None


def test_a_garbled_mark_still_says_the_folder_was_counted(tmp_path: Path) -> None:
    folder = _game(tmp_path)
    (folder / MINED_FILE).write_text("{")
    assert mine_recording(folder, tmp_path / "out") is None
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("name", ["PIT-CIN", "2026-11-15-PIT-XYZ", "2026-13-45-PIT-CIN"])
def test_a_folder_not_named_for_a_date_and_two_clubs_cant_be_mined(tmp_path: Path, name: str) -> None:
    rec = Recording(tmp_path / name)
    rec.scoreboard(0, game_row())
    with pytest.raises(ValueError, match="named"):
        mine_recording(rec.folder, tmp_path / "out")


def test_a_recording_whose_scoreboards_never_list_the_game_cant_be_mined(tmp_path: Path) -> None:
    rec = Recording(tmp_path / "2026-11-15-DAL-NYG")
    rec.scoreboard(0, game_row())
    with pytest.raises(ValueError, match="no recorded scoreboard lists DAL @ NYG"):
        mine(rec.folder)


def _small(root: Path) -> Path:
    """Three readable looks (live, halftime, final), one the provider can't read, and some broken lines."""
    rec = Recording(root / "2026-11-16-LAC-BAL")
    teams: dict[str, Any] = {"away": "LAC", "home": "BAL", "game_id": 7}
    rec.scoreboard(0, game_row(**teams), query={"game_id": 7})
    rec.plays(0.5, recorder=True, billed="0")
    rec.scoreboard(10, game_row(game_id=8, away="DAL", home="NYG"), recorder=True)  # the game isn't listed
    rec.scoreboard(20, game_row(**teams, period=2, clock="0:00", detail="Halftime", situation=False), poll=15)
    rec.plays(20.5, {"change_id": 5, "play": None}, {"play": {"play_number": 9}}, recorder=True, billed="x")
    rec.plays(20.7, {"change_id": 6, "play": {"play_number": 9, "quarter": "second"}}, recorder=True)
    rec.scoreboard(35, game_row(**teams, phase="post", period=4, clock="0:00", detail="Final"), billed=None, poll=0)
    rec.raw("live-scores.jsonl", "{not json")
    rec.raw("live-scores.jsonl", "[1, 2]")
    rec.raw("live-scores.jsonl", json.dumps({"received_at": "2026-11-16T01:00:00", "body": {}}))  # no offset
    rec.raw("play-changes.jsonl", json.dumps({"received_at": 5, "body": {}}))
    rec.raw("play-changes.jsonl", json.dumps({"received_at": "yesterday", "body": {"data": "x", "meta": "y"}}))
    return rec.folder


def test_coverage_counts_per_field_across_live_halftime_and_final(tmp_path: Path) -> None:
    coverage = mine(_small(tmp_path))["coverage"]
    assert coverage["snapshots"] == 3
    for field in ("score", "period", "clock", "interval"):
        assert coverage[field] == {"reported": 3}
    assert coverage["possession"] == {"reported": 1, "not_applicable": 2}  # no one has it over halftime
    assert coverage["receiving"] == {"unavailable": 1, "not_applicable": 2}  # halftime's, unseen here
    assert coverage["down_distance"] == coverage["spot"] == {"reported": 1, "not_applicable": 2}
    assert coverage["timeouts"] == {"inferred": 1, "not_applicable": 2}
    assert coverage["challenges"] == {"inferred": 2, "not_applicable": 1}


def test_failed_looks_unreadable_lines_and_rows_and_a_recording_without_whole_reads(tmp_path: Path) -> None:
    counts = mine(_small(tmp_path))
    assert counts["replay"] == {"scoreboards": 4, "looks_failed": 1, "unreadable_lines": 5, "unreadable_rows": 3}
    assert counts["order"]["history_reads"] == 0
    assert "vanished_plays" not in counts["order"] and "returned_plays" not in counts["order"]
    assert counts["billing"]["live-scores"]["billed_rows"] == 3
    assert counts["billing"]["live-scores"]["billed_per_read"] == {"1": 3}
    assert counts["billing"]["play-changes"] == {
        "requests": 3,
        "billed_rows": 1,  # an unreadable count isn't billed
        "billed_per_read": {"0": 1, "1": 1},
        "rows_per_read": {"0": 1, "1": 1, "2-4": 1},
        "empty_reads": 1,
        "answer_gap": {"0-1s": 1, "20-30s": 1},
    }
    assert counts["billing"]["live-scores"]["answer_gap"] == {"10-20s": 3}
    assert counts["recommended_pace"] == {"10-20s": 3}  # 10 s twice and 15 s once
    assert counts["breaks"] == {  # the halftime row doesn't say when it was written: NFLMeta's observation dates it
        "nfl halftime": {
            "count": 1,
            "onsets_observed": 1,
            "onset_to_receipt": {"20-30s": 1},
            "onset_to_next_action": {},
            "receipt_to_next_action_receipt": {},
        }
    }
    assert counts["latency"]["plays"] == 0 and counts["latency"]["score_moves"] == 0
    assert counts["cadence"] == {"snap_gap": {}, "quarter_wall": {}}


def test_the_guard_refuses_a_digest_holding_anything_off_its_lists(tmp_path: Path) -> None:
    path = mine_recording(_game(tmp_path), tmp_path / "out")
    assert path is not None
    digest = read_digest(path, measures=MEASURES)
    check_digest(digest, measures=MEASURES)
    counts = digest["counts"]
    with pytest.raises(DigestLeak, match="a name in counts isn't a declared measure"):
        check_digest({**digest, "counts": {**counts, "PIT": 1}}, measures=MEASURES)
    with pytest.raises(DigestLeak, match=r"the value at counts\.latency\.plays isn't a count"):
        check_digest({**digest, "counts": {**counts, "latency": {"plays": PHRASE}}}, measures=MEASURES)
    with pytest.raises(DigestLeak, match=r"the value at counts\.latency\.plays isn't a count"):
        check_digest({**digest, "counts": {**counts, "latency": {"plays": 6.5}}}, measures=MEASURES)


def test_every_kind_of_score_and_a_play_a_penalty_wiped_out(tmp_path: Path) -> None:
    """NE scores a safety, a field goal and a touchdown with a two-point try; NYJ's touchdown is wiped out by a
    penalty, and a field goal of theirs shows on the scoreboard with no play behind it."""
    rec = Recording(tmp_path / "2026-11-17-NYJ-NE")
    teams: dict[str, Any] = {"away": "NYJ", "home": "NE"}
    rec.scoreboard(0, game_row(**teams))
    rec.plays(0.5, cursor=None, more=True, next_cursor=f"{PHRASE} never read")  # a whole read left unfinished
    plays = [
        change(1, 10, written=10, quarter=1, play_type="safety", offense="NYJ"),
        change(2, 20, written=30, quarter=1, play_type="field_goal_good", offense="NE", field_goal_result="made"),
        change(
            3,
            30,
            written=50,
            quarter=1,
            play_type="rushing_touchdown",
            offense="NE",
            touchdown=True,
            two_point_conv_result="success",
        ),
        change(
            4,
            40,
            written=60,
            quarter=1,
            play_type="passing_touchdown",
            offense="NYJ",
            touchdown=True,
            description=f"{PHRASE} TOUCHDOWN. PENALTY on NYJ-{PHRASE}, Holding, 10 yards, enforced. - No Play.",
        ),
    ]
    for at, row, scores in zip((20, 40, 60, 70), plays, ((0, 2), (0, 5), (0, 13), (0, 13))):
        rec.scoreboard(at, game_row(**teams, scores=scores))
        rec.plays(at + 0.5, row)
    unwritten = [change(5, 50, written=0, quarter=1), change(6, 50, written=0, quarter=1, revision=2)]
    for row in unwritten:
        del row["changed_at"]  # rows that don't say when the feed wrote them
    for at, row, state in zip((80, 100), unwritten, ("out", "questionable_to_return")):
        rec.scoreboard(at, game_row(**teams, scores=(0, 13), injuries=(injury(at - 5, state),)))
        rec.plays(at + 0.5, row)
    rec.scoreboard(75, game_row(**teams, scores=(0, 13), injuries=(injury(74),)))
    rec.scoreboard(105, game_row(**teams, scores=(0, 13), period=2))
    rec.plays(105.5, change(7, 60, written=105, quarter=2))  # a quarter of one play has no wall to measure
    rec.scoreboard(110, game_row(**teams, scores=(3, 13), period=2))
    counts = mine(rec.folder)
    assert sum(counts["cadence"]["quarter_wall"].values()) == 1
    latency = counts["latency"]
    assert (latency["score_moves"], latency["scoreboard_first"], latency["never_explained"]) == (4, 3, 1)
    assert latency["scoreboard_lead"] == {"0-1s": 3}  # 0.5 s each
    assert counts["order"]["revision_delay"] == {"20-30s": 1}  # 20 s, by arrival, the rows not saying when written
    assert counts["order"]["history_reads"] == 0
    assert counts["breaks"]["nfl injury timeout"]["count"] == 2  # questionable, out, then questionable again


def test_a_recording_the_provider_cant_read_cant_be_mined(tmp_path: Path) -> None:
    rec = Recording(tmp_path / FOLDER)
    rec.scoreboard(0, game_row(phase="halfway"))
    with pytest.raises(ValueError, match="the provider read none of the recorded scoreboards"):
        mine(rec.folder)


def test_a_change_id_is_read_as_the_feed_writes_it_a_string_of_digits() -> None:
    from omni.telemetry.nflmeta_mine import _change_id

    assert _change_id("40213") == 40213
    assert _change_id(40213) == 40213
    assert _change_id("c-7") is None
    assert _change_id(None) is None
