"""Nothing an onlooker can see of an NFL game is news before the broadcast is: two invented streams that differ only
in what's still inside a 45 s delay give the same trace, the same pass reports, the same card and the same frames
until each difference clears it. Through the shared board's whole chain (`tests.nfl_chain`), with made-up clubs,
plays and times only."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tests.nfl_chain import GAME_ID, S, Chain, differences, invented_clubs, line

pytestmark = pytest.mark.usefixtures(invented_clubs.__name__)

DELAY = 45
FORK = 60  # where the two streams part
RELEASE = FORK + DELAY  # the fork's answer is read at once, a favorite's game being read every 10 s
END = 125

Script = Callable[[Chain, int], None]


def _opening(chain: Chain, at: int) -> None:
    feed = chain.feed
    if at == 0:
        feed.set(GAME_ID, phase="in", situation=line("AAA", 1, 10, "1st & 10", 75))
        feed.play(1, "Kickoff to the AAA end zone, touchback.", play_type="kickoff", offense="BBB")
    elif at == 20:
        feed.play(5, "A.Aaa up the middle to AAA 29 for 4 yards (B.Bbb).", yards_gained=4)
        feed.set(GAME_ID, situation=line("AAA", 2, 6, "2nd & 6", 71))


def _pair(one: Script, other: Script) -> tuple[Chain, Chain]:
    return Chain(DELAY).run(END, one), Chain(DELAY).run(END, other)


def _touchdown(chain: Chain, at: int) -> None:
    _opening(chain, at)
    if at == FORK:
        text = "A.Aab pass deep left to A.Aac for 65 yards, TOUCHDOWN."
        chain.feed.play(6, text, play_type="passing_touchdown", touchdown=True, yards_gained=65)
        chain.feed.set(GAME_ID, away_team={"abbr": "AAA", "score": 6})  # the line stands still: left behind
    elif at == FORK + 10:
        text = "A.Aab pass deep left to A.Aac for 65 yards, TOUCHDOWN. A.Aad extra point is GOOD."
        chain.feed.play(
            6,
            text,
            play_type="passing_touchdown",
            touchdown=True,
            yards_gained=65,
            revision=2,
            extra_point_result="good",
        )
        chain.feed.set(
            GAME_ID, away_team={"abbr": "AAA", "score": 7}, situation=line("BBB", None, None, "Kickoff", None)
        )


def _incomplete(chain: Chain, at: int) -> None:
    _opening(chain, at)
    if at == FORK:
        chain.feed.play(6, "A.Aab pass incomplete short right to A.Aac.", play_type="pass_incompletion")
        chain.feed.set(GAME_ID, situation=line("AAA", 3, 6, "3rd & 6", 71))
    elif at == FORK + 10:
        chain.feed.play(7, "A.Aae punts 45 yards to BBB 26, fair catch by B.Bbd.", play_type="punt")
        chain.feed.set(GAME_ID, situation=line("BBB", 1, 10, "1st & 10", 74))


def test_a_touchdown_s_field_and_try_are_told_no_sooner_than_the_field_clears_the_delay() -> None:
    scored, punted = _pair(_touchdown, _incomplete)
    assert scored.first(lambda second: "away_score=6" in second.card) == RELEASE
    assert differences(scored, punted, RELEASE) == []
    told = scored.first(lambda second: any("left behind" in each for each in second.fields))
    tried = scored.first(lambda second: second.tries != ())
    assert told is not None and told >= RELEASE and tried is not None and tried >= RELEASE + 10
    assert differences(scored, punted, END) != []


def _early(score: int) -> Script:
    def script(chain: Chain, at: int) -> None:
        _opening(chain, at)
        if at == FORK:
            written = chain.clock.now() - 8 * S  # a credible write time: the play clears 8 s before its answer
            chain.feed.play(6, "A.Aaa left end to AAA 32 for 3 yards (B.Bbc).", yards_gained=3, written=written)
            if score:  # the scoreboard is ahead of the plays: a field goal and the kickoff after it
                situation = line("BBB", 1, 10, "1st & 10", 75)
                chain.feed.set(GAME_ID, away_team={"abbr": "AAA", "score": score}, situation=situation)
            else:
                chain.feed.set(GAME_ID, situation=line("AAA", 3, 3, "3rd & 3", 68))

    return script


def test_a_play_cleared_early_captions_nothing_until_its_answer_s_field_clears_too() -> None:
    level, ahead = _pair(_early(0), _early(3))
    assert level.first(lambda second: "down=3" in second.card) == RELEASE
    assert ahead.first(lambda second: "away_score=3" in second.card) == RELEASE
    assert differences(level, ahead, RELEASE) == []
    captioned = level.first(lambda second: "3 YARD RUN" in second.texts)
    assert captioned is None or captioned >= RELEASE


def _late(touchdown: bool) -> Script:
    def script(chain: Chain, at: int) -> None:
        _opening(chain, at)
        if at == FORK:
            if touchdown:
                text = "B.Bbe 12 yard run, TOUCHDOWN."
                chain.feed.play(
                    3, text, play_type="rushing_touchdown", touchdown=True, offense="BBB", yards_gained=12, latest=False
                )
            else:
                chain.feed.play(3, "B.Bbe 2 yard run (A.Aaf).", offense="BBB", yards_gained=2, latest=False)
            chain.feed.play(6, "A.Aaa right guard to AAA 31 for 2 yards (B.Bbb).", yards_gained=2)
            chain.feed.set(GAME_ID, situation=line("AAA", 3, 4, "3rd & 4", 69))

    return script


def test_a_late_play_s_label_is_told_with_its_answer_once_that_clears_the_delay() -> None:
    major, routine = _pair(_late(True), _late(False))
    assert differences(major, routine, RELEASE) == []
    told = major.first(lambda second: any("late play: major play #3" in each for each in second.warnings))
    assert told is not None and told >= RELEASE


def _whistle(over: bool) -> Script:
    def script(chain: Chain, at: int) -> None:
        _opening(chain, at)
        if at == 40:
            chain.feed.set(GAME_ID, away_team={"abbr": "AAA", "score": 7}, period=4, clock="00:20")
        elif at == FORK and over:
            chain.feed.set(GAME_ID, phase="post", status_detail="Final", clock="00:00", situation={})
            chain.feed.play(6, "END GAME", play_type="end_of_game", offense=None)
        elif at == FORK:
            chain.feed.play(6, "A.Aaa kneels to AAA 28 for -1 yards.", yards_gained=-1)
            chain.feed.set(GAME_ID, clock="00:00", situation=line("AAA", 3, 7, "3rd & 7", 72))

    return script


def test_the_final_whistle_reads_as_one_more_snap_until_the_final_clears_the_delay() -> None:
    final, kneel = _pair(_whistle(True), _whistle(False))
    assert final.first(lambda second: "FINAL" in second.texts) == RELEASE
    assert differences(final, kneel, RELEASE) == []
