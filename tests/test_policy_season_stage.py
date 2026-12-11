"""The season stage (`BOARD_POLICY.md` §3.2, `omni.policy.season_stage`).

The preseason nerf drops a game in the preseason one tier after its ranking is decided. Which stages are the
preseason; each tier's step down, its ``F`` and the floor; a favorite in a preseason primetime game; what the weight
says; mutes, an unknown stage and the setting off; then through the board: the trace's note, the "why" sentence and
the card's name, a card's own game, breaks, and the shadow beside the board.

The postseason buff, its twin, weighs a postseason game's stage in its stakes, and an NBA Cup knockout's: ``J`` is 0
for every game with it off, and its arithmetic is as it always was with it on, through the allocation and the board.
"""

from __future__ import annotations

import dataclasses

import pytest

from omni.core.enum import League, SeasonStage
from omni.domain.breaks import BreakKind
from omni.domain.contest import TeamGame
from omni.policy.allocation import (
    AllocationPolicy,
    AllocationSettings,
    SetAside,
    SetAsideReason,
    stakes_factor,
    targets,
    weigh,
)
from omni.policy.leverage import Leverage, ModelStatus
from omni.policy.names import PolicyName
from omni.policy.pool import PRIMETIME_RANK, PoolEntry, Ranking, Stakes
from omni.policy.promotion import PromotionRefusal
from omni.policy.season_stage import (
    CUP_KNOCKOUT_J,
    NERFED_RANK,
    POSTSEASON_J,
    PRESEASON_MATINEE_F,
    PRESEASON_STAGES,
    PreseasonNerf,
    buff,
    in_postseason,
    in_preseason,
    nerf,
)
from omni.policy.settings import PolicySettings
from omni.preferences.favorites import Favorites
from omni.replay.policy_lines import policy_line
from omni.tower.decisions import BaseTurnNote, PromotionNote, WaitNote, f_words
from omni.tower.director import v5_rules
from omni.tower.shadow import ShadowLane
from tests.board_policy import Run, at, big_play, evidence, facts, major
from tests.football_fixtures import nfl_game
from tests.test_policy_primetime import CHA, EAGLES, HORNETS, V3, V4, _card, _eastern, _lines, _nfl

LEVERAGE = Leverage(g=0.4, status=ModelStatus.PROXY)
CAR_SECOND = Favorites({League.NFL: ["DAL", "CAR"], League.NBA: ["CHA"]})  # the Panthers a second favorite
CAR_THIRD = Favorites({League.NFL: ["DAL", "PHI", "CAR"]})


def _preseason(game: TeamGame) -> TeamGame:
    return dataclasses.replace(game, stage=SeasonStage.PRESEASON)


# Sunday 9:30 PM Eastern (the fixture's kickoff) is primetime; Sunday 1:00 PM isn't.
NIGHT = nfl_game("CAR", "NYJ", "402")
AFTERNOON = _nfl(_eastern(2026, 11, 15, 13, 0), "CAR", "NYJ", "403")


# --- the preseason -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stage", "preseason"),
    [
        (SeasonStage.PRESEASON, True),  # MLB's spring training
        (SeasonStage.EXHIBITION, True),  # and its exhibitions
        (SeasonStage.REGULAR, False),
        (SeasonStage.POSTSEASON, False),
        (SeasonStage.ALL_STAR, False),
        (SeasonStage.UNKNOWN, False),  # a stage the source doesn't say is never the preseason
    ],
)
def test_the_preseason_is_spring_training_and_exhibitions_and_an_unknown_stage_isn_t_in_it(
    stage: SeasonStage, preseason: bool
) -> None:
    game = dataclasses.replace(NIGHT, stage=stage)
    assert in_preseason(game) is preseason and (stage in PRESEASON_STAGES) is preseason
    assert (nerf(game, None, on=True) is not None) is preseason
    assert nerf(game, None, on=False) is None  # off, it moves nothing


def test_a_preseason_matinee_weighs_as_a_matinee_does_beside_a_primetime_game() -> None:
    primetime_f = 1.0 + AllocationPolicy().rank_boost / PRIMETIME_RANK
    assert PRESEASON_MATINEE_F == pytest.approx(1.0 / primetime_f) == pytest.approx(0.4)
    assert NERFED_RANK == 2  # a first favorite counts as a second
    assert [each.rank for each in PreseasonNerf] == [NERFED_RANK, None, None]


# --- one tier down -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("favorites", "primetime", "before", "after"),
    [
        # (favorite rank, from primetime, F) as the ranking has it; then (favorite rank, the nerf, F) one tier down.
        (CHA, None, (1, False, 4.0), (2, PreseasonNerf.SECOND_FAVORITE, 2.5)),  # a first favorite
        (CHA, PRIMETIME_RANK, (1, False, 4.0), (2, PreseasonNerf.SECOND_FAVORITE, 2.5)),  # one in primetime
        (CAR_SECOND, None, (2, False, 2.5), (None, PreseasonNerf.MATINEE, 1.0)),  # a second favorite
        (CAR_SECOND, PRIMETIME_RANK, (2, False, 2.5), (None, PreseasonNerf.MATINEE, 1.0)),  # one in primetime
        (CAR_THIRD, None, (3, False, 2.0), (None, PreseasonNerf.MATINEE, 1.0)),  # a lower favorite
        (Favorites(), PRIMETIME_RANK, (2, True, 2.5), (None, PreseasonNerf.MATINEE, 1.0)),  # a primetime game
        (Favorites(), None, (None, False, 1.0), (None, PreseasonNerf.PRESEASON_MATINEE, PRESEASON_MATINEE_F)),
    ],
)
def test_a_preseason_game_drops_exactly_one_tier_after_its_ranking_and_off_it_weighs_as_ever(
    favorites: Favorites,
    primetime: int | None,
    before: tuple[int | None, bool, float],
    after: tuple[int | None, PreseasonNerf, float],
) -> None:
    def entry(game: TeamGame, *, nerfed: bool = True) -> PoolEntry:
        return PoolEntry.of(game, leverage=LEVERAGE, favorites=favorites, primetime=primetime, preseason_nerf=nerfed)

    regular, preseason, off = entry(NIGHT), entry(_preseason(NIGHT)), entry(_preseason(NIGHT), nerfed=False)
    rank, from_primetime, f = before
    assert (regular.favorite_rank, regular.primetime, regular.preseason, weigh(regular).f) == (
        rank,
        from_primetime,
        None,
        f,
    )
    assert off == regular and weigh(off) == weigh(regular)  # off, the preseason weighs as the regular season
    rank, dropped, f = after
    weight = weigh(preseason)
    assert (preseason.favorite_rank, preseason.preseason, weight.f, weight.preseason) == (rank, dropped, f, True)
    assert not preseason.primetime and not weight.primetime  # what's left of a primetime game is no favorite's rank
    assert weight.acting_favorite is (rank is not None)  # only a first favorite stays one
    assert Ranking.of(_preseason(NIGHT), favorites, primetime=primetime) == Ranking(rank, False, dropped)


def test_a_rank_from_primetime_the_nerf_leaves_a_favorite_s_stays_primetime_s() -> None:
    """No window ranks a game first today; one that did would drop to a second favorite still ranked by its slot."""
    ranking = Ranking.of(_preseason(NIGHT), Favorites(), primetime=1)
    assert ranking == Ranking(NERFED_RANK, True, PreseasonNerf.SECOND_FAVORITE)


def test_the_weight_says_preseason_only_when_its_f_is_the_tier_the_nerf_dropped_it_to() -> None:
    second = PoolEntry.of(_preseason(NIGHT), leverage=LEVERAGE, favorites=CHA)
    resting = weigh(dataclasses.replace(second, in_break=True))
    assert (resting.f, resting.preseason, resting.acting_favorite) == (
        1.0,
        False,
        False,
    )  # the break's 1, not the nerf's
    matinee = PoolEntry.of(_preseason(NIGHT), leverage=LEVERAGE, favorites=CAR_SECOND, in_break=True)
    assert (weigh(matinee).f, weigh(matinee).preseason) == (1.0, True)  # no favorite: its break changes nothing
    assert f_words(weigh(second)) == "F 2.50 preseason" and f_words(weigh(matinee)) == "F 1.00 preseason"
    plain = PoolEntry.of(_preseason(AFTERNOON), leverage=LEVERAGE, favorites=Favorites())
    assert f_words(weigh(plain)) == "F 0.40 preseason"
    assert f_words(weigh(PoolEntry.of(NIGHT, leverage=LEVERAGE, favorites=CHA))) == "F 4.00"  # as it always read


@pytest.mark.parametrize(
    ("rank", "dropped"),
    [
        (1, PreseasonNerf.SECOND_FAVORITE),
        (None, PreseasonNerf.SECOND_FAVORITE),
        (2, PreseasonNerf.MATINEE),
        (2, PreseasonNerf.PRESEASON_MATINEE),
    ],
)
def test_a_game_the_nerf_moved_counts_as_the_rank_it_left_it(rank: int | None, dropped: PreseasonNerf) -> None:
    with pytest.raises(ValueError, match="counts as the rank it left it"):
        PoolEntry(contest=NIGHT.id, leverage=LEVERAGE, favorite_rank=rank, preseason=dropped)


def _game(raw: str, *, preseason: bool = False) -> TeamGame:
    game = _nfl(_eastern(2026, 11, 15, 13, 0), "NYG", "DAL", raw)
    return _preseason(game) if preseason else game


def test_a_first_favorite_nerfed_keeps_its_floor_and_its_rest_and_a_lower_one_keeps_neither() -> None:
    others = [PoolEntry.of(_game(f"o{index}"), leverage=LEVERAGE, favorites=CHA) for index in range(2)]
    first = PoolEntry.of(_preseason(NIGHT), leverage=LEVERAGE, favorites=CHA)
    kept = targets([first, *others])
    assert kept.floor is not None and kept.floor.level == pytest.approx(0.72)
    game = kept.game(first.contest)
    assert game is not None and game.share == pytest.approx(0.72)  # still a favorite: the floor binds for it
    second = PoolEntry.of(_preseason(NIGHT), leverage=LEVERAGE, favorites=CAR_SECOND)
    assert targets([second, *others]).floor is None  # a matinee now: no favorite acts
    resting = targets([dataclasses.replace(first, in_break=True), *others])
    assert resting.set_aside == (SetAside(first.contest, SetAsideReason.FAVORITE_IN_BREAK),)
    assert targets([dataclasses.replace(second, in_break=True), *others]).set_aside == ()  # it doesn't rest


def test_a_mute_still_wins_over_the_nerf_and_a_muted_game_is_never_weighed() -> None:
    muted = PoolEntry.of(_preseason(NIGHT), leverage=LEVERAGE, favorites=CHA, muted=True)
    other = PoolEntry.of(_game("o1"), leverage=LEVERAGE, favorites=CHA)
    result = targets([muted, other])
    assert result.set_aside == (SetAside(muted.contest, SetAsideReason.MUTED),)
    assert [game.contest for game in result.games] == [other.contest]


def test_the_setting_is_on_by_default() -> None:
    assert PolicySettings().preseason_nerf is True
    assert PolicySettings(preseason_nerf=False).preseason_nerf is False


# --- through the board ---------------------------------------------------------------------------------------------

EARLY = _nfl(_eastern(2026, 9, 20, 13, 0), "NYG", "DAL", "403")  # a Sunday afternoon game: no primetime
PANTHERS = _nfl(EAGLES.scheduled_start, "CAR", "NYJ", "402")  # the Panthers on the same Sunday night


@pytest.mark.parametrize(
    ("game", "favorites", "f", "why"),
    [
        (_preseason(PANTHERS), CHA, "F 2.50 preseason", "Panthers: second favorite, preseason"),
        (_preseason(PANTHERS), CAR_SECOND, "F 1.00 preseason", "Panthers at Jets: preseason"),  # no favorite's
        (_preseason(EAGLES), CHA, "F 1.00 preseason", "Eagles at Commanders: preseason"),
        (_preseason(EARLY), CHA, "F 0.40 preseason", "Giants at Cowboys: preseason"),
        (PANTHERS, CAR_SECOND, "F 2.50", "Panthers: second favorite"),  # the regular season's, as ever
        (EAGLES, CHA, "F 2.50 primetime", "Eagles at Commanders: primetime"),
    ],
)
def test_a_preseason_game_s_turn_says_its_tier_is_the_nerf_s_in_the_trace_and_why(
    game: TeamGame, favorites: Favorites, f: str, why: str
) -> None:
    run = Run(settings=V4, favorites=favorites)
    run.stage(_card(HORNETS), _card(game))
    run.describe(facts(HORNETS, 0.4), facts(game, 0.4))
    run.publish()
    run.run(0, 300)
    [turn, *_] = [note for note in run.of(BaseTurnNote) if note.contest == game.id]
    assert turn.why == why
    assert f"| G 0.400 proxy {f} T 1.000 Q 0.500 |" in policy_line(turn)
    [written] = [line for line in _lines([turn]) if line.startswith("base ")]
    assert f"| G 0.400 proxy {f} T 1.000 Q 0.500 |" in written and written.endswith(f"| why: {why}")


def test_with_the_nerf_off_a_preseason_game_s_turn_is_as_it_always_was() -> None:
    run = Run(settings=dataclasses.replace(V4, preseason_nerf=False), favorites=CHA)
    game = _preseason(EAGLES)
    run.stage(_card(HORNETS), _card(game))
    run.describe(facts(HORNETS, 0.4), facts(game, 0.4))
    run.publish()
    run.run(0, 120)
    [turn, *_] = [note for note in run.of(BaseTurnNote) if note.contest == game.id]
    assert (turn.weight.f, turn.weight.primetime, turn.weight.preseason) == (2.5, True, False)
    assert turn.why == "Eagles at Commanders: primetime"


def test_a_preseason_primetime_game_s_play_is_no_favorite_s_own_and_waits_on_the_bar() -> None:
    """With the nerf off, the Eagles' play, below the action bar while the Hornets act, leads the Eagles' next turn, as
    a primetime game's own play does; with it on, the game is a matinee, so its play waits on the bar and runs out
    unseen, as any other game's does."""
    game = _preseason(EAGLES)
    play = big_play(game, "td", window=120)
    shown: dict[bool, list[tuple[float, float | None]]] = {}
    for on in (False, True):
        run = Run(settings=dataclasses.replace(V4, preseason_nerf=on), favorites=CHA)
        run.stage(_card(HORNETS), _card(game), play)
        run.describe(facts(HORNETS, 0.5), facts(game, 0.5))
        run.offers.append(major(play, 0.9, model=False))  # a proxy value: it can never cut into action
        run.publish()
        run.run(0, 150)
        shown[on] = run.shown(play.dedupe_key.raw)
        assert run.of(PromotionNote) == []
        if on:
            reasons = {note.reason for note in run.of(WaitNote)}
            assert {PromotionRefusal.BELOW_BAR, PromotionRefusal.RETIRED} <= reasons  # it waited, then ran out
        else:
            first = min(note.at.monotonic.seconds for note in run.of(BaseTurnNote) if note.contest == game.id)
            assert shown[on] == [(first, first + 6)]  # the head of the Eagles' first turn, for its minimum
    assert shown[True] == []


@pytest.mark.parametrize(
    ("favorites", "rests"),
    [(CHA, True), (CAR_SECOND, False)],  # a first favorite, nerfed to a second, still rests; a lower one doesn't
)
def test_a_nerfed_favorite_in_a_confirmed_break_rests_only_while_it_s_still_a_favorite(
    favorites: Favorites, rests: bool
) -> None:
    game = _preseason(PANTHERS)
    timeout = evidence(game, BreakKind.NFL_TEAM_TIMEOUT, received=-45, onset=0)
    run = Run(settings=V4, favorites=favorites)
    run.stage(_card(HORNETS), _card(game))
    run.describe(facts(HORNETS, 0.4), facts(game, 0.4, breaks=(timeout,)))
    run.publish()
    run.step(0)
    [turn] = run.of(BaseTurnNote)
    assert turn.targets is not None
    resting = [(aside.contest, aside.reason.value) for aside in turn.targets.set_aside]
    assert resting == ([(game.id, "favorite in break")] if rests else [])


@pytest.mark.parametrize("on", [True, False])
def test_the_shadow_beside_the_board_ranks_a_preseason_game_by_the_board_s_own_setting(on: bool) -> None:
    run = Run(settings=dataclasses.replace(V4, preseason_nerf=on), favorites=CHA)
    shadow = ShadowLane(run.profile, run.settings, favorites=CHA, rules=v5_rules(PolicyName.BOARD_V4))
    game = _preseason(EAGLES)
    run.stage(_card(HORNETS), _card(game))
    run.describe(facts(HORNETS, 0.4), facts(game, 0.4))
    run.publish()
    run.run(0, 120)
    decided = [note for t in range(0, 121, 4) for note in shadow.step(run.board.input, at(t)).decisions]
    weights = {
        (note.weight.f, note.weight.primetime, note.weight.preseason)
        for note in [*run.of(BaseTurnNote), *decided]
        if isinstance(note, BaseTurnNote) and note.contest == game.id
    }
    assert weights == ({(1.0, False, True)} if on else {(2.5, True, False)})
    assert any(isinstance(note, BaseTurnNote) and note.policy is PolicyName.BOARD_V5 for note in decided)


def test_policy_3_has_no_primetime_tier_so_its_preseason_night_game_is_a_preseason_matinee() -> None:
    game = _preseason(EAGLES)
    run = Run(settings=V3, favorites=CHA)
    run.stage(_card(HORNETS), _card(game))
    run.describe(facts(HORNETS, 0.4), facts(game, 0.4))
    run.publish()
    run.run(0, 300)
    [turn, *_] = [note for note in run.of(BaseTurnNote) if note.contest == game.id]
    assert (turn.weight.f, turn.weight.preseason, turn.why) == (
        PRESEASON_MATINEE_F,
        True,
        "Eagles at Commanders: preseason",
    )


# --- the postseason buff -------------------------------------------------------------------------------------------


def _postseason(game: TeamGame) -> TeamGame:
    return dataclasses.replace(game, stage=SeasonStage.POSTSEASON)


@pytest.mark.parametrize("stage", list(SeasonStage))
def test_the_postseason_is_the_schedule_s_own_stage_and_an_unknown_stage_isn_t_in_it(stage: SeasonStage) -> None:
    game = dataclasses.replace(NIGHT, stage=stage)
    assert in_postseason(game) is (stage is SeasonStage.POSTSEASON)
    assert Stakes.of(game).postseason is in_postseason(game)


@pytest.mark.parametrize(
    ("stakes", "j"),
    [
        (Stakes(), 0.0),
        (Stakes(postseason=True), POSTSEASON_J),
        (Stakes(cup_knockout=True), CUP_KNOCKOUT_J),
        (Stakes(postseason=True, cup_knockout=True), POSTSEASON_J),  # a postseason game isn't a Cup game too
        (Stakes(season_decider=True, national_tv=True), 0.0),  # the rest of the stakes are no stage
    ],
)
def test_the_buff_is_the_stage_s_j_on_and_nothing_off(stakes: Stakes, j: float) -> None:
    assert (POSTSEASON_J, CUP_KNOCKOUT_J) == (1.0, 0.5)
    assert buff(stakes, on=True) == j
    assert buff(stakes, on=False) == 0.0


@pytest.mark.parametrize(
    ("stakes", "on", "off"),
    [
        (Stakes(postseason=True), 1.15, 1.0),
        (Stakes(cup_knockout=True), 1.075, 1.0),
        (Stakes(postseason=True, national_tv=True), 1.18, 1.03),  # off takes the stage's part, and only that
        (Stakes(), 1.0, 1.0),
    ],
)
def test_with_the_buff_off_a_postseason_or_cup_knockout_game_s_stakes_weigh_as_the_regular_season_s(
    stakes: Stakes, on: float, off: float
) -> None:
    assert stakes_factor(stakes, 0.5) == stakes_factor(stakes, 0.5, postseason_buff=True) == pytest.approx(on)
    assert stakes_factor(stakes, 0.5, postseason_buff=False) == pytest.approx(off)


def test_the_allocation_weighs_the_buff_as_its_settings_say_and_on_it_s_as_it_always_was() -> None:
    playoff = PoolEntry.of(_postseason(NIGHT), leverage=LEVERAGE, favorites=Favorites())
    cup = PoolEntry.of(AFTERNOON, leverage=LEVERAGE, favorites=Favorites(), cup_knockout=True)
    other = PoolEntry.of(_nfl(EARLY.scheduled_start, "NYG", "DAL", "404"), leverage=LEVERAGE, favorites=Favorites())
    pool = [playoff, cup, other]
    assert AllocationSettings().postseason_buff is True
    on, off = targets(pool), targets(pool, AllocationSettings(postseason_buff=False))
    assert on == targets(pool, AllocationSettings(postseason_buff=True))
    assert {game.contest: round(game.weight.t, 3) for game in on.games} == {
        playoff.contest: 1.15,
        cup.contest: 1.075,
        other.contest: 1.0,
    }
    assert {round(game.weight.t, 3) for game in off.games} == {1.0}
    assert len({round(game.share, 9) for game in off.games}) == 1  # three alike games, alike shares
    assert weigh(playoff, postseason_buff=False) == weigh(dataclasses.replace(playoff, stakes=Stakes()))


@pytest.mark.parametrize(
    ("on", "t", "why"),
    [(True, "T 1.150", "Giants at Cowboys: postseason"), (False, "T 1.000", "Giants at Cowboys: in rotation")],
)
def test_the_board_weighs_a_postseason_game_s_stakes_and_says_so_only_with_the_buff_on(
    on: bool, t: str, why: str
) -> None:
    run = Run(settings=dataclasses.replace(V4, postseason_buff=on), favorites=CHA)
    game = _postseason(EARLY)
    run.stage(_card(HORNETS), _card(game))
    run.describe(facts(HORNETS, 0.4), facts(game, 0.4))
    run.publish()
    run.run(0, 300)
    [turn, *_] = [note for note in run.of(BaseTurnNote) if note.contest == game.id]
    assert f"| G 0.400 proxy F 1.00 {t} Q 0.500 |" in policy_line(turn)
    assert turn.why == why  # off, its stage weighed nothing, so it isn't a reason


@pytest.mark.parametrize(("on", "t"), [(True, 1.075), (False, 1.0)])
def test_the_board_weighs_a_cup_knockout_s_stakes_only_with_the_buff_on(on: bool, t: float) -> None:
    run = Run(settings=dataclasses.replace(V3, postseason_buff=on), favorites=CHA)
    game = EARLY
    run.stage(_card(HORNETS), _card(game))
    run.describe(facts(HORNETS, 0.4), dataclasses.replace(facts(game, 0.4), cup_knockout=True))
    run.publish()
    run.run(0, 300)
    [turn, *_] = [note for note in run.of(BaseTurnNote) if note.contest == game.id]
    assert turn.weight.t == pytest.approx(t)


@pytest.mark.parametrize(("on", "t"), [(True, 1.15), (False, 1.0)])
def test_the_shadow_beside_the_board_weighs_a_postseason_game_by_the_board_s_own_buff(on: bool, t: float) -> None:
    run = Run(settings=dataclasses.replace(V4, postseason_buff=on), favorites=CHA)
    shadow = ShadowLane(run.profile, run.settings, favorites=CHA, rules=v5_rules(PolicyName.BOARD_V4))
    game = _postseason(EARLY)
    run.stage(_card(HORNETS), _card(game))
    run.describe(facts(HORNETS, 0.4), facts(game, 0.4))
    run.publish()
    run.run(0, 120)
    decided = [note for second in range(0, 121, 4) for note in shadow.step(run.board.input, at(second)).decisions]
    shadowed = [note for note in decided if isinstance(note, BaseTurnNote) and note.contest == game.id]
    assert shadowed and {note.policy for note in shadowed} == {PolicyName.BOARD_V5}
    assert {round(note.weight.t, 3) for note in [*shadowed, *run.of(BaseTurnNote)] if note.contest == game.id} == {t}


def test_the_twins_are_set_apart_and_each_is_on_by_default() -> None:
    settings = PolicySettings()
    assert (settings.preseason_nerf, settings.postseason_buff) == (True, True)
    nerfed_only = dataclasses.replace(settings, postseason_buff=False)
    assert (nerfed_only.preseason_nerf, nerfed_only.postseason_buff) == (True, False)
