"""What an NFL field rests on after a score: the scoreboard's down line, held as left behind or taken, read without its
spot, and what the plays infer in the down's place or beside it: a kickoff (or one set aside once the scoreboard has
put the ball in play), a touchdown's try, the receiver's 1st and 10 after the kick, or a spot from the kick's words.

Every row and play is synthetic: CIN (home) and PIT (away), the second quarter, a poll every ten seconds with the play
feed read each time, one page a poll.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from omni.core.enum import HomeAway
from omni.domain.football import SetPiece
from omni.domain.football_basis import (
    FieldBasis,
    KickoffReason,
    LineBasis,
    LineGap,
    PlaysBasis,
    ScorePosting,
    TryKind,
)
from omni.providers.nflmeta import NflLiveSnapshot, PlayFeedPace
from tests.test_nflmeta import GAME, T0, FakeFeed, _at, _change, _page, _provider, _row, _scores

# CIN's ball, goal to go: the line a CIN score leaves behind.
GOAL = {"possession_abbr": "CIN", "down": 1, "distance": 4, "text": "1st & Goal at PIT 4", "yardline_100": 4}
# PIT's ball after the kickoff, and after its first snap.
RECEIVED = {"possession_abbr": "PIT", "down": 1, "distance": 10, "text": "1st & 10 at PIT 35", "yardline_100": 65}
SNAPPED = {"possession_abbr": "PIT", "down": 2, "distance": 6, "text": "2nd & 6 at PIT 39", "yardline_100": 61}
# PIT's ball where NFLMeta can't parse a spot from the line's words: the down and distance still come.
NO_SPOT = {"possession_abbr": "PIT", "down": 1, "distance": 10, "text": "1st & 10 at 50", "yardline_100": None}
# Lines without a spot: PIT's after a 1st and 10 has already been posted, PIT's after a snap, and CIN's.
LATER_NO_SPOT = {"possession_abbr": "PIT", "down": 1, "distance": 10, "text": "1st & 10 at 41", "yardline_100": None}
SNAPPED_NO_SPOT = {"possession_abbr": "PIT", "down": 2, "distance": 6, "text": "2nd & 6 at 50", "yardline_100": None}
CIN_NO_SPOT = {"possession_abbr": "CIN", "down": 1, "distance": 10, "text": "1st & 10 at 48", "yardline_100": None}
# CIN kept the ball: an onside kick it recovered.
ONSIDE = {"possession_abbr": "CIN", "down": 1, "distance": 10, "text": "1st & 10 at CIN 48", "yardline_100": 52}

_TD = "A.Passer pass short left to B.Catcher for 4 yards, TOUCHDOWN."
_KICK = "C.Kicker kicks 65 yards from CIN 35 to PIT 0. D.Returner to PIT 30 for 30 yards (E.Tackler)."
_FLAG = " PENALTY on CIN-F.Gunner, Unnecessary Roughness, 15 yards, enforced at PIT 30."
_WIPED = (
    "C.Kicker kicks 65 yards from CIN 35 to PIT 0."
    " PENALTY on CIN-F.Gunner, Offside on Free Kick, 5 yards, enforced at CIN 35 - No Play."
)


def _touchdown(revision: int = 1, *, try_result: str | None = "good", offense: str = "CIN", **play: Any) -> Any:
    words = _TD + (" C.Kicker extra point is GOOD." if try_result == "good" else "")
    kind = play.pop("play_type", "passing_touchdown")
    tried = {"extra_point_result": try_result} if try_result is not None else {}
    return _change("td", 100, words, revision, play_type=kind, touchdown=True, posteam_abbr=offense, **tried, **play)


def _kickoff(words: str = _KICK, number: int = 101, **play: Any) -> Any:
    return _change(f"k{number}", number, words, play_type="kickoff", posteam_abbr="PIT", **play)


def _at_score(home: int, situation: Any, *, away: int = 0, **changes: Any) -> dict[str, Any]:
    return _row(
        situation=situation,
        home_team={"abbr": "CIN", "score": home},
        away_team={"abbr": "PIT", "score": away},
        **changes,
    )


def _game(rows: list[dict[str, Any]], pages: list[Any]) -> list[NflLiveSnapshot]:
    """Each row's answer, one poll a row, the play feed read at every poll: the n-th read gets the n-th page."""
    feed = FakeFeed()
    feed.scores = [_scores(row) for row in rows]
    feed.plays = pages
    provider = _provider(feed, play_feed=PlayFeedPace.EVERY_POLL)
    return [provider.poll(GAME, _at(T0 + timedelta(seconds=10 * n))) for n in range(len(rows))]


def _basis(snapshot: NflLiveSnapshot) -> FieldBasis:
    assert snapshot.basis is not None
    return snapshot.basis


def _down(snapshot: NflLiveSnapshot) -> tuple[Any, ...]:
    state = snapshot.state
    assert state is not None
    return state.possession, state.down, state.distance, state.yards_to_goal, state.set_piece


_LEFT = FieldBasis(line=LineBasis.LEFT_BEHIND, left_by=ScorePosting.TOUCHDOWN)
_KICKING = FieldBasis(
    line=LineBasis.LEFT_BEHIND, left_by=ScorePosting.TOUCHDOWN, plays=PlaysBasis.KICKOFF, why=KickoffReason.SCORE
)
_TAKEN = FieldBasis(line=LineBasis.TAKEN)


def test_a_try_that_posts_after_the_kickoffs_line_leaves_that_line_standing() -> None:
    """H1: the touchdown leaves its line behind; the kickoff's line comes; then the try's point posts with it."""
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(16, RECEIVED), _at_score(17, RECEIVED)]
    pages = [_page(), _page(_touchdown(try_result=None)), _page(_touchdown(2)), _page()]
    before, scored, received, tried = _game(rows, pages)
    assert _down(before)[1] == 1 and _basis(before) == _TAKEN
    assert _down(scored) == (HomeAway.HOME, None, None, None, SetPiece.TRY)  # left behind; the try is next
    assert _basis(scored) == replace(_LEFT, plays=PlaysBasis.TRY, why=TryKind.UNKNOWN)
    assert _down(received) == (HomeAway.AWAY, 1, 10, 65, None)
    assert _down(tried) == (HomeAway.AWAY, 1, 10, 65, None)  # not a kickoff over PIT's real 1st & 10
    assert _basis(tried) == _TAKEN


@pytest.mark.parametrize("points", [1, 2])
def test_the_line_a_touchdown_left_behind_stays_so_through_its_try(points: int) -> None:
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(16 + points, GOAL), _at_score(16 + points, RECEIVED)]
    pages = [_page(), _page(_touchdown()), _page()]
    _, scored, tried, received = _game(rows, pages)
    for held in (scored, tried):
        assert _down(held) == (HomeAway.HOME, None, None, 65, SetPiece.KICKOFF)  # never CIN's 1st & Goal
        assert _basis(held) == _KICKING
    assert _down(received)[:2] == (HomeAway.AWAY, 1) and _basis(received) == _TAKEN


def test_a_score_and_its_try_posted_together_leave_the_line_behind() -> None:
    rows = [_at_score(10, GOAL), _at_score(17, GOAL)]
    _, scored = _game(rows, [_page(), _page(_touchdown())])
    assert _basis(scored) == FieldBasis(
        line=LineBasis.LEFT_BEHIND,
        left_by=ScorePosting.TOUCHDOWN_AND_TRY,
        plays=PlaysBasis.KICKOFF,
        why=KickoffReason.SCORE,
    )


def test_a_line_whose_words_stood_still_while_its_down_moved_is_taken() -> None:
    moved = {**GOAL, "possession_abbr": "PIT", "down": 1, "distance": 10, "yardline_100": None}
    rows = [_at_score(10, GOAL), _at_score(17, moved)]
    _, scored = _game(rows, [_page(), _page(_touchdown())])
    assert _down(scored) == (HomeAway.AWAY, 1, 10, None, None)
    assert _basis(scored) == FieldBasis(line=LineBasis.TAKEN, gaps=(LineGap.SPOT,))


def test_a_try_owed_past_the_receivers_first_snap_is_a_score_of_its_own() -> None:
    """A missed try posts nothing: a two for the same side once PIT has snapped is a safety, and leaves PIT's line
    behind. While the kickoff's line still stands, the same two would read as the try."""
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(16, RECEIVED), _at_score(16, SNAPPED)]
    rows.append(_at_score(18, SNAPPED))
    safety = _change("s", 103, "G.Runner tackled in the end zone, SAFETY.", play_type="safety", posteam_abbr="PIT")
    pages = [_page(), _page(_touchdown(try_result="failed")), _page(_kickoff()), _page(), _page(safety)]
    *_, two = _game(rows, pages)
    assert _down(two) == (HomeAway.AWAY, None, None, 80, SetPiece.KICKOFF)  # PIT free-kicks from its 20
    assert _basis(two) == FieldBasis(
        line=LineBasis.LEFT_BEHIND, left_by=ScorePosting.TWO_POINTS, plays=PlaysBasis.KICKOFF, why=KickoffReason.SAFETY
    )
    early = _game(rows[:3] + [_at_score(18, RECEIVED)], pages[:3] + [_page()])[-1]
    assert _down(early)[:2] == (HomeAway.AWAY, 1) and _basis(early) == _TAKEN


@pytest.mark.parametrize(
    ("kickoff", "spot", "plays"),
    [(None, None, None), (_kickoff(_KICK + _FLAG, penalty=True), 55, PlaysBasis.SPOT_FROM_KICK)],
    ids=["before the kickoff lands", "after a kickoff with a flag"],
)
def test_a_down_line_without_its_spot_is_taken(kickoff: Any, spot: int | None, plays: PlaysBasis | None) -> None:
    """H4: NFLMeta nulls the spot when it can't parse it from the line's words; the down and distance still stand,
    before the kickoff's play lands (no KICKOFF over them) and after (no blank field), when the kick's words fill
    the spot alone: returned to PIT's 30, and 15 yards on CIN."""
    rows = [_at_score(10, GOAL), _at_score(17, GOAL), _at_score(17, NO_SPOT)]
    pages = [_page(), _page(_touchdown()), _page(kickoff) if kickoff is not None else _page()]
    *_, received = _game(rows, pages)
    assert _down(received) == (HomeAway.AWAY, 1, 10, spot, None)
    assert _basis(received) == FieldBasis(line=LineBasis.TAKEN, gaps=(LineGap.SPOT,), plays=plays)


@pytest.mark.parametrize(
    ("situation", "gaps"),
    [
        ({**RECEIVED, "possession_abbr": "DAL"}, (LineGap.POSSESSION,)),
        ({**RECEIVED, "down": 0, "yardline_100": 0}, (LineGap.SPOT, LineGap.DOWN)),
        ({**RECEIVED, "distance": None}, (LineGap.DISTANCE,)),
    ],
)
def test_an_unreadable_line_names_each_check_it_failed(situation: Any, gaps: tuple[LineGap, ...]) -> None:
    rows = [_at_score(10, GOAL), _at_score(17, GOAL), _at_score(17, situation)]
    *_, unread = _game(rows, [_page(), _page(_touchdown())])
    assert _down(unread)[1:] == (None, None, 65, SetPiece.KICKOFF)  # the kickoff the plays still call for
    assert _basis(unread) == FieldBasis(
        line=LineBasis.UNREADABLE, gaps=gaps, plays=PlaysBasis.KICKOFF, why=KickoffReason.SCORE
    )


def test_once_the_receiver_has_a_down_the_kickoff_never_returns_for_that_score() -> None:
    """The plays still call for the kickoff, but the scoreboard has put PIT's ball in play: a line it then loses
    shows no down, not the kickoff again."""
    rows = [_at_score(10, GOAL), _at_score(17, GOAL), _at_score(17, RECEIVED), _at_score(17, None)]
    *_, lost = _game(rows, [_page(), _page(_touchdown())])
    assert _down(lost) == (None, None, None, None, None)
    assert _basis(lost) == FieldBasis(
        line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF_SET_ASIDE, why=KickoffReason.SCORE
    )


def test_a_wiped_out_kickoff_after_the_receivers_down_is_no_rekick() -> None:
    """H2: the kickoff's words read "No Play", but the scoreboard gave PIT the ball: no re-kick shows when the line
    is then left behind or lost."""
    rows = [_at_score(10, GOAL), _at_score(17, GOAL), _at_score(17, RECEIVED), _at_score(17, None)]
    pages = [_page(), _page(_touchdown()), _page(), _page(_kickoff(_WIPED, penalty=True))]
    *_, wiped = _game(rows, pages)
    assert _down(wiped)[4] is None
    assert _basis(wiped) == FieldBasis(
        line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF_SET_ASIDE, why=KickoffReason.REKICK
    )


def test_a_rekick_that_really_happens_shows_from_where_the_penalty_moves_it() -> None:
    rows = [_at_score(10, GOAL), _at_score(17, GOAL), _at_score(17, None)]
    pages = [_page(), _page(_touchdown()), _page(_kickoff(_WIPED, penalty=True))]
    *_, again = _game(rows, pages)
    assert _down(again) == (HomeAway.HOME, None, None, 70, SetPiece.KICKOFF)  # five yards back, from CIN's 30
    assert _basis(again) == FieldBasis(line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF, why=KickoffReason.REKICK)


def test_the_next_score_opens_its_own_kickoff() -> None:
    rows = [_at_score(10, GOAL), _at_score(17, GOAL), _at_score(17, RECEIVED), _at_score(20, RECEIVED)]
    goal = _change("fg", 102, "C.Kicker 30 yard field goal is GOOD.", play_type="field_goal", posteam_abbr="CIN")
    pages = [
        _page(),
        _page(_touchdown()),
        _page(_kickoff()),
        _page({**goal, "play": {**goal["play"], "field_goal_result": "made"}}),
    ]
    *_, kicked = _game(rows, pages)
    assert _down(kicked)[4] is SetPiece.KICKOFF  # PIT's down was for the touchdown's kickoff, not this one
    assert _basis(kicked) == FieldBasis(
        line=LineBasis.LEFT_BEHIND, left_by=ScorePosting.FIELD_GOAL, plays=PlaysBasis.KICKOFF, why=KickoffReason.SCORE
    )


def test_an_onside_recovery_keeps_the_kickers_line_through_a_late_try() -> None:
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(16, ONSIDE), _at_score(17, ONSIDE)]
    pages = [_page(), _page(_touchdown(try_result=None)), _page(_touchdown(2)), _page()]
    *_, recovered, tried = _game(rows, pages)
    for kept in (recovered, tried):
        assert _down(kept) == (HomeAway.HOME, 1, 10, 52, None)
        assert _basis(kept) == _TAKEN


def test_a_defensive_touchdown_leaves_the_victims_line_behind_and_takes_its_next_one() -> None:
    """PIT's pick six: CIN had the ball, and receives after it. CIN's old line is held; its new one stands through
    the late try, and the kickoff doesn't come back once it's lost."""
    attack = {"possession_abbr": "CIN", "down": 3, "distance": 7, "text": "3rd & 7 at PIT 30", "yardline_100": 30}
    received = {"possession_abbr": "CIN", "down": 1, "distance": 10, "text": "1st & 10 at CIN 35", "yardline_100": 65}
    rows = [_at_score(10, attack), _at_score(10, attack, away=6), _at_score(10, received, away=6)]
    rows += [_at_score(10, received, away=7), _at_score(10, None, away=7)]
    pick = _touchdown(play_type="interception_return_touchdown", interception=True)  # the row names CIN, who threw it
    pages = [_page(), _page(pick)]
    _, scored, kicked, tried, lost = _game(rows, pages)
    assert _down(scored) == (HomeAway.AWAY, None, None, 65, SetPiece.KICKOFF)  # PIT kicks
    assert _basis(scored) == _KICKING
    assert _down(kicked)[:2] == _down(tried)[:2] == (HomeAway.HOME, 1)
    assert _basis(tried) == _TAKEN
    assert _basis(lost) == FieldBasis(
        line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF_SET_ASIDE, why=KickoffReason.SCORE
    )


def test_a_safetys_free_kick_gives_way_to_the_receivers_line() -> None:
    backed_up = {"possession_abbr": "PIT", "down": 2, "distance": 10, "text": "2nd & 10 at PIT 1", "yardline_100": 99}
    rows = [_at_score(10, backed_up), _at_score(12, backed_up), _at_score(12, ONSIDE), _at_score(12, None)]
    safety = _change("s", 100, "G.Runner tackled in the end zone, SAFETY.", play_type="safety", posteam_abbr="PIT")
    _, scored, received, lost = _game(rows, [_page(), _page(safety)])
    assert _down(scored) == (HomeAway.AWAY, None, None, 80, SetPiece.KICKOFF)
    assert _basis(scored) == FieldBasis(
        line=LineBasis.LEFT_BEHIND, left_by=ScorePosting.TWO_POINTS, plays=PlaysBasis.KICKOFF, why=KickoffReason.SAFETY
    )
    assert _down(received)[:2] == (HomeAway.HOME, 1)
    assert _basis(lost) == FieldBasis(
        line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF_SET_ASIDE, why=KickoffReason.SAFETY
    )


def test_overtimes_toss_kickoff_gives_way_to_either_sides_down_in_overtime_alone() -> None:
    late = {**RECEIVED, "text": "1st & 10 at PIT 35 late"}
    rows = [_at_score(17, late, away=17, period=4, status_detail="0:30 - 4th")]
    rows += [_at_score(17, None, away=17, period=5, status_detail="10:00 - OT")]
    rows += [_at_score(17, RECEIVED, away=17, period=5, status_detail="9:55 - OT")]
    rows += [_at_score(17, None, away=17, period=5, status_detail="9:50 - OT")]
    _, toss, received, lost = _game(rows, [_page()])
    assert _down(toss) == (None, None, None, None, SetPiece.KICKOFF)  # regulation's downs don't count
    assert _basis(toss) == FieldBasis(line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF, why=KickoffReason.TOSS)
    assert _basis(received) == _TAKEN
    assert _basis(lost) == FieldBasis(line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF_SET_ASIDE, why=KickoffReason.TOSS)


def test_the_second_halfs_kickoff_is_the_halfs() -> None:
    opening = _change("k1", 1, _KICK, play_type="kickoff", quarter=1, posteam_abbr="PIT")
    rows = [_at_score(10, None, period=3, status_detail="15:00 - 3rd")]
    (opened,) = _game(rows, [_page(opening)])
    assert _down(opened) == (HomeAway.AWAY, None, None, 65, SetPiece.KICKOFF)  # PIT received the first half's
    assert _basis(opened) == FieldBasis(line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF, why=KickoffReason.HALF)


def test_breaks_and_unusual_score_changes_have_their_own_basis() -> None:
    rows = [_at_score(10, GOAL), _at_score(7, GOAL), _at_score(7, None, status_detail="Halftime", clock="0:00")]
    _, taken_back, half = _game(rows, [_page()])
    assert _basis(taken_back) == FieldBasis(line=LineBasis.LEFT_BEHIND, left_by=ScorePosting.UNUSUAL)
    assert _basis(half) == FieldBasis(line=LineBasis.BREAK)


def test_a_slate_answer_carries_its_lines_basis() -> None:
    feed = FakeFeed()
    feed.scores = [_scores(_at_score(10, NO_SPOT), _at_score(10, None, game_id=7), _row(game_id=8, phase="pre"))]
    slate = _provider(feed).day_list()
    assert [snapshot.basis for snapshot in slate.snapshots] == [
        FieldBasis(line=LineBasis.TAKEN, gaps=(LineGap.SPOT,)),
        FieldBasis(line=LineBasis.ABSENT),
        None,
    ]


@pytest.mark.parametrize(("line", "spot"), [(RECEIVED, 65), (NO_SPOT, None)], ids=["placed", "without its spot"])
def test_a_try_the_plays_still_owe_gives_way_to_the_receivers_line(line: dict[str, Any], spot: int | None) -> None:
    """The plays trail the scoreboard: they have the touchdown but not yet its try, while the scoreboard has posted
    the point and PIT's ball. PIT's line stands, with or without its spot, and no kick has landed to give one."""
    rows = [_at_score(10, GOAL), _at_score(16, GOAL), _at_score(17, line)]
    pages = [_page(), _page(_touchdown(try_result=None)), _page()]
    _, scored, received = _game(rows, pages)
    assert _down(scored) == (HomeAway.HOME, None, None, None, SetPiece.TRY)
    assert _down(received) == (HomeAway.AWAY, 1, 10, spot, None)
    assert _basis(received) == FieldBasis(line=LineBasis.TAKEN, gaps=() if spot is not None else (LineGap.SPOT,))


@pytest.mark.parametrize(
    ("line", "basis"),
    [
        (None, FieldBasis(line=LineBasis.ABSENT, plays=PlaysBasis.AFTER_KICKOFF)),
        (
            GOAL,
            FieldBasis(
                line=LineBasis.LEFT_BEHIND, left_by=ScorePosting.TOUCHDOWN_AND_TRY, plays=PlaysBasis.AFTER_KICKOFF
            ),
        ),
    ],
    ids=["absent", "left behind"],
)
def test_with_no_line_of_its_own_the_receiver_gets_the_kicks_first_and_ten(
    line: dict[str, Any] | None, basis: FieldBasis
) -> None:
    rows = [_at_score(10, GOAL), _at_score(17, GOAL), _at_score(17, line)]
    *_, kicked = _game(rows, [_page(), _page(_touchdown()), _page(_kickoff())])
    assert _down(kicked) == (HomeAway.AWAY, 1, 10, 70, None)  # returned to PIT's 30
    assert _basis(kicked) == basis


@pytest.mark.parametrize(
    ("lines", "pages"),
    [
        ([RECEIVED, LATER_NO_SPOT], [_page(_touchdown()), _page(_kickoff()), _page()]),
        ([SNAPPED_NO_SPOT], [_page(_touchdown()), _page(_kickoff())]),
        ([CIN_NO_SPOT], [_page(_touchdown()), _page(_kickoff())]),
        ([NO_SPOT], [_page(_touchdown()), _page(_kickoff("C.Kicker kicks 65 yards from CIN 35 to PIT 0."))]),
    ],
    ids=[
        "PIT's first line was the kick's",
        "a snap since the kick",
        "the kick gave PIT the ball",
        "the kick's words place nothing",
    ],
)
def test_a_kicks_spot_fills_only_the_line_of_its_own_next_snap(lines: list[dict[str, Any]], pages: list[Any]) -> None:
    rows = [_at_score(10, GOAL), _at_score(17, GOAL)] + [_at_score(17, line) for line in lines]
    *_, last = _game(rows, [_page(), *pages])
    assert _down(last)[3] is None
    assert _basis(last).plays is None and _basis(last).gaps == (LineGap.SPOT,)


def test_a_kicks_spot_waits_while_the_scoreboard_shows_points_no_play_explains() -> None:
    """The newest kick in the plays may be an earlier one: a score the plays haven't caught up with came after it."""
    rows = [_at_score(10, GOAL), _at_score(17, NO_SPOT)]
    _, scored = _game(rows, [_page(_kickoff()), _page()])
    assert _down(scored) == (HomeAway.AWAY, 1, 10, None, None)
    assert _basis(scored) == FieldBasis(line=LineBasis.TAKEN, gaps=(LineGap.SPOT,))


@pytest.mark.parametrize(
    ("basis", "words"),
    [
        (_TAKEN, "taken"),
        (FieldBasis(line=LineBasis.TAKEN, gaps=(LineGap.SPOT,)), "taken (no spot)"),
        (FieldBasis(line=LineBasis.UNREADABLE, gaps=(LineGap.SPOT, LineGap.DOWN)), "unreadable (no spot, no down)"),
        (_KICKING, "left behind (touchdown) | kickoff (score)"),
        (
            FieldBasis(line=LineBasis.ABSENT, plays=PlaysBasis.KICKOFF_SET_ASIDE, why=KickoffReason.REKICK),
            "absent | kickoff set aside (rekick)",
        ),
        (
            FieldBasis(line=LineBasis.TAKEN, gaps=(LineGap.SPOT,), plays=PlaysBasis.SPOT_FROM_KICK),
            "taken (no spot) | spot from kick",
        ),
        (replace(_LEFT, plays=PlaysBasis.TRY, why=TryKind.TWO), "left behind (touchdown) | try (two)"),
        (FieldBasis(line=LineBasis.ABSENT, plays=PlaysBasis.AFTER_KICKOFF), "absent | after kickoff"),
    ],
)
def test_a_basis_says_itself_in_typed_words(basis: FieldBasis, words: str) -> None:
    assert basis.words == words
