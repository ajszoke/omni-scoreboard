"""What the scoreboard's down line says of a touchdown's try while it's owed, matched with the kind the try turned out
to be (`NflLiveSnapshot.tries`): the plays' result row tells the kind, or, without one, the points the scoreboard
posted for it.

Every row and play is synthetic: CIN (home) and PIT (away), the second quarter, a poll every ten seconds with the play
feed read each time, one page a poll.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from omni.domain.football_basis import (
    LineBasis,
    SettledTry,
    TryBall,
    TryDown,
    TryLine,
    TryOutcome,
    TryTold,
    TryWords,
    TryYards,
)
from omni.providers.nflmeta import FINAL_DRAIN, NflLiveSnapshot
from tests.test_nflmeta import (
    _OPENS,
    GAME,
    T0,
    FakeFeed,
    _at,
    _change,
    _final_row,
    _ot_touchdown,
    _page,
    _provider,
    _row,
    _scores,
)
from tests.test_nflmeta_field_basis import _TD, GOAL, RECEIVED, SNAPPED, _at_score, _game, _kickoff, _touchdown

# CIN's ball at the 15 with no down: the line an extra point would give, if the scoreboard ever gave one.
PAT = {"possession_abbr": "CIN", "down": None, "distance": None, "text": "PAT", "yardline_100": 15}
# CIN's ball at the 2 with no down, worded as a two-point try.
TWO_PT = {"possession_abbr": "CIN", "down": None, "distance": None, "text": "2PT Conversion", "yardline_100": 2}

_LEFT = TryLine(line=LineBasis.LEFT_BEHIND)
_ABSENT = TryLine(line=LineBasis.ABSENT)
_TAKEN = LineBasis.TAKEN
_UNREADABLE = LineBasis.UNREADABLE


def _tries(answers: list[NflLiveSnapshot]) -> list[tuple[SettledTry, ...]]:
    return [answer.tries for answer in answers]


def _untried(**play: Any) -> Any:
    """CIN's touchdown, its row without the try's result yet."""
    return _touchdown(try_result=None, **play)


def test_a_kick_the_plays_tell_carries_each_line_seen_while_its_try_was_owed() -> None:
    rows = [
        _at_score(10, GOAL),
        _at_score(16, GOAL),  # the touchdown posts and leaves CIN's line behind
        _at_score(16, None),
        _at_score(16, None),
        _at_score(16, PAT),
        _at_score(17, PAT),  # the point posts, and the touchdown's row has the try's result
    ]
    pages = [_page(), _page(_untried()), _page(), _page(), _page(), _page(_touchdown(2))]
    answers = _game(rows, pages)
    pat = TryLine(
        line=_UNREADABLE,
        ball=TryBall.SCORER,
        down=TryDown.NONE,
        distance=TryYards.NONE,
        spot=TryYards.KICK,
        words=TryWords.KICK,
    )
    kick = SettledTry(kind=TryOutcome.KICK, told_by=TryTold.PLAYS, lines=((_LEFT, 1), (_ABSENT, 2), (pat, 1)))
    assert _tries(answers) == [(), (), (), (), (), (kick,)]
    assert kick.words == (
        "kick (plays) | left behind x1; absent x2; "
        "unreadable: ball scorer, down none, distance none, spot kick, words kick x1"
    )


def test_a_two_the_plays_tell() -> None:
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(16, TWO_PT), _at_score(18, TWO_PT)]
    tried = _touchdown(2, try_result=None, two_point_conv_result="success")
    answers = _game(rows, [_page(), _page(_untried()), _page(), _page(tried)])
    two = TryLine(line=_UNREADABLE, ball=TryBall.SCORER, spot=TryYards.TWO, words=TryWords.TWO)  # no down, no distance
    assert answers[-1].tries == (SettledTry(kind=TryOutcome.TWO, told_by=TryTold.PLAYS, lines=((_LEFT, 1), (two, 1))),)
    assert _tries(answers[:-1]) == [(), (), ()]


@pytest.mark.parametrize(("points", "kind"), [(1, TryOutcome.KICK), (2, TryOutcome.TWO)])
def test_with_no_result_row_the_points_posted_tell_the_kind_once_the_plays_move_on(
    points: int, kind: TryOutcome
) -> None:
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(16 + points, GOAL), _at_score(16 + points, RECEIVED)]
    answers = _game(rows, [_page(), _page(_untried()), _page(), _page(_kickoff())])
    told = SettledTry(kind=kind, told_by=TryTold.POINTS, lines=((_LEFT, 2),))  # its point's answer saw it too
    assert _tries(answers) == [(), (), (), (told,)]


def test_a_try_with_no_result_and_no_points_is_unsettled_once_the_scoreboard_moves_on_too() -> None:
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(16, RECEIVED), _at_score(16, SNAPPED)]
    answers = _game(rows, [_page(), _page(_untried()), _page(_kickoff()), _page()])
    received = TryLine(
        line=_TAKEN,
        ball=TryBall.OTHER,
        down=TryDown.GIVEN,
        distance=TryYards.NEITHER,
        spot=TryYards.NEITHER,
        words=TryWords.DOWN,
    )
    unsettled = SettledTry(kind=TryOutcome.UNSETTLED, lines=((_LEFT, 1), (received, 1)))
    # The plays had the kickoff a poll before, but its point could still post after the kickoff's line.
    assert _tries(answers) == [(), (), (), (unsettled,)]
    assert unsettled.words == (
        "unsettled | left behind x1; taken: ball other, down given, distance neither, spot neither, words down x1"
    )


def test_a_touchdown_and_its_try_posted_with_the_result_settle_at_once_with_no_line_seen() -> None:
    answers = _game([_at_score(10, GOAL), _at_score(17, GOAL)], [_page(), _page(_touchdown())])
    kick = SettledTry(kind=TryOutcome.KICK, told_by=TryTold.PLAYS)
    assert _tries(answers) == [(), (kick,)]
    assert kick.words == "kick (plays) | none"


def test_a_touchdown_row_first_seen_after_the_kickoff_s_is_still_the_try_s() -> None:
    run = _change("r90", 90, "A.Runner up the middle for 3 yards.", posteam_abbr="CIN")
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(17, GOAL), _at_score(17, RECEIVED)]
    answers = _game(rows, [_page(run), _page(), _page(_kickoff()), _page(_untried())])
    assert _tries(answers) == [
        (),
        (),
        (),
        (SettledTry(kind=TryOutcome.KICK, told_by=TryTold.POINTS, lines=((_LEFT, 1),)),),
    ]


@pytest.mark.parametrize("posted", [[16, 17], [17, 17]])
def test_a_try_the_plays_owe_before_the_scoreboard_posts_its_touchdown_is_watched_from_then(posted: list[int]) -> None:
    rows = [_at_score(10, GOAL), _at_score(10, GOAL), *(_at_score(score, GOAL) for score in posted)]
    answers = _game(rows, [_page(), _page(_untried()), _page(), _page(_touchdown(2))])
    goal = TryLine(
        line=_TAKEN,
        ball=TryBall.SCORER,
        down=TryDown.GIVEN,
        distance=TryYards.NEITHER,
        spot=TryYards.NEITHER,
        words=TryWords.DOWN,
    )
    # Posted alone or with its point, the touchdown leaves the line behind while the plays still owe its try.
    lines = ((goal, 1), (_LEFT, 1))
    assert _tries(answers) == [(), (), (), (SettledTry(kind=TryOutcome.KICK, told_by=TryTold.PLAYS, lines=lines),)]


def test_a_touchdown_taken_back_or_wiped_out_leaves_no_try() -> None:
    taken_back = _game([_at_score(10, GOAL), _at_score(16, GOAL), _at_score(10, GOAL)], [_page(), _page(_untried())])
    holding = " PENALTY on CIN-G.Guard, Offensive Holding, 10 yards, enforced at PIT 14 - No Play."
    wiped = _change("td", 100, _TD + holding, 2, play_type="passing_touchdown", touchdown=True, posteam_abbr="CIN")
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(16, GOAL), _at_score(10, GOAL)]
    wiped_out = _game(rows, [_page(), _page(_untried()), _page(wiped), _page()])
    assert _tries(taken_back) == [(), (), ()]
    assert _tries(wiped_out) == [(), (), (), ()]


def test_an_overtime_touchdown_that_ends_the_game_has_no_try() -> None:
    first_wins: dict[str, Any] = {
        "period": 5,
        "week": 11,
        "kickoff_at": "2024-11-17T18:00:00.000Z",  # a season where the first overtime touchdown wins
        "status_detail": "6:00 - OT",
    }
    rows = [_at_score(10, None, **first_wins), _at_score(16, None, **first_wins), _at_score(16, None, **first_wins)]
    answers = _game(rows, [_page(_OPENS), _page(_ot_touchdown(2, "CIN"))])
    assert _tries(answers) == [(), (), ()]


def test_another_score_settles_a_try_whose_row_never_came_by_its_points() -> None:
    rows = [
        _at_score(10, GOAL),
        _at_score(16, GOAL),
        _at_score(17, GOAL),
        _at_score(16, GOAL),  # its point taken back: the try isn't done with
        _at_score(18, GOAL),
        _at_score(18, RECEIVED, away=3),
    ]
    answers = _game(rows, [_page()])
    assert _tries(answers) == [
        (),
        (),
        (),
        (),
        (),
        (SettledTry(kind=TryOutcome.TWO, told_by=TryTold.POINTS, lines=((_LEFT, 1),)),),
    ]


def test_both_sides_scoring_at_once_or_another_touchdown_settles_the_try_owed() -> None:
    both = _game([_at_score(10, GOAL), _at_score(16, GOAL), _at_score(17, GOAL, away=3)], [_page()])
    unsettled = SettledTry(kind=TryOutcome.UNSETTLED, lines=((_LEFT, 1),))
    assert _tries(both) == [(), (), (unsettled,)]
    again = _game([_at_score(10, GOAL), _at_score(16, GOAL), _at_score(22, GOAL), _at_score(23, GOAL)], [_page()])
    assert _tries(again)[2] == (SettledTry(kind=TryOutcome.UNSETTLED, lines=((_LEFT, 1),)),)  # the first one's
    assert again[-1].tries == ()  # the second one's point posted: it waits on its row, or another score


def test_a_try_watched_without_its_row_gives_way_to_the_next_touchdown_s_row() -> None:
    rows = [
        _at_score(10, GOAL),
        _at_score(10, GOAL, away=6),  # PIT's touchdown, with no row behind it
        _at_score(10, GOAL, away=6),  # CIN's touchdown is in the plays first
        _at_score(16, GOAL, away=6),
        _at_score(17, GOAL, away=6),
    ]
    answers = _game(rows, [_page(), _page(), _page(_untried()), _page(), _page(_touchdown(2))])
    pit = SettledTry(kind=TryOutcome.UNSETTLED, lines=((_LEFT, 2),))
    cin = SettledTry(kind=TryOutcome.KICK, told_by=TryTold.PLAYS, lines=((_LEFT, 1),))
    assert _tries(answers) == [(), (), (), (pit,), (cin,)]


def test_the_final_s_last_read_settles_a_try_still_owed() -> None:
    feed = FakeFeed()
    late = {"period": 4, "clock": "0:00", "status_detail": "0:00 - 4th", "situation": GOAL}
    feed.scores = [
        _scores(_row(**late)),
        _scores(_row(**late, home_team={"abbr": "CIN", "score": 16})),
        _scores(_final_row(home_team={"abbr": "CIN", "score": 16})),
    ]
    feed.plays = [_page(), _page(_touchdown(try_result=None, quarter=4)), _page()]
    provider = _provider(feed)
    at = [T0, T0 + timedelta(seconds=10), T0 + timedelta(seconds=20), T0 + timedelta(seconds=20) + FINAL_DRAIN]
    answers = [provider.poll(GAME, _at(moment)) for moment in at]
    waived = SettledTry(kind=TryOutcome.UNSETTLED, lines=((_LEFT, 1),))  # the final's own answers aren't the try's
    assert _tries(answers) == [(), (), (), (waived,)]
    assert provider.poll(GAME, _at(at[-1] + timedelta(seconds=10))).tries == ()


def test_an_answer_given_again_carries_no_try() -> None:
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(17, GOAL), _at_score(17, GOAL, observed_at=None)]
    answers = _game(rows, [_page(), _page(_untried()), _page(_touchdown(2))])
    assert answers[2].tries != () and answers[3].rejected and answers[3].tries == ()


def test_inside_the_halftime_hold_the_answer_given_again_carries_no_try() -> None:
    feed = FakeFeed()
    halftime = {"status_detail": "Halftime", "clock": "0:00", "play_sync": {"status": "matched", "last_play_id": "td"}}
    feed.scores = [
        _scores(_row(clock="0:04", status_detail="0:04 - 2nd")),
        _scores(_row(**halftime, home_team={"abbr": "CIN", "score": 17})),
    ]
    feed.plays = [_page(_untried()), _page(_touchdown(2))]
    provider = _provider(feed)
    provider.poll(GAME, _at(T0))
    half = provider.poll(GAME, _at(T0 + timedelta(minutes=1)))
    assert half.tries != ()
    assert provider.holding(GAME, _at(T0 + timedelta(minutes=2)))
    assert provider.poll(GAME, _at(T0 + timedelta(minutes=2))).tries == ()


_SCORER_LINE = {"possession_abbr": "CIN", "down": 1, "distance": 10, "yardline_100": 4}


@pytest.mark.parametrize(
    ("situation", "seen"),
    [
        (None, _ABSENT),
        (  # the scorer's ball at the 2 with a down: worded as a two
            {"possession_abbr": "CIN", "down": 1, "distance": 2, "text": "2-PT at PIT 2", "yardline_100": 2},
            TryLine(
                line=_TAKEN,
                ball=TryBall.SCORER,
                down=TryDown.GIVEN,
                distance=TryYards.TWO,
                spot=TryYards.TWO,
                words=TryWords.TWO,
            ),
        ),
        (  # a down at the 15
            {"possession_abbr": "CIN", "down": 1, "distance": 15, "text": "1st & 15 at PIT 15", "yardline_100": 15},
            TryLine(
                line=_TAKEN,
                ball=TryBall.SCORER,
                down=TryDown.GIVEN,
                distance=TryYards.KICK,
                spot=TryYards.KICK,
                words=TryWords.DOWN,
            ),
        ),
        (  # no side of the game's, no down, a distance that isn't one, words for both kinds
            {"possession_abbr": "DAL", "down": 5, "distance": "x", "text": "Extra point or 2-pt", "yardline_100": None},
            TryLine(line=_UNREADABLE, words=TryWords.OTHER),
        ),
        (  # words of neither kind and no down; no down given
            {"possession_abbr": "CIN", "down": 0, "distance": 3, "text": "Timeout", "yardline_100": 3},
            TryLine(
                line=_UNREADABLE,
                ball=TryBall.SCORER,
                distance=TryYards.NEITHER,
                spot=TryYards.NEITHER,
                words=TryWords.OTHER,
            ),
        ),
    ],
)
def test_each_part_of_the_line_is_classed_alone(situation: Any, seen: TryLine) -> None:
    answers = _game([_at_score(16, situation), _at_score(17, situation)], [_page(_untried()), _page(_touchdown(2))])
    assert answers[1].tries == (SettledTry(kind=TryOutcome.KICK, told_by=TryTold.PLAYS, lines=((seen, 1),)),)


@pytest.mark.parametrize(
    ("words", "said"),
    [
        ("XP", TryWords.KICK),
        ("Extra Point", TryWords.KICK),
        ("kick", TryWords.KICK),
        ("Two-Point Conversion", TryWords.TWO),
        ("2 PT", TryWords.TWO),
        ("3rd and Goal at PIT 4", TryWords.DOWN),
        ("4th & inches", TryWords.DOWN),
        ("Kickoff", TryWords.OTHER),  # not a kick's word
        ("PAT or 2PT", TryWords.OTHER),
        ("   ", TryWords.NONE),
        (15, TryWords.NONE),
    ],
)
def test_the_line_s_words_say_one_kind_a_down_or_neither(words: Any, said: TryWords) -> None:
    line = {**_SCORER_LINE, "text": words}
    answers = _game([_at_score(16, line), _at_score(17, line)], [_page(_untried()), _page(_touchdown(2))])
    (settled,) = answers[1].tries
    ((seen, _),) = settled.lines
    assert seen.words is said
