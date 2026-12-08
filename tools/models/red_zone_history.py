"""The red-zone historical check (`BOARD_POLICY.md` §3.6): the standardized touchdown branch against
conventional historical touchdown restarts, on held-out nflverse games.

    uv venv /tmp/model-tools && uv pip install --python /tmp/model-tools/bin/python pyarrow
    /tmp/model-tools/bin/python -I tools/models/red_zone_history.py \\
        --pbp /tmp/pbp/play_by_play_2025.parquet --pbp /tmp/pbp/play_by_play_2026.parquet > report.md

The play-by-play is nflverse's (https://github.com/nflverse/nflverse-data/releases/tag/pbp, CC BY 4.0); the script
reads its own copies, given as paths, and never fetches. NFLMeta's data is never read: its terms bar evaluating on it.

**The cohort.** Held-out regular-season games: 2025's weeks 15 to 18 (after the pinned model's last change, Dec. 9,
2025) and every completed 2026 game in the file. In each, every offensive touchdown scored from a red-zone scrimmage
snap that `omni-board-policy/5` would weigh: the snap measured by `omni.policy.red_zone.measure` with the pinned model
(`omni.models.nfl_wp`) qualifies. Its features come through Omni's own adapter, with upstream's conventions for what the
board can't see in the play-by-play (the second half's receiver is the game's first defense; the venue its
``location``).

**The comparison.** For each touchdown, from the scoring team's view:
- ``W_reference``: the model at the standardized branch (`omni.models.touchdown.StandardTouchdown`, ``td-ref/1``:
  seven points, the other team's first-and-10 at its own 35, six seconds later, the timeouts before the snap);
- ``W_restart``: the model at the actual restart: the other team's first scrimmage snap after the try and the kickoff,
  with its actual clock, spot, down and distance, score and timeouts.

The error is ``W_reference - W_restart`` in percentage points: signed (bias) and absolute. The **conventional**
cohort is the one the branch stands for: a made extra point, then a kickoff (not an onside try) after which the other
team snaps first, in the same half. The alternates are reported apart: a missed kick, a two-point try, an onside try,
a restart in the next half (or none), and a kickoff the kicking team kept.

**The guard:** the conventional cohort's mean absolute difference at most 5 pp, and its absolute signed
bias at most 3 pp in each material cohort (at least 40 distinct games) by score band, clock and the late trailing
cohort. Observed touchdowns check the transition; they can't identify the effect of making every state a touchdown.
"""

from __future__ import annotations

import argparse
import hashlib
import statistics
import sys
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT))  # so `omni` resolves when this script is run directly

from omni.core.enum import GameStatus, HomeAway, League, SeasonStage  # noqa: E402
from omni.core.ids import LeagueScopedId, SourceRef  # noqa: E402
from omni.domain.contest import TeamGame  # noqa: E402
from omni.domain.football import FootballGameState, TeamTimeouts  # noqa: E402
from omni.models.nfl_wp import NflWinProbability, open_nfl_wp  # noqa: E402
from omni.models.results import Estimate  # noqa: E402
from omni.models.states import HalfReceiver, ReceiverBasis, ReleasedFootball  # noqa: E402
from omni.models.touchdown import StandardTouchdown  # noqa: E402
from omni.policy.red_zone import measure  # noqa: E402
from omni.providers.nfl_teams import NflTeamRegistry  # noqa: E402
from omni.providers.nflverse_schedules import franchise  # noqa: E402

_SOURCE = SourceRef("nflverse")
_TEAMS = NflTeamRegistry.default(source=_SOURCE)
_SNAPS = frozenset({"pass", "run", "punt", "field_goal", "qb_kneel", "qb_spike"})
_COLUMNS = (
    "game_id",
    "play_id",
    "order_sequence",
    "game_date",
    "week",
    "season_type",
    "location",
    "home_team",
    "away_team",
    "posteam",
    "defteam",
    "qtr",
    "quarter_seconds_remaining",
    "down",
    "ydstogo",
    "yardline_100",
    "posteam_score",
    "defteam_score",
    "posteam_timeouts_remaining",
    "defteam_timeouts_remaining",
    "play_type",
    "touchdown",
    "td_team",
    "extra_point_attempt",
    "extra_point_result",
    "two_point_attempt",
    "kickoff_attempt",
    "own_kickoff_recovery",
    "desc",
)
_BANDS: tuple[tuple[int, int, str], ...] = (
    (-99, -9, "down 9+"),
    (-8, -4, "down 4-8"),
    (-3, -1, "down 1-3"),
    (0, 0, "tied"),
    (1, 3, "up 1-3"),
    (4, 8, "up 4-8"),
    (9, 99, "up 9+"),
)
_MATERIAL_GAMES = 40
_MAD_LIMIT = 5.0  # pp
_BIAS_LIMIT = 3.0  # pp


@dataclass(frozen=True, slots=True)
class Touchdown:
    """One measured touchdown: where it was scored from, both figures, and how the game really restarted."""

    game: str
    quarter: int
    clock: int  # seconds left in the quarter at the snap
    margin: int  # the scoring team's margin before it
    now: float  # its figure at the snap
    reference: float  # at the standardized branch
    restart: float | None  # at the actual restart, when the other team snapped first in the same half
    cohort: str  # "conventional", or the alternate it falls in

    @property
    def error(self) -> float:
        """``W_reference - W_restart``, in percentage points."""
        assert self.restart is not None
        return 100.0 * (self.reference - self.restart)


def _rows(path: Path) -> list[dict[str, Any]]:
    import pyarrow.parquet as pq

    table = pq.read_table(path)
    names = [name for name in _COLUMNS if name in table.column_names]
    return list(table.select(names).to_pylist())


def _held_out(row: Mapping[str, Any]) -> bool:
    season = int(str(row["game_id"])[:4])
    return row["season_type"] == "REG" and (season == 2026 or (season == 2025 and int(row["week"]) >= 15))


def _games(rows: Iterable[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    games: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        if _held_out(row):
            games[row["game_id"]].append(row)
    for plays in games.values():
        plays.sort(key=lambda row: (float(row.get("order_sequence") or 0.0), float(row["play_id"])))
    return games


def _team_game(plays: Sequence[Mapping[str, Any]]) -> TeamGame:
    first = plays[0]
    day = date.fromisoformat(str(first["game_date"]))
    return TeamGame(
        id=LeagueScopedId(League.NFL, _SOURCE, str(first["game_id"])),
        league=League.NFL,
        status=GameStatus.LIVE,
        scheduled_start=datetime(day.year, day.month, day.day, 18, tzinfo=timezone.utc),
        provider_date=day,
        away=_TEAMS.resolve(franchise(str(first["away_team"]))),
        home=_TEAMS.resolve(franchise(str(first["home_team"]))),
        stage=SeasonStage.REGULAR,
        neutral_site=first["location"] == "Neutral",
    )


def _released(game: TeamGame, row: Mapping[str, Any], receiver: HalfReceiver | None) -> ReleasedFootball | None:
    """A scrimmage row's pre-snap state, as a released state, or None when the row lacks what it needs."""
    needed = (
        "posteam",
        "qtr",
        "quarter_seconds_remaining",
        "down",
        "ydstogo",
        "yardline_100",
        "posteam_score",
        "defteam_score",
        "posteam_timeouts_remaining",
        "defteam_timeouts_remaining",
    )
    if any(row.get(name) is None for name in needed) or int(row["qtr"]) > 4:
        return None
    home = franchise(str(row["posteam"])) == game.home.abbreviation
    ours, theirs = int(row["posteam_score"]), int(row["defteam_score"])
    mine, yours = int(row["posteam_timeouts_remaining"]), int(row["defteam_timeouts_remaining"])
    state = FootballGameState(
        period=int(row["qtr"]),
        clock_seconds=int(row["quarter_seconds_remaining"]),
        away_score=theirs if home else ours,
        home_score=ours if home else theirs,
        possession=HomeAway.HOME if home else HomeAway.AWAY,
        down=int(row["down"]),
        distance=int(row["ydstogo"]),
        yards_to_goal=int(row["yardline_100"]),
        timeouts=TeamTimeouts(away=yours if home else mine, home=mine if home else yours),
    )
    return ReleasedFootball(game=game, generation=0, state=state, receiver=receiver)


def _receiver(game: TeamGame, plays: Sequence[Mapping[str, Any]]) -> HalfReceiver | None:
    """Upstream's convention: the game's first defense receives the second half's kickoff."""
    first = next((row["defteam"] for row in plays if row.get("defteam")), None)
    if first is None:
        return None
    side = HomeAway.HOME if franchise(str(first)) == game.home.abbreviation else HomeAway.AWAY
    return HalfReceiver(side=side, basis=ReceiverBasis.REPORTED_TOSS)


def _half(quarter: int) -> int:
    return 1 if quarter <= 2 else 2


def _restart(plays: Sequence[Mapping[str, Any]], at: int, scorer: str) -> tuple[str, Mapping[str, Any] | None]:
    """How the game restarted after the touchdown at ``at``: its cohort, and the other team's first snap when it's the
    other team's, in the same half."""
    touchdown = plays[at]
    tried, kickoff = "none", None
    for row in plays[at + 1 :]:
        if row.get("extra_point_attempt") == 1 and tried == "none":
            tried = "xp_good" if row.get("extra_point_result") == "good" else "xp_missed"
        elif row.get("two_point_attempt") == 1 and tried == "none":
            tried = "two_point"
        elif row.get("kickoff_attempt") == 1 and kickoff is None:
            kickoff = row
        elif row.get("play_type") in _SNAPS and row.get("down") is not None:
            same_half = _half(int(row["qtr"])) == _half(int(touchdown["qtr"])) and int(row["qtr"]) <= 4
            if not same_half:
                return "next half", None
            onside = kickoff is not None and (
                "onside" in str(kickoff.get("desc") or "").lower() or kickoff.get("own_kickoff_recovery") == 1
            )
            if onside:
                return "onside", None
            if row["posteam"] == scorer:
                return "kicking team kept it", None
            if tried != "xp_good":
                return tried if tried != "none" else "no try", row
            return "conventional", row
    return "next half", None


def touchdowns(path: Path, model: NflWinProbability, reference: StandardTouchdown) -> list[Touchdown]:
    """Every measured held-out touchdown in ``path``'s play-by-play."""
    found: list[Touchdown] = []
    for plays in _games(_rows(path)).values():
        game = _team_game(plays)
        receiver = _receiver(game, plays)
        for at, row in enumerate(plays):
            scored = row.get("touchdown") == 1 and row.get("td_team") == row.get("posteam")
            if not scored or row.get("play_type") not in ("pass", "run"):
                continue
            released = _released(game, row, receiver)
            if released is None:
                continue
            measured = measure(released, model, reference=reference)
            if not measured.qualifies or measured.swing is None:
                continue
            cohort, snap = _restart(plays, at, str(row["posteam"]))
            restart = None
            after = _released(game, snap, receiver) if snap is not None else None
            if after is not None:
                figure = model.win(after)
                if isinstance(figure, Estimate):
                    offense = released.state.possession
                    assert offense is not None
                    restart = figure.value.of(offense)
            if snap is not None and restart is None:
                cohort = "restart unscored"
            found.append(
                Touchdown(
                    game=str(row["game_id"]),
                    quarter=int(row["qtr"]),
                    clock=int(row["quarter_seconds_remaining"]),
                    margin=int(row["posteam_score"]) - int(row["defteam_score"]),
                    now=measured.swing.value.before,
                    reference=measured.swing.value.after,
                    restart=restart,
                    cohort=cohort,
                )
            )
    return found


def _band(margin: int) -> str:
    return next(label for low, high, label in _BANDS if low <= margin <= high)


def _clock(touchdown: Touchdown) -> str:
    if touchdown.quarter < 4:
        return f"Q{touchdown.quarter}"
    return "Q4 5:00 or less" if touchdown.clock <= 300 else "Q4 before 5:00"


def _line(label: str, group: Sequence[Touchdown]) -> tuple[str, bool, bool]:
    """A cohort's table row, whether it's material (40 games or more), and whether its bias passes."""
    errors = [each.error for each in group]
    games = len({each.game for each in group})
    bias = statistics.fmean(errors)
    mad = statistics.fmean(abs(error) for error in errors)
    material = games >= _MATERIAL_GAMES
    row = f"| {label} | {len(group)} | {games} | {bias:+.2f} | {mad:.2f} | {'yes' if material else 'no'} |"
    return row, material, abs(bias) <= _BIAS_LIMIT


def report(found: Sequence[Touchdown], sources: Sequence[tuple[Path, str]]) -> str:
    """The check as a markdown page."""
    scored = [each for each in found if each.restart is not None]
    conventional = [each for each in scored if each.cohort == "conventional"]
    lines = [
        "# The red-zone historical check: the standardized touchdown against actual restarts",
        "",
        "Generated by `tools/models/red_zone_history.py`. Play-by-play: nflverse (CC BY 4.0), read from these files:",
        "",
        *(f"- `{path.name}`, SHA-256 `{digest}`" for path, digest in sources),
        "",
        "Held-out regular-season games (2025 weeks 15-18, completed 2026); touchdowns scored from red-zone snaps that"
        " `omni-board-policy/5` weighs; the error is `W_reference - W_restart` from the scoring team's view, in"
        " percentage points, under the pinned nflfastR model.",
        "",
        f"- **Touchdowns measured:** {len(found)} in {len({each.game for each in found})} games; with a restart the"
        f" model scored: {len(scored)}.",
    ]
    if not conventional:
        return "\n".join([*lines, "- **Conventional restarts:** none.", ""])
    mad = statistics.fmean(abs(each.error) for each in conventional)
    rows: list[tuple[str, bool, bool]] = [_line("all conventional", conventional)]
    for _, _, label in _BANDS:
        group = [each for each in conventional if _band(each.margin) == label]
        if group:
            rows.append(_line(f"score: {label}", group))
    for label in ("Q1", "Q2", "Q3", "Q4 before 5:00", "Q4 5:00 or less"):
        group = [each for each in conventional if _clock(each) == label]
        if group:
            rows.append(_line(f"clock: {label}", group))
    late = [each for each in conventional if each.quarter == 4 and each.clock <= 300 and each.margin < 0]
    if late:
        rows.append(_line("late trailing (Q4 5:00 or less, behind)", late))
    biased = [row for row, material, ok in rows if material and not ok]
    holds = mad <= _MAD_LIMIT and not biased
    lines += [
        f"- **The guard** (conventional mean absolute difference ≤ {_MAD_LIMIT:.0f} pp; |bias| ≤ {_BIAS_LIMIT:.0f} pp"
        f" in each material cohort of {_MATERIAL_GAMES}+ games): **{'holds' if holds else 'fails'}**."
        f" Mean absolute difference {mad:.2f} pp over {len(conventional)} conventional restarts.",
        "",
        "## Conventional restarts",
        "",
        "| Cohort | Touchdowns | Games | Bias (pp) | Mean abs (pp) | Material |",
        "|---|---:|---:|---:|---:|---|",
        *(row for row, _, _ in rows),
        "",
        "## Alternates (reported apart)",
        "",
        "| Restart | Touchdowns | Games | Bias (pp) | Mean abs (pp) | Material |",
        "|---|---:|---:|---:|---:|---|",
    ]
    alternates = sorted({each.cohort for each in scored if each.cohort != "conventional"})
    lines += [_line(cohort, [each for each in scored if each.cohort == cohort])[0] for cohort in alternates]
    unscored: defaultdict[str, int] = defaultdict(int)
    for each in found:
        if each.restart is None:
            unscored[each.cohort] += 1
    lines += [
        "",
        "With no restart to compare: "
        + (", ".join(f"{cohort} {count}" for cohort, count in sorted(unscored.items())) or "none")
        + ".",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pbp", type=Path, action="append", required=True, help="an nflverse play-by-play parquet")
    args = parser.parse_args(argv)
    model = open_nfl_wp()
    if not isinstance(model, NflWinProbability):
        raise SystemExit(str(model))
    reference = StandardTouchdown()
    found: list[Touchdown] = []
    sources: list[tuple[Path, str]] = []
    for path in args.pbp:
        sources.append((path, hashlib.sha256(path.read_bytes()).hexdigest()))
        found += touchdowns(path, model, reference)
    sys.stdout.write(report(found, sources))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
