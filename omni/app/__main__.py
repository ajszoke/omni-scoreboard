"""``python -m omni.app`` — run the live scoreboard on the RGBMatrixEmulator, or on a board.

    python -m omni.app --emulated --profile quad_128x64 --favorite mlb:ATL --favorite mlb:COL --favorite nfl:CAR
    python -m omni.app --profile quad_128x64 --sink-command "ssh omni-board sudo python3 omni/board_frame_sink.py"

Polls the MLB StatsAPI and NFLMeta, runs each league's delay-safe pipeline, and rotates both leagues' cards on
the emulator (browser at http://localhost:8888/), the default. With ``--sink-command`` it drives a board's
receiver instead (`tools/board_frame_sink.py`, started by the command, restarted if it drops): frames go to it off
the frame loop with a heartbeat at least every 2 s, and a card's time on the board counts only from the receiver's
word that its first frame is on the panel (`omni.app.frame_stream`). This is the thin I/O shell around the
deterministic `AppLoop`; everything testable lives in `runner.py` / `loop.py`.

``--leagues`` names the leagues that run, ``mlb`` unless you say otherwise: NFL and NBA on the shared board are opt-in
(``--leagues mlb,nfl,nba``) until their live paths have passed a staffed dogfood, and the NFL runner
(`omni.app.football`) stays NFL's fallback. NFL reads NFLMeta with ``NFLMETA_API_KEY``, NBA BALLDONTLIE with
``BALLDONTLIE_API_KEY``, each from the environment or the git-ignored ``.env``; without its key, the app says once that
the league is off and why, and runs the others. NFL's games are held back by ``--nfl-delay``, NBA's by
``--nba-delay``, MLB's by ``--delay``. Every league asks through one poll plan, each ask spending its own provider's
account. ``--balldontlie-plan`` names the BALLDONTLIE tier the key is on, free unless you say otherwise: Free reads
the day's games alone, so NBA's cards have no captions, stat panels or foul counts; ALL-STAR adds the players' lines.
``--nba-period`` is how NBA's cards name the period beside the clock: ``ordinal`` (``1st`` to ``4th``, then ``OT``),
the default, or ``pips`` (four quarter pips). Each live NBA game's foul count is kept under ``--state-dir``
(`omni.app.nba_fouls_store`), so a restart takes it up again instead of leaving the period's fouls blank.

The board policy's settings (`omni.policy.settings.PolicySettings`): ``--board-policy`` picks the policy, ``4``
(`omni-board-policy/4`) unless you say ``3`` or ``1``. ``4`` is ``3`` with each primetime NFL game (off Sunday, or on a
Sunday from 6:00 PM Eastern) ranked as a favorite (`BOARD_POLICY.md` §3.2); ``3`` stays for rollback, and ``1`` is the
scheduler's old bands. ``2`` is retired but still accepted, so a launch line written for it runs: it's read as ``3``,
and the app says so as it starts and records the migration in the versions line, so no run passes for one under
policy 2.
``--mute LEAGUE`` or ``--mute LEAGUE:TEAM`` keeps a league or a team off the board (repeatable; a team is checked as a
favorite is); ``--league-weight LEAGUE=W`` weighs a league's share, from 0.5 to 2 (repeatable); ``--no-promotions``
keeps big moments elsewhere from cutting in; and ``--slot`` is the turn, from 8 to 30 seconds. A setting out of bounds
stops the app with a usage error that names it. The season stage's two settings (`BOARD_POLICY.md` §3.2) are on unless
turned off, and ``3`` and ``4`` honor both. The preseason nerf (``--no-preseason-nerf`` turns it off) drops a game in
the preseason one tier: a first favorite counts as a second, a lower favorite or a primetime game as a matinee, and a
matinee weighs 0.4. Only MLB's source marks the preseason yet. The postseason buff (``--no-postseason-buff``) weighs a
postseason game's stakes, and an NBA Cup knockout's; off, they weigh as the regular season's.

Each card stays up for its turn (``--slot``, held within the card's own minimum and maximum)
unless a bigger moment takes over, and frames draw ``--fps`` times a second, so scrolling lines
and countdowns move. Each change on the board is traced. The network is read by a poller on its
own threads, on the cadences in `omni.app.planned_mlb.MLB_POLICIES` and `omni.app.planned_nfl.NFL_POLICIES`,
pregame details and odds included; a refresh reads its latest answers whenever one lands, and never waits on a
request.

Each ``--favorite`` is a league and a team, and their order is the rank within each league: above, ATL
is MLB's first and COL its second. A bare team (``--favorite COL``) is read as MLB's, the only league
the flag once meant, and the app says so as it starts. An unknown league or team stops it with a usage
error that names the entry.

The trace opens with what the run decides with (`omni.app.versions`): the board policy, a digest of the
settings that change its decisions (spelled out on the line under it), the rule table, and the commit.

The live win meter is on unless ``--no-meter`` is given. With ``OMNI_CLOUD_URL`` and ``OMNI_CLOUD_TOKEN`` in the
environment or a git-ignored ``.env``, MLB's meter reads Omni's market service (``cloud/``); without them it reads
Polymarket's public quotes. Either way MLB's model takes over when the market has nothing. NFL's and NBA's meters
always read Polymarket's public quotes, each league through its own reader at its own pace (NFL's every 5 s, since
each play is rated by how far the market moved across it): the market service files their games under its own
listing's ids, which aren't the board's.
The pregame odds (Bovada's coupon, MLB's and NBA's) are on unless ``--no-odds``. NFL's pregame card counts the
clubs' regular-season records from nflverse's schedule release (CC BY 4.0), read at most once a day, never through
NFLMeta, and kept under ``--state-dir`` (`omni.app.nfl_records`).

Under a ranked policy (``--board-policy 4`` or ``3``), `omni-board-policy/5` runs in shadow beside the board unless
``--no-shadow`` turns it off (`BOARD_POLICY.md` §3.6; ``--shadow-policy 5`` names it): the red-zone factor over the
board's own policy, whose rules it layers over so that the two differ by the factor alone, for the trace alone
(`omni.tower.shadow`). It's a second director over the board's own input, with its own queue, ledger and simulated
receipts, whose decisions are written marked ``shadow``. It never decides what the board shows, asks no source, and
isn't a setting in the config digest; one that fails or runs past its time is stopped for the run, and the board paints
on (``shadow stopped``, `omni.app.loop`). Its model, ``wp-fastr-2.1.0``, which measures each live NFL game's red-zone
moments with the schedule's venues, is loaded and checked as the app starts. The versions line names both, the shadow
with the policy it layers over (``models NFL wp-fastr-2.1.0@f833d26ff10b [shadow:td-ref] manifest cd285638f9a4 |
shadow omni-board-policy/5 over omni-board-policy/4``). Under policy 1, which it can't layer over, none runs, and the
app says why. A model that fails its checks leaves the shadow off: the app says so, and starts without it.

``--shadow-model MODEL`` (repeatable) loads a registered game model for shadow traces only (`omni.models.registry`):
it's checked as the app starts (its manifest, its artifact's hash and size, its rules and its pinned parity rows) and
named in the versions line with its digest and capability. On its own it changes no decision; one that fails a check
is left out, and the app says why. With no model loaded, the line reads ``models none``.

Every request is counted against its provider account's quota (`omni.app.quota`), and the month's counts
are kept under ``--state-dir`` so a restart doesn't forget them. ``--nflmeta-plan`` names the plan of the
NFLMeta key, free unless you say otherwise. On Builder every live NFL game's plays are read, so each card has its
timeouts, challenges and play line; on Free only a favorite's are.

The app runs the expiry sweep (`omni.app.expiry.ExpirySweeper`) over ``build/recordings/``, the NFL runner's log
folder and the shared app's as soon as its log is open, before anything else, every hour while it runs, and as it
stops: each stamped folder past its delete-by is mined into our own counts, then deleted, with a line naming it. A
sweep that fails is logged, and the board carries on.

While NBA reads BALLDONTLIE live, the app records what it read and what the board showed of NBA unless
``--no-nba-recording`` turns it off: every answer the NBA source gets, in the standalone recorder's format, with no
request of its own (`omni.providers.balldontlie_recording`), and a line for each change in an NBA card on the panel,
at the display's word (`omni.app.nba_recording`), a folder a night under ``build/recordings/balldontlie/nba/board/``.
BALLDONTLIE's terms allow keeping it, so no sweep deletes it; each night is gzipped once its date is two days past,
as the app starts and every hour. Nothing of another league is recorded there, and the recording puts nothing in
the log but a line as it starts, packs a night or stops.

The log names NFLMeta's games and plays and the time of day, so it's a copy of NFLMeta's data to keep no longer than
its recordings. ``--log-dir build/logs/shared`` has the app write it itself (`omni.app.app_log`): before anything else
it points its stdout and stderr at ``app.log`` in a new folder under the root, stamped to expire with NFLMeta's
recordings when NFL is among the leagues, and moves to a new folder every day. Never append its output to a file of
your own: nothing sweeps it. The root, resolved from the working directory through any link or ``..``, must be the
sweep's ``build/logs/shared`` or a folder in it: the app refuses any other on the launcher's own stderr and exits
(status 2) having opened nothing.
"""

from __future__ import annotations

import argparse
import functools
import os
import shlex
import sys
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Mapping, Sequence, cast
from zoneinfo import ZoneInfo

from omni.core.clock import SystemClock
from omni.app.app_log import AppLog
from omni.app.background import Repeating
from omni.app.display import MatrixDevice, MatrixDisplaySink
from omni.app.expiry import SHARED_LOGS, ExpirySweeper, contained
from omni.app.frame_stream import StreamDisplay, StreamDisplaySink, stream_display
from omni.app.planned_mlb import MarketReader
from omni.app.planned_nfl import PLAY_MARKET_POLICY
from omni.app.quota import BalldontliePlan, Meter, NflMetaPlan, ProviderAccount
from omni.app.runner import build_planned_loop, run_forever
from omni.app.versions import (
    DecisionConfig,
    ModelVersion,
    PolicyName,
    ShadowVersion,
    SourceRevision,
    Versions,
    read_source_revision,
)
from omni.core.enum import League, PanelProfile
from omni.core.env import read_env_file
from omni.core.log_line import log_line
from omni.core.time import DurationSeconds
from omni.domain.rules import RULES
from omni.app.nfl_red_zone import RedZoneLens
from omni.app.nfl_records import NflVenues
from omni.models.nfl_wp import NflWinProbability, open_nfl_wp
from omni.models.permissions import ModelId
from omni.models.registry import LoadRefused, load
from omni.panels.geometry import geometry_for
from omni.policy.settings import Mutes, PolicySettings
from omni.preferences.favorites import Favorites, parse_favorites
from omni.preferences.migrations import AppliedMigration, ConfigMigration
from omni.renderers.image import LogoStore
from omni.renderers.period_style import PeriodStyle
from omni.renderers.text_lane import DEFAULT_MARQUEE, ScrollSpeed
from omni.tower.board import BoardPolicy
from omni.tower.director import DirectorPolicy, PolicyDirector, v5_rules
from omni.tower.interruption import InterruptionPolicy

if TYPE_CHECKING:
    from datetime import datetime

    from omni.app.planned_mlb import OddsReader
    from omni.app.planned_nba import MarketReader as NbaMarketReader
    from omni.app.planned_nba import NbaOddsReader
    from omni.app.poll_plan import AccountMap
    from omni.app.quota import QuotaLedger
    from omni.domain.basketball import FavoriteLine
    from omni.domain.contest import TeamGame
    from omni.app.loop import PanelWatcher
    from omni.providers.balldontlie import BdlFetch
    from omni.providers.balldontlie_recording import NightFolders
    from omni.providers.market_service import ServiceTransport
    from omni.providers.mlb_statsapi import MlbStatsApiProvider

__all__ = ["main"]

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BOARD_LEAGUES = (League.MLB, League.NFL, League.NBA)  # the leagues the shared board can run
_POLICIES = {"1": PolicyName.BOARD_V1, "3": PolicyName.BOARD_V3, "4": PolicyName.BOARD_V4}
_SHADOW_POLICIES = {"5": PolicyName.BOARD_V5}  # candidates that run beside the board, never for it
_SHADOW = "5"  # the candidate a ranked board runs beside it unless told not to
# Each retired policy's flag, the flag it's read as, and the migration that says so: launch lines written for it run.
_RETIRED_POLICIES = {"2": ("3", ConfigMigration.BOARD_POLICY_2_IS_3)}
# Each league that reads a keyed source, and the key's name in the environment or .env.
_KEYS = {League.NFL: "NFLMETA_API_KEY", League.NBA: "BALLDONTLIE_API_KEY"}
_PACK_EVERY = timedelta(hours=1)  # how often a run that lasts days gzips the NBA recording's finished nights


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="omni.app", description="Run the Omni scoreboard loop.")
    parser.add_argument("--profile", required=True, choices=[profile.value for profile in PanelProfile])
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="write the log to app.log in a new folder under this root, stamped to expire when NFL is on, and a new"
        " folder every day (build/logs/shared or a folder in it, the root the expiry sweep covers: any other is"
        " refused; default: stdout)",
    )
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--emulated", action="store_true", help="render on the RGBMatrixEmulator (the default)")
    display.add_argument(
        "--sink-command",
        metavar="COMMAND",
        help="drive a board's receiver: the command whose stdin takes the frames, e.g. \"ssh omni-board sudo"
        ' python3 omni/board_frame_sink.py" (see tools/board_frame_sink.py)',
    )
    parser.add_argument(
        "--favorite",
        action="append",
        default=[],
        metavar="LEAGUE:ABBR",
        help="a favorite team, e.g. mlb:ATL or nfl:CAR (repeatable; the order is the rank, and a bare ABBR is MLB)",
    )
    parser.add_argument(
        "--leagues",
        default="mlb",
        metavar="LEAGUE,...",
        help="the leagues on the board, of mlb, nfl and nba (default mlb; NFL needs NFLMETA_API_KEY, NBA"
        " BALLDONTLIE_API_KEY)",
    )
    parser.add_argument("--delay", type=int, default=45, help="TV broadcast delay in seconds (default 45)")
    parser.add_argument(
        "--nfl-delay",
        type=int,
        default=0,
        help="TV broadcast delay for NFL games in seconds (default 0, as the NFL runner's --delay)",
    )
    parser.add_argument(
        "--nba-delay",
        type=int,
        default=2,
        help="TV broadcast delay for NBA games in seconds (default 2: BALLDONTLIE's score can beat an antenna by about"
        " that much)",
    )
    parser.add_argument(
        "--slot",
        "--tick",
        dest="slot",
        type=int,
        default=12,
        help="seconds a card in rotation stays up when another is waiting, within its own minimum and maximum"
        " (8 to 30, default 12)",
    )
    parser.add_argument(
        "--board-policy",
        choices=sorted({*_POLICIES, *_RETIRED_POLICIES}),
        default="4",
        help="the board policy that shares the airtime: 4 (3, with NFL primetime games ranked as favorites; the"
        " default), 3 (leverage, ranked favorites, promotions) or 1 (the scheduler's old bands); 2 is retired and"
        " read as 3",
    )
    parser.add_argument(
        "--mute",
        action="append",
        default=[],
        metavar="LEAGUE[:ABBR]",
        help="a league, e.g. nba, or a team, e.g. nfl:DAL, never to show (repeatable)",
    )
    parser.add_argument(
        "--league-weight",
        action="append",
        default=[],
        metavar="LEAGUE=W",
        help="a league's weight in the board's share, 0.5 to 2, e.g. nfl=1.5 (repeatable; the others weigh 1)",
    )
    parser.add_argument(
        "--no-promotions", action="store_true", help="keep big moments elsewhere from cutting in (rotation only)"
    )
    parser.add_argument(
        "--preseason-nerf",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="drop each game in the preseason one tier under policy 3 or 4: a first favorite counts as a second, a"
        " lower favorite or a primetime game as a matinee, and a matinee weighs 0.4 (default on; only MLB's source"
        " marks the preseason yet)",
    )
    parser.add_argument(
        "--postseason-buff",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="weigh a postseason game's stakes, and an NBA Cup knockout's, under policy 3 or 4; off, they weigh as the"
        " regular season's (default on)",
    )
    parser.add_argument(
        "--timezone",
        default="America/New_York",
        metavar="IANA",
        help="IANA zone for the schedule day and board clocks, e.g. America/Denver (default America/New_York)",
    )
    parser.add_argument("--no-odds", action="store_true", help="leave sportsbook odds off the pregame card")
    parser.add_argument(
        "--meter",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="show the live win meter: MLB's market, then its model; NFL's and NBA's market (default on)",
    )
    parser.add_argument(
        "--scroll-speed",
        choices=["slow", "medium", "fast"],
        default="slow",
        help="how fast scrolling lines move at their peak: slow, medium (1.25x) or fast (1.5x)",
    )
    parser.add_argument(
        "--nba-period",
        choices=[style.value for style in PeriodStyle],
        default=PeriodStyle.ORDINAL.value,
        help="how NBA's cards name the period: ordinal (1st to 4th, then OT; the default) or pips (four quarter pips)",
    )
    parser.add_argument("--fps", type=float, default=10.0, help="frames drawn a second (marquees move this fast)")
    parser.add_argument(
        "--nflmeta-plan",
        choices=[plan.value for plan in NflMetaPlan],
        default=NflMetaPlan.FREE.value,
        help="the NFLMeta plan the key is on, whose limits the board keeps to (default free)",
    )
    parser.add_argument(
        "--balldontlie-plan",
        choices=[plan.value for plan in BalldontliePlan],
        default=BalldontliePlan.FREE.value,
        help="the BALLDONTLIE tier the key is on (default free: the day's games alone; all-star adds the players'"
        " lines, so the captions and the stat panels)",
    )
    parser.add_argument(
        "--nba-recording",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="record what NBA reads from BALLDONTLIE and what the board shows of NBA, a folder a night under"
        " build/recordings/balldontlie/nba/board (default on)",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="where the month's quota usage, nflverse's schedule and NBA's live foul counts are kept"
        " (default $XDG_STATE_HOME/omni, else ~/.local/state/omni)",
    )
    parser.add_argument(
        "--shadow-model",
        action="append",
        default=[],
        choices=[model.value for model in ModelId],
        help="check a registered game model at startup and name it in the versions line, for shadow traces only:"
        " it changes no decision (repeatable)",
    )
    shadow = parser.add_mutually_exclusive_group()
    shadow.add_argument(
        "--shadow-policy",
        choices=sorted(_SHADOW_POLICIES),
        default=None,
        help="the candidate board policy run beside the board, for the trace alone: 5, the red-zone factor over the"
        " board's own policy, with its model, wp-fastr-2.1.0 (the default under --board-policy 4 or 3); it never"
        " decides what the board shows",
    )
    shadow.add_argument(
        "--no-shadow",
        action="store_true",
        help="run no candidate policy beside the board (by default policy 5 runs beside --board-policy 4 or 3)",
    )
    args = parser.parse_args(argv)
    migrations: list[AppliedMigration] = []

    def migrated(applied: AppliedMigration) -> None:
        migrations.append(applied)
        log_line(f"omni.app: {applied}")

    try:
        args.favorites = parse_favorites(args.favorite, note=migrated)
        args.leagues = _parse_leagues(args.leagues)
        args.settings = PolicySettings(
            policy=_POLICIES[_policy_flag(args.board_policy, note=migrated)],
            mutes=_parse_mutes(args.mute),
            league_weights=MappingProxyType(_parse_weights(args.league_weight)),
            slot=timedelta(seconds=args.slot),
            promotions=not args.no_promotions,
            preseason_nerf=args.preseason_nerf,
            postseason_buff=args.postseason_buff,
        )
    except ValueError as exc:
        parser.error(str(exc))
    args.migrations = tuple(migrations)
    ranked = PolicyDirector.decides(args.settings)
    if args.shadow_policy is not None and not ranked:
        parser.error(f"--shadow-policy {args.shadow_policy} runs beside --board-policy 4 or 3")
    named = args.shadow_policy if args.shadow_policy is not None else _SHADOW
    args.shadow = _SHADOW_POLICIES[named] if ranked and not args.no_shadow else None
    if args.shadow is not None:  # its model comes with it, checked as the app starts
        args.shadow_model = [*args.shadow_model, ModelId.NFL_WP_FASTR_2_1_0.value]
    return args


def _log_args(argv: Sequence[str] | None) -> tuple[Path | None, bool]:
    """The log's root (``--log-dir``), and whether its folders are stamped: when NFL is among the leagues, or the
    leagues can't be read (the full parse will say why, into the stamped log). Read before anything is written, so
    that nothing is."""
    early = argparse.ArgumentParser(add_help=False)
    early.add_argument("--log-dir", type=Path, default=None)
    early.add_argument("--leagues", default="mlb")
    known, _ = early.parse_known_args(argv)
    try:
        stamped = League.NFL in _parse_leagues(known.leagues)
    except ValueError:
        stamped = True
    return known.log_dir, stamped


def _open_log(
    log_dir: Path | None,
    sweeper: ExpirySweeper,
    make_log: Callable[[Path], AppLog],
    *,
    managed: Path = SHARED_LOGS,
) -> AppLog | None:
    """The run's own log, when ``--log-dir`` names a root, opened before anything else is written; then the sweep's
    first pass at once, so whatever came due while the app was down goes before the rest of its setup.

    The root is resolved from the working directory, through every link and ``..``, and one outside ``managed``
    raises `ValueError` (`omni.app.expiry.contained`) before anything is opened, so nothing is written where no
    sweep would find it. The log (``make_log``) moves to a new folder every day, and the sweep runs every hour from
    here."""
    app_log = None
    if log_dir is not None:
        app_log = make_log(contained(log_dir, managed))
        app_log.open()
        app_log.start()
    sweeper.start()
    return app_log


def _policy_flag(flag: str, *, note: Callable[[AppliedMigration], None]) -> str:
    """The ``--board-policy`` flag a run decides with: ``flag``, or the policy a retired one is read as, which ``note``
    is handed as a migration."""
    retired = _RETIRED_POLICIES.get(flag)
    if retired is None:
        return flag
    successor, migration = retired
    note(AppliedMigration(migration, original=flag, migrated=successor))
    return successor


def _league(name: str, entry: str, flag: str) -> League:
    """The league ``name`` spells; `ValueError` naming the entry when it isn't one."""
    try:
        return League(name.strip().lower())
    except ValueError:
        known = ", ".join(league.value for league in League)
        raise ValueError(f"{flag} {entry}: unknown league {name!r} (one of {known})") from None


def _parse_leagues(entry: str) -> frozenset[League]:
    """The leagues ``--leagues`` names, each one the shared board can run."""
    leagues = frozenset(_league(name, entry, "--leagues") for name in entry.split(",") if name.strip())
    if not leagues:
        raise ValueError("--leagues: name at least one league")
    beyond = sorted(league.value for league in leagues - set(_BOARD_LEAGUES))
    if beyond:
        raise ValueError(f"--leagues {entry}: the board can't run {', '.join(beyond)} yet (only mlb, nfl and nba)")
    return leagues


def _parse_mutes(entries: Iterable[str]) -> Mutes:
    """The leagues and teams the ``--mute`` entries keep off the board; each team resolved as a favorite is."""
    leagues: set[League] = set()
    teams: dict[League, list[str]] = {}
    for entry in entries:
        name, colon, team = entry.partition(":")
        league = _league(name, entry, "--mute")
        if not colon:
            leagues.add(league)
            continue
        try:
            resolved = Favorites({league: [team]}).teams(league)
        except ValueError as exc:
            raise ValueError(f"--mute {entry}: {exc}") from None
        teams.setdefault(league, []).extend(resolved)
    return Mutes.of(leagues, teams)


def _parse_weights(entries: Iterable[str]) -> dict[League, float]:
    """Each league's weight the ``--league-weight`` entries set, the last for a league standing. A weight of 1 is
    the default, so it isn't kept."""
    weights: dict[League, float] = {}
    for entry in entries:
        name, equals, raw = entry.partition("=")
        league = _league(name, entry, "--league-weight")
        try:
            weight = float(raw) if equals else None
        except ValueError:
            weight = None
        if weight is None:
            raise ValueError(f"--league-weight {entry}: give a weight, e.g. {league.value}=1.5")
        weights[league] = weight
    return {league: weight for league, weight in weights.items() if weight != 1.0}


def _leagues_on(
    args: argparse.Namespace, keys: Mapping[League, str | None], say: Callable[[str], None]
) -> frozenset[League]:
    """The leagues this run puts on the board: those asked for, less each keyed league whose key ``keys`` lacks,
    which is said once. With nothing left to run, the app stops, saying why."""
    asked: frozenset[League] = args.leagues
    leagues = asked
    for league, name in _KEYS.items():
        if league not in asked or keys.get(league):
            continue
        leagues = leagues - {league}
        code = league.value.upper()
        off = f"omni.app: {code} is off: set {name} in the environment or .env to put {code} on the board"
        if not leagues:
            left = "it's the only league asked for" if len(asked) == 1 else "no league asked for is left"
            raise SystemExit(f"{off}, and {left}")
        say(off)
    return leagues


def _keys(leagues: Collection[League]) -> dict[League, str | None]:  # pragma: no cover - reads the env and .env
    """Each keyed league's key, for the leagues asked for, from the environment or the git-ignored ``.env``. The
    keys are only handed on, never printed."""
    env = {**read_env_file(_REPO_ROOT / ".env"), **os.environ}
    return {league: env.get(name) for league, name in _KEYS.items() if league in leagues}


def _shadow_models(names: Iterable[str], say: Callable[[str], None]) -> tuple[ModelVersion, ...]:
    """The models ``--shadow-model`` names, each checked as it loads, as the versions line names them. One that
    fails a check is left out, and ``say`` is told why; the board keeps its proxy either way."""
    models: list[ModelVersion] = []
    for name in dict.fromkeys(names):
        loaded = load(ModelId(name))
        if isinstance(loaded, LoadRefused):
            say(f"omni.app: {loaded}")
            continue
        version = ModelVersion.of(loaded)
        say(f"omni.app: model {version} checked, for shadow traces only: it changes no decision")
        models.append(version)
    return tuple(models)


def _shadow_policy(
    args: argparse.Namespace,
    models: tuple[ModelVersion, ...],
    venues: NflVenues | None,
    *,
    say: Callable[[str], None],
) -> tuple[DirectorPolicy | None, RedZoneLens | None]:
    """The candidate run beside the board, and what measures NFL's games for it. Both are None with ``--no-shadow``,
    under a policy the candidate can't layer over, or when its model didn't pass its checks; ``say`` is told why."""
    if args.shadow is None:
        policy: PolicyName = args.settings.policy
        why = "--no-shadow" if args.no_shadow else f"it layers over policy 3 or 4, and the board runs {policy}"
        say(f"omni.app: {_SHADOW_POLICIES[_SHADOW]} isn't running in shadow: {why}")
        return None, None
    model = open_nfl_wp() if any(each.model is ModelId.NFL_WP_FASTR_2_1_0 for each in models) else None
    if not isinstance(model, NflWinProbability):
        say(f"omni.app: {args.shadow} isn't running in shadow: its model didn't pass its checks")
        return None, None
    rules = v5_rules(args.settings.policy)  # over the board's own policy, so the two differ by the factor alone
    say(
        f"omni.app: {args.shadow} runs in shadow over {rules.base}, beside the board, for the trace alone: it decides"
        " nothing shown"
    )
    return rules, RedZoneLens(model, venues=venues)


def _versions(
    args: argparse.Namespace,
    source: SourceRevision,
    models: tuple[ModelVersion, ...] = (),
    shadow: DirectorPolicy | None = None,
) -> Versions:
    """What a run with these flags decides with, the models it loaded and the candidate it runs in shadow. The display
    target and the frame rate aren't settings that change a decision, so they're left out; neither is a shadow model
    or policy, which decides nothing the board shows."""
    board = _board_policy(args)
    settings: PolicySettings = args.settings
    return Versions(
        policy=settings.policy,
        config=DecisionConfig(
            profile=PanelProfile(args.profile),
            delay=timedelta(seconds=args.delay),
            favorites=args.favorites,
            turn=board.slot,
            takeover_cap=board.takeover_cap,
            timezone=ZoneInfo(args.timezone),
            meter=args.meter,
            odds=not args.no_odds,
            scroll_speed=ScrollSpeed(args.scroll_speed),
            policy=settings.policy,
            mutes=settings.mutes,
            league_weights=settings.league_weights,
            promotions=settings.promotions,
            preseason_nerf=settings.preseason_nerf,
            postseason_buff=settings.postseason_buff,
            nfl_delay=timedelta(seconds=args.nfl_delay),
            nba_delay=timedelta(seconds=args.nba_delay) if League.NBA in args.leagues else None,
            nba_plan=BalldontliePlan(args.balldontlie_plan) if League.NBA in args.leagues else None,
            nba_period=PeriodStyle(args.nba_period) if League.NBA in args.leagues else None,
        ),
        rules=RULES,
        models=models,
        shadow=ShadowVersion(shadow.name, shadow.base) if shadow is not None else None,
        source=source,
        migrations=args.migrations,
    )


def _board_policy(args: argparse.Namespace) -> BoardPolicy:
    return BoardPolicy(slot=args.settings.slot)


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - drives the live emulator + network
    log_dir, stamped = _log_args(argv)
    clock = SystemClock()
    sweeper = ExpirySweeper(clock, log=log_line)
    try:  # before anything else is written, so all of it lands in the stamped folder
        app_log = _open_log(log_dir, sweeper, lambda root: AppLog(root, clock, stamped=stamped, say=log_line))
    except ValueError as exc:  # nothing is open yet, so the launcher's own stderr hears why
        print(f"omni.app: {exc}", file=sys.stderr)
        return 2
    args = _parse_args(argv)
    profile = PanelProfile(args.profile)
    keys = _keys(args.leagues)
    leagues = _leagues_on(args, keys, say=log_line)
    key = keys.get(League.NFL)

    # Lazy imports keep the network libraries and emulator out of import time and tests.
    from omni.app.football import NflMetaHttp
    from omni.app.nba_fouls_store import FOULS_FILE, FoulKeeper, FoulsFile
    from omni.providers.nflverse_schedules import NflverseHttp, ScheduleCache
    from omni.app.planned_mlb import PlannedMlb
    from omni.app.poller import Poller
    from omni.app.quota_store import default_state_dir, open_ledger
    from omni.app.runner import NbaSource, board_plan, planned_nba_source, planned_nfl_source

    state_dir = args.state_dir if args.state_dir is not None else default_state_dir(os.environ, Path.home())
    tier = BalldontliePlan(args.balldontlie_plan)
    ledger = open_ledger(
        state_dir,
        NflMetaPlan(args.nflmeta_plan),
        balldontlie=tier,
        log=log_line,
        who="omni.app",
    )
    zone = ZoneInfo(args.timezone)
    source = read_source_revision(_REPO_ROOT)
    models = _shadow_models(args.shadow_model, say=log_line)

    mlb: _Mlb | None = _mlb(args, clock, ledger, zone, source) if League.MLB in leagues else None
    plan = board_plan(
        ledger=ledger,
        mlb=mlb.accounts if mlb is not None else None,
        nfl=League.NFL in leagues,
        nba=tier if League.NBA in leagues else None,
    )
    planned = None
    if mlb is not None:
        planned = PlannedMlb(
            plan,
            clock,
            mlb.provider,
            market=mlb.market,
            odds=mlb.odds,
            favorites=args.favorites,
            meter=Meter(ledger, ProviderAccount.MLB_STATSAPI, clock),
        )
    # NFL's and NBA's meters: the public quotes, each league's through a reader of its own. NFL's reads a game as often
    # as its plan asks (every 5 s), so a reading sits close to each side of a play; NBA's at the provider's own pace.
    quoted = [league for league in (League.NFL, League.NBA) if league in leagues] if args.meter else []
    nfl = None
    if League.NFL in leagues:
        assert key is not None  # NFL runs only with a key
        nfl_quotes = _public_quotes(clock, ledger, PLAY_MARKET_POLICY.every) if args.meter else None
        nfl = planned_nfl_source(
            plan,
            clock,
            NflMetaHttp(key, None).get,
            ledger=ledger,
            favorites=args.favorites,
            market=nfl_quotes,
            tier=NflMetaPlan(args.nflmeta_plan),
            release=NflverseHttp().get,
            schedule_cache=ScheduleCache(state_dir / "nflverse-schedules.json", log=log_line),
        )
    nba = None
    nba_fouls = None
    recording: NightFolders | None = None
    watchers: tuple[PanelWatcher, ...] = ()
    if League.NBA in leagues:
        from omni.app.nba_recording import BOARD_RECORDINGS, NbaPanelRecorder
        from omni.providers.balldontlie import BalldontlieHttp
        from omni.providers.balldontlie_recording import NightFolders, RecordingBdl

        nba_key = keys.get(League.NBA)
        assert nba_key is not None  # NBA runs only with a key
        fetch: BdlFetch = BalldontlieHttp(nba_key)
        if args.nba_recording:  # what NBA reads, and what the board shows of it
            recording = NightFolders(BOARD_RECORDINGS, clock, log=log_line)
            fetch = RecordingBdl(fetch, recording, clock)
            watchers = (NbaPanelRecorder(recording),)
        planned_nba = planned_nba_source(
            plan,
            clock,
            fetch,
            ledger=ledger,
            tier=tier,
            odds=_nba_odds(args, clock, ledger),
            market=_public_quotes(clock, ledger) if args.meter else None,
            log=log_line,
        )
        nba_fouls = FoulKeeper(FoulsFile(state_dir / FOULS_FILE, log=log_line))
        nba = NbaSource.of(planned_nba, fouls=nba_fouls)

    board: StreamDisplay | None = None
    sink: MatrixDisplaySink | StreamDisplaySink
    if args.sink_command:
        board = stream_display(shlex.split(args.sink_command), profile, log=log_line)
        sink = board.sink
    else:
        from RGBMatrixEmulator import RGBMatrix, RGBMatrixOptions

        options = RGBMatrixOptions()
        width, height = geometry_for(profile).size
        options.cols, options.rows = width, height
        options.chain_length = 1
        options.parallel = 1
        matrix = RGBMatrix(options=options)

        # The emulator's RGBMatrix is the matrix API at runtime, but its SwapOnVSync is typed with
        # the emulator's own canvas type and extra args — broader than our minimal MatrixDevice
        # protocol. Assert the boundary match precisely instead of blanket-ignoring the whole call.
        sink = MatrixDisplaySink(cast(MatrixDevice, matrix), profile)
    shadow, red_zone = _shadow_policy(args, models, nfl.venues if nfl is not None else None, say=log_line)
    loop = build_planned_loop(
        planned,
        sink,
        meter=args.meter,
        favorites=args.favorites,
        broadcast_lag=DurationSeconds(args.delay),
        nfl=nfl,
        nfl_delay=DurationSeconds(args.nfl_delay),
        nba=nba,
        nba_delay=DurationSeconds(args.nba_delay),
        logos=LogoStore(),  # resolve committed team tiles from assets/ (lazy, cached)
        display_timezone=zone,
        marquee=DEFAULT_MARQUEE.at(ScrollSpeed(args.scroll_speed)),
        period_style=PeriodStyle(args.nba_period),
        policy=_board_policy(args),
        settings=args.settings,
        interruptions=InterruptionPolicy(),  # a sleep, a stall or a lost panel is noticed and taken in
        shadow=shadow,
        red_zone=red_zone,
        watchers=watchers,
    )
    on = ", ".join(league.value for league in League if league in leagues)
    target = f"the board's receiver ({args.sink_command})" if board is not None else "http://localhost:8888/"
    meter = mlb.meter if mlb is not None else ("on" if args.meter else "off")  # MLB's says which market it reads
    quoted_meter = f" ({', '.join(league.value for league in quoted)}: Polymarket public quotes)" if quoted else ""
    nba_tier = f" nba {tier.label}," if nba is not None else ""
    log_line(
        f"omni.app: {profile.value}, leagues {on}, delay {args.delay}s (nfl {args.nfl_delay}s, nba {args.nba_delay}s),"
        f"{nba_tier} favorites {args.favorites}, meter {meter}{quoted_meter} — {target}"
    )
    if recording is not None:
        log_line(f"omni.app: NBA is recorded under {recording.root}, a folder a night: what it reads and what it shows")
    elif League.NBA in leagues:
        log_line("omni.app: NBA isn't recorded (--no-nba-recording)")
    packer = _packer(recording, clock)
    if board is not None:
        board.start()
    try:
        run_forever(
            loop,
            clock,
            fps=args.fps,
            log=log_line,
            timezone=zone,
            poller=Poller(plan, clock),
            versions=_versions(args, source, models, shadow),
        )
    except KeyboardInterrupt:
        pass
    finally:
        if board is not None:
            board.stop()  # the receiver blanks the panel as its input ends
        ledger.save(clock.read(), force=True)  # the month's usage, for the next run
        if nba_fouls is not None:
            nba_fouls.flush(clock.read())  # each live NBA game's foul count, for the next run to take up
        if packer is not None:
            packer.stop(timeout=10.0)  # a pack cut short finishes at the next run's
        sweeper.stop()
        if app_log is not None:
            app_log.stop()
    return 0


def _packer(recording: NightFolders | None, clock: SystemClock) -> Repeating | None:
    """The NBA recording's packing, now and then every hour on a thread of its own, so a night being gzipped never
    holds up a frame or a read; None without a recording."""
    if recording is None:
        return None

    def pack() -> None:
        recording.pack()

    def failed(exc: Exception) -> None:
        log_line(f"omni.app: packing the NBA recording failed ({type(exc).__name__}); the next pack tries again")

    packer = Repeating("nba-pack", clock, _PACK_EVERY, pack, on_error=failed)
    packer.start()
    return packer


@dataclass(frozen=True, slots=True)
class _Mlb:
    """MLB's sources for a run: StatsAPI, the sportsbook's odds and the meter's market, each counted, and the
    accounts they spend."""

    provider: MlbStatsApiProvider
    odds: OddsReader | None
    market: MarketReader | None
    meter: str  # which market the meter reads, for the startup line
    accounts: AccountMap


def _mlb(
    args: argparse.Namespace, clock: SystemClock, ledger: QuotaLedger, zone: ZoneInfo, source: SourceRevision
) -> _Mlb:  # pragma: no cover - drives the network
    """MLB's sources, from the flags: odds unless ``--no-odds``, the live meter's market unless ``--no-meter``."""
    import statsapi  # noqa: F401  (ensures the dependency is present before we start)

    from omni.app.planned_mlb import mlb_accounts
    from omni.providers import bovada_odds
    from omni.providers.bovada_odds import BovadaOddsProvider
    from omni.providers.market_service import (
        HeartbeatSender,
        MarketServiceClient,
        MarketServiceConfig,
        UrllibTransport,
    )
    from omni.providers.mlb_statsapi import MlbStatsApiProvider
    from omni.providers.mlb_teams import MlbTeamRegistry
    from omni.providers.polymarket_us import PolymarketUsProvider, fetch_market_data

    provider = MlbStatsApiProvider(MlbTeamRegistry.from_color_file(), schedule_timezone=zone)
    # The sportsbook's coupon fetch, each request counted (the provider refreshes it at its own pace).
    sportsbook = Meter(ledger, ProviderAccount.BOVADA, clock).counted(bovada_odds._default_fetch)
    odds = None if args.no_odds else BovadaOddsProvider(fetch=sportsbook)

    # With the meter on, the shared market service when this board has a token for it, else the public quotes.
    market: MarketReader | None = None
    market_account = ProviderAccount.POLYMARKET_US
    meter = "off"
    if args.meter:
        cloud = MarketServiceConfig.from_env({**read_env_file(_REPO_ROOT / ".env"), **os.environ})
        if cloud is not None:
            transport = UrllibTransport(cloud)
            HeartbeatSender(transport, version=str(source)).start()
            service = _CountedTransport(transport, Meter(ledger, ProviderAccount.MARKET_SERVICE, clock))
            market, meter = MarketServiceClient(service).win_probability, "market service"
            market_account = ProviderAccount.MARKET_SERVICE
        else:
            quotes = Meter(ledger, ProviderAccount.POLYMARKET_US, clock).counted(fetch_market_data)
            market, meter = PolymarketUsProvider(fetch=quotes).win_probability, "Polymarket public quotes"
    accounts = mlb_accounts(provider.source, market=market_account)
    return _Mlb(provider, odds.lines_for if odds is not None else None, market, meter, accounts)


def _nba_odds(
    args: argparse.Namespace, clock: SystemClock, ledger: QuotaLedger
) -> NbaOddsReader | None:  # pragma: no cover - drives the network
    """NBA's pregame line from Bovada's NBA coupon unless ``--no-odds``, each request counted."""
    from omni.providers import bovada_odds
    from omni.providers.bovada_odds import BovadaCoupon, BovadaOddsProvider, favorite_line

    if args.no_odds:
        return None
    coupon = Meter(ledger, ProviderAccount.BOVADA, clock).counted(
        functools.partial(bovada_odds._default_fetch, BovadaCoupon.NBA)
    )
    sportsbook = BovadaOddsProvider(fetch=coupon, coupon=BovadaCoupon.NBA)

    def odds(game: TeamGame, now: datetime) -> FavoriteLine | None:
        lines = sportsbook.lines_for(game, now)
        return favorite_line(lines) if lines is not None else None

    return odds


def _public_quotes(
    clock: SystemClock, ledger: QuotaLedger, every: timedelta | None = None
) -> NbaMarketReader:  # pragma: no cover - drives the network
    """A game's win probability from Polymarket's public quotes, each request counted: NFL's or NBA's meter. Each game
    is read at most once ``every`` (the provider's own pace when None), however often it's asked."""
    from omni.providers.polymarket_us import PolymarketUsProvider, fetch_market_data

    quotes = Meter(ledger, ProviderAccount.POLYMARKET_US, clock).counted(fetch_market_data)
    if every is None:
        return PolymarketUsProvider(fetch=quotes).win_probability
    pace = DurationSeconds(int(every.total_seconds()))
    return PolymarketUsProvider(fetch=quotes, refresh_every=pace).win_probability


class _CountedTransport:  # pragma: no cover - wraps the real network
    """The market service's transport, each request it makes counted against the service's account."""

    def __init__(self, transport: ServiceTransport, meter: Meter) -> None:
        self._transport = transport
        self._meter = meter

    def get(self, path: str, *, timeout_s: float) -> Any:
        return self._meter.counted(self._transport.get)(path, timeout_s=timeout_s)

    def post(self, path: str, body: Mapping[str, Any], *, timeout_s: float) -> Any:
        return self._meter.counted(self._transport.post)(path, body, timeout_s=timeout_s)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
