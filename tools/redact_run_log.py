"""Redact the NFL runner's log for a one-off bundle; or check what's going into a bundle, failing closed.

    .venv/bin/python tools/redact_run_log.py build/logs/nflmeta/2026-11-19-NYJ-NE/runner.log \\
        --out bundle/sources/nfl-2026-11-19.redacted.log --first-date 2026-11-19
    .venv/bin/python tools/redact_run_log.py --check sources/ [--allow plans/round-12.md ...]

**Writing** reads the NFL runner's log, in any of its formats (`omni.telemetry.runner_log_mine`), and writes it
redacted (`omni.telemetry.runner_log_redact`): each line's stamp, kind and our own words kept, NFLMeta's ids numbered
in the order first seen, its words replaced. ``--first-date`` dates the log's nights in the header. It never
overwrites a file, and prints only counts: the lines kept as they were, those with words or ids replaced, and those
not kept. It redacts the runner's format alone: a log with no run of the runner in it (the shared app's log, say) is
refused. A redacted log still retells the game in order, so under the owner's rule it's a copy of NFLMeta's data:
it's for a one-off bundle that goes within the raw log's week, never kept, and it's refused anywhere under
``build/telemetry/``.

**--check** is the gate before anything is bundled or shared, and it fails closed: a file passes only when the check
can vouch for it, and it exits 1 naming each file it can't with a reason code, never the file's content:
- a ``.log`` passes only as a redacted runner log, with its header and nothing left to redact (``unredacted-log``),
  and named with ``--allow``: a redacted log still retells a game, so it goes only into a bundle deleted within the
  raw log's week, never into one kept for good (``redacted-log``). The shared app's log can't be redacted, and always
  fails (``shared-app-log``);
- a ``.json`` passes only as a day's digest of our counts (`omni.telemetry.digest`: ``not-a-digest``), and a ``.md``
  beside one only as that digest's own summary (``summary-mismatch``);
- a ``.md``, ``.py``, ``.yaml``, ``.yml`` or ``.toml`` under a ``repo/`` folder passes as a copy of the repo's docs
  or source only when it's text (``not-text``) and byte for byte a file committed in the repo's history
  (``not-committed``): its blob's id among those git lists from the repo's branches, tags and HEAD, read with no
  network. When git can't list them, every such copy fails, and naming one with ``--allow`` never passes it: a
  copy that isn't committed could be anything;
- any other file named with ``--allow`` (its path as the check prints it, past the folder or archive given, or as
  given) passes as reviewed by hand;
- every other file fails (``unvetted-type``): a ``.txt``, ``.gz``, ``.jsonl``, ``.csv``, a file with no suffix.
A folder is walked whole, hidden files too. A ``.zip`` is read in memory, member by member, and so is a zip inside it,
within limits (``zip-too-deep``, ``zip-too-many``, ``zip-too-large``, ``zip-ratio``); an encrypted member
(``zip-encrypted``), a member named outside the archive (``zip-unsafe-name``) or an archive that can't be read
(``zip-unreadable``) fails. A link (``symlink``), anything that isn't a file or a folder (``special-file``), and a path
that's missing or can't be read (``missing``, ``unreadable``) fail too.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import zipfile
import zlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import Enum
from pathlib import Path, PurePosixPath

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))  # so `omni` resolves when this script is run directly

from omni.app.app_log import APP_LOG_FILE
from omni.app.expiry import TELEMETRY
from omni.telemetry import nflmeta_mine, runner_log_mine, shared_log_mine
from omni.telemetry.digest import DigestLeak, check_digest, summary
from omni.telemetry.runner_log_mine import read_nights
from omni.telemetry.runner_log_redact import SCHEMA as REDACTED_SCHEMA
from omni.telemetry.runner_log_redact import lines_to_redact, redact

_LOG = ".log"
_ZIP = ".zip"
_REPO = "repo"  # a folder of copies of the repo's own docs and source
_REVIEWED = frozenset({".md", ".py", ".yaml", ".yml", ".toml"})
_SHARED_LINE = "omni.app: "  # how the shared app's own lines start; the runner's start "omni.app.football: "
_MEASURES = nflmeta_mine.MEASURES | runner_log_mine.MEASURES | shared_log_mine.MEASURES
# Limits on what an archive may unpack to, in memory.
MAX_DEPTH = 3  # archives inside archives
MAX_MEMBERS = 10_000  # in one archive
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024  # across an archive given or found, and every archive inside it
MAX_RATIO = 200  # unpacked to packed, for a member past `RATIO_FLOOR`
RATIO_FLOOR = 1024 * 1024


class Refusal(str, Enum):
    """Why the check can't vouch for a file: a code, never the file's content."""

    REDACTED_LOG = "redacted-log"
    UNREDACTED_LOG = "unredacted-log"
    SHARED_APP_LOG = "shared-app-log"
    NOT_A_DIGEST = "not-a-digest"
    SUMMARY_MISMATCH = "summary-mismatch"
    NOT_TEXT = "not-text"
    NOT_COMMITTED = "not-committed"
    UNVETTED_TYPE = "unvetted-type"
    SYMLINK = "symlink"
    SPECIAL_FILE = "special-file"
    MISSING = "missing"
    UNREADABLE = "unreadable"
    ZIP_UNREADABLE = "zip-unreadable"
    ZIP_TOO_DEEP = "zip-too-deep"
    ZIP_TOO_MANY = "zip-too-many"
    ZIP_TOO_LARGE = "zip-too-large"
    ZIP_RATIO = "zip-ratio"
    ZIP_ENCRYPTED = "zip-encrypted"
    ZIP_UNSAFE_NAME = "zip-unsafe-name"


def main(
    argv: Sequence[str] | None = None,
    *,
    repo: Path | None = None,
    git: Callable[[Sequence[str]], bytes] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log", nargs="?", type=Path, help="the runner's log to redact")
    parser.add_argument("--out", type=Path, help="where the redacted log goes; never overwritten")
    parser.add_argument(
        "--first-date", type=date.fromisoformat, help="the date of the log's first night, for the header"
    )
    parser.add_argument(
        "--check", nargs="+", type=Path, metavar="PATH", help="exit 1 unless every file here can be vouched for"
    )
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="PATH",
        help="with --check, a file reviewed by hand, by its path as the check prints it past what was given",
    )
    args = parser.parse_args(argv)
    if args.check is not None:
        if args.log is not None or args.out is not None or args.first_date is not None:
            parser.error("--check takes only the paths to check, and --allow")
        committed = _Committed(repo if repo is not None else _ROOT, git if git is not None else _git)
        return _check(args.check, frozenset(args.allow), committed)
    if args.allow:
        parser.error("--allow goes with --check")
    if args.log is None or args.out is None:
        parser.error("give a log and --out to redact it, or --check PATH ...")
    return _write(args.log, args.out, args.first_date)


# --- writing -----------------------------------------------------------------------------------------------------


def _write(log: Path, out: Path, first_date: date | None, *, telemetry: Path = TELEMETRY) -> int:
    if out.exists():
        print(f"{out} is already there; not overwritten", file=sys.stderr)
        return 1
    if out.resolve().is_relative_to(telemetry.resolve()):
        print(f"{out} is under {telemetry}, which keeps counts alone; not written", file=sys.stderr)
        return 1
    lines = _lines(log.read_bytes())
    if not any(night.runs for night in read_nights(lines)):
        print(f"{log} has no run of the NFL runner in it; not redacted", file=sys.stderr)
        return 1
    redaction = redact(lines, first_date=first_date)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf-8") as written:
        written.write("\n".join(redaction.lines) + "\n")
    print(f"{out}: {redaction.kept} lines kept, {redaction.replaced} replaced, {redaction.not_kept} not kept")
    return 0


# --- checking ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Found:
    """A file to vet: its name as printed, its path past what was given, and its bytes or why it can't be read."""

    name: str
    rel: str
    data: bytes | Refusal


class _Budget:
    """What the archives found under one path given may unpack to, in all."""

    def __init__(self) -> None:
        self.spent = 0


def _git(command: Sequence[str]) -> bytes:
    """What git prints for ``command``; `subprocess.CalledProcessError` when it fails. It never asks the network: no
    transport is allowed (``-c protocol.allow=never``), and an object a partial clone lacks stays missing."""
    environment = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(command, capture_output=True, check=True, timeout=120, env=environment).stdout


class _Committed:
    """Whether a file is byte for byte one the repo has committed: whether its blob's id is among the objects
    reachable from the repo's branches, tags, remotes' branches and HEAD, which git lists once, when first asked."""

    def __init__(self, repo: Path, git: Callable[[Sequence[str]], bytes]) -> None:
        self._repo = repo
        self._git = git
        self._asked = False
        self._history: tuple[str, frozenset[str]] | None = None

    def holds(self, data: bytes) -> bool | None:
        """Whether ``data`` is a committed blob; None when git couldn't list the repo's history."""
        if not self._asked:
            self._asked = True
            self._history = self._listed()
        if self._history is None:
            return None
        algorithm, ids = self._history
        return hashlib.new(algorithm, b"blob %d\x00" % len(data) + data).hexdigest() in ids

    def _listed(self) -> tuple[str, frozenset[str]] | None:
        git = ["git", "-C", str(self._repo), "-c", "protocol.allow=never"]
        try:
            algorithm = self._git([*git, "rev-parse", "--show-object-format"]).decode("ascii").strip()
            listed = self._git([*git, "rev-list", "--objects", "--branches", "--tags", "--remotes", "HEAD"])
        except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
            return None
        if algorithm not in ("sha1", "sha256"):
            return None
        return algorithm, frozenset(line.split(b" ", 1)[0].decode("ascii") for line in listed.splitlines())


def _check(paths: Sequence[Path], allow: frozenset[str], committed: _Committed) -> int:
    checked = failing = 0
    for path in paths:
        found = list(_found(path))
        siblings = {item.rel: item.data for item in found}
        for item in found:
            checked += 1
            refusal, detail = _vet(item, siblings, allow, committed)
            if refusal is not None:
                failing += 1
                print(f"{item.name}: {refusal.value}{detail}")
    print(f"checked {checked} files: {failing} can't be vouched for")
    return 1 if failing else 0


def _found(path: Path) -> Iterator[_Found]:
    """Every file under ``path``: a folder walked whole, an archive unpacked in memory, a file as it is."""
    given = path.as_posix()
    if path.is_symlink():
        yield _Found(given, given, Refusal.SYMLINK)
    elif path.is_dir():
        yield from _walk(path)
    elif not path.exists():
        yield _Found(given, given, Refusal.MISSING)
    elif path.suffix.lower() == _ZIP:
        data = _read(path)
        if isinstance(data, Refusal):
            yield _Found(given, "", data)
        else:
            yield from _members(data, given + ":", "", 1, _Budget())
    else:
        yield _Found(given, given, _read(path))


def _walk(root: Path) -> Iterator[_Found]:
    """Every file under the folder ``root``, links and special files refused, archives unpacked."""
    failed: list[OSError] = []
    for folder, folders, files in os.walk(root, onerror=failed.append):
        here = Path(folder)
        for name in sorted(folders):
            if (here / name).is_symlink():
                rel = (here / name).relative_to(root).as_posix()
                yield _Found(f"{root.as_posix()}/{rel}", rel, Refusal.SYMLINK)
        folders.sort()
        for name in sorted(files):
            file = here / name
            rel = file.relative_to(root).as_posix()
            shown = f"{root.as_posix()}/{rel}"
            try:
                mode = file.lstat().st_mode
            except OSError:
                yield _Found(shown, rel, Refusal.UNREADABLE)
                continue
            if stat.S_ISLNK(mode):
                yield _Found(shown, rel, Refusal.SYMLINK)
            elif not stat.S_ISREG(mode):
                yield _Found(shown, rel, Refusal.SPECIAL_FILE)
            elif file.suffix.lower() == _ZIP:
                data = _read(file)
                if isinstance(data, Refusal):
                    yield _Found(shown, rel, data)
                else:
                    yield from _members(data, shown + ":", rel + "/", 1, _Budget())
            else:
                yield _Found(shown, rel, _read(file))
    for error in failed:
        where = Path(error.filename).relative_to(root).as_posix() if error.filename else root.as_posix()
        yield _Found(f"{root.as_posix()}/{where}", where, Refusal.UNREADABLE)


def _members(data: bytes, shown: str, rel: str, depth: int, budget: _Budget) -> Iterator[_Found]:
    """Every file in the archive ``data``, read in memory within the limits; an archive inside it in turn."""
    whole = shown.removesuffix(":")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError):
        yield _Found(whole, rel.removesuffix("/"), Refusal.ZIP_UNREADABLE)
        return
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_MEMBERS:
            yield _Found(whole, rel.removesuffix("/"), Refusal.ZIP_TOO_MANY)
            return
        for info in infos:
            if info.is_dir():
                continue
            name, inner = shown + info.filename, rel + info.filename
            refusal = _member_refusal(info, budget)
            if refusal is not None:
                yield _Found(name, inner, refusal)
                continue
            content = _unpack(archive, info)
            if isinstance(content, Refusal):
                yield _Found(name, inner, content)
            elif PurePosixPath(info.filename).suffix.lower() != _ZIP:
                yield _Found(name, inner, content)
            elif depth >= MAX_DEPTH:
                yield _Found(name, inner, Refusal.ZIP_TOO_DEEP)
            else:
                yield from _members(content, name + ":", inner + "/", depth + 1, budget)


def _member_refusal(info: zipfile.ZipInfo, budget: _Budget) -> Refusal | None:
    """Why a member can't be unpacked, by its header alone; None when it may be, its size spent from ``budget``."""
    parts = PurePosixPath(info.filename).parts
    if info.filename.startswith("/") or "\\" in info.filename or ".." in parts:
        return Refusal.ZIP_UNSAFE_NAME
    if stat.S_ISLNK(info.external_attr >> 16):
        return Refusal.SYMLINK
    if info.flag_bits & 0x1:
        return Refusal.ZIP_ENCRYPTED
    if info.file_size > MAX_MEMBER_BYTES or budget.spent + info.file_size > MAX_TOTAL_BYTES:
        return Refusal.ZIP_TOO_LARGE
    if info.file_size > RATIO_FLOOR and info.file_size > MAX_RATIO * max(info.compress_size, 1):
        return Refusal.ZIP_RATIO
    budget.spent += info.file_size
    return None


def _unpack(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes | Refusal:
    """A member's bytes: never more than its header declared (the reader stops there), and checked against its
    CRC."""
    try:
        with archive.open(info) as member:
            return member.read()
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError, zlib.error):
        return Refusal.ZIP_UNREADABLE


def _vet(
    item: _Found, siblings: Mapping[str, bytes | Refusal], allow: frozenset[str], committed: _Committed
) -> tuple[Refusal | None, str]:
    """Whether a file passes, and a detail for one that doesn't (a count, never its content)."""
    if isinstance(item.data, Refusal):
        return item.data, ""
    path = PurePosixPath(item.rel)
    suffix = path.suffix.lower()
    if suffix == _LOG:
        refusal, detail = _vet_log(path, item.data)
        if refusal is None and item.rel not in allow:  # clean, but still a game's timeline
            return Refusal.REDACTED_LOG, " (allow it by name only for a bundle deleted within the week)"
        return refusal, detail
    if _REPO in path.parts[:-1] and suffix in _REVIEWED:  # vouched for by the repo's history alone, never by hand
        if not _is_text(item.data):
            return Refusal.NOT_TEXT, ""
        held = committed.holds(item.data)
        if held:
            return None, ""
        return Refusal.NOT_COMMITTED, "" if held is False else " (git couldn't list the repo's history)"
    if item.rel in allow:
        return None, ""
    if suffix == ".json":
        return (None if _digest(item.data) is not None else Refusal.NOT_A_DIGEST), ""
    if suffix == ".md":
        digest = _digest(siblings.get(path.with_suffix(".json").as_posix()))
        if digest is not None:
            return (None if item.data == summary(digest).encode("utf-8") else Refusal.SUMMARY_MISMATCH), ""
    return Refusal.UNVETTED_TYPE, ""


def _vet_log(path: PurePosixPath, data: bytes) -> tuple[Refusal | None, str]:
    lines = _lines(data)
    if path.name == APP_LOG_FILE or any(line.startswith(_SHARED_LINE) for line in lines):
        return Refusal.SHARED_APP_LOG, ""
    if not lines or not lines[0].startswith(f"# {REDACTED_SCHEMA} "):
        return Refusal.UNREDACTED_LOG, " (no redacted log's header)"
    changed = lines_to_redact(lines)
    return (Refusal.UNREDACTED_LOG, f" ({changed} lines would change under redaction)") if changed else (None, "")


def _digest(data: bytes | Refusal | None) -> dict[str, object] | None:
    """``data`` as a day's digest of our counts, or None when it isn't one."""
    if not isinstance(data, bytes):
        return None
    try:
        digest = json.loads(data.decode("utf-8"))
        check_digest(digest, measures=_MEASURES)
    except (ValueError, DigestLeak):
        return None
    return dict(digest)


def _is_text(data: bytes) -> bool:
    try:
        return "\x00" not in data.decode("utf-8")
    except UnicodeDecodeError:
        return False


def _read(path: Path) -> bytes | Refusal:
    try:
        return path.read_bytes()
    except OSError:
        return Refusal.UNREADABLE


def _lines(data: bytes) -> list[str]:
    return data.decode("utf-8", errors="replace").splitlines()


if __name__ == "__main__":
    raise SystemExit(main())
