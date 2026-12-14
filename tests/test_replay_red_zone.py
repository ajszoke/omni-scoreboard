"""The red-zone shadow packet (`omni.replay.red_zone`): the board's own policy (`/4`, or `/3` for comparison) against
`/5` over it on the same inputs, its committed report, and what each pathology shows.

The committed report (`tests/fixtures/replay/red-zone-packet.md`) is a behavior baseline, regenerated deliberately with
`tools/red_zone_packet.py`; a change to the policy, the model or the factor shows up as a diff in it.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path

import pytest

from omni.cards.base import ScoreboardCard
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import League
from omni.policy.names import PolicyName
from omni.policy.red_zone import RedZoneMask
from omni.policy.view import PolicyView
from omni.preferences.favorites import Favorites
from omni.replay.red_zone import (
    CANDIDATE,
    GUARD,
    SCENARIOS,
    Guard,
    GameTurns,
    MatchedRun,
    PacketKeeper,
    PacketRun,
    TargetChange,
    Turns,
    packet_report,
    run_scenario,
)
from omni.tower.board import BoardFrame, FrameKind, _card_segment, _frame_segment
from omni.tower.lane import ChangeKind, EndReason, LaneChange
from omni.tower.shadow import ShadowStep
from tests.football_fixtures import T, live_football_card
from tests.test_tower_shadow import SF, _state
from tools import red_zone_packet

REPORT = Path(__file__).parent / "fixtures" / "replay" / "red-zone-packet.md"


@pytest.fixture(scope="module")
def scenarios() -> Mapping[str, PacketRun]:
    return {scenario.name: run_scenario(scenario) for scenario in SCENARIOS}


@pytest.fixture(scope="module")
def days() -> tuple[PacketRun, ...]:
    return red_zone_packet.days()


def test_the_committed_packet_is_its_replay(days: tuple[PacketRun, ...], scenarios: Mapping[str, PacketRun]) -> None:
    """Regenerate with `tools/red_zone_packet.py > tests/fixtures/replay/red-zone-packet.md`, and explain the diff."""
    assert packet_report(days, tuple(scenarios.values())) == REPORT.read_text(encoding="utf-8")


def test_the_guard_holds_over_4_and_the_bump_moves_no_league_past_a_tenth_of_its_mass(
    days: tuple[PacketRun, ...], scenarios: Mapping[str, PacketRun]
) -> None:
    runs = (*days, *scenarios.values())
    assert CANDIDATE is PolicyName.BOARD_V4 and {run.base for run in runs} == {PolicyName.BOARD_V4, PolicyName.BOARD_V3}
    changes = [abs(change.after) for run in runs for change in run.bumped()]
    assert changes and max(changes) < 0.0191 <= GUARD.p95  # the mass cap's own bound, about 1.91 points, either base
    assert not any(run.starved() for run in runs if run.base is CANDIDATE)


def test_over_an_afternoon_slate_policy_4_ranks_as_3_does_so_the_packet_is_the_same(
    scenarios: Mapping[str, PacketRun],
) -> None:
    afternoon = next(scenario for scenario in SCENARIOS if scenario.name == "binding favorite floor")
    over_3 = run_scenario(dataclasses.replace(afternoon, policy=PolicyName.BOARD_V3))
    assert dataclasses.replace(over_3, base=PolicyName.BOARD_V4) == scenarios[afternoon.name]


def test_a_primetime_night_over_4_shares_the_floor_and_the_bump_moves_the_primetime_game_within_the_guard(
    scenarios: Mapping[str, PacketRun],
) -> None:
    night = scenarios["a primetime night"]
    contests = {game.contest.raw: game.contest for game in night.control.games}
    phi, cha = contests["9991"], contests["8101"]  # PHI at WAS, and CHA at POR
    assert phi.league is League.NFL and cha.league is League.NBA
    for turns in (night.control, night.candidate):
        assert [(game.contest, game.favorite) for game in turns.games if game.favorite is not None] == [
            (cha, 1),
            (phi, 2),  # the primetime game, a second favorite
        ]
    assert night.control.floor_turns == night.candidate.floor_turns > 0  # the two favorites' floor binds throughout
    assert night.red_zone() and all(moment.qualifies for moment in night.red_zone())  # both drives, both ways
    assert night.candidate.game(cha) == night.control.game(cha)  # CHA keeps its share
    control, candidate = night.control.game(phi), night.candidate.game(phi)
    assert control is not None and candidate is not None and candidate.actual > control.actual  # a turn more
    after = [abs(change.after) for change in night.bumped()]
    assert max(after) < 0.0191 and not night.starved()
    # Within the floor the bump's target moves from CHA to the primetime game, and the rest of the slate keeps its own.
    assert max(night.games[cha]) < 0 < min(night.games[phi]) and max(night.games[phi]) == pytest.approx(
        0.0113, abs=5e-5
    )
    others = [change for contest, changes in night.games.items() if contest not in (cha, phi) for change in changes]
    assert others and all(change == pytest.approx(0.0, abs=1e-12) for change in others)


def test_over_3_the_primetime_game_is_no_favorite_and_the_bump_reorders_the_rest_a_wait_two_turns_longer(
    scenarios: Mapping[str, PacketRun],
) -> None:
    night = scenarios["a primetime night over /3"]
    assert night.base is PolicyName.BOARD_V3
    assert [game.favorite for game in night.control.games if game.favorite is not None] == [1]  # CHA alone
    assert [(game.contest, game.actual) for game in night.control.games] == [
        (game.contest, game.actual) for game in night.candidate.games
    ]  # every game's airtime the same: CHA's floor takes the bump
    [(contest, before, after)] = night.starved()
    assert contest.raw == "8002" and (before, after) == (384.0, 408.0)
    by_raw = {contest.raw: changes for contest, changes in night.games.items()}
    assert all(change == pytest.approx(0.0, abs=1e-12) for change in by_raw["8101"])  # CHA's floor is its own
    assert min(by_raw["9991"]) > 0 and all(max(by_raw[raw]) < 0 for raw in ("8001", "8002", "8003"))


def test_on_the_mixed_days_no_red_zone_moment_qualifies_and_the_two_policies_turn_alike(
    days: tuple[PacketRun, ...],
) -> None:
    for day in days:
        assert day.red_zone() and not any(
            each.qualifies for each in day.red_zone()
        )  # their NFL games' stage is unknown
        assert not day.bumped() and day.control == day.candidate  # nothing qualified: the same turns, to the second


def test_the_cap_holds_the_factor_at_1_40(scenarios: Mapping[str, PacketRun]) -> None:
    cap = scenarios["the cap"]
    [moment] = cap.red_zone()
    assert moment.qualifies and moment.gain > 0.2  # a touchdown worth over 20 points: 2S is past the cap
    nfl = [change.after for change in cap.bumped() if change.league is League.NFL]
    assert max(nfl) == pytest.approx(0.0175, abs=5e-4)


def test_a_binding_favorite_floor_absorbs_the_bump(scenarios: Mapping[str, PacketRun]) -> None:
    floor = scenarios["binding favorite floor"]
    assert floor.control.floor_turns > 0 and floor.candidate.floor_turns == floor.control.floor_turns
    car = [game for game in floor.candidate.games if game.favorite == 1]
    assert car and car[0] == floor.control.game(car[0].contest)  # the favorite keeps its floor's share either way


def test_the_gate_holds_the_factor_through_a_break_and_after_a_gap(scenarios: Mapping[str, PacketRun]) -> None:
    assert {"break", "awaiting_action", "weighed"} <= set(scenarios["a break"].weighed)
    assert {"gap", "weighed"} <= set(scenarios["a stale state and a gap"].weighed)
    kept = scenarios["red-zone snaps kept out"]
    masks = {moment.mask for moment in kept.red_zone()}
    assert masks == {
        RedZoneMask.REDUCED,
        RedZoneMask.QUARTER_END,
        RedZoneMask.MODEL_UNAVAILABLE,
        RedZoneMask.LATE_TRAILING,
    }
    assert not kept.bumped()


def test_a_late_correction_takes_the_factor_back_with_its_new_release(scenarios: Mapping[str, PacketRun]) -> None:
    correction = scenarios["a late correction"]
    bumped = sorted({change.at for change in correction.bumped()})
    assert bumped and bumped[-1] < 150 + 12  # nothing weighed past the correction's release and the turn it fell in


# --- the keeper and the report, piece by piece ------------------------------------------------------------------


def _reading(seconds: float) -> ClockReading:
    return ClockReading(T + timedelta(seconds=seconds), MonotonicTime(seconds))


def test_the_keeper_follows_each_shadow_by_its_policy_and_what_it_has_up() -> None:
    keeper = PacketKeeper()
    card = live_football_card(_state(15))
    frame = BoardFrame(FrameKind.IDLE, "nothing eligible")
    up = LaneChange(ChangeKind.UP, _card_segment(card, revision=0), _reading(1))
    down = LaneChange(ChangeKind.DOWN, _card_segment(card, revision=0), _reading(2), reason=EndReason.RAN_ITS_TIME)
    idle = LaneChange(ChangeKind.UP, _frame_segment(frame, _reading(2), revision=0), _reading(2))
    control = ShadowStep(PolicyName.BOARD_V3, None, (up, down, idle))
    keeper.observe(3.0, shadows=(control,), view=PolicyView())
    assert keeper.control.showing.frame == "idle" and keeper.control.showing.card is None
    assert keeper.control.keeper.board["live_game"] == 1.0 and keeper.control.keeper.board["frame idle"] == 1.0
    assert keeper.candidate.keeper.last is None  # no candidate stepped


def test_a_run_with_no_events_stops_when_nothing_is_due() -> None:
    run = MatchedRun(favorites=Favorites())
    run.run(60)
    assert run.policy is PolicyName.BOARD_V4 and run.at(0).utc == run.origin
    assert run.keeper.run(name="empty", description="", seconds=0.0, base=run.policy).changes == ()


def _turns(*games: GameTurns) -> Turns:
    return Turns(base=0.0, leagues={}, games=games, rescues=0, floor_turns=0)


def test_a_longer_wait_under_policy_5_than_the_guard_allows_is_starvation() -> None:
    longer = GameTurns(contest=SF.id, favorite=None, actual=0.0, longest_wait=40.0)
    run = PacketRun(
        name="starved",
        description="A game waits half a minute longer.",
        seconds=60.0,
        base=PolicyName.BOARD_V4,
        control=_turns(),
        candidate=_turns(longer),
        changes=(TargetChange(at=0.0, league=League.NFL, after=0.05, before=0.05, bumped=True),),
        moments=(),
        weighed={},
    )
    assert run.starved() == ((SF.id, 0.0, 40.0),) and run.starved(Guard(wait_slack=60.0)) == ()
    report = packet_report((), (run,))
    assert "**fails**" in report and "- **Red-zone moments:** none." in report
    assert "starved: nfl:nflmeta:201 0.0 s -> 40.0 s" in report and "| nfl:nflmeta:201 | - | 0.0 s | 0.0 s |" in report


def test_a_mixed_replay_s_shadows_run_beside_the_board_policy_s_own_settings() -> None:
    from omni.core.enum import PanelProfile
    from omni.replay.mixed import run_mixed
    from omni.tower.director import v5_rules
    from tests.test_replay_mixed import mixed_slate

    with pytest.raises(ValueError, match="own settings"):
        run_mixed(mixed_slate(), profile=PanelProfile.QUAD_128X64, shadows=(v5_rules(PolicyName.BOARD_V4),))


def test_a_mixed_replay_writes_a_shadow_the_loop_stopped_where_it_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    from omni.core.enum import PanelProfile
    from omni.policy.settings import PolicySettings
    from omni.replay import mixed
    from omni.tower.board import BoardInput
    from omni.tower.director import v5_rules
    from omni.tower.shadow import Overdue, ShadowLane
    from tests.test_replay_mixed import _playing, _short

    class _Broken(ShadowLane):
        def step(self, board: BoardInput, at: ClockReading, *, overdue: Overdue | None = None) -> ShadowStep:
            raise RuntimeError("the books don't balance")

    monkeypatch.setattr(mixed, "ShadowLane", _Broken)
    settings = PolicySettings(policy=PolicyName.BOARD_V4)
    run = mixed.run_mixed(
        _short(_playing()), profile=PanelProfile.QUAD_128X64, settings=settings, shadows=(v5_rules(settings.policy),)
    )
    assert [line for line in run.decisions if "shadow" in line] == [
        "     0.0  shadow  stopped omni-board-policy/5: its step failed (RuntimeError: the books don't balance)"
    ]
