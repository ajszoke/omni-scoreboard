"""`omni-board-policy/5` in shadow: the red-zone factor in the director's targets, its gate at each decision, the
layer over the board's own policy (`/4`, whose primetime ranking it keeps, or `/3`), the shadow lane beside the board,
and the words its trace says.

The board runs in the synthetic time loop of `tests.board_policy` (every cue committed at once). NFL states are
measured as the pipeline measures them: the pinned model through the touchdown reference. The factor's own arithmetic
is tested over `/3`, whose games rank no primetime; the fixture's games kick off at 9:30 PM Eastern, so under `/4` each
is primetime.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from types import MappingProxyType
from typing import Any

import pytest

from omni.cards.base import CardId, CardKind, CardPriority, DedupeKey, DisplayTiming, LayoutSupport, ScoreboardCard
from omni.cards.football import LiveFootballCardPayload
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import DisplayPriority, HomeAway, League, PanelProfile, SeasonStage
from omni.core.time import DurationSeconds
from omni.domain.breaks import BreakKind
from omni.domain.contest import TeamGame
from omni.domain.football import FootballGameState, TeamTimeouts
from omni.models.nfl_wp import NflWinProbability, open_nfl_wp
from omni.models.results import UnavailableReason
from omni.models.states import ReleasedFootball
from omni.policy.allocation import AllocationPolicy, targets
from omni.policy.leverage import football_proxy
from omni.policy.names import PolicyName
from omni.policy.red_zone import RedZoneFactor, RedZoneMask, RedZoneOpportunity, RedZoneWeights, measure
from omni.policy.settings import PolicySettings
from omni.policy.view import GameFacts, PolicyView
from omni.preferences.favorites import Favorites
from omni.queue.scheduler import InterleavedCardQueue
from omni.replay.policy_lines import policy_line
from omni.tower.board import BoardHealth, BoardSession
from omni.tower.decisions import (
    BaseTurnNote,
    RedZoneNote,
    factor_words,
    factored_words,
    red_zone_words,
)
from omni.tower.director import DirectorPolicy, v5_rules
from omni.tower.interruption import Interruption, InterruptionReason
from omni.tower.shadow import ShadowLane, ShadowOverran, ShadowStep
from tests.board_policy import PROFILES, T0, Run, action, at, evidence, facts, games, live, offline
from tests.football_fixtures import nfl_game

NO_FAVORITES = Favorites()
V3, V4 = PolicySettings(policy=PolicyName.BOARD_V3), PolicySettings(policy=PolicyName.BOARD_V4)
OVER_3, OVER_4 = v5_rules(PolicyName.BOARD_V3), v5_rules(PolicyName.BOARD_V4)  # policy 5 over each base


def _model() -> NflWinProbability:
    model = open_nfl_wp()
    assert isinstance(model, NflWinProbability)
    return model


MODEL = _model()


def _game(raw: str, away: str, home: str) -> TeamGame:
    return dataclasses.replace(nfl_game(away, home, raw), stage=SeasonStage.REGULAR, neutral_site=False)


SF, DAL = _game("201", "SF", "SEA"), _game("202", "DAL", "NYG")


def _state(to_go: int = 15, *, clock: int = 300, down: int = 1, distance: int = 10) -> FootballGameState:
    """Q4, tied 21-21, the away team on offense, two timeouts each."""
    return FootballGameState(
        period=4,
        clock_seconds=clock,
        away_score=21,
        home_score=21,
        possession=HomeAway.AWAY,
        down=down,
        distance=min(distance, to_go),
        yards_to_goal=to_go,
        timeouts=TeamTimeouts(away=2, home=2),
    )


def _card(game: TeamGame, state: FootballGameState) -> ScoreboardCard[Any]:
    key = f"{game.id}:live"
    return ScoreboardCard(
        id=CardId(key),
        kind=CardKind.LIVE_GAME,
        contest=game,
        timing=DisplayTiming(available_at=T0, min_display=DurationSeconds(8), max_display=DurationSeconds(30)),
        priority=CardPriority(band=DisplayPriority.NORMAL, score=0.0),
        layout_support=LayoutSupport(profiles=frozenset(PROFILES)),
        dedupe_key=DedupeKey(key),
        payload=LiveFootballCardPayload(state=state),
    )


def _measured(game: TeamGame, state: FootballGameState, generation: int = 1) -> RedZoneOpportunity:
    return measure(ReleasedFootball(game=game, generation=generation, state=state), MODEL)


def _facts(game: TeamGame, state: FootballGameState, generation: int = 1, **changes: Any) -> GameFacts:
    measured = _measured(game, state, generation)
    return GameFacts(game=game, leverage=football_proxy(state), fresh=True, red_zone=measured, **changes)


def _two_games(run: Run, *, generation: int = 1) -> None:
    """SF at the SEA 15 (a qualifying red-zone snap), DAL at midfield."""
    run.stage(_card(SF, _state(15)), _card(DAL, _state(50)))
    run.describe(_facts(SF, _state(15), generation), _facts(DAL, _state(50), generation))


def _bases(run: Run) -> list[BaseTurnNote]:
    return [note for note in run.notes if isinstance(note, BaseTurnNote)]


# --- the director under policy 5 -------------------------------------------------------------------------------------


def test_policy_5_weighs_a_red_zone_game_in_full_within_its_league_and_writes_both_targets() -> None:
    run = Run(favorites=NO_FAVORITES, rules=OVER_3)
    _two_games(run)
    run.publish()
    run.run(0, 120)
    notes = _bases(run)
    assert notes and all(note.policy is PolicyName.BOARD_V5 and note.flat is not None for note in notes)
    pool, flat = notes[0].targets, notes[0].flat
    assert pool is not None and flat is not None
    sf, dal = pool.game(SF.id), pool.game(DAL.id)
    assert sf is not None and dal is not None and sf.weight.red_zone is not None
    factor = sf.weight.red_zone.value
    assert factor == pytest.approx(1.258, abs=1e-3) and sf.weight.b0 is not None
    assert sf.weight.b == pytest.approx(sf.weight.b0 * factor)
    assert sf.weight.mass == pytest.approx(sf.weight.b0 * (1 + 0.25 * (factor - 1)))
    assert dal.weight.red_zone is not None and dal.weight.red_zone.mask is RedZoneMask.OUTSIDE_RED_ZONE
    flat_sf = flat.game(SF.id)
    assert flat_sf is not None and flat_sf.weight.red_zone is None and flat_sf.weight.b == sf.weight.b0
    assert sf.within_league > flat_sf.within_league  # the bump moves turns toward the red zone within the league
    changed = [note for note in run.notes if isinstance(note, RedZoneNote)]
    assert {note.target.contest for note in changed} == {SF.id, DAL.id}  # each written once, when it first showed
    assert all(note.policy is PolicyName.BOARD_V5 for note in changed)


def test_the_flat_targets_are_policy_3_s_on_the_same_pool() -> None:
    v5, v3 = Run(favorites=NO_FAVORITES, rules=OVER_3), Run(favorites=NO_FAVORITES)
    for run in (v5, v3):
        _two_games(run)
        run.publish()
        run.run(0, 12)
    flat, plain = _bases(v5)[0].flat, _bases(v3)[0].targets
    assert flat is not None and plain is not None
    assert [(game.contest, game.share, game.weight.b) for game in flat.games] == [
        (game.contest, game.share, game.weight.b) for game in plain.games
    ]


def test_policy_5_over_4_ranks_a_primetime_game_as_4_does_and_weighs_its_factor_on_top() -> None:
    """Both games kick off in primetime: under `/5` over `/4` each is a second favorite as under `/4`, the red-zone
    game's factor multiplies that weight, and its flat targets are `/4`'s own; over `/3` neither is a favorite."""
    over_4, board_4, over_3 = (
        Run(favorites=NO_FAVORITES, settings=V4, rules=OVER_4),
        Run(favorites=NO_FAVORITES, settings=V4),
        Run(favorites=NO_FAVORITES, rules=OVER_3),
    )
    for run in (over_4, board_4, over_3):
        _two_games(run)
        run.publish()
        run.run(0, 12)
    note, plain, other = _bases(over_4)[0], _bases(board_4)[0].targets, _bases(over_3)[0]
    assert note.flat is not None and note.targets is not None and plain is not None and other.targets is not None
    assert [(game.contest, game.share, game.weight.b) for game in note.flat.games] == [
        (game.contest, game.share, game.weight.b) for game in plain.games
    ]
    sf, sf_3 = note.targets.game(SF.id), other.targets.game(SF.id)
    assert sf is not None and sf_3 is not None and sf.weight.red_zone is not None and sf_3.weight.red_zone is not None
    assert (sf.weight.f, sf.weight.primetime, sf.weight.favorite_rank) == (2.5, True, 2)
    assert (sf_3.weight.f, sf_3.weight.primetime, sf_3.weight.favorite_rank) == (1.0, False, None)
    assert sf.weight.red_zone.value == sf_3.weight.red_zone.value == pytest.approx(1.258, abs=1e-3)
    assert sf.weight.b0 is not None and sf_3.weight.b0 is not None
    assert sf.weight.b0 == pytest.approx(2.5 * sf_3.weight.b0)  # primetime's F, then the factor on top
    assert sf.weight.b == pytest.approx(sf.weight.b0 * sf.weight.red_zone.value)
    assert "F 2.50 primetime" in policy_line(note) and "| RZ 1.26 " in policy_line(note)


def test_a_director_runs_its_settings_policy_or_a_layer_over_it() -> None:
    with pytest.raises(ValueError, match="under omni-board-policy/4 runs its rules, or a layer over them"):
        Run(settings=V4, rules=OVER_3)
    with pytest.raises(ValueError, match="under omni-board-policy/3 runs its rules, or a layer over them"):
        Run(settings=V3, rules=DirectorPolicy(name=PolicyName.BOARD_V4))


def test_policy_3_reads_no_factor_even_when_the_facts_carry_one() -> None:
    measured, plain = Run(favorites=NO_FAVORITES), Run(favorites=NO_FAVORITES)
    _two_games(measured)
    plain.stage(_card(SF, _state(15)), _card(DAL, _state(50)))
    plain.describe(
        GameFacts(game=SF, leverage=football_proxy(_state(15)), fresh=True),
        GameFacts(game=DAL, leverage=football_proxy(_state(50)), fresh=True),
    )
    for run in (measured, plain):
        run.publish()
        run.run(0, 300)
    assert [(note.at, note.contest, note.target) for note in _bases(measured)] == [
        (note.at, note.contest, note.target) for note in _bases(plain)
    ]
    note = _bases(measured)[0]
    assert note.flat is None and note.weight.red_zone is None and note.weight.b0 is None
    assert factored_words(note) == "" and not any(isinstance(each, RedZoneNote) for each in measured.notes)


def test_a_game_s_factor_is_written_again_only_when_it_changes() -> None:
    run = Run(favorites=NO_FAVORITES, rules=OVER_3)
    _two_games(run)
    run.publish()
    nearer = _state(9, clock=260, down=2, distance=6)
    run.publish_at(60, lambda: run.describe(_facts(SF, _state(15), 2)))  # a newer release, the same factor
    run.publish_at(120, lambda: run.describe(_facts(SF, _state(40, clock=250), 3)))  # out of the red zone
    run.publish_at(180, lambda: run.describe(_facts(SF, nearer, 4)))
    run.run(0, 240)
    said = [
        (note.at.monotonic.seconds, note.target.weight.red_zone) for note in run.notes if isinstance(note, RedZoneNote)
    ]
    masks = [factor.mask for _, factor in said if factor is not None and factor.contest == SF.id]
    assert masks == [None, RedZoneMask.OUTSIDE_RED_ZONE, None]


def test_policy_5_holds_the_factor_through_a_break_until_new_action_is_released() -> None:
    run = Run(favorites=NO_FAVORITES, rules=OVER_3)
    _two_games(run)
    run.publish()
    timeout = evidence(SF, BreakKind.NFL_TEAM_TIMEOUT, received=40, marker="to")
    run.publish_at(60, lambda: run.describe(_facts(SF, _state(15), 1, breaks=(timeout,))))
    resumed = action(SF, "snap", received=200, closes=(timeout.id,))
    run.publish_at(200, lambda: run.describe(_facts(SF, _state(12, clock=290), 2, breaks=(timeout,), action=resumed)))
    run.run(0, 260)
    factors = {note.at.monotonic.seconds: _factor(note, SF) for note in _bases(run)}
    in_break = [factor.mask for when, factor in factors.items() if 60 < when < 200]
    assert in_break and set(in_break) == {RedZoneMask.BREAK}  # the 30 s lease ran out long before: still off
    assert all(factor.mask is None for when, factor in factors.items() if when >= 200)


def _factor(note: BaseTurnNote, game: TeamGame) -> RedZoneFactor:
    assert note.targets is not None
    target = note.targets.game(game.id)
    assert target is not None and target.weight.red_zone is not None
    return target.weight.red_zone


def test_policy_5_waits_for_a_new_release_after_an_outage_or_an_interruption() -> None:
    run = Run(favorites=NO_FAVORITES, rules=OVER_3)
    _two_games(run)
    run.publish()

    def outage() -> None:
        run.health = offline()

    def back() -> None:
        run.health = BoardHealth()

    run.publish_at(40, outage)
    run.publish_at(70, back)
    run.publish_at(150, lambda: run.describe(_facts(SF, _state(14, clock=290), 2)))
    run.run(0, 200)
    after = [_factor(note, SF).mask for note in _bases(run) if 70 <= note.at.monotonic.seconds < 150]
    assert after and set(after) == {RedZoneMask.GAP}
    assert all(_factor(note, SF).mask is None for note in _bases(run) if note.at.monotonic.seconds >= 150)
    board = run.board
    board.interrupted(Interruption(serial=1, reason=InterruptionReason.OUTPUT_LOSS, before=at(205), after=at(206)))
    run.run(206, 260)
    late = [_factor(note, SF).mask for note in _bases(run) if note.at.monotonic.seconds >= 206]
    assert late and set(late) == {RedZoneMask.GAP}


def test_released_break_evidence_no_action_has_closed_is_a_break_even_without_a_lease() -> None:
    run = Run(favorites=NO_FAVORITES, rules=OVER_3)
    old = evidence(SF, BreakKind.NFL_TEAM_TIMEOUT, received=-400, marker="old")
    over = dataclasses.replace(old, ended=True)
    run.stage(_card(SF, _state(15)), _card(DAL, _state(50)))
    run.describe(_facts(SF, _state(15), 1, breaks=(over,)), _facts(DAL, _state(50)))
    run.publish()
    run.run(0, 12)
    assert _factor(_bases(run)[0], SF).mask is None  # a break the feed marked over is no break
    stale = Run(favorites=NO_FAVORITES, rules=OVER_3)
    stale.stage(_card(SF, _state(15)), _card(DAL, _state(50)))
    stale.describe(_facts(SF, _state(15), 1, breaks=(old,)), _facts(DAL, _state(50)))  # too old for a lease
    stale.publish()
    stale.run(0, 12)
    assert _factor(_bases(stale)[0], SF).mask is RedZoneMask.BREAK


def test_the_factor_moves_no_league_more_than_a_tenth_of_its_mass() -> None:
    # One capped NFL game against four MLB games: the most the bump alone can move NFL's league share.
    pool_games = games(4)
    capped = _state(20, clock=150, down=4, distance=4)
    run = Run(favorites=NO_FAVORITES, rules=OVER_3)
    run.stage(_card(SF, capped), *(live(game) for game in pool_games))
    run.describe(_facts(SF, capped), *(facts(game, 0.4) for game in pool_games))
    run.publish()
    run.run(0, 12)
    note = _bases(run)[0]
    assert note.targets is not None and note.flat is not None
    assert _factor(note, SF).value == pytest.approx(1.40)
    league, flat = note.targets.league(League.NFL), note.flat.league(League.NFL)
    assert league is not None and flat is not None
    assert 0 < league.share - flat.share < 0.0191  # the mass cap's own bound: about 1.91 points


def test_the_director_runs_policies_3_4_and_5_and_only_5_weighs_the_factor() -> None:
    assert DirectorPolicy().name is PolicyName.BOARD_V3 and OVER_4.name is PolicyName.BOARD_V5
    with pytest.raises(ValueError, match="director runs"):
        DirectorPolicy(name=PolicyName.BOARD_V1)
    with pytest.raises(ValueError, match="only its"):
        DirectorPolicy(name=PolicyName.BOARD_V5)
    with pytest.raises(ValueError, match="only its"):
        DirectorPolicy(allocation=AllocationPolicy(red_zone=RedZoneWeights()))
    layer = AllocationPolicy(red_zone=RedZoneWeights())
    with pytest.raises(ValueError, match="layers over"):
        DirectorPolicy(name=PolicyName.BOARD_V5, allocation=layer)  # a layer names its base
    with pytest.raises(ValueError, match="layers over"):
        DirectorPolicy(name=PolicyName.BOARD_V5, base=PolicyName.BOARD_V1, allocation=layer)
    with pytest.raises(ValueError, match="layers over"):
        DirectorPolicy(base=PolicyName.BOARD_V3)  # a base names none
    with pytest.raises(ValueError, match="layers over"):
        v5_rules(PolicyName.BOARD_V5)
    assert (OVER_4.base, OVER_4.basis, OVER_3.base, OVER_3.basis) == (
        PolicyName.BOARD_V4,
        PolicyName.BOARD_V4,
        PolicyName.BOARD_V3,
        PolicyName.BOARD_V3,
    )
    assert DirectorPolicy(name=PolicyName.BOARD_V4).basis is PolicyName.BOARD_V4  # a base is its own
    with pytest.raises(ValueError, match="runs only in shadow"):
        PolicySettings(policy=PolicyName.BOARD_V5)


# --- the shadow lane ------------------------------------------------------------------------------------------------


class _Matched:
    """A board under policy 3 (or 4) and a shadow under policy 5 over it, published the same input at set times."""

    def __init__(
        self, favorites: Favorites = NO_FAVORITES, *, every: float | None = None, settings: PolicySettings = V3
    ) -> None:
        self.run = Run(favorites=favorites, settings=settings)
        rules = v5_rules(settings.policy)
        self.shadow = ShadowLane(PanelProfile.QUAD_128X64, self.run.settings, favorites=favorites, rules=rules)
        self.steps: list[ShadowStep] = []
        self.every = every  # step the shadow only this often, when given

    def go(self, until: float) -> None:
        last: float | None = None
        original = self.run.step

        def step(seconds: float) -> Any:
            nonlocal last
            cue = original(seconds)
            if self.every is None or last is None or seconds - last >= self.every:
                self.steps.append(self.shadow.step(self.run.board.input, at(seconds)))
                last = seconds
            return cue

        self.run.step = step  # type: ignore[method-assign]
        self.run.run(0, until)
        self.steps.append(self.shadow.step(self.run.board.input, at(until)))

    def decisions(self) -> list[Any]:
        return [note for step in self.steps for note in step.decisions]


@pytest.mark.parametrize("settings", [V3, V4], ids=["over-3", "over-4"])
def test_the_shadow_decides_beside_the_board_and_changes_nothing_the_board_does(settings: PolicySettings) -> None:
    alone, beside = Run(favorites=NO_FAVORITES, settings=settings), _Matched(settings=settings)
    for run in (alone, beside.run):
        _two_games(run)
        run.publish()
    alone.run(0, 300)
    beside.go(300)
    assert [(up.at, up.key) for up in beside.run.ups] == [(up.at, up.key) for up in alone.ups]
    assert [str(note) for note in beside.run.notes] == [str(note) for note in alone.notes]
    assert {note.policy for note in _bases(beside.run)} == {settings.policy}  # the board's notes name its own
    shadowed = [note for note in beside.decisions() if isinstance(note, BaseTurnNote)]
    assert shadowed and all(note.policy is PolicyName.BOARD_V5 for note in shadowed)
    assert (beside.shadow.policy, beside.shadow.base) == (PolicyName.BOARD_V5, settings.policy)
    assert all((step.policy, step.base) == (PolicyName.BOARD_V5, settings.policy) for step in beside.steps)
    assert any(beside.steps)


def test_with_no_factor_above_one_the_shadow_s_turns_are_the_board_s() -> None:
    matched = _Matched()
    run = matched.run
    run.stage(_card(SF, _state(50)), _card(DAL, _state(45)))
    run.describe(_facts(SF, _state(50)), _facts(DAL, _state(45)))
    run.publish()
    matched.go(400)
    live_turns = [(note.at.monotonic.seconds, note.contest) for note in run.notes if isinstance(note, BaseTurnNote)]
    shadow_turns = [
        (note.at.monotonic.seconds, note.contest) for note in matched.decisions() if isinstance(note, BaseTurnNote)
    ]
    assert shadow_turns == live_turns


def test_the_shadow_keeps_its_own_time_however_seldom_it_is_stepped() -> None:
    often, seldom = _Matched(), _Matched(every=60.0)
    for matched in (often, seldom):
        _two_games(matched.run)
        matched.run.publish()
        matched.go(400)
    assert [str(note) for note in seldom.decisions()] == [str(note) for note in often.decisions()]


def test_the_shadow_books_in_its_own_queue_never_the_board_s() -> None:
    queue = InterleavedCardQueue()
    board = BoardSession(queue, PanelProfile.QUAD_128X64, settings=PolicySettings(), favorites=NO_FAVORITES)
    shadow = ShadowLane(PanelProfile.QUAD_128X64, PolicySettings(), favorites=NO_FAVORITES, rules=OVER_3)
    queue.ingest(_card(SF, _state(15)), at(0))
    board.publish(BoardHealth(), PolicyView(MappingProxyType({SF.id: _facts(SF, _state(15))})))
    assert shadow.next_deadline(at(0)) is None  # nothing decided yet
    step = shadow.step(board.input, at(0))
    assert step and not queue.aired(f"{SF.id}:live")  # the shadow put it up; the board's queue booked nothing
    assert shadow.next_deadline(at(0)) is not None


def test_an_interruption_reaches_the_shadow_after_its_own_deadlines_up_to_the_gap() -> None:
    matched = _Matched()
    _two_games(matched.run)
    matched.run.publish()
    shadow, board = matched.shadow, matched.run.board
    gap = Interruption(serial=1, reason=InterruptionReason.OUTPUT_LOSS, before=at(5), after=at(6))
    shadow.interrupted(gap)  # before its first decision: nothing to end
    matched.go(100)
    shadow.interrupted(Interruption(serial=2, reason=InterruptionReason.OUTPUT_LOSS, before=at(130), after=at(131)))
    step = shadow.step(board.input, at(140))
    assert any(isinstance(note, BaseTurnNote) for note in step.decisions)


def test_a_shadow_out_of_time_stops_partway_through_its_catch_up_and_one_with_time_to_spare_decides_as_ever() -> None:
    spare, short, untimed = _Matched(), _Matched(), _Matched()
    for matched in (spare, short, untimed):
        _two_games(matched.run)
        matched.run.publish()
        matched.go(30)
    board = spare.run.board
    timed = spare.shadow.step(board.input, at(400), overdue=lambda: False)
    plain = untimed.shadow.step(untimed.run.board.input, at(400))
    assert [str(note) for note in timed.decisions] == [str(note) for note in plain.decisions] and timed.decisions
    assert timed.generation == board.input.generation == plain.generation  # the input each decided from
    asked: list[bool] = []

    def overdue() -> bool:
        asked.append(True)
        return len(asked) > 1  # time for one of its own deadlines, not two

    with pytest.raises(ShadowOverran, match="out of time after 1 of its own deadlines, still behind"):
        short.shadow.step(short.run.board.input, at(400), overdue=overdue)
    gap = Interruption(serial=1, reason=InterruptionReason.OUTPUT_LOSS, before=at(800), after=at(801))
    with pytest.raises(ShadowOverran, match="out of time after 0 of its own deadlines"):
        short.shadow.interrupted(gap, overdue=lambda: True)


def test_a_shadow_runs_beside_a_ranked_policy_over_that_policy_alone() -> None:
    with pytest.raises(ValueError, match="beside a ranked policy"):
        ShadowLane(
            PanelProfile.QUAD_128X64,
            PolicySettings(policy=PolicyName.BOARD_V1),
            favorites=NO_FAVORITES,
            rules=OVER_3,
        )
    for settings, rules in ((V4, OVER_3), (V3, OVER_4), (V4, DirectorPolicy())):  # another base: not the layer alone
        with pytest.raises(ValueError, match=f"under {settings.policy.value} runs its rules, or a layer over them"):
            ShadowLane(PanelProfile.QUAD_128X64, settings, favorites=NO_FAVORITES, rules=rules)
    control = ShadowLane(PanelProfile.QUAD_128X64, V4, favorites=NO_FAVORITES, rules=DirectorPolicy(name=V4.policy))
    assert (control.policy, control.base) == (PolicyName.BOARD_V4, None)  # a replay's control runs the board's own
    assert not ShadowStep(PolicyName.BOARD_V5, PolicyName.BOARD_V4)


# --- what the trace says -----------------------------------------------------------------------------------------


def test_a_factor_says_its_reference_s_figures_or_what_kept_it_at_one() -> None:
    measured = _measured(SF, _state(15))
    qualified = RedZoneFactor(
        contest=SF.id, value=RedZoneWeights().factor(measured.gain), mask=None, opportunity=measured
    )
    assert factor_words(qualified) == ("RZ 1.26 | W 66.8% -> 79.7% (+12.9 pp, S 12.9 pp) | wp-fastr-2.1.0 td-ref/1 g1")
    held = dataclasses.replace(qualified, value=1.0, mask=RedZoneMask.BREAK)
    assert factor_words(held).startswith("RZ 1.00 (break) | W 66.8%")
    refused = measure(
        ReleasedFootball(game=dataclasses.replace(SF, neutral_site=None), generation=4, state=_state(15)),
        MODEL,
        model_id=MODEL.loaded.model,
    )
    assert refused.detail is UnavailableReason.VENUE_UNKNOWN
    said = RedZoneFactor(contest=SF.id, value=1.0, mask=refused.mask, opportunity=refused)
    assert factor_words(said) == "RZ 1.00 (model_unavailable: venue_unknown) | wp-fastr-2.1.0 td-ref/1 g4"
    far = measure(ReleasedFootball(game=SF, generation=2, state=_state(40)), MODEL)
    assert factor_words(RedZoneFactor(contest=SF.id, value=1.0, mask=far.mask, opportunity=far)) == (
        "RZ 1.00 (outside_red_zone) | - td-ref/1 g2"
    )
    assert factor_words(RedZoneFactor(contest=SF.id, value=1.0, mask=RedZoneMask.NOT_MEASURED)) == (
        "RZ 1.00 (not_measured)"
    )


def test_the_trace_lines_name_the_factor_both_weights_and_the_shares_both_ways() -> None:
    run = Run(favorites=NO_FAVORITES, rules=OVER_3)
    _two_games(run)
    run.publish()
    run.run(0, 12)
    base = _bases(run)[0]
    note = next(each for each in run.notes if isinstance(each, RedZoneNote) and each.target.contest == SF.id)
    assert factored_words(base).startswith(" | RZ ") and "| league flat 100.00%" in factored_words(base)
    assert "RZ " in policy_line(base) and policy_line(note) == f"rz      {red_zone_words(note)}"
    assert red_zone_words(note).startswith(f"{SF.id} RZ 1.26 | W 66.8% -> 79.7%")
    assert (
        "| b " in red_zone_words(note) and "(flat " in red_zone_words(note) and "| nfl 100.00%" in red_zone_words(note)
    )


def test_a_red_zone_note_is_about_a_weighed_game_and_its_own_league() -> None:
    run = Run(favorites=NO_FAVORITES, rules=OVER_3)
    _two_games(run)
    run.publish()
    run.run(0, 12)
    note = next(each for each in run.notes if isinstance(each, RedZoneNote) and each.target.contest == SF.id)
    with pytest.raises(ValueError, match="weighed with its factor"):
        dataclasses.replace(note, target=note.flat)
    other = next(each for each in run.notes if isinstance(each, RedZoneNote) and each.target.contest == DAL.id)
    with pytest.raises(ValueError, match="own game"):
        dataclasses.replace(note, flat=other.flat)


def test_a_pool_entry_and_facts_carry_only_their_own_game_s_factor() -> None:
    from omni.policy.pool import PoolEntry

    with pytest.raises(ValueError, match="own game"):
        PoolEntry.of(
            SF,
            leverage=football_proxy(_state()),
            favorites=NO_FAVORITES,
            red_zone=RedZoneFactor(contest=DAL.id, value=1.0, mask=RedZoneMask.NOT_MEASURED),
        )
    with pytest.raises(ValueError, match="red-zone measurement"):
        GameFacts(game=SF, leverage=football_proxy(_state()), fresh=True, red_zone=_measured(DAL, _state()))


def test_the_board_follows_another_board_s_input_whole() -> None:
    queue, other = InterleavedCardQueue(), InterleavedCardQueue()
    board = BoardSession(other, PanelProfile.QUAD_128X64, settings=PolicySettings(), favorites=NO_FAVORITES)
    source = BoardSession(queue, PanelProfile.QUAD_128X64, settings=PolicySettings(), favorites=NO_FAVORITES)
    queue.ingest(_card(SF, _state(15)), ClockReading(T0, MonotonicTime(0.0)))
    source.publish(BoardHealth(), PolicyView())
    board.follow(source.input)
    assert board.input is source.input and other.published is queue.published
    assert board.health is source.health and other.card(f"{SF.id}:live") is None  # nothing staged in its own queue
    assert timedelta(0) == board.unknown_display
