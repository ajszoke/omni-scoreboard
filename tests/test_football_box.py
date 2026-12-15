"""A football game in numbers: the passer rating, the box a ledger counts from its plays, and a play's matchup.

Every play here is synthetic: invented players in the league's play-text grammar. PIT is away, CIN home.
"""

from __future__ import annotations

from typing import Any

import pytest

from omni.core.enum import HomeAway
from omni.domain.basketball import BySide
from omni.domain.football import FootballGameState, FootballInterval
from omni.domain.football_box import (
    RATING_MIN_ATTEMPTS,
    FootballBox,
    MatchupLine,
    PlayerGameLine,
    PlayMatchup,
    PlayRole,
    TeamGameStats,
    passer_rating,
)
from omni.events.football import ConversionResult, FootballPlay, FootballPlayType
from omni.events.football_ledger import PlayLedger
from omni.providers.nfl_teams import NflTeamRegistry

_TEAMS = NflTeamRegistry.default()
A, H = HomeAway.AWAY, HomeAway.HOME


def _ledger() -> PlayLedger:
    return PlayLedger(_TEAMS.resolve("PIT"), _TEAMS.resolve("CIN"))


def play(number: int, description: str, play_type: str = "rush", **fields: Any) -> FootballPlay:
    """A synthetic play, PIT's ball in the first quarter unless it says otherwise."""
    return FootballPlay(
        number=number,
        revision=1,
        play_type=FootballPlayType(play_type),
        quarter=fields.pop("quarter", 1),
        description=description,
        offense=fields.pop("offense", "PIT"),
        **fields,
    )


def state(away: int, home: int, period: int = 2, interval: FootballInterval | None = None) -> FootballGameState:
    return FootballGameState(period=period, clock_seconds=300, away_score=away, home_score=home, interval=interval)


# --- the passer rating -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("completions", "attempts", "yards", "touchdowns", "interceptions", "rating"),
    [
        (18, 27, 241, 2, 1, 104.1),
        (20, 20, 400, 4, 0, 158.3),  # every part held at its cap: a perfect rating
        (0, 10, 0, 0, 3, 0.0),  # every part held at zero
        (10, 20, 100, 0, 0, 64.6),
    ],
)
def test_the_passer_rating_is_the_nfl_s_four_parts_each_held_to_their_cap(
    completions: int, attempts: int, yards: int, touchdowns: int, interceptions: int, rating: float
) -> None:
    found = passer_rating(
        completions=completions, attempts=attempts, yards=yards, touchdowns=touchdowns, interceptions=interceptions
    )
    assert found == rating


def test_a_passer_rating_needs_an_attempt() -> None:
    with pytest.raises(ValueError):
        passer_rating(completions=0, attempts=0, yards=0, touchdowns=0, interceptions=0)


def test_a_line_shows_a_rating_only_from_its_fifth_attempt() -> None:
    four = PlayerGameLine(name="A.Passer", side=A, completions=4, attempts=4, passing_yards=60)
    assert RATING_MIN_ATTEMPTS == 5 and four.passer_rating is None
    five = PlayerGameLine(name="A.Passer", side=A, completions=4, attempts=5, passing_yards=60)
    assert five.passer_rating == passer_rating(completions=4, attempts=5, yards=60, touchdowns=0, interceptions=0)


def test_totals_add_up() -> None:
    line = PlayerGameLine(name="B.Back", side=H, rushing_yards=40, receiving_yards=12, return_yards=20)
    assert line.all_purpose_yards == 72
    assert TeamGameStats(passing_yards=210, rushing_yards=-4).total_yards == 206


def test_a_box_refuses_what_it_can_t_be() -> None:
    with pytest.raises(ValueError, match="same periods"):
        FootballBox(line_score=BySide((7,), (0, 3)))
    line = PlayerGameLine(name="B.Back", side=A)
    with pytest.raises(ValueError, match="at most two"):
        FootballBox(recent=(line, line, line))
    with pytest.raises(ValueError, match="once one has thrown"):
        FootballBox(passers=BySide(None, None))


def test_a_matchup_lists_the_offense_first() -> None:
    passer = MatchupLine(won=False, role=PlayRole.PASSER, line=PlayerGameLine(name="A.Passer", side=A))
    picker = MatchupLine(won=True, role=PlayRole.INTERCEPTOR, line=PlayerGameLine(name="D.Back", side=H))
    assert PlayMatchup(first=passer, second=picker).lines == (passer, picker)


# --- the box ------------------------------------------------------------------------------------------------------

_DRIVE = [
    play(1, "A.Passer pass short right to C.Catcher to CIN 40 for 15 yards (D.Back).", "pass_reception",
         yards_gained=15, first_down=True),
    play(2, "B.Back up the middle to CIN 36 for 4 yards (E.End, F.Lineman).", yards_gained=4),
    play(3, "A.Passer sacked at CIN 44 for -8 yards (E.End).", "sack", yards_gained=-8),
    play(4, "A.Passer pass incomplete short left to C.Catcher.", "pass_incompletion"),
    play(5, "A.Passer pass short middle to C.Catcher for 44 yards, TOUCHDOWN.", "passing_touchdown",
         yards_gained=44, touchdown=True, extra_point=ConversionResult.GOOD),
]  # fmt: skip


def test_the_line_score_counts_each_side_s_points_by_quarter_through_the_one_under_way() -> None:
    ledger = _ledger()
    field_goal = play(6, "K.Kicker 40 yard field goal is GOOD.", "field_goal_good", quarter=2, offense="CIN")
    ledger.absorb([*_DRIVE, field_goal])
    box = ledger.box(state(7, 3), complete=True)
    assert box is not None and box.line_score == BySide((7, 0), (0, 3))


def test_a_line_score_that_doesn_t_add_up_to_the_score_isn_t_shown() -> None:
    ledger = _ledger()
    ledger.absorb(_DRIVE)
    assert ledger.box(state(7, 3), complete=False) is None  # a field goal the plays haven't brought yet
    assert ledger.box(state(7, 0), complete=False) == FootballBox(line_score=BySide((7, 0), (0, 0)))
    late = _ledger()
    late.absorb([play(1, "B.Back up the middle for 2 yards, TOUCHDOWN.", "rushing_touchdown", touchdown=True,
                      quarter=3, extra_point=ConversionResult.GOOD)])  # fmt: skip
    assert late.box(state(7, 0, period=2), complete=True) == _without_line_score(late, state(7, 0, period=2))


def _without_line_score(ledger: PlayLedger, at: FootballGameState) -> FootballBox | None:
    box = ledger.box(at, complete=True)
    assert box is not None and box.line_score is None
    return box


def test_a_partial_read_shows_the_line_score_alone() -> None:
    ledger = _ledger()
    ledger.absorb(_DRIVE)
    assert ledger.box(state(7, 0), complete=False) == FootballBox(line_score=BySide((7, 0), (0, 0)))


def test_team_stats_count_net_passing_rushing_first_downs_turnovers_and_penalties() -> None:
    ledger = _ledger()
    others = [
        play(6, "G.Runner left end to PIT 30 for 6 yards (T.Tackler).", offense="CIN", yards_gained=6, quarter=2),
        play(7, "H.Thrower pass short left intended for I.Wide INTERCEPTED by D.Back at PIT 35. D.Back to PIT 35 for"
             " no gain (I.Wide).", "pass_interception_return", offense="CIN", interception=True, quarter=2),
        play(8, "B.Back right tackle to CIN 20 for 3 yards (E.End). B.Back FUMBLES (E.End), RECOVERED by CIN-F.Lineman"
             " at CIN 20.", "fumble_recovery_opponent", yards_gained=3, fumble_lost=True, quarter=2),
        play(9, "G.Runner right guard to PIT 40 for 12 yards (T.Tackler). PENALTY on PIT-T.Tackler, Face Mask, 15 yards,"
             " enforced at PIT 40.", offense="CIN", yards_gained=12, first_down=True, quarter=2),
        play(10, "H.Thrower pass deep right to I.Wide for 30 yards. PENALTY on CIN-J.Lineman, Offensive Holding, 10"
             " yards, enforced at PIT 40 - No Play.", "penalty", offense="CIN", quarter=2),
        play(11, "(Punt formation) PENALTY on CIN, Delay of Game, 5 yards, enforced at PIT 45 - No Play.", "penalty",
             offense="CIN", quarter=2),
        play(12, "H.Thrower pass incomplete. PENALTY on PIT-K.Corner, Defensive Holding, declined.",
             "pass_incompletion", offense="CIN", quarter=2),
        play(13, "Timeout #1 by CIN at 02:00.", "timeout", offense="CIN", quarter=2),
        play(14, "H.Thrower kneels to PIT 46 for -1 yards.", offense="CIN", yards_gained=-1, quarter=2),
        play(15, "Z.Nobody up the middle for 3 yards. PENALTY on NYJ-Z.Other, Holding, 10 yards, enforced at PIT 30.",
             offense="NYJ", yards_gained=3, quarter=2),
    ]  # fmt: skip
    ledger.absorb([*_DRIVE, *others])
    box = ledger.box(state(7, 0), complete=True)
    assert box is not None and box.teams is not None
    assert box.teams.away == TeamGameStats(
        passing_yards=51, rushing_yards=7, first_downs=1, turnovers=1, penalties=1, penalty_yards=15
    )  # 15 + 44 passing, less the sack's 8; the fumbled carry's 3 counts
    assert box.teams.home == TeamGameStats(
        passing_yards=0, rushing_yards=17, first_downs=1, turnovers=1, penalties=2, penalty_yards=15
    )  # the run with a flag after it still counts its 12; the kneel takes one off


def test_each_side_s_passer_is_its_player_with_the_most_attempts() -> None:
    ledger = _ledger()
    backup = [
        play(6, "Q.Backup pass incomplete.", "pass_incompletion"),
        play(7, "H.Thrower pass short left to I.Wide for 9 yards.", "pass_reception", offense="CIN", yards_gained=9),
        play(8, "N.Other pass short left to I.Wide for 4 yards.", "pass_reception", offense="CIN", yards_gained=4),
    ]
    ledger.absorb([*_DRIVE, *backup])
    box = ledger.box(state(7, 0), complete=True)
    assert box is not None and box.passers is not None
    assert box.passers.away == PlayerGameLine(
        name="A.Passer",
        side=A,
        completions=2,
        attempts=3,
        passing_yards=59,
        passing_touchdowns=1,
        times_sacked=1,
    )
    home = box.passers.home
    assert home is not None and home.name == "H.Thrower"  # one attempt each: the more yards


def test_no_passer_is_named_before_anyone_throws() -> None:
    ledger = _ledger()
    ledger.absorb([play(1, "B.Back up the middle to CIN 36 for 4 yards (E.End).", yards_gained=4)])
    box = ledger.box(state(0, 0), complete=True)
    assert box is not None and box.passers is None
    assert ledger.box(state(0, 0, period=1), complete=False) == FootballBox(line_score=BySide((0,), (0,)))


def test_the_latest_players_are_one_a_side_away_first_where_both_sides_have_one() -> None:
    ledger = _ledger()
    ledger.absorb(_DRIVE)  # the touchdown's catcher, and CIN's latest: the sacker three plays back
    box = ledger.box(state(7, 0), complete=True)
    assert box is not None and [(line.name, line.side) for line in box.recent] == [("C.Catcher", A), ("E.End", H)]
    kick = play(
        6,
        "K.Kicker kicks 65 yards from PIT 35 to CIN 0. R.Returner to CIN 28 for 28 yards (T.Tackler).",
        "kickoff",
        offense="CIN",  # a kickoff's row names the receiving team
    )
    ledger.absorb([kick])
    box = ledger.box(state(7, 0), complete=True)
    assert box is not None and [(line.name, line.side) for line in box.recent] == [("C.Catcher", A), ("R.Returner", H)]
    alone = _ledger()
    alone.absorb(_DRIVE[3:])  # PIT's alone: its two latest, the touchdown's catcher then its passer
    box = alone.box(state(7, 0, period=1), complete=True)
    assert box is not None and [line.name for line in box.recent] == ["C.Catcher", "A.Passer"]


def test_the_latest_players_look_back_a_few_plays_and_skip_a_wiped_out_one() -> None:
    ledger = _ledger()
    plays = [
        play(1, "G.Runner left end for 6 yards.", offense="CIN", yards_gained=6),
        *[play(n, f"B.Back up the middle for {n} yards.", yards_gained=n) for n in range(2, 7)],
        play(7, "C.Catcher left end for 9 yards. PENALTY on PIT-J.Lineman, Holding, 10 yards, enforced - No Play.",
             "penalty", penalty=True),
    ]  # fmt: skip
    ledger.absorb(plays)
    box = ledger.box(state(0, 0, period=1), complete=True)
    assert box is not None and [line.name for line in box.recent] == ["B.Back"]  # CIN's run is six plays back


def test_the_latest_players_skip_plays_that_feature_no_one() -> None:
    ledger = _ledger()
    plays = [
        play(1, "A.Passer pass incomplete deep left.", "pass_incompletion"),
        play(2, "K.Kicker kicks 65 yards from PIT 35 to end zone, Touchback.", "kickoff", offense="CIN"),
        play(3, "Aborted snap, no gain.", offense="CIN"),
    ]
    ledger.absorb(plays)
    box = ledger.box(state(0, 0, period=1), complete=True)
    assert box is not None and [line.name for line in box.recent] == ["A.Passer"]


def test_a_punt_s_returner_is_the_receiving_side_and_its_tacklers_the_kicking_side() -> None:
    ledger = _ledger()
    punt = play(1, "P.Punter punts 45 yards to CIN 20. R.Returner to CIN 31 for 11 yards (T.Tackler).", "punt")
    recovered = play(
        2,
        "B.Back up the middle to CIN 30 for 1 yard (E.End). B.Back FUMBLES (E.End), RECOVERED by CIN-F.Lineman.",
        "fumble_recovery_opponent",
        yards_gained=1,
        fumble_lost=True,
    )
    ledger.absorb([punt, recovered])
    box = ledger.box(state(0, 0, period=1), complete=True)
    assert box is not None
    sides = {line.name: line.side for line in box.recent}
    assert sides == {"F.Lineman": H, "B.Back": A}  # the latest play's: its recoverer then its runner
    recoverer = ledger.line("F.Lineman")
    assert recoverer is not None and recoverer.recoveries == 1


def test_an_interception_s_latest_players_are_its_passer_and_interceptor() -> None:
    ledger = _ledger()
    picked = play(
        1,
        "A.Passer pass deep left intended for C.Catcher INTERCEPTED by D.Back at CIN 10. D.Back to CIN 10 for no gain.",
        "pass_interception_return",
        interception=True,
    )
    ledger.absorb([picked])
    box = ledger.box(state(0, 0, period=1), complete=True)
    assert box is not None and [line.name for line in box.recent] == ["A.Passer", "D.Back"]


def test_a_passer_sacked_before_he_throws_adds_nothing_to_the_players_line() -> None:
    ledger = _ledger()
    events = ledger.absorb([play(1, "A.Passer sacked at PIT 30 for -6 yards (E.End).", "sack", yards_gained=-6)])
    assert events[0].players_line == "E.End 1 SCK"


# --- a play's matchup -----------------------------------------------------------------------------------------


def _matchup(*plays: FootballPlay) -> PlayMatchup | None:
    ledger = _ledger()
    events = ledger.absorb(plays)
    return events[-1].summary.matchup if events else None


def _named(matchup: PlayMatchup | None) -> list[tuple[str, HomeAway, bool, PlayRole]]:
    assert matchup is not None
    return [(entry.line.name, entry.line.side, entry.won, entry.role) for entry in matchup.lines]


def test_an_interception_pairs_the_passer_who_lost_it_with_the_interceptor() -> None:
    picked = play(
        6,
        "A.Passer pass deep left intended for C.Catcher INTERCEPTED by D.Back at CIN 10. D.Back to CIN 25 for 15"
        " yards (C.Catcher).",
        "pass_interception_return",
        interception=True,
    )
    matchup = _matchup(*_DRIVE, picked)
    assert _named(matchup) == [("A.Passer", A, False, PlayRole.PASSER), ("D.Back", H, True, PlayRole.INTERCEPTOR)]
    assert matchup is not None and matchup.first.line.interceptions_thrown == 1 and matchup.first.line.attempts == 4


def test_a_sack_pairs_the_passer_with_the_first_sacker() -> None:
    sacked = play(6, "A.Passer sacked at PIT 30 for -6 yards (E.End; F.Lineman).", "sack", yards_gained=-6)
    matchup = _matchup(*_DRIVE, sacked)
    assert _named(matchup) == [("A.Passer", A, False, PlayRole.SACKED), ("E.End", H, True, PlayRole.SACKER)]
    assert matchup is not None and matchup.first.line.times_sacked == 2 and matchup.second.line.sacks == 1.5


def test_a_lost_fumble_pairs_the_fumbler_with_the_recoverer_by_the_club_that_recovered() -> None:
    lost = play(
        6,
        "B.Back right tackle to CIN 20 for 3 yards (E.End). B.Back FUMBLES (E.End), RECOVERED by CIN-F.Lineman at"
        " CIN 20.",
        "fumble_recovery_opponent",
        yards_gained=3,
        fumble_lost=True,
    )
    assert _named(_matchup(*_DRIVE, lost)) == [
        ("B.Back", A, False, PlayRole.FUMBLER),
        ("F.Lineman", H, True, PlayRole.RECOVERER),
    ]


def test_a_touchdown_pass_pairs_its_passer_and_receiver_both_winning() -> None:
    assert _named(_matchup(*_DRIVE)) == [
        ("A.Passer", A, True, PlayRole.PASSER),
        ("C.Catcher", A, True, PlayRole.RECEIVER),
    ]


def test_a_matchup_counts_the_lines_as_of_its_play_not_after() -> None:
    later = play(6, "A.Passer pass short left to C.Catcher for 5 yards.", "pass_reception", yards_gained=5)
    ledger = _ledger()
    events = ledger.absorb([*_DRIVE, later])
    touchdown = next(event for event in events if event.play == 5)
    matchup = touchdown.summary.matchup
    assert matchup is not None and matchup.first.line.attempts == 3  # not the fourth, thrown after it
    passer = ledger.line("A.Passer")
    assert passer is not None and passer.attempts == 4


@pytest.mark.parametrize(
    "unmatched",
    [
        play(6, "A.Passer pass incomplete short left to C.Catcher.", "pass_incompletion"),
        play(6, "B.Back up the middle for 4 yards, TOUCHDOWN.", "rushing_touchdown", touchdown=True),
        play(6, "A.Passer pass short right to C.Catcher for 9 yards.", "pass_reception", yards_gained=9),
        # A flag wiped it out.
        play(6, "A.Passer sacked at PIT 30 for -6 yards (E.End). PENALTY on CIN-K.Corner, Holding, 5 yards, enforced"
             " at PIT 36 - No Play.", "penalty", penalty=True),
        # A sack whose words name no sacker.
        play(6, "A.Passer sacked at PIT 30 for -6 yards ().", "sack", yards_gained=-6),
        # A lost fumble recovered by a club neither side is, or with no fumbler named.
        play(6, "B.Back up the middle for 2 yards. B.Back FUMBLES, RECOVERED by NYJ-Z.Nobody.",
             "fumble_recovery_opponent", fumble_lost=True),
        play(6, "B.Back up the middle for 2 yards. FUMBLES, RECOVERED by CIN-F.Lineman.",
             "fumble_recovery_opponent", fumble_lost=True),
        # No side to put the players on.
        play(6, "A.Passer sacked at PIT 30 for -6 yards (E.End).", "sack", offense=None),
        # A ruling's words are the play's story.
        play(6, "A.Passer pass deep left intended for C.Catcher INTERCEPTED by D.Back at CIN 10. D.Back to CIN 10 for"
             " no gain.The Replay Official reviewed the interception ruling, and the play was Upheld.",
             "pass_interception_return", interception=True),
    ],
)  # fmt: skip
def test_only_a_play_with_a_clear_winner_and_loser_both_named_has_a_matchup(unmatched: FootballPlay) -> None:
    assert _matchup(unmatched) is None
