"""``tools/redact_run_log.py``: redacting the NFL runner's log for a one-off bundle, and the export gate, which fails
closed on anything it can't vouch for.

The gate is tried on a clean review bundle (copies of the repo under ``repo/``, a day's digest and its summary, a
redacted log and a plan allowed by hand), as a folder and as a zip, and then on each kind of file it must refuse:
suffixes that could hide a log, raw and shared-app logs, digests and summaries that aren't ours, repo copies that
aren't committed, links, special files, and archives past their limits. Its output names files and reason codes, never
what a file says. The repo copies are vouched for by a git repo of the tests' own, never this checkout's history.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from omni.app.app_log import APP_LOG_FILE
from omni.telemetry.nflmeta_mine import mine_recording
from omni.telemetry.runner_log_redact import lines_to_redact, redact
from tests.nflmeta_recording import PHRASE
from tests.test_telemetry_nflmeta import _game
from tests.test_telemetry_runner_log import NIGHT_TWO, NOV_19, NOV_19_DATE
from tools import redact_run_log as tool

REDACTED = "\n".join(redact(NIGHT_TWO).lines) + "\n"
RAW = "\n".join(NIGHT_TWO) + "\n"
SHARED = f"omni.app: quad_128x64, leagues nfl\nup 20:15:00: nfl:nflmeta:4021:live (rotation)\n{PHRASE}\n"
# The invented repo files the bundles below copy under repo/, committed in the tests' own repo.
COMMITTED = {
    "AGENTS.md": "# AGENTS.md\n",
    "omni/app/loop.py": "x = 1\n",
    "docs/BACKLOG.yaml": "items: []\n",
    "pyproject.toml": "[tool.black]\n",
    "ok.yml": "a: 1\n",
    "ok.md": "fine\n",
    "twenty.md": "x" * 20,
}


def _git(repo: Path, *args: str) -> None:
    environment = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    identity = ["-c", "user.name=tests", "-c", "user.email=tests@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(repo), *identity, *args], check=True, capture_output=True, env=environment)


def _repo(root: Path, files: Mapping[str, str], *, object_format: str = "sha1") -> Path:
    """A git repo at ``root`` with ``files`` committed."""
    root.mkdir(parents=True)
    _git(root, "init", "-q", f"--object-format={object_format}")
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "invented files")
    return root


@pytest.fixture(scope="module")
def committed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _repo(tmp_path_factory.mktemp("committed") / "repo", COMMITTED)


@pytest.fixture(autouse=True)
def _vouched_by_the_tests_own_repo(committed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool, "_ROOT", committed)


# --- writing -----------------------------------------------------------------------------------------------------


def test_the_tool_writes_a_redacted_log_printing_counts_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log, out = tmp_path / "runner.log", tmp_path / "bundle" / "nfl-2026-11-19.redacted.log"
    log.write_text("\n".join(NOV_19) + "\n")
    assert tool.main([str(log), "--out", str(out), "--first-date", "2026-11-19"]) == 0
    assert out.read_text() == "\n".join(redact(NOV_19, first_date=NOV_19_DATE).lines) + "\n"
    printed = capsys.readouterr()
    assert printed.out == f"{out}: 20 lines kept, 18 replaced, 1 not kept\n" and printed.err == ""
    assert tool.main([str(log), "--out", str(out)]) == 1  # never over a file that's there
    printed = capsys.readouterr()
    assert printed.out == "" and printed.err == f"{out} is already there; not overwritten\n"
    assert out.read_text().startswith("# omni-redacted-run-log/1 | night 2026-11-19 |")


def test_the_tool_redacts_the_runner_s_log_alone_and_never_into_the_kept_telemetry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shared = tmp_path / APP_LOG_FILE
    shared.write_text(SHARED)
    out = tmp_path / "out.redacted.log"
    assert tool.main([str(shared), "--out", str(out)]) == 1
    assert capsys.readouterr().err == f"{shared} has no run of the NFL runner in it; not redacted\n"
    assert not out.exists()
    log = tmp_path / "runner.log"
    log.write_text(RAW)
    telemetry = tmp_path / "telemetry"
    kept = telemetry / "nfl-runner" / "x.redacted.log"
    assert tool._write(log, kept, None, telemetry=telemetry) == 1
    assert capsys.readouterr().err == f"{kept} is under {telemetry}, which keeps counts alone; not written\n"
    assert not kept.exists()


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["runner.log"],
        ["--out", "out.log"],
        ["--check", "sources", "--out", "out.log"],
        ["--check", "a", "--first-date", "2026-11-19"],
        ["runner.log", "--out", "out.log", "--allow", "x.md"],
    ],
)
def test_the_tool_wants_a_log_and_out_or_only_paths_to_check(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        tool.main(argv)
    assert stopped.value.code == 2


# --- the gate: a clean bundle ------------------------------------------------------------------------------------


def _bundle(root: Path, tmp_path: Path) -> Path:
    """A review bundle that passes: the repo's docs and source under repo/, a day's digest and its summary, a
    redacted runner log and a plan (allowed by hand)."""
    (root / "repo" / "omni" / "app").mkdir(parents=True)
    (root / "repo" / "docs").mkdir()
    (root / "repo" / "AGENTS.md").write_text("# AGENTS.md\n")
    (root / "repo" / "omni" / "app" / "loop.py").write_text("x = 1\n")
    (root / "repo" / "docs" / "BACKLOG.yaml").write_text("items: []\n")
    (root / "repo" / "pyproject.toml").write_text("[tool.black]\n")
    digest = mine_recording(_game(tmp_path / "recordings"), tmp_path / "telemetry")
    assert digest is not None
    (root / "telemetry").mkdir()
    shutil.copy(digest, root / "telemetry" / digest.name)
    shutil.copy(digest.with_suffix(".md"), root / "telemetry" / digest.with_suffix(".md").name)
    (root / "evidence").mkdir()
    (root / "evidence" / "nfl.redacted.log").write_text(REDACTED)
    (root / "plans").mkdir()
    (root / "plans" / "round-12.md").write_text("# Round 12\n")
    return root


def _zipped(folder: Path, archive: Path) -> Path:
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zipped:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                zipped.write(path, path.relative_to(folder).as_posix())
    return archive


def test_a_clean_bundle_passes_as_a_folder_and_as_a_zip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sources = _bundle(tmp_path / "sources", tmp_path)
    allow = ["--allow", "plans/round-12.md", "--allow", "evidence/nfl.redacted.log"]
    assert tool.main(["--check", str(sources), *allow]) == 0
    assert capsys.readouterr().out == "checked 8 files: 0 can't be vouched for\n"
    bundle = _zipped(sources, tmp_path / "round-12.zip")
    assert tool.main(["--check", str(bundle), *allow]) == 0
    assert capsys.readouterr().out == "checked 8 files: 0 can't be vouched for\n"
    alone = str(sources / "evidence" / "nfl.redacted.log")
    assert tool.main(["--check", alone, "--allow", alone]) == 0  # a file given on its own is named as given
    capsys.readouterr()


def test_a_plan_or_a_redacted_log_not_allowed_by_hand_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sources = _bundle(tmp_path / "sources", tmp_path)
    assert tool.main(["--check", str(sources)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        f"{sources.as_posix()}/evidence/nfl.redacted.log: redacted-log (allow it by name only for a bundle deleted"
        " within the week)",
        f"{sources.as_posix()}/plans/round-12.md: unvetted-type",
        "checked 8 files: 2 can't be vouched for",
    ]


# --- the gate: what it refuses -----------------------------------------------------------------------------------


def _refusals(capsys: pytest.CaptureFixture[str]) -> dict[str, str]:
    printed = capsys.readouterr().out
    assert PHRASE not in printed and "4021" not in printed  # names and codes only
    return {line.rpartition(": ")[0]: line.rpartition(": ")[2] for line in printed.splitlines()[:-1]}


@pytest.mark.parametrize("name", ["notes.txt", "run.log.gz", "answers.jsonl", "table.csv", "README", ".hidden"])
def test_a_file_it_can_t_vouch_for_by_its_kind_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    (tmp_path / name).write_text(RAW)
    assert tool.main(["--check", str(tmp_path)]) == 1
    assert _refusals(capsys) == {f"{tmp_path.as_posix()}/{name}": "unvetted-type"}


def test_logs_pass_only_redacted_and_the_shared_app_s_never(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "runner.log").write_text(RAW)
    (tmp_path / APP_LOG_FILE).write_text("# omni-redacted-run-log/1 | formats: none | no NFLMeta text or ids\n")
    (tmp_path / "board.log").write_text(SHARED)
    (tmp_path / "plain.log").write_text("20:00:00  final: no more polling\n")  # our words, but no redacted header
    (tmp_path / "touched.log").write_text(REDACTED + f"20:00:00    ! late play: {PHRASE}\n")
    root = tmp_path.as_posix()
    every = [
        arg
        for name in ("runner.log", APP_LOG_FILE, "board.log", "plain.log", "touched.log")
        for arg in ("--allow", name)
    ]
    assert tool.main(["--check", str(tmp_path), *every]) == 1  # allowing a log never vouches for what's in it
    printed = capsys.readouterr().out
    assert printed.splitlines() == [
        f"{root}/{APP_LOG_FILE}: shared-app-log",
        f"{root}/board.log: shared-app-log",
        f"{root}/plain.log: unredacted-log (no redacted log's header)",
        f"{root}/runner.log: unredacted-log (no redacted log's header)",
        f"{root}/touched.log: unredacted-log (1 lines would change under redaction)",
        "checked 5 files: 5 can't be vouched for",
    ]
    assert PHRASE not in printed and lines_to_redact(RAW.splitlines()) > 0


def test_a_digest_passes_only_as_ours_and_its_summary_only_as_its_own(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    digest = mine_recording(_game(tmp_path / "recordings"), tmp_path / "telemetry")
    assert digest is not None
    sources = tmp_path / "sources"
    sources.mkdir()
    shutil.copy(digest, sources / "day.json")
    (sources / "day.md").write_text(digest.with_suffix(".md").read_text() + f"{PHRASE}\n")
    (sources / "raw.json").write_text(f'{{"body": "{PHRASE}"}}')
    (sources / "broken.json").write_bytes(b"\xff\xfe")
    (sources / "lonely.md").write_text("# a summary with no digest\n")
    assert tool.main(["--check", str(sources)]) == 1
    root = sources.as_posix()
    assert _refusals(capsys) == {
        f"{root}/broken.json": "not-a-digest",
        f"{root}/day.md": "summary-mismatch",
        f"{root}/lonely.md": "unvetted-type",
        f"{root}/raw.json": "not-a-digest",
    }


def test_repo_copies_pass_only_as_text_with_a_reviewed_suffix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "binary.md").write_bytes(b"PK\x03\x04\x00")
    (repo / "nul.py").write_text("x = '\x00'\n")
    (repo / "requirements.txt").write_text("pytest\n")
    (repo / "ok.yml").write_text("a: 1\n")
    assert tool.main(["--check", str(tmp_path)]) == 1
    root = tmp_path.as_posix()
    assert _refusals(capsys) == {
        f"{root}/repo/binary.md": "not-text",
        f"{root}/repo/nul.py": "not-text",
        f"{root}/repo/requirements.txt": "unvetted-type",
    }


def test_a_repo_copy_passes_only_byte_for_byte_a_file_the_repo_committed_and_never_by_hand(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "sources" / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "AGENTS.md").write_text("# AGENTS.md\n")  # committed, under any name
    (repo / "docs" / "renamed.yaml").write_text("items: []\n")
    (repo / "docs" / "notes.md").write_text(f"# AGENTS.md\n{SHARED}")  # a log under a doc's name
    (repo / "loop.py").write_text("x = 1\n\n")  # one byte more than the committed file
    calls: list[Sequence[str]] = []

    def git(command: Sequence[str]) -> bytes:
        calls.append(command)
        return tool._git(command)

    sources = tmp_path / "sources"
    assert tool.main(["--check", str(sources), "--allow", "repo/docs/notes.md"], git=git) == 1
    root = sources.as_posix()
    assert _refusals(capsys) == {f"{root}/repo/docs/notes.md": "not-committed", f"{root}/repo/loop.py": "not-committed"}
    assert len(calls) == 2 and all(["-c", "protocol.allow=never"] == list(call[3:5]) for call in calls)  # asked once
    calls.clear()
    (repo / "docs" / "notes.md").unlink()
    (repo / "loop.py").unlink()
    assert tool.main(["--check", str(sources)], git=git) == 0
    assert capsys.readouterr().out == "checked 2 files: 0 can't be vouched for\n"
    (tmp_path / "plain").mkdir()
    (tmp_path / "plain" / "day.redacted.log").write_text(REDACTED)
    assert tool.main(["--check", str(tmp_path / "plain"), "--allow", "day.redacted.log"], git=git) == 0
    assert len(calls) == 2  # no repo copy, no git
    capsys.readouterr()


def test_a_file_only_staged_isn_t_committed_and_a_sha256_repo_vouches_by_its_own_ids(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    own = _repo(tmp_path / "own", {"kept.md": "kept\n"}, object_format="sha256")
    (own / "staged.md").write_text("staged only\n")
    _git(own, "add", "staged.md")  # in the object store, on no branch
    repo = tmp_path / "sources" / "repo"
    repo.mkdir(parents=True)
    (repo / "kept.md").write_text("kept\n")
    (repo / "staged.md").write_text("staged only\n")
    assert tool.main(["--check", str(tmp_path / "sources")], repo=own) == 1
    assert _refusals(capsys) == {f"{(repo / 'staged.md').as_posix()}": "not-committed"}


@pytest.mark.parametrize("answer", ["not a repo", "no git", "timed out", "unknown ids", "garbled"])
def test_when_git_can_t_list_the_repo_s_history_no_repo_copy_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], answer: str
) -> None:
    repo = tmp_path / "sources" / "repo"
    repo.mkdir(parents=True)
    (repo / "AGENTS.md").write_text("# AGENTS.md\n")

    def git(command: Sequence[str]) -> bytes:
        if answer == "not a repo":
            return tool._git([*command[:2], str(tmp_path / "nowhere"), *command[3:]])
        if answer == "no git":
            raise FileNotFoundError("git")
        if answer == "timed out":
            raise subprocess.TimeoutExpired(list(command), 120)
        return b"sha512\n" if answer == "unknown ids" else b"\xff\xfe"

    assert tool.main(["--check", str(tmp_path / "sources")], git=git) == 1
    assert _refusals(capsys) == {
        f"{(repo / 'AGENTS.md').as_posix()}": "not-committed (git couldn't list the repo's history)"
    }


def test_links_special_files_and_what_can_t_be_read_fail(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sources = tmp_path / "sources"
    (sources / "repo").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "runner.log").write_text(RAW)
    (sources / "repo" / "linked.md").symlink_to(outside / "runner.log")
    (sources / "folder").symlink_to(outside)
    os.mkfifo(sources / "pipe.md")
    locked = sources / "repo" / "locked.md"
    locked.write_text("# locked\n")
    locked.chmod(0)
    shut = sources / "shut"
    shut.mkdir()
    (shut / "inside.md").write_text("x\n")
    shut.chmod(0)
    try:
        assert tool.main(["--check", str(sources), str(tmp_path / "missing"), str(sources / "folder")]) == 1
        root = sources.as_posix()
        assert _refusals(capsys) == {
            f"{root}/folder": "symlink",
            f"{root}/pipe.md": "special-file",
            f"{root}/repo/linked.md": "symlink",
            f"{root}/repo/locked.md": "unreadable",
            f"{root}/shut": "unreadable",
            f"{(tmp_path / 'missing').as_posix()}": "missing",
        }
    finally:
        shut.chmod(0o755)
        locked.chmod(0o644)


# --- the gate: archives ------------------------------------------------------------------------------------------


def _zip(path: Path, members: dict[str, str | bytes], *, compression: int = zipfile.ZIP_STORED) -> Path:
    with zipfile.ZipFile(path, "w", compression) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def test_members_are_vetted_as_files_are_in_archives_inside_archives_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    inner = _zip(tmp_path / "inner.zip", {"runner.log": RAW, "repo/ok.md": "fine\n", "notes.txt": PHRASE})
    bundle = _zip(tmp_path / "bundle.zip", {"inner.zip": inner.read_bytes(), "ok.redacted.log": REDACTED, "d/": ""})
    folder = tmp_path / "sources"
    folder.mkdir()
    shutil.copy(bundle, folder / "bundle.zip")
    allow = ["--allow", "inner.zip/notes.txt", "--allow", "ok.redacted.log", "--allow", "bundle.zip/ok.redacted.log"]
    assert tool.main(["--check", str(bundle), str(folder), *allow]) == 1
    at, inside = bundle.as_posix(), f"{folder.as_posix()}/bundle.zip"
    assert capsys.readouterr().out.splitlines() == [
        f"{at}:inner.zip:runner.log: unredacted-log (no redacted log's header)",
        f"{inside}:inner.zip:runner.log: unredacted-log (no redacted log's header)",
        f"{inside}:inner.zip:notes.txt: unvetted-type",  # allowed by its path within what was given
        "checked 8 files: 3 can't be vouched for",
    ]


def test_archives_past_their_limits_or_that_can_t_be_read_fail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    deepest = _zip(tmp_path / "z1.zip", {"repo/a.md": "a\n"})
    deeper = _zip(tmp_path / "z2.zip", {"z1.zip": deepest.read_bytes()})
    deep = _zip(tmp_path / "z3.zip", {"z2.zip": deeper.read_bytes()})
    nested = _zip(tmp_path / "nested.zip", {"z3.zip": deep.read_bytes()})
    broken = tmp_path / "broken.zip"
    broken.write_text("not a zip")
    locked = _zip(tmp_path / "locked.zip", {"repo/a.md": "a\n"})
    locked.chmod(0)
    try:
        assert tool.main(["--check", str(nested), str(broken), str(locked)]) == 1
    finally:
        locked.chmod(0o644)
    assert _refusals(capsys) == {
        f"{nested.as_posix()}:z3.zip:z2.zip:z1.zip": "zip-too-deep",
        broken.as_posix(): "zip-unreadable",
        locked.as_posix(): "unreadable",
    }

    monkeypatch.setattr(tool, "MAX_MEMBERS", 2)
    many = _zip(tmp_path / "many.zip", {f"repo/{n}.md": "x\n" for n in range(3)})
    assert tool.main(["--check", str(many)]) == 1
    assert _refusals(capsys) == {many.as_posix(): "zip-too-many"}

    monkeypatch.setattr(tool, "MAX_MEMBERS", 3)
    monkeypatch.setattr(tool, "MAX_MEMBER_BYTES", 30)
    monkeypatch.setattr(tool, "MAX_TOTAL_BYTES", 40)
    big = _zip(tmp_path / "big.zip", {"repo/big.md": "x" * 31, "repo/a.md": "x" * 20, "repo/b.md": "x" * 21})
    assert tool.main(["--check", str(big)]) == 1
    assert _refusals(capsys) == {
        f"{big.as_posix()}:repo/big.md": "zip-too-large",
        f"{big.as_posix()}:repo/b.md": "zip-too-large",  # past the archive's whole budget
    }

    monkeypatch.setattr(tool, "RATIO_FLOOR", 10)
    monkeypatch.setattr(tool, "MAX_RATIO", 2)
    bomb = _zip(tmp_path / "bomb.zip", {"repo/a.md": "a" * 25}, compression=zipfile.ZIP_DEFLATED)
    assert tool.main(["--check", str(bomb)]) == 1
    assert _refusals(capsys) == {f"{bomb.as_posix()}:repo/a.md": "zip-ratio"}


def test_members_that_are_links_encrypted_unsafely_named_or_corrupt_fail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive = tmp_path / "odd.zip"
    with zipfile.ZipFile(archive, "w") as odd:
        link = zipfile.ZipInfo("repo/link.md")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        odd.writestr(link, "../../runner.log")
        odd.writestr("../escape.md", "x\n")
        odd.writestr("/abs.md", "x\n")
        odd.writestr("repo\\back.md", "x\n")
        odd.writestr("repo/secret.md", "x\n")
        odd.writestr("repo/corrupt.md", "y" * 40)
    data = bytearray(archive.read_bytes())
    central = data.find(b"PK\x01\x02", data.find(b"repo/secret.md") + 1)  # the secret member's central header
    while data[central + 46 : central + 46 + len(b"repo/secret.md")] != b"repo/secret.md":
        central = data.find(b"PK\x01\x02", central + 1)
    data[central + 8] |= 0x1  # its flag bits: encrypted
    payload = data.find(b"y" * 40)
    data[payload] = ord("z")  # its bytes no longer match its CRC
    archive.write_bytes(bytes(data))
    assert tool.main(["--check", str(archive)]) == 1
    at = archive.as_posix()
    assert _refusals(capsys) == {
        f"{at}:repo/link.md": "symlink",
        f"{at}:../escape.md": "zip-unsafe-name",
        f"{at}:/abs.md": "zip-unsafe-name",
        f"{at}:repo\\back.md": "zip-unsafe-name",
        f"{at}:repo/secret.md": "zip-encrypted",
        f"{at}:repo/corrupt.md": "zip-unreadable",
    }
