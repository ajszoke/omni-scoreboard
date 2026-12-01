"""Time the NFL win-probability model as a board would run it: cold load, warm slate updates, and memory.

For the Pi (the Zero 2 W the family boards use, and the owner's 3A+), and for comparison anywhere else. It measures:

- **import:** loading ``omni.models.nfl_wp`` in this fresh process;
- **cold load:** the registry's checks and the evaluator's setup (manifest, digests, unpack, parity rows);
- **warm updates:** a slate of ``--games`` active games (16 by default), each update asking every game's released
  state anew (the cache misses, since each update moves every clock), with the feature extraction, and its touchdown
  reference branch: first every game's (the worst case), then only a red-zone snap's, as the branch is asked for;
  p50, p95, p99 and the worst, over ``--updates`` updates;
- **cached updates:** the same slate asked again unchanged, as a repeated poll is;
- **memory:** the Python heap the loaded model and a full cache hold (tracemalloc), and the process's peak resident
  size before and after the load.

The budget it checks against (`omni.models.registry.RuntimeBudget`): p95 under 5 ms and p99 under 10 ms an update of
16 games, under 2 MiB for the loaded model and its cache. Measure on the board under the quad's actual output; a
number from anywhere else only says how far off it is.

Standard library only, with the Python the app runs on (3.10 or later). Run from the repo root:

    python3 tools/models/bench_nfl_wp.py [--games 16] [--updates 2000]
"""

from __future__ import annotations

import time

_STARTED = time.perf_counter()

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import os  # noqa: E402
import platform  # noqa: E402
import resource  # noqa: E402
import statistics  # noqa: E402
import sys  # noqa: E402
import tracemalloc  # noqa: E402
from collections.abc import Sequence  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # the repo root

from omni.core.enum import GameStatus, HomeAway, League, SeasonStage  # noqa: E402
from omni.core.ids import LeagueScopedId, SourceRef  # noqa: E402
from omni.domain.contest import TeamGame  # noqa: E402
from omni.domain.football import FootballGameState, TeamTimeouts  # noqa: E402
from omni.models.nfl_wp import NflWinProbability  # noqa: E402
from omni.models.permissions import ModelId  # noqa: E402
from omni.models.registry import LoadedModel, load  # noqa: E402
from omni.providers.nfl_teams import NFL_TEAMS, NflTeamRegistry  # noqa: E402
from omni.models.states import (  # noqa: E402
    HalfReceiver,
    HypotheticalFootball,
    ReceiverBasis,
    ReleasedFootball,
    Scenario,
)

_IMPORTED = time.perf_counter()
_SOURCE = SourceRef("bench")
_KICKOFF = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)


def _game(number: int) -> TeamGame:
    """A regular-season game at a home site, between clubs paired in the registry's order (not anyone's schedule)."""
    clubs = sorted(NFL_TEAMS)
    registry = NflTeamRegistry.default(source=_SOURCE)
    away, home = (registry.resolve(clubs[(2 * number + side) % len(clubs)]) for side in (0, 1))
    return TeamGame(
        id=LeagueScopedId(League.NFL, _SOURCE, str(number)),
        league=League.NFL,
        status=GameStatus.LIVE,
        scheduled_start=_KICKOFF,
        away=away,
        home=home,
        stage=SeasonStage.REGULAR,
        neutral_site=False,
    )


def _state(number: int, update: int) -> FootballGameState:
    """Game ``number``'s state at ``update``: a scrimmage snap somewhere in regulation, its clock moved each update."""
    period = 1 + (number + update // 450) % 4
    return FootballGameState(
        period=period,
        clock_seconds=30 + (number * 37 + update * 2) % 860,
        away_score=(number * 3) % 28,
        home_score=(number * 7) % 31,
        possession=HomeAway.AWAY if (number + update) % 2 else HomeAway.HOME,
        down=1 + (number + update) % 4,
        distance=1 + (number + update) % 10,
        yards_to_goal=11 + (number * 13 + update) % 80,
        timeouts=TeamTimeouts(away=number % 4, home=(number + 1) % 4),
    )


def _branch(released: ReleasedFootball) -> HypotheticalFootball:
    """The touchdown reference branch: a touchdown and kick on this snap, the other team first-and-10 at its own 35,
    six seconds later. Only for timing; the board's own branch comes with its policy."""
    now = released.state
    offense = now.possession
    assert offense is not None
    away = now.away_score + (7 if offense is HomeAway.AWAY else 0)
    home = now.home_score + (7 if offense is HomeAway.HOME else 0)
    restart = dataclasses.replace(
        now,
        clock_seconds=max(now.clock_seconds - 6, 1),
        away_score=away,
        home_score=home,
        possession=HomeAway.HOME if offense is HomeAway.AWAY else HomeAway.AWAY,
        down=1,
        distance=10,
        yards_to_goal=65,
    )
    return HypotheticalFootball(anchor=released, scenario=Scenario.TOUCHDOWN_REFERENCE, state=restart)


def _slate(games: Sequence[TeamGame], update: int) -> list[tuple[ReleasedFootball, HypotheticalFootball]]:
    receiver = HalfReceiver(side=HomeAway.HOME, basis=ReceiverBasis.REPORTED_TOSS)
    released = [
        ReleasedFootball(game=game, generation=update, state=_state(number, update), receiver=receiver)
        for number, game in enumerate(games)
    ]
    return [(each, _branch(each)) for each in released]


_RED_ZONE = 20


def _update(
    model: NflWinProbability,
    slate: Sequence[tuple[ReleasedFootball, HypotheticalFootball]],
    *,
    every_branch: bool = True,
) -> tuple[int, int]:
    """Ask the model about each game's state and its branch (every game's, or only a red-zone snap's): how many
    queries were asked, and how many answered."""
    asked = answered = 0
    for released, branch in slate:
        asked += 1
        answered += not hasattr(model.win(released), "reason")
        to_goal = released.state.yards_to_goal
        if every_branch or (to_goal is not None and to_goal <= _RED_ZONE):
            asked += 1
            answered += not hasattr(model.win(branch), "reason")
    return asked, answered


def _timed(
    model: NflWinProbability,
    slates: Sequence[Sequence[tuple[ReleasedFootball, HypotheticalFootball]]],
    *,
    every_branch: bool,
) -> tuple[list[float], int, int]:
    timings, asked, answered = [], 0, 0
    for slate in slates:
        began = time.perf_counter()
        counts = _update(model, slate, every_branch=every_branch)
        timings.append(time.perf_counter() - began)
        asked, answered = asked + counts[0], answered + counts[1]
    return timings, asked, answered


def _report(label: str, timings: Sequence[float], asked: int, answered: int) -> None:
    print(
        f"{label} ({answered} of {asked} queries answered): p50 {_ms(statistics.median(timings))}, p95"
        f" {_ms(_percentile(timings, 0.95))}, p99 {_ms(_percentile(timings, 0.99))}, worst {_ms(max(timings))};"
        f" {_ms(sum(timings) / asked)} a query"
    )


def _ms(seconds: float) -> str:
    return f"{seconds * 1000:.3f} ms"


def _percentile(samples: Sequence[float], share: float) -> float:
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def _rss_kib() -> int:
    """The process's peak resident size so far, in KiB (Linux reports KiB; macOS, bytes)."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak // 1024 if sys.platform == "darwin" else peak


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--games", type=int, default=16, help="active games in a slate update (default 16)")
    parser.add_argument("--updates", type=int, default=2000, help="slate updates to time (default 2000)")
    args = parser.parse_args(argv)
    print(f"{platform.machine()} {platform.processor() or ''} Python {platform.python_version()}".strip())
    print(f"import: {_ms(_IMPORTED - _STARTED)}")

    rss_before = _rss_kib()
    tracemalloc.start()
    began = time.perf_counter()
    loaded = load(ModelId.NFL_WP_FASTR_2_1_0)
    if not isinstance(loaded, LoadedModel):
        print(loaded)
        return 1
    model = NflWinProbability(loaded)
    print(f"cold load: {_ms(time.perf_counter() - began)} (manifest, digests, unpack, parity rows)")
    games = [_game(number) for number in range(args.games)]
    _update(model, _slate(games, 0))  # fill the cache once, so the heap below holds a full one
    heap, heap_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(f"memory: {heap / 1024:.0f} KiB of heap for the model and a full cache (peak {heap_peak / 1024:.0f} KiB);")
    print(f"        peak resident {rss_before} KiB before the load, {_rss_kib()} KiB after")

    # Each update moves every clock, so each game's state is new and nothing is answered from the cache. Two
    # passes, each over its own generations: every game's branch too (the worst case), then only a red-zone snap's,
    # as the reference branch is asked for.
    worst = [_slate(games, update) for update in range(1, args.updates + 1)]  # built ahead: not the model's time
    _report(f"warm updates of {args.games} games, a branch each", *_timed(model, worst, every_branch=True))
    asked = [_slate(games, update) for update in range(args.updates + 1, 2 * args.updates + 1)]
    _report(f"warm updates of {args.games} games, red-zone branches", *_timed(model, asked, every_branch=False))
    _report("cached updates (a repeated poll)", *_timed(model, [asked[-1]] * min(args.updates, 500), every_branch=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
