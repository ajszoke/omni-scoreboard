"""Print the red-zone shadow packet: omni-board-policy/5 against the board's own policy (/4) on the same inputs, for the
bump's guard.

    .venv/bin/python tools/red_zone_packet.py > tests/fixtures/replay/red-zone-packet.md

The inputs are the committed mixed days (`tests.mixed_slate_v2`, and the day it extends, here under policy 4, which
ranks their afternoon games as policy 3 does) and the synthetic pathologies declared in `omni.replay.red_zone`: no
key, no network, no recording, and no NFLMeta data. The
committed copy of the report is checked against the replay by the tests, so a change to the policy, the model or the
red-zone factor shows up as a diff in it.

The report goes to stdout whatever the verdict; the verdict goes to stderr, in a line that says which way it went,
and sets the exit status: 0 when the packet holds, 1 when the guard fails over the candidate's base, and 2 when the
evidence is insufficient (a material slate missing, or without support or a bump), so nothing was compared.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import MappingProxyType

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))  # so `omni` and the committed fixtures resolve when this script is run directly

from omni.policy.names import PolicyName  # noqa: E402
from omni.policy.settings import PolicySettings  # noqa: E402
from omni.preferences.favorites import Favorites  # noqa: E402
from omni.replay.red_zone import (  # noqa: E402
    SCENARIOS,
    GuardOutcome,
    PacketRun,
    judge_packet,
    packet_report,
    run_day,
    run_scenario,
)
from tests.mixed_slate_v2 import FAVORITES, mixed_slate_v2  # noqa: E402
from tests.test_replay_mixed import mixed_slate  # noqa: E402

_OWNER = PolicySettings(policy=PolicyName.BOARD_V4)  # the owner's board
EXIT = MappingProxyType({GuardOutcome.HOLDS: 0, GuardOutcome.FAILS: 1, GuardOutcome.INSUFFICIENT: 2})


def days() -> tuple[PacketRun, ...]:
    """The committed mixed days, each under policy 4 with the shadows beside it."""
    return (
        run_day(
            "the mixed day",
            "The mixed Sunday of `tests.test_replay_mixed` (MLB and NFL, with its outage, partial slate, corrected"
            " final and clock step), with no favorites.",
            mixed_slate(),
            favorites=Favorites(),
            settings=_OWNER,
        ),
        run_day(
            "the mixed day with the favorites",
            "`tests.mixed_slate_v2`: the same day with ATL, COL and CAR playing.",
            mixed_slate_v2(),
            favorites=FAVORITES,
            settings=_OWNER,
        ),
    )


def main() -> int:
    committed = days()
    scenarios = tuple(run_scenario(scenario) for scenario in SCENARIOS)
    sys.stdout.write(packet_report(committed, scenarios))
    verdict = judge_packet((*committed, *scenarios))
    sys.stderr.write(f"red_zone_packet: the packet {verdict.summary()}\n")
    return EXIT[verdict.outcome]


if __name__ == "__main__":
    raise SystemExit(main())
