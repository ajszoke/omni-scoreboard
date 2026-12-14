"""NFLMeta's miner for the expiry sweep: a recording, the NFL runner's log or the shared app's log, each counted into
the day's digests and marked mined, and nothing else kept."""

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from omni.app.app_log import APP_LOG_FILE
from omni.app.expiry import MINERS, TELEMETRY
from omni.app.run_log import RUN_LOG_FILE
from omni.providers.rights import DataSource, retention_stamp
from omni.telemetry.digest import MINED_FILE
from omni.telemetry.miners import NflMetaMiner
from tests.nflmeta_recording import PHRASE
from tests.test_telemetry_nflmeta import FOLDER, _game
from tests.test_telemetry_runner_log import NIGHT_ONE
from tools import nflmeta_mine as tool

_STAMP = retention_stamp(DataSource.NFLMETA, datetime(2026, 11, 15, 23, 0, tzinfo=timezone.utc))


def _kept(root: Path) -> list[str]:
    """Everything the miner left under the telemetry root, by its path from there."""
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def test_the_sweep_mines_nflmeta_into_the_telemetry_root_and_marks_each_folder_in_itself() -> None:
    miner = MINERS[DataSource.NFLMETA]
    assert isinstance(miner, NflMetaMiner) and miner._root == TELEMETRY
    assert miner.digest_for(Path("2026-11-15-PIT-CIN"), _STAMP) == Path("2026-11-15-PIT-CIN") / MINED_FILE


def test_a_recording_is_counted_into_its_day_and_not_counted_twice(tmp_path: Path) -> None:
    miner = NflMetaMiner(tmp_path / "telemetry")
    folder = _game(tmp_path / "recordings")
    digest = miner.mine(folder, _STAMP)
    assert digest == tmp_path / "telemetry" / "nflmeta" / "2026-11-15.json"
    assert miner.digest_for(folder, _STAMP).is_file() and PHRASE not in digest.read_text()
    assert miner.mine(folder, _STAMP) == digest
    assert _kept(tmp_path / "telemetry") == [".lock", "nflmeta/2026-11-15.json", "nflmeta/2026-11-15.md"]
    assert FOLDER not in "".join(_kept(tmp_path / "telemetry"))


def test_a_run_s_log_folder_is_counted_night_by_night_and_no_redacted_log_is_kept(tmp_path: Path) -> None:
    miner = NflMetaMiner(tmp_path / "telemetry")
    folder = tmp_path / "logs" / "2026-11-15-PIT-CIN"
    folder.mkdir(parents=True)
    (folder / RUN_LOG_FILE).write_text("\n".join(NIGHT_ONE) + "\n")
    digest = miner.mine(folder, _STAMP)
    assert digest == tmp_path / "telemetry" / "nfl-runner" / "2026-11-15.json"
    assert digest is not None and PHRASE not in digest.read_text() and "22920" not in digest.read_text()
    assert _kept(tmp_path / "telemetry") == [".lock", "nfl-runner/2026-11-15.json", "nfl-runner/2026-11-15.md"]


def test_a_run_log_folder_without_a_dated_name_is_dated_by_its_stamp(tmp_path: Path) -> None:
    miner = NflMetaMiner(tmp_path / "telemetry")
    folder = tmp_path / "logs" / "a-run"
    folder.mkdir(parents=True)
    (folder / RUN_LOG_FILE).write_text(f"no run started: {PHRASE}\n")
    digest = miner.mine(folder, _STAMP)
    assert digest is not None and digest.name == f"{date(2026, 11, 15).isoformat()}.json"
    assert PHRASE not in digest.read_text()


def test_an_empty_run_log_mines_nothing(tmp_path: Path) -> None:
    folder = tmp_path / "logs" / "2026-11-15-PIT-CIN"
    folder.mkdir(parents=True)
    (folder / RUN_LOG_FILE).write_text("")
    assert NflMetaMiner(tmp_path / "telemetry").mine(folder, _STAMP) is None


def test_the_shared_app_s_log_folder_is_counted_into_its_day(tmp_path: Path) -> None:
    miner = NflMetaMiner(tmp_path / "telemetry")
    folder = tmp_path / "shared" / "2026-11-15T230000Z"
    folder.mkdir(parents=True)
    (folder / APP_LOG_FILE).write_text(f"up 18:00:00: nfl:nflmeta:4021:live (rotation)\n{PHRASE}\n")
    digest = miner.mine(folder, _STAMP)
    assert digest == tmp_path / "telemetry" / "shared-app" / "2026-11-15.json"
    assert PHRASE not in digest.read_text() and "4021" not in digest.read_text()


def test_a_folder_that_is_none_of_them_holds_nothing_to_mine(tmp_path: Path) -> None:
    assert NflMetaMiner(tmp_path / "telemetry").mine(tmp_path, _STAMP) is None


def test_the_tool_mines_a_recording_or_a_run_s_log_and_prints_only_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "telemetry"
    folder = _game(tmp_path / "recordings")
    assert tool.main(["--out", str(out), "recording", str(folder)]) == 0
    day = out / "nflmeta" / "2026-11-15.json"
    assert capsys.readouterr().out == f"{day}\n{day.with_suffix('.md')}\n"
    (folder / MINED_FILE).write_text("{")
    assert tool.main(["--out", str(out), "recording", str(folder)]) == 1
    assert "nothing written" in capsys.readouterr().out
    logs = tmp_path / "logs" / "2026-11-15-PIT-CIN"
    logs.mkdir(parents=True)
    (logs / RUN_LOG_FILE).write_text("\n".join(NIGHT_ONE) + "\n")
    assert tool.main(["--out", str(out), "runner-log", str(logs)]) == 0
    night = out / "nfl-runner" / "2026-11-15.json"
    printed = capsys.readouterr().out
    assert printed == f"{night}\n{night.with_suffix('.md')}\n" and PHRASE not in printed
    undated = tmp_path / "logs" / "a-run"
    undated.mkdir()
    with pytest.raises(SystemExit):
        tool.main(["--out", str(out), "runner-log", str(undated)])
    (undated / RUN_LOG_FILE).write_text("")
    assert tool.main(["--out", str(out), "runner-log", str(undated), "--first-date", "2026-11-19"]) == 0
