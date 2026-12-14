"""A day's digest: counts alone, in buckets where they were spans, guarded, pooled across what's mined for the day, and
each folder counted once."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from omni.core.enum import League
from omni.telemetry.digest import (
    BUCKETS,
    MINED_FILE,
    SCHEMA,
    DigestKind,
    DigestLeak,
    check_digest,
    count_histogram,
    counted,
    folder_day,
    measures_of,
    merge,
    mined_into,
    pool,
    read_digest,
    span_histogram,
    summary,
)

DAY = date(2026, 12, 13)
MEASURES = measures_of(League, names=("cards", "took"))


def _digest(**changes: Any) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "kind": "shared app logs",
        "date": "2026-12-13",
        "mined": 1,
        "counts": {"cards": {"nfl": 2}},
    } | changes


def test_spans_are_counted_by_bucket_and_one_that_runs_backward_by_its_size() -> None:
    assert span_histogram([0, 0.999, 1, 59.9, 60, 3_599, 3_600, 86_400, -9.5, -0.5]) == {
        "0-1s": 2,
        "1-2s": 1,
        "30-60s": 1,
        "1-2m": 1,
        "30-60m": 1,
        "1h+": 2,
        "minus 0-1s": 1,
        "minus 5-10s": 1,
    }
    assert span_histogram([]) == {}
    assert count_histogram([0, 1, 4, 5, 24, 25, 99, 100, 7_000]) == {
        "0": 1,
        "1": 1,
        "2-4": 1,
        "5-9": 1,
        "10-24": 1,
        "25-49": 1,
        "50-99": 1,
        "100+": 2,
    }
    assert counted(["b", "a", "b"]) == {"a": 1, "b": 2}
    assert {"0-1s", "minus 1h+", "100+"} <= BUCKETS and "nfl" in MEASURES and "took" in MEASURES


def test_tallies_merge_name_by_name() -> None:
    merged = merge({"cards": {"nfl": 2}, "runs": 1}, {"cards": {"nfl": 1, "nba": 4}, "took": {"0-1s": 3}, "runs": 2})
    assert merged == {"cards": {"nba": 4, "nfl": 3}, "runs": 3, "took": {"0-1s": 3}}
    with pytest.raises(DigestLeak, match="cards is a count on one side and a tally on the other"):
        merge({"cards": 1}, {"cards": {"nfl": 1}})


@pytest.mark.parametrize(
    ("digest", "message"),
    [
        ([1], "a digest holds a schema"),
        (_digest(extra=1), "a digest holds a schema"),
        (_digest(schema="omni-mined/1"), "schema isn't this one"),
        (_digest(kind="nfl runner log"), "kind isn't one of ours"),
        (_digest(date=20261213), "date isn't a date"),
        (_digest(date="2026-12-32"), "date isn't a date"),
        (_digest(date="20261213"), "date isn't a date"),
        (_digest(mined=-1), "count of folders isn't a count"),
        (_digest(mined=True), "count of folders isn't a count"),
        (_digest(counts=[1]), "counts isn't a tally"),
        (_digest(counts={"PIT @ CIN": 1}), "a name in counts isn't a declared measure"),
        (_digest(counts={"cards": {"4021": 1}}), r"a name in counts\.cards isn't a declared measure"),
        (_digest(counts={"cards": {"nfl": 1.5}}), r"the value at counts\.cards\.nfl isn't a count"),
        (_digest(counts={"cards": {"nfl": "7-3"}}), r"the value at counts\.cards\.nfl isn't a count"),
        (_digest(counts={"took": {"0-1s": -1}}), r"the value at counts\.took\.0-1s isn't a count"),
        (_digest(counts={1: 1}), "a name in counts isn't a declared measure"),
    ],
)
def test_the_guard_refuses_anything_but_declared_names_and_counts(digest: Any, message: str) -> None:
    with pytest.raises(DigestLeak, match=message):
        check_digest(digest, measures=MEASURES)


def test_the_guard_passes_counts_under_declared_names_and_an_http_status() -> None:
    check_digest(_digest(counts={"cards": {"nfl": 2, "503": 1}, "took": {"0-1s": 0}}), measures=MEASURES)


def test_a_folder_s_day_is_its_name_s_or_else_the_one_given() -> None:
    assert folder_day(Path("2026-11-19-NYJ-NE"), DAY) == date(2026, 11, 19)
    assert folder_day(Path("2026-12-14T010203Z"), DAY) == date(2026, 12, 14)
    assert folder_day(Path("a-run"), DAY) == DAY


def test_a_folder_s_counts_pool_into_its_day_once(tmp_path: Path) -> None:
    root, first, second = tmp_path / "telemetry", tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    assert mined_into(first, root) is None
    kind = DigestKind.SHARED_APP_LOGS
    (path,) = pool(first, root, [(kind, DAY, {"cards": {"nfl": 2}})], measures=MEASURES)
    assert path == root / "shared-app" / "2026-12-13.json"
    assert mined_into(first, root) == [path]
    assert pool(first, root, [(kind, DAY, {"cards": {"nfl": 2}})], measures=MEASURES) == [path]  # not again
    pool(second, root, [(kind, DAY, {"cards": {"nba": 1}, "took": {"0-1s": 1}})], measures=MEASURES)
    digest = read_digest(path, measures=MEASURES)
    assert (digest["mined"], digest["counts"]) == (2, {"cards": {"nba": 1, "nfl": 2}, "took": {"0-1s": 1}})
    assert path.with_suffix(".md").read_text() == summary(digest)
    assert sorted(p.name for p in path.parent.iterdir()) == ["2026-12-13.json", "2026-12-13.md"]  # nothing partial


def test_a_tally_off_its_list_is_refused_before_anything_is_written(tmp_path: Path) -> None:
    folder = tmp_path / "one"
    folder.mkdir()
    with pytest.raises(DigestLeak, match="isn't a declared measure"):
        pool(folder, tmp_path / "telemetry", [(DigestKind.NFLMETA_RECORDINGS, DAY, {"PIT": 1})], measures=MEASURES)
    assert not (tmp_path / "telemetry").exists() and not (folder / MINED_FILE).exists()


def test_a_day_s_file_that_isn_t_the_digest_it_should_be_is_refused(tmp_path: Path) -> None:
    root, folder = tmp_path / "telemetry", tmp_path / "one"
    folder.mkdir()
    path = root / "nflmeta" / "2026-12-13.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(_digest()))  # a shared app log's digest where a recording's belongs
    with pytest.raises(DigestLeak, match="another kind or day"):
        pool(folder, root, [(DigestKind.NFLMETA_RECORDINGS, DAY, {"cards": {"nfl": 1}})], measures=MEASURES)
    path.write_text("{")
    with pytest.raises(DigestLeak, match="isn't JSON"):
        read_digest(path, measures=MEASURES)
    assert not (folder / MINED_FILE).exists()


def test_a_mark_names_its_digests_and_a_garbled_one_still_says_mined(tmp_path: Path) -> None:
    root = tmp_path / "telemetry"
    (tmp_path / MINED_FILE).write_text(json.dumps({"digests": ["nflmeta/2026-12-13.json", 7]}))
    assert mined_into(tmp_path, root) == [root / "nflmeta" / "2026-12-13.json"]
    (tmp_path / MINED_FILE).write_text(json.dumps({"other": 1}))
    assert mined_into(tmp_path, root) == []


def test_the_summary_lists_each_section_and_holds_nothing_more() -> None:
    digest = _digest(counts={"runs": 3, "took": {}, "cards": {"nfl": {"up": 2, "down": 1}, "nba": 1}})
    assert summary(digest) == (
        "# Shared app logs, 2026-12-13\n"
        "\n"
        "Our own counts, pooled across the 1 folders mined for the day: no ids, no times of day, no scores, nothing"
        " in order. A span is counted in its bucket.\n"
        "\n"
        "## cards\n"
        "\n"
        "- nba: 1\n"
        "- nfl: down 1, up 2\n"
        "\n"
        "## runs\n"
        "\n"
        "- 3\n"
        "\n"
        "## took\n"
        "\n"
    )
    assert summary(_digest(counts={"cards": {"nfl": {}}})).endswith("- nfl: none\n")
    assert summary(_digest(counts={"cards": {"nfl": {"up": {"nba": 1}}}})).endswith("- nfl: up (nba 1)\n")
    assert [kind.folder for kind in DigestKind] == ["nflmeta", "nfl-runner", "shared-app"]
