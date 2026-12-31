"""``python -m omni.app.football`` — follow one live NFL game on a board.

    python -m omni.app.football --profile quad_128x64 --teams PIT,CIN \\
        --sink-command "ssh omni-board sudo python3 omni/board_frame_sink.py"

Reads NFLMeta with ``NFLMETA_API_KEY`` (environment or the git-ignored ``.env``); ``--odds`` adds the win
meter from Polymarket US's public quotes (off by default: see `omni.app.football_board`). Frames go to
the display process the sink command starts, which is restarted if it drops, and the strip counts a
frame as shown once that process says it showed it (`omni.app.frame_stream`); ``--emulated`` draws on
the RGBMatrixEmulator instead. The feed is read on one thread and frames are written on another, so
neither a slow request nor a stalled display holds up drawing. ``--record`` appends every NFLMeta
response to a recording under ``build/recordings/nflmeta/``, for diagnosing the feed; NFLMeta's terms
allow ordinary caching but not a standing copy of its data, so keep recordings to what a diagnosis needs
and delete them after: the recording's ``RETENTION.json`` says by when (`omni.providers.rights`). The log
opens with what the run decides with (`omni.app.versions`).

The log quotes NFLMeta (a play's description, an injury's text, a note from the feed), and its terms allow
no standing copy. So stdout gets our own telemetry only: kinds, ids, reasons, timings, counts, where a line
names a play by its kind ("routine play #57") instead of quoting it. Every line in full goes to
``runner.log`` in a folder for the run under ``--log-dir`` (``build/logs/nflmeta/<date>-<away>-<home>/``),
stamped to expire with NFLMeta's recordings (`omni.app.run_log`).

Every NFLMeta request is counted against the month's quota (`omni.app.quota`), at the plan
``--nflmeta-plan`` names (free unless you say otherwise), and the count is kept under ``--state-dir`` so a
restart doesn't forget it. The game is followed at its cadence until the month is exhausted; then the
feed stops asking and the card goes stale, saying why. When Free's month is spent, the log says so once,
with the next step: switch the account to Builder and restart with ``--nflmeta-plan builder``. The month's
counts carry over, and Builder's limits judge them. At shutdown the runner prints the month's usage. One process
at a time polls NFLMeta on a machine (`omni.app.quota_store.FileLocks`): while the shared board or the recorder
holds it under the same ``--state-dir``, the runner refuses to start, saying which process does.

At start and at exit the runner runs the expiry sweep (`omni.app.expiry`) over ``build/recordings/`` and
the log folder, deleting each stamped folder past its delete-by and logging a line for each.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

from omni.core.clock import Pacer, SystemClock
from omni.app.football_board import FootballBoard
from omni.app.football_feed import BackgroundFeed, GameFeed
from omni.app.expiry import NFLMETA_RUN_LOGS, RECORDINGS, contained, expire
from omni.app.quota import HttpAnswer, NflMetaPlan
from omni.app.run_log import LogLine, RunLog
from omni.app.versions import DecisionConfig, PolicyName, SourceRevision, Versions, read_source_revision
from omni.core.enum import PanelProfile
from omni.core.env import read_env_file
from omni.domain.rules import RULES
from omni.providers.base import ProviderError
from omni.providers.nflmeta import HALFTIME_HOLD, PlayFeedPace
from omni.providers.rights import DataSource, stamp_recording
from omni.renderers.text_lane import DEFAULT_MARQUEE, ScrollSpeed

__all__ = ["main", "open_run_log"]

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BASE_URL = "https://nflmeta.org"
_LOG_DIR = NFLMETA_RUN_LOGS


class NflMetaHttp:  # pragma: no cover - real network
    """Reads NFLMeta, appending each response to a recording when given a folder for one."""

    def __init__(self, key: str, record_dir: Path | None) -> None:
        self._key = key
        self._record_dir = record_dir
        if record_dir is not None:
            record_dir.mkdir(parents=True, exist_ok=True)

    def get(self, path: str, query: Mapping[str, str | int]) -> HttpAnswer:
        from urllib.parse import urlencode
        from urllib.request import Request, urlopen

        url = _BASE_URL + path + (f"?{urlencode(dict(query))}" if query else "")
        request = Request(url, headers={"X-NFLMeta-Key": self._key, "User-Agent": "omni-scoreboard"})
        with urlopen(request, timeout=10) as response:
            headers = {k.lower(): v for k, v in response.headers.items()}
            body = json.load(response)
        if self._record_dir is not None:
            name = "play-changes.jsonl" if "/play-changes" in path else "live-scores.jsonl"
            line = {
                "received_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "rows": headers.get("x-nflmeta-response-rows"),
                "quota_remaining": headers.get("x-monthly-quota-remaining"),
                "query": dict(query),
                "body": body,
            }
            with open(self._record_dir / name, "a", encoding="utf-8") as out:
                out.write(json.dumps(line) + "\n")
        return HttpAnswer(body, headers)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="omni.app.football", description="Follow one live NFL game on a board.")
    parser.add_argument("--profile", required=True, choices=[profile.value for profile in PanelProfile])
    parser.add_argument("--teams", required=True, metavar="AWAY,HOME", help="the game, e.g. PIT,CIN")
    display = parser.add_mutually_exclusive_group(required=True)
    display.add_argument("--sink-command", help="command whose stdin takes the frames (see board_frame_sink.py)")
    display.add_argument("--emulated", action="store_true", help="draw on the RGBMatrixEmulator")
    parser.add_argument("--delay", type=int, default=0, help="seconds to hold the feed back to a broadcast")
    parser.add_argument(
        "--meter-lag", type=int, default=15, help="seconds the win meter trails the market, to match the feed"
    )
    parser.add_argument(
        "--halftime-hold",
        type=int,
        default=None,
        metavar="SECONDS",
        help="how long after halftime begins to stop polling (default 13 minutes)",
    )
    parser.add_argument(
        "--scroll-speed",
        choices=[speed.value for speed in ScrollSpeed],
        default=ScrollSpeed.SLOW.value,
        help="how fast scrolling lines move at their peak: slow, medium (1.25x) or fast (1.5x)",
    )
    parser.add_argument("--fps", type=float, default=10.0, help="frames drawn a second (marquees move this fast)")
    parser.add_argument("--timezone", default="America/New_York", metavar="IANA")
    parser.add_argument(
        "--play-feed",
        choices=[pace.value for pace in PlayFeedPace],
        default=PlayFeedPace.ON_CHANGE.value,
        help="read the play feed when the scoreboard flags a new play, or every poll (about twice the requests)",
    )
    parser.add_argument("--odds", action="store_true", help="show the win meter from the market (experimental)")
    parser.add_argument("--record", action="store_true", help="keep the NFLMeta responses, to diagnose the feed")
    parser.add_argument(
        "--nflmeta-plan",
        choices=[plan.value for plan in NflMetaPlan],
        default=NflMetaPlan.FREE.value,
        help="the NFLMeta plan the key is on, whose limits the board keeps to (default free)",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="where the month's quota usage is kept (default $XDG_STATE_HOME/omni, else ~/.local/state/omni)",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=_LOG_DIR,
        help="where each run's full log goes, in a folder stamped to expire: build/logs/nflmeta (the default) or a"
        " folder in it, the root the expiry sweep covers; any other is refused",
    )
    return parser.parse_args(argv)


def _expiry_roots(args: argparse.Namespace) -> tuple[Path, ...]:
    """What the runner's expiry sweep sweeps: the recordings, and its own log folder."""
    return RECORDINGS, args.log_dir


def open_run_log(
    log_dir: Path, away: str, home: str, now: datetime, *, out: Callable[[str], None] | None = None
) -> RunLog:
    """The run's log: telemetry to ``out`` (stdout), and every line in full to ``runner.log`` in the run's
    folder under ``log_dir``, named for the local date and the game and stamped to expire with NFLMeta's
    recordings. A second run of the game that day appends to the same folder, under its first stamp."""
    return RunLog(log_dir / f"{now.astimezone():%Y-%m-%d}-{away}-{home}", DataSource.NFLMETA, now, out=out)


def _versions(args: argparse.Namespace, source: SourceRevision) -> Versions:
    """What a run with these flags decides with. The game it follows is its input, not a setting; the
    display, the recording and the frame rate don't change a decision."""
    return Versions(
        policy=PolicyName.NFL_SOLO_V1,
        config=DecisionConfig(
            profile=PanelProfile(args.profile),
            delay=timedelta(seconds=args.delay),
            timezone=ZoneInfo(args.timezone),
            meter=args.odds,  # the market's win meter is the one thing --odds turns on
            scroll_speed=ScrollSpeed(args.scroll_speed),
            halftime_hold=_halftime_hold(args),
            play_feed=PlayFeedPace(args.play_feed),
            meter_lag=timedelta(seconds=args.meter_lag),
        ),
        rules=RULES,
        source=source,
    )


def _halftime_hold(args: argparse.Namespace) -> timedelta:
    return timedelta(seconds=args.halftime_hold) if args.halftime_hold is not None else HALFTIME_HOLD


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - drives the network and a display
    args = _parse_args(argv)
    try:  # before anything is written: a run's log outside the sweep's root would never be deleted
        args.log_dir = contained(args.log_dir, NFLMETA_RUN_LOGS)
    except ValueError as exc:
        raise SystemExit(f"omni.app.football: {exc}") from None
    profile = PanelProfile(args.profile)

    from omni.app.display import DisplaySink, MatrixDevice, MatrixDisplaySink
    from omni.app.frame_stream import BackgroundFrameWriter, DisplayLink, SinkProcess, StreamDisplaySink, StreamFrame
    from omni.panels.geometry import geometry_for
    from omni.providers.nfl_teams import NflTeamRegistry
    from omni.providers.nflmeta import NFLMETA_SOURCE, NflMetaLiveProvider
    from omni.providers.polymarket_us import PolymarketUsProvider
    from omni.renderers.image import LogoStore
    from omni.app.quota import Meter, MeteredHttp, ProviderAccount, nflmeta_billed, spent_notice, usage_line
    from omni.app.quota_store import default_state_dir, open_ledger

    key = {**read_env_file(_REPO_ROOT / ".env"), **os.environ}.get("NFLMETA_API_KEY")
    if not key:
        raise SystemExit("omni.app.football: set NFLMETA_API_KEY in the environment or .env")
    away, _, home = args.teams.upper().partition(",")
    clock = SystemClock()
    run_log = open_run_log(args.log_dir, away, home, clock.now())

    def log(line: LogLine | str) -> None:
        run_log(line, at=clock.now())

    expire(_expiry_roots(args), clock.now(), log)
    record_dir = None
    if args.record:
        day = datetime.now().strftime("%Y-%m-%d")
        record_dir = RECORDINGS / "nflmeta" / f"{day}-{away}-{home}"
        stamp_recording(record_dir, DataSource.NFLMETA, datetime.now(timezone.utc))
    state_dir = args.state_dir if args.state_dir is not None else default_state_dir(os.environ, Path.home())
    ledger = open_ledger(state_dir, NflMetaPlan(args.nflmeta_plan), log=run_log, who="omni.app.football")
    elsewhere = ledger.claim(ProviderAccount.NFLMETA)
    if elsewhere is not None:
        run_log.close()
        raise SystemExit(f"omni.app.football: {elsewhere}")
    meter = Meter(ledger, ProviderAccount.NFLMETA, clock, billed=nflmeta_billed)
    provider = NflMetaLiveProvider(
        NflTeamRegistry.default(source=NFLMETA_SOURCE),
        fetch=MeteredHttp(NflMetaHttp(key, record_dir).get, meter),
        halftime_hold=_halftime_hold(args),
        play_feed=PlayFeedPace(args.play_feed),
    )
    notice = spent_notice(ledger, clock.read())
    if notice is not None:
        log(notice)
    try:
        game_id = provider.find_game(away, home)
    except ProviderError as exc:
        ledger.save(clock.read(), force=True)
        log(LogLine("omni.app.football: the game couldn't be found", f"omni.app.football: {exc}"))
        expire(_expiry_roots(args), clock.now(), log)
        run_log.close()
        raise SystemExit("omni.app.football: the game couldn't be found (the run log says why)") from None
    if game_id is None:
        ledger.save(clock.read(), force=True)
        expire(_expiry_roots(args), clock.now(), log)
        run_log.close()
        raise SystemExit(f"omni.app.football: no game today between {away} and {home}")
    run_log(usage_line(ledger, ProviderAccount.NFLMETA, clock.read()))

    sink: DisplaySink
    pipe: SinkProcess | None = None
    writer: BackgroundFrameWriter[StreamFrame] | None = None
    if args.emulated:
        from RGBMatrixEmulator import RGBMatrix, RGBMatrixOptions

        options = RGBMatrixOptions()
        options.cols, options.rows = geometry_for(profile).size
        sink = MatrixDisplaySink(cast(MatrixDevice, RGBMatrix(options=options)), profile)
    else:
        link = DisplayLink()
        pipe = SinkProcess(shlex.split(args.sink_command), link, log=log)
        writer = BackgroundFrameWriter(
            pipe.write,
            on_error=lambda exc: log(f"display: a frame write failed: {type(exc).__name__}: {exc}"),
            heartbeat=pipe.heartbeat,
        )
        sink = StreamDisplaySink(profile, writer, link, beat=writer.beat)  # heartbeats keep a held frame up

    market = PolymarketUsProvider().win_probability if args.odds else None
    feed = BackgroundFeed(GameFeed(provider, game_id, win_probability=market, ledger=ledger), clock)
    board = FootballBoard(
        feed,
        sink,
        delay=timedelta(seconds=args.delay),
        meter_lag=timedelta(seconds=args.meter_lag),
        logos=LogoStore(),
        timezone=ZoneInfo(args.timezone),
        marquee=DEFAULT_MARQUEE.at(ScrollSpeed(args.scroll_speed)),
        log=log,
    )
    run_log(f"omni.app.football: {away} @ {home} (game {game_id}), {profile.value}, delay {args.delay}s")
    run_log(f"omni.app.football: the full log is {run_log.path}, deleted by {run_log.stamp.delete_by:%Y-%m-%d}")
    versions = _versions(args, read_source_revision(_REPO_ROOT))
    log(versions.line())
    log(versions.config.line())
    if writer is not None:
        writer.start()
    feed.start()
    frames = Pacer(clock, timedelta(seconds=1.0 / args.fps))
    failing: str | None = None
    try:
        while True:
            try:
                board.step(clock.read())
            except Exception as exc:  # a bug in one step never stops the board: the next one tries again
                if f"{exc!r}" != failing:
                    failing = f"{exc!r}"
                    failed = f"step failed: {type(exc).__name__}"
                    run_log(LogLine(failed, f"{failed}: {exc}"))  # its message may quote the feed
            else:
                failing = None
            frames.wait()
    except KeyboardInterrupt:
        pass
    finally:
        feed.stop(timeout=10)
        if writer is not None:
            writer.stop(timeout=5)
        if pipe is not None:
            pipe.close()
        ledger.save(clock.read(), force=True)
        run_log(usage_line(ledger, ProviderAccount.NFLMETA, clock.read()))
        expire(_expiry_roots(args), clock.now(), log)
        run_log.close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
