"""Basketball's game state and the numbers beside it: what each accepts, and what it derives."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from omni.core.enum import HomeAway
from omni.domain.basketball import (
    FOUL_LIMIT,
    BasketballGameState,
    BasketballPhase,
    BasketballSide,
    BoxStat,
    BySide,
    FavoriteLine,
    GameClock,
    PlayerCallChange,
    CallChange,
    PlayerLine,
    ScoringRun,
    StandingRanks,
    TeamBox,
    TimeoutLength,
    best_player,
    by_impact,
    by_plus_minus,
    by_plus_minus_size,
    full_clock,
    game_score,
    game_score_terms,
    period_label,
    period_ordinal,
    timeout_length,
)
from tests.basketball_fixtures import player

A, H = HomeAway.AWAY, HomeAway.HOME
LIVE, FINAL = BasketballPhase.LIVE, BasketballPhase.FINAL


def _state(**changes: Any) -> BasketballGameState:
    values: dict[str, Any] = {
        "phase": LIVE,
        "period": 3,
        "away": BasketballSide(score=58, periods=(26, 25, 7), timeouts=4),
        "home": BasketballSide(score=68, periods=(26, 33, 9), timeouts=5),
        "clock": GameClock(4380),
    }
    return BasketballGameState(**{**values, **changes})


# --- the period and the clock ------------------------------------------------------------------------------


@pytest.mark.parametrize("period, label", [(1, "Q1"), (4, "Q4"), (5, "OT"), (6, "2OT"), (8, "4OT")])
def test_a_period_reads_as_a_quarter_then_as_overtimes(period: int, label: str) -> None:
    assert period_label(period) == label


@pytest.mark.parametrize(
    "period, words",
    [(1, ("1", "st")), (2, ("2", "nd")), (3, ("3", "rd")), (4, ("4", "th")), (5, ("OT", "")), (7, ("3OT", ""))],
)
def test_a_period_in_words_is_its_number_and_suffix_then_an_overtimes_label(
    period: int, words: tuple[str, str]
) -> None:
    assert period_ordinal(period) == words


def test_a_periods_full_clock_is_twelve_minutes_in_regulation_and_five_in_overtime() -> None:
    assert [full_clock(period) for period in (1, 4, 5, 6)] == [GameClock.of(12, 0)] * 2 + [GameClock.of(5, 0)] * 2


@pytest.mark.parametrize("named", [period_label, period_ordinal, full_clock])
def test_there_is_no_period_zero(named: Any) -> None:
    with pytest.raises(ValueError):
        named(0)


@pytest.mark.parametrize(
    "tenths, text", [(7200, "12:00"), (4380, "7:18"), (3670, "6:07"), (600, "1:00"), (599, ":59.9"), (482, ":48.2")]
)
def test_the_clock_reads_minutes_then_tenths_under_a_minute(tenths: int, text: str) -> None:
    assert GameClock(tenths).text == text


def test_a_clock_built_from_its_reading() -> None:
    assert GameClock.of(7, 18) == GameClock(4380)
    assert GameClock.of(0, 48, 2) == GameClock(482)


@pytest.mark.parametrize("tenths", [-1, 7201])
def test_the_clock_runs_from_twelve_minutes_to_zero(tenths: int) -> None:
    with pytest.raises(ValueError):
        GameClock(tenths)


@pytest.mark.parametrize("reading", [(-1, 0, 0), (1, 60, 0), (1, 0, 10), (0, -1, 0), (0, 0, -1)])
def test_a_clock_reading_has_seconds_and_tenths_in_range(reading: tuple[int, int, int]) -> None:
    with pytest.raises(ValueError):
        GameClock.of(*reading)


# --- each side and the state -------------------------------------------------------------------------------


@pytest.mark.parametrize("changes", [{"score": -1}, {"periods": (10, -1)}, {"timeouts": -1}, {"timeouts": 8}], ids=str)
def test_a_side_refuses_negative_points_and_impossible_timeouts(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        BasketballSide(**{"score": 10, **changes})


def test_a_side_may_not_know_its_timeouts() -> None:
    assert BasketballSide(score=0).timeouts is None


@pytest.mark.parametrize(
    "changes",
    [
        {"phase": BasketballPhase.SCHEDULED},
        {"phase": BasketballPhase.POSTPONED},
        {"period": 0},
        {"phase": BasketballPhase.HALFTIME, "period": 3, "clock": None},
        {"phase": FINAL, "period": 3, "clock": None},
        {"phase": FINAL, "period": 4, "clock": None, "home": BasketballSide(score=58)},
        {"phase": BasketballPhase.END_OF_PERIOD},  # a break has no running clock
        {"phase": BasketballPhase.END_OF_PERIOD, "clock": None, "timeout": A},
        {"period": 2},  # the sides have points in three periods
    ],
    ids=str,
)
def test_the_state_refuses_what_cant_happen(changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _state(**changes)


def test_the_state_names_its_sides_and_its_overtime() -> None:
    state = _state()
    assert state.side(A).score == 58 and state.side(H).score == 68
    assert not state.is_overtime
    assert _state(period=5).is_overtime


def test_only_a_final_has_a_winner() -> None:
    assert _state().winner is None
    assert _state(phase=FINAL, period=4, clock=None).winner is H
    away_wins = BasketballSide(score=70)
    assert _state(phase=FINAL, period=4, clock=None, away=away_wins).winner is A


def test_by_side_reads_each_side() -> None:
    pair = BySide("POR", "MIN")
    assert (pair[A], pair[H]) == ("POR", "MIN")


# --- standings, odds and runs ------------------------------------------------------------------------------


@pytest.mark.parametrize("ranks", [(0, 1), (16, 1), (1, 0), (1, 6)])
def test_ranks_stay_inside_a_conference_and_a_division(ranks: tuple[int, int]) -> None:
    with pytest.raises(ValueError):
        StandingRanks(conference=ranks[0], division=ranks[1])


@pytest.mark.parametrize("line", [(-99, -2.5), (99, -2.5), (-110, 1.5)])
def test_a_favorites_line_is_american_odds_and_gives_points(line: tuple[int, float]) -> None:
    with pytest.raises(ValueError):
        FavoriteLine(favorite=H, moneyline=line[0], spread=line[1])


def test_a_pickem_line_is_accepted() -> None:
    assert FavoriteLine(favorite=A, moneyline=-110, spread=0.0).spread == 0.0


@pytest.mark.parametrize("run", [(7, 7, 30), (7, -1, 30), (0, 0, 0), (7, 0, -1)])
def test_a_run_outscores_the_other_side_over_a_real_span(run: tuple[int, int, int]) -> None:
    with pytest.raises(ValueError):
        ScoringRun(team=H, scored=run[0], allowed=run[1], span_seconds=run[2])


# --- timeouts by length ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "period, nth, length",
    [
        (1, 1, TimeoutLength.LONG),
        (3, 2, TimeoutLength.LONG),
        (3, 3, TimeoutLength.SHORT),
        (4, 5, TimeoutLength.SHORT),
        (5, 1, TimeoutLength.SHORT),  # every overtime timeout is short
        (6, 2, TimeoutLength.SHORT),
    ],
)
def test_a_quarters_first_two_timeouts_are_long_and_the_rest_short(
    period: int, nth: int, length: TimeoutLength
) -> None:
    assert timeout_length(period, nth) is length


@pytest.mark.parametrize("period, nth", [(0, 1), (1, 0)])
def test_timeouts_and_periods_count_from_one(period: int, nth: int) -> None:
    with pytest.raises(ValueError):
        timeout_length(period, nth)


# --- player lines, the team box and the best player --------------------------------------------------------


def test_a_player_line_adds_its_points_and_rebounds() -> None:
    line = player("A.Edwards", 15, 8, 15, 4, 9, 2, 2, 0, 4, 3, 1, 0, 2, 1)
    assert line.points == 2 * 8 + 4 + 2 and line.rebounds == 4


_GOOD: dict[str, Any] = {
    "name": "J.Doe",
    "points": 5,
    "fg_made": 2,
    "fg_attempted": 4,
    "threes_made": 1,
    "threes_attempted": 2,
    "ft_made": 0,
    "ft_attempted": 0,
    "offensive_rebounds": 0,
    "defensive_rebounds": 1,
    "assists": 0,
    "steals": 0,
    "blocks": 0,
    "turnovers": 0,
    "fouls": 1,
    "plus_minus": -2,
}


@pytest.mark.parametrize(
    "changes",
    [
        {"name": ""},
        {"steals": -1},
        {"fouls": 7},
        {"fouls": -1},
        {"ft_made": 1, "points": 6},  # a make with no attempt
        {"threes_made": 3, "threes_attempted": 3, "points": 7},  # more threes than field goals
        {"threes_attempted": 5},  # more threes tried than field goals
        {"points": 6},  # not what the makes add up to
        {"minutes": -1},
    ],
    ids=str,
)
def test_a_player_line_refuses_what_doesnt_add_up(changes: dict[str, Any]) -> None:
    PlayerLine(**_GOOD)
    with pytest.raises(ValueError):
        PlayerLine(**{**_GOOD, **changes})


def test_a_player_lines_minutes_are_not_known_until_given() -> None:
    assert PlayerLine(**_GOOD).minutes is None
    assert PlayerLine(**_GOOD, minutes=0).minutes == 0  # a player yet to play: known, and none


def test_a_sixth_foul_puts_a_player_out() -> None:
    lines = tuple(PlayerLine(**{**_GOOD, "fouls": fouls}) for fouls in (0, 5, 6))
    assert [line.fouled_out for line in lines] == [False, False, True]


# --- Game Score: a player's stats by their impact -------------------------------------------------------------

PTS, REB, AST, STL, BLK, TO, PF = (
    BoxStat.POINTS,
    BoxStat.REBOUNDS,
    BoxStat.ASSISTS,
    BoxStat.STEALS,
    BoxStat.BLOCKS,
    BoxStat.TURNOVERS,
    BoxStat.FOULS,
)


def test_each_stats_share_of_the_game_score_is_in_tenths_and_the_shares_sum_to_hollingers_score() -> None:
    line = player("A.Edwards", 15, 8, 15, 4, 9, 2, 3, 1, 4, 3, 1, 1, 2, 1)  # 22 PTS, a free throw missed
    terms = game_score_terms(line)
    # 22 + 0.4*8 - 0.7*15 - 0.4*1, the rebounds 0.7*1 + 0.3*4, 0.7 an assist or a block, a steal 1, a turnover -1
    assert terms == {PTS: 143, REB: 19, AST: 21, STL: 10, BLK: 7, TO: -20, PF: -4}
    game_score = 22 + 0.4 * 8 - 0.7 * 15 - 0.4 * 1 + 0.7 * 1 + 0.3 * 4 + 1 + 0.7 * 3 + 0.7 * 1 - 0.4 * 1 - 2
    assert sum(terms.values()) == round(10 * game_score) == 176


def test_a_plus_players_stats_that_helped_lead_the_largest_first_then_the_rest_by_size() -> None:
    grant = player("J.Grant", 8, 4, 10, 1, 4, 0, 0, 0, 3, 2, 4, 0, 1, 2)  # 4 STL (40) over 9 PTS on 4/10 (36)
    # the turnover (-10) before the stats worth less than a point: the rebounds (9) that helped, then the fouls (-8)
    assert by_impact(grant) == (STL, PTS, AST, TO, REB, PF, BLK)


def test_a_minus_players_stats_that_hurt_lead_the_largest_first_then_the_rest_by_size() -> None:
    randle = player("J.Randle", -7, 6, 11, 1, 3, 3, 4, 1, 4, 4, 0, 0, 5, 3)  # 5 TO (-50), 3 PF (-12), 16 PTS (103)
    assert by_impact(randle) == (TO, PF, PTS, AST, REB, STL, BLK)


def test_a_scorers_points_lead_whatever_else_helped() -> None:
    edwards = player("A.Edwards", 15, 11, 18, 4, 8, 6, 6, 0, 3, 2, 1, 0, 1, 2)  # 32 PTS on 11/18 (238)
    assert by_impact(edwards) == (PTS, AST, STL, TO, REB, PF, BLK)


def test_an_even_players_stats_go_by_size_whichever_way_they_point() -> None:
    grant = player("J.Grant", 0, 2, 7, 1, 3, 2, 2, 0, 2, 1, 0, 0, 2, 3)  # 7 PTS (29), 2 TO (-20), 3 PF (-12)
    assert by_impact(grant) == (PTS, TO, PF, AST, REB, STL, BLK)  # the turnovers lead only when they're the largest
    worse = player("J.Grant", 0, 1, 7, 0, 3, 0, 0, 0, 2, 1, 0, 0, 4, 3)  # 2 PTS (-21), 4 TO (-40)
    assert by_impact(worse)[:2] == (TO, PTS)


@pytest.mark.parametrize("plus_minus", [2, 1, -1, -2])
def test_a_plus_minus_within_two_of_even_says_no_way_so_its_stats_go_by_size(plus_minus: int) -> None:
    giveaways = player("J.Doe", plus_minus, 2, 5, 0, 0, 0, 0, 0, 0, 0, 2, 0, 5, 0)  # 5 TO (-50), 2 STL (20), 4 PTS (13)
    assert by_impact(giveaways) == (TO, STL, PTS, REB, AST, BLK, PF)
    assert by_impact(replace(giveaways, plus_minus=3)) == (STL, PTS, TO, REB, AST, BLK, PF)  # past it, sign first
    conley = player("M.Conley", -1, 2, 4, 2, 3, 0, 0, 0, 1, 6, 1, 0, 0, 1)  # 6 AST (42), 6 PTS (40), 1 PF (-4)
    assert by_impact(replace(conley, plus_minus=plus_minus))[:2] == (AST, PTS)  # not the foul that hurt a minus


def test_a_stat_worth_less_than_a_point_never_leads() -> None:
    cold = player("J.Doe", 6, 0, 3, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0)  # 0/3 (-21), a turnover (-10), a rebound (3)
    assert by_impact(cold) == (PTS, TO, REB, AST, STL, BLK, PF)  # the rebound helped the plus, but is worth 0.3
    slight = player("J.Doe", -6, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 2)  # a rebound (3), two fouls (-8): all slight
    assert by_impact(slight) == (PF, REB, PTS, AST, STL, BLK, TO)  # among themselves, as any stats go


def test_a_tie_keeps_the_box_scores_order() -> None:
    boards = player("J.Doe", 3, 1, 3, 0, 0, 0, 0, 2, 2, 0, 2, 0, 0, 0)  # 4 REB and 2 STL, both 20
    assert by_impact(boards) == (REB, STL, PTS, AST, BLK, TO, PF)  # and the stats with no share, in order last
    level = player("J.Doe", 0, 1, 2, 0, 0, 0, 0, 0, 0, 0, 1, 0, 1, 0)  # 2 PTS on 1/2, a steal, a turnover: all 10
    assert by_impact(level) == (PTS, STL, TO, REB, AST, BLK, PF)


def test_players_order_by_plus_minus_with_points_breaking_a_tie() -> None:
    sharpe = player("S.Sharpe", -12, 9, 24, 4, 11, 4, 4, 0, 3, 2, 1, 0, 4, 2)  # 26 points
    camara = player("T.Camara", 1, 4, 8, 3, 6, 0, 0, 1, 4, 2, 2, 1, 1, 3)
    grant = player("J.Grant", -12, 5, 11, 2, 6, 2, 2, 0, 4, 1, 0, 1, 1, 3)  # 14 points
    assert by_plus_minus([sharpe, grant, camara]) == (camara, sharpe, grant)
    assert best_player([sharpe, grant, camara]) is camara  # not the top scorer
    assert best_player([grant, sharpe]) is sharpe  # level at -12: the higher points
    assert best_player([]) is None


def test_the_duel_orders_players_by_the_size_of_their_plus_minus_then_game_score_then_minutes() -> None:
    swung = player("G.Big", -15, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, minutes=8)  # the largest, the way it points
    better = player("B.Minus", -9, 4, 6, 0, 0, 0, 0, 0, 3, 0, 0, 0, 0, 0, minutes=20)  # Game Score 6.3
    worse = player("A.Plus", 9, 2, 4, 0, 0, 0, 0, 0, 3, 0, 0, 0, 0, 0, minutes=20)  # 2.9: a plus no better for it
    level = (1, 2, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0)  # every one 2 PTS on 1/2 and a rebound: Game Score alike
    longer, shorter = player("C.Long", 4, *level, minutes=30), player("D.Short", -4, *level, minutes=12)
    unknown, twin = player("E.Unknown", 4, *level), player("F.Twin", -4, *level)  # minutes not known: none
    assert game_score(better) > game_score(worse) and game_score(longer) == game_score(unknown)
    given = [unknown, twin, shorter, longer, worse, better, swung]
    assert by_plus_minus_size(given) == (swung, better, worse, longer, shorter, unknown, twin)  # then as given


def test_a_team_box_sums_its_players_both_lines() -> None:
    lines = (
        player("A", 3, 3, 5, 2, 3, 0, 0, 1, 3, 1, 2, 1, 0, 2),
        player("B", -4, 6, 12, 2, 5, 2, 2, 1, 5, 4, 1, 0, 2, 2),
        player("C", -1, 1, 4, 0, 1, 3, 5, 2, 1, 0, 0, 2, 1, FOUL_LIMIT),  # fouled out: still the team's
    )
    assert TeamBox.of(lines) == TeamBox(
        fg_pct=48,
        threes_made=4,
        threes_attempted=9,
        rebounds=13,
        assists=5,
        turnovers=3,
        ft_made=5,
        ft_attempted=7,
        offensive_rebounds=4,
        steals=3,
        blocks=3,
        fouls=4 + FOUL_LIMIT,
    )
    assert TeamBox.of(()).fg_pct == 0  # no shot tried yet


_BOX: dict[str, Any] = {
    "fg_pct": 44,
    "threes_made": 8,
    "threes_attempted": 20,
    "rebounds": 25,
    "assists": 13,
    "turnovers": 8,
    "ft_made": 6,
    "ft_attempted": 9,
    "offensive_rebounds": 6,
    "steals": 5,
    "blocks": 3,
    "fouls": 12,
}


@pytest.mark.parametrize(
    "changes",
    [
        {"fg_pct": 101},
        {"fg_pct": -1},
        {"rebounds": -1},
        {"threes_made": 21},
        {"ft_made": 10},
        {"offensive_rebounds": 26},
        {"steals": -1},
        {"blocks": -1},
        {"fouls": -1},
    ],
    ids=str,
)
def test_a_team_box_refuses_impossible_numbers(changes: dict[str, Any]) -> None:
    TeamBox(**_BOX)  # the numbers it starts from stand
    with pytest.raises(ValueError):
        TeamBox(**{**_BOX, **changes})


def test_a_call_change_names_its_player() -> None:
    with pytest.raises(ValueError):
        PlayerCallChange(change=CallChange.FOUL_OFF, player="")
