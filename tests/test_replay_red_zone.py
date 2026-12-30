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
from omni.core.time import DurationSeconds
from omni.policy.names import PolicyName
from omni.policy.red_zone import RedZoneMask, RedZoneOpportunity
from omni.policy.view import PolicyView
from omni.preferences.favorites import Favorites
from omni.replay.red_zone import (
    CANDIDATE,
    GUARD,
    MATERIAL,
    MIN_SUPPORT,
    SCENARIOS,
    WAIT_ALLOWANCE,
    Guard,
    GuardOutcome,
    GameTurns,
    MatchedRun,
    Material,
    PacketKeeper,
    PacketRun,
    Shortfall,
    TargetChange,
    Turns,
    judge,
    judge_packet,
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
    verdict = judge_packet(runs)
    assert verdict.outcome is GuardOutcome.HOLDS and verdict.candidate.outcome is GuardOutcome.HOLDS
    assert len(verdict.candidate.runs) == 13 and len(verdict.candidate.material) == 10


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


def test_a_longer_wait_under_policy_5_than_the_guard_allows_is_starvation(
    scenarios: Mapping[str, PacketRun],
) -> None:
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
    assert run.starved() == ((SF.id, 0.0, 40.0),) and run.starved(Guard(wait_allowance=DurationSeconds(60))) == ()
    supported = dataclasses.replace(run, moments=(_qualified(scenarios),))  # one qualified moment: judged
    report = packet_report((), (supported,), material=(Material("starved", PolicyName.BOARD_V4),))
    assert "- **The packet:** **fails**, as the guard over `/4`" in report and "- **Red-zone moments:** 1" in report
    assert "by more than 12 s; starved: nfl:nflmeta:201 0.0 s -> 40.0 s" in report
    assert "| nfl:nflmeta:201 | - | 0.0 s | 0.0 s |" in report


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


# --- the verdict: insufficient evidence before any comparison ----------------------------------------------------


def _qualified(scenarios: Mapping[str, PacketRun]) -> RedZoneOpportunity:
    """A qualified red-zone moment from the committed pathologies: support for a run built by hand."""
    return next(moment for run in scenarios.values() for moment in run.red_zone() if moment.qualifies)


def _without(scenarios: Mapping[str, PacketRun], name: str) -> tuple[PacketRun, ...]:
    return tuple(run for run in scenarios.values() if run.name != name)


def test_an_empty_packet_is_insufficient_and_compares_nothing() -> None:
    verdict = judge_packet(())
    assert verdict.outcome is GuardOutcome.INSUFFICIENT
    for judged in (verdict.candidate, *verdict.comparisons):
        assert (
            not judged.compared and judged.runs == () and (judged.bumped, judged.every, judged.starved) == ((), (), ())
        )
        assert set(judged.shortfalls) == {(name, Shortfall.MISSING) for name in judged.material} != set()
    assert {judged.base for judged in verdict.comparisons} == {PolicyName.BOARD_V3}  # the adverse control, judged too
    report = packet_report((), ())
    assert "**holds**" not in report and "**fails**" not in report and "0.00 pp" not in report
    assert (
        "- **The packet:** **insufficient**: over a judged base whose evidence falls short, nothing is compared."
        in (report)
    )
    assert "over the 0 runs on `/4` and its 10 material slates: **insufficient**, nothing compared: lone NFL" in report
    assert "- **Over `/3`, for comparison** (no run; 1 material): the guard is **insufficient**" in report
    assert "the committed days' red-zone moments: none." in report


def test_a_packet_missing_one_material_slate_is_insufficient_and_names_it(
    days: tuple[PacketRun, ...], scenarios: Mapping[str, PacketRun]
) -> None:
    runs = (*days, *_without(scenarios, "the cap"))
    verdict = judge_packet(runs)
    assert verdict.outcome is GuardOutcome.INSUFFICIENT and verdict.candidate.shortfalls == (
        ("the cap", Shortfall.MISSING),
    )
    assert verdict.comparisons[0].outcome is GuardOutcome.FAILS  # the /3 control's own evidence is all there
    assert verdict.summary() == "is insufficient: nothing compared over /4 (the cap: missing)"
    report = packet_report(days, _without(scenarios, "the cap"))
    assert ": **insufficient**, nothing compared: the cap: missing." in report
    assert "- **Starvation:**" not in report and "- **Per-league target change" not in report  # nothing compared


def test_a_material_slate_run_over_another_base_lacks_its_judged_base(scenarios: Mapping[str, PacketRun]) -> None:
    cap = scenarios["the cap"]
    moved = (*_without(scenarios, "the cap"), dataclasses.replace(cap, base=PolicyName.BOARD_V3))
    verdict = judge(moved, CANDIDATE)
    assert verdict.outcome is GuardOutcome.INSUFFICIENT and verdict.shortfalls == (("the cap", Shortfall.OTHER_BASE),)
    assert verdict.lacking() == "the cap: not over its base"


def test_support_below_the_minimum_is_insufficient(scenarios: Mapping[str, PacketRun]) -> None:
    assert MIN_SUPPORT == GUARD.support == 1
    unsupported = dataclasses.replace(scenarios["the cap"], moments=())  # its bumps kept, its one qualified moment gone
    runs = (*_without(scenarios, "the cap"), unsupported)
    assert judge(runs, CANDIDATE).shortfalls == (("the cap", Shortfall.SUPPORT),)
    # A higher minimum: the cap and the late correction each rest on one qualified moment.
    stricter = judge(tuple(scenarios.values()), CANDIDATE, guard=Guard(support=2))
    assert stricter.outcome is GuardOutcome.INSUFFICIENT and stricter.shortfalls == (
        ("the cap", Shortfall.SUPPORT),
        ("a late correction", Shortfall.SUPPORT),
    )


def test_a_material_slate_with_no_bump_is_insufficient(scenarios: Mapping[str, PacketRun]) -> None:
    unbumped = dataclasses.replace(scenarios["the cap"], changes=())  # its qualified moment kept, never weighed
    runs = (*_without(scenarios, "the cap"), unbumped)
    assert judge(runs, CANDIDATE).shortfalls == (("the cap", Shortfall.NO_BUMP),)
    # Declared material, the slate whose snaps are all kept at 1 lacks both.
    kept = Material("red-zone snaps kept out", PolicyName.BOARD_V4)
    assert judge(tuple(scenarios.values()), CANDIDATE, material=(*MATERIAL, kept)).shortfalls == (
        (kept.name, Shortfall.SUPPORT),
        (kept.name, Shortfall.NO_BUMP),
    )


def test_a_base_with_no_material_slate_judged_on_it_is_insufficient_when_it_s_the_candidate_s() -> None:
    verdict = judge((), CANDIDATE, material=())
    assert verdict.outcome is GuardOutcome.INSUFFICIENT and verdict.shortfalls == ()
    assert verdict.lacking() == "no material slate is judged over it"


def test_the_committed_packet_holds_beside_its_failing_3_control(
    days: tuple[PacketRun, ...], scenarios: Mapping[str, PacketRun]
) -> None:
    verdict = judge_packet((*days, *scenarios.values()))
    candidate, (control,) = verdict.candidate, verdict.comparisons
    assert verdict.outcome is GuardOutcome.HOLDS and candidate.outcome is GuardOutcome.HOLDS
    assert candidate.material == tuple(slate.name for slate in MATERIAL if slate.base is CANDIDATE)
    assert {"the mixed day", "red-zone snaps kept out"} <= {run.name for run in candidate.runs} - set(
        candidate.material
    )  # judged for starvation, though not material
    assert control.base is PolicyName.BOARD_V3 and control.outcome is GuardOutcome.FAILS and control.starved
    assert verdict.unjudged == ()
    assert verdict.summary() == "holds: the guard holds over /4, the candidate's base"


def test_a_comparison_whose_evidence_falls_short_makes_the_packet_insufficient(
    days: tuple[PacketRun, ...], scenarios: Mapping[str, PacketRun]
) -> None:
    verdict = judge_packet((*days, *_without(scenarios, "a primetime night over /3")))
    assert verdict.candidate.outcome is GuardOutcome.HOLDS and verdict.outcome is GuardOutcome.INSUFFICIENT
    assert verdict.summary() == "is insufficient: nothing compared over /3 (a primetime night over /3: missing)"


def test_a_base_the_packet_runs_over_with_no_material_slate_is_not_judged_and_the_page_says_so(
    days: tuple[PacketRun, ...], scenarios: Mapping[str, PacketRun]
) -> None:
    stray = PacketRun(
        name="a stray run",
        description="A run over a base no material slate is judged on.",
        seconds=60.0,
        base=PolicyName.BOARD_V1,
        control=_turns(),
        candidate=_turns(),
        changes=(),
        moments=(),
        weighed={},
    )
    verdict = judge_packet((*days, *scenarios.values(), stray))
    assert verdict.unjudged == (PolicyName.BOARD_V1,) and verdict.outcome is GuardOutcome.HOLDS
    report = packet_report(days, (*scenarios.values(), stray))
    assert "- **Over `/1`: not judged**, as no material slate is judged on it (a stray run)." in report
    assert "(0 of 5 red-zone moments qualified)." in report and "a stray run (" not in report


def test_the_wait_allowance_is_pinned_at_12_seconds_not_a_turn() -> None:
    assert WAIT_ALLOWANCE == DurationSeconds(12) and GUARD.wait_allowance is WAIT_ALLOWANCE
    before = GameTurns(contest=SF.id, favorite=None, actual=0.0, longest_wait=60.0)

    def waited(longest: float) -> PacketRun:
        after = GameTurns(contest=SF.id, favorite=None, actual=0.0, longest_wait=longest)
        return PacketRun(
            name="waits",
            description="",
            seconds=600.0,
            base=PolicyName.BOARD_V4,
            control=_turns(before),
            candidate=_turns(after),
            changes=(),
            moments=(),
            weighed={},
        )

    assert waited(72.0).starved() == () and waited(72.5).starved() == ((SF.id, 60.0, 72.5),)


def test_every_page_says_the_packet_certifies_neither_stage_nor_timeouts() -> None:
    for report in (packet_report((), ()), REPORT.read_text(encoding="utf-8")):
        assert "- **Not certified: season stage and timeouts.** A synthetic slate's games carry the season stage" in (
            report
        )
    assert (
        "the committed days' red-zone moments: 2, 0 qualified (model_unavailable: unsupported_stage 2)."
        in REPORT.read_text(encoding="utf-8")
    )
    assert [scenario.name for scenario in SCENARIOS if not scenario.material] == ["red-zone snaps kept out"]


def test_the_packet_tool_writes_the_committed_page_and_exits_0_when_the_packet_holds(
    days: tuple[PacketRun, ...],
    scenarios: Mapping[str, PacketRun],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(red_zone_packet, "days", lambda: days)
    monkeypatch.setattr(red_zone_packet, "run_scenario", lambda scenario: scenarios[scenario.name])
    assert red_zone_packet.main() == 0
    out, err = capsys.readouterr()
    assert out == REPORT.read_text(encoding="utf-8")
    assert err == "red_zone_packet: the packet holds: the guard holds over /4, the candidate's base\n"


def test_the_packet_tool_exits_nonzero_saying_whether_the_guard_failed_or_the_evidence_fell_short(
    days: tuple[PacketRun, ...],
    scenarios: Mapping[str, PacketRun],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(red_zone_packet, "days", lambda: ())
    monkeypatch.setattr(red_zone_packet, "SCENARIOS", ())
    assert red_zone_packet.main() == red_zone_packet.EXIT[GuardOutcome.INSUFFICIENT] == 2
    assert capsys.readouterr().err.startswith(
        "red_zone_packet: the packet is insufficient: nothing compared over /4 (lone NFL game against NBA: missing;"
    )
    cap = scenarios["the cap"]
    past = TargetChange(at=0.0, league=League.NFL, after=0.05, before=0.05, bumped=True)  # past the 4-point max
    failing = {**scenarios, cap.name: dataclasses.replace(cap, changes=(*cap.changes, past))}
    monkeypatch.setattr(red_zone_packet, "days", lambda: days)
    monkeypatch.setattr(red_zone_packet, "SCENARIOS", SCENARIOS)
    monkeypatch.setattr(red_zone_packet, "run_scenario", lambda scenario: failing[scenario.name])
    assert red_zone_packet.main() == red_zone_packet.EXIT[GuardOutcome.FAILS] == 1
    assert (
        capsys.readouterr().err == "red_zone_packet: the packet fails: the guard fails over /4, the candidate's base\n"
    )
