"""The NFL live card's strip while no caption is up: which panel it shows, and for how long.

The rotation is fed what the pipeline would feed it: the panels a game's numbers vouch for, and the display's word that
a frame carried one, in which of the card's turns on the board.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest

from omni.app.nfl_strip import StripRotation
from omni.cards.football import LiveFootballCardPayload, StripPanel, strip_panels
from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway
from omni.domain.basketball import BySide
from omni.domain.football import FootballGameState, FootballInterval
from omni.domain.football_box import FootballBox, PlayerGameLine, TeamGameStats
from omni.domain.football_records import FootballRecord

NEXT, LINE, TEAMS, PASSERS, RECENT = StripPanel
ALL = (LINE, TEAMS, PASSERS, RECENT)


def at(seconds: float) -> MonotonicTime:
    return MonotonicTime(seconds)


def test_each_panel_holds_a_whole_turn_from_its_first_confirmed_frame_then_gives_way_to_the_next() -> None:
    strip = StripRotation()
    assert strip.turn == timedelta(seconds=12)
    assert strip.panel(at(0), ALL) is LINE
    assert strip.next_change(at(0)) is None  # not shown yet: its turn hasn't started
    assert strip.panel(at(30), ALL) is LINE  # however long it waits for the board
    strip.shown(1, at(31), LINE)
    strip.shown(1, at(32), LINE)  # a later frame starts nothing
    assert strip.next_change(at(31)) == at(43)
    assert strip.panel(at(42.9), ALL) is LINE
    assert strip.panel(at(43), ALL) is TEAMS
    assert strip.next_change(at(43)) is None
    strip.shown(1, at(43), TEAMS)
    for panel, start in ((PASSERS, 55), (RECENT, 67), (LINE, 79)):  # round to the first
        assert strip.panel(at(start), ALL) is panel
        strip.shown(1, at(start), panel)


def test_a_caption_leaves_the_panel_s_turn_running() -> None:
    strip = StripRotation()
    strip.panel(at(0), ALL)
    strip.shown(1, at(0), LINE)
    strip.shown(1, at(4), None)  # a caption took the strip
    assert strip.panel(at(8), ALL) is LINE  # back to the panel, its turn still running
    assert strip.panel(at(14), ALL) is TEAMS  # or the next, once it's over


def test_a_panel_cut_short_by_the_card_s_leaving_starts_again_if_the_card_is_back_within_its_turn() -> None:
    strip = StripRotation()
    strip.panel(at(0), ALL)
    strip.shown(1, at(0), LINE)
    strip.shown(2, at(8), LINE)  # the card left at 4 s and came back at 8 s: the panel starts again
    assert strip.panel(at(8), ALL) is LINE and strip.next_change(at(8)) == at(20)
    late = StripRotation()
    late.panel(at(0), ALL)
    late.shown(1, at(0), LINE)
    late.shown(2, at(30), None)  # back once its turn's time had passed, as NBA's: it gives way
    assert late.panel(at(30), ALL) is TEAMS


def test_the_rotation_follows_the_panels_the_numbers_vouch_for() -> None:
    strip = StripRotation()
    assert strip.panel(at(0), ()) is None
    assert strip.panel(at(0), (LINE,)) is LINE
    strip.shown(1, at(0), LINE)
    assert strip.panel(at(12), (LINE,)) is LINE  # alone, it starts again
    strip.shown(1, at(12), LINE)
    assert strip.panel(at(13), (TEAMS, RECENT)) is TEAMS  # the panel up is no longer vouched for
    strip.shown(1, at(13), TEAMS)
    assert strip.panel(at(25), (LINE, RECENT)) is RECENT  # picks up after the one it was on
    assert strip.panel(at(26), (NEXT, LINE)) is NEXT  # round to the first


def test_a_host_s_gap_forgets_the_panel_s_start_and_the_card_s_turn_but_keeps_the_place() -> None:
    strip = StripRotation()
    strip.panel(at(0), ALL)
    strip.shown(1, at(0), LINE)
    strip.reset()
    assert strip.next_change(at(1)) is None
    assert strip.panel(at(100), ALL) is LINE
    strip.shown(1, at(100), LINE)  # the same turn's number starts it afresh
    assert strip.next_change(at(100)) == at(112)


def test_a_turn_must_be_positive() -> None:
    with pytest.raises(ValueError):
        StripRotation(timedelta(0))


# --- which panels a strip may show --------------------------------------------------------------------------------


def _state(
    interval: FootballInterval | None = None,
    *,
    period: int = 2,
    clock_seconds: int = 0,
    receiving: HomeAway | None = None,
) -> FootballGameState:
    return FootballGameState(
        period=period,
        clock_seconds=clock_seconds,
        away_score=7,
        home_score=3,
        interval=interval,
        receiving=receiving,
    )


_LINE = PlayerGameLine(name="A.Passer", side=HomeAway.AWAY, completions=3, attempts=5, passing_yards=40)
FULL = FootballBox(
    line_score=BySide((7, 0), (0, 3)),
    teams=BySide(TeamGameStats(), TeamGameStats()),
    passers=BySide(_LINE, None),
    recent=(_LINE,),
)


def test_a_strip_shows_what_s_next_at_a_break_then_whatever_the_numbers_vouch_for() -> None:
    assert strip_panels(_state(period=2, clock_seconds=300), FULL) == ALL
    assert strip_panels(_state(period=2, clock_seconds=300), None) == ()
    assert strip_panels(_state(period=2, clock_seconds=300), FootballBox(recent=(_LINE,))) == (RECENT,)
    halftime = _state(FootballInterval.HALFTIME, receiving=HomeAway.HOME)
    assert strip_panels(halftime, FULL) == (NEXT, *ALL)
    assert strip_panels(_state(FootballInterval.HALFTIME), FULL) == ALL  # no receiver known: nothing to say
    tied = FootballGameState(
        period=4, clock_seconds=0, away_score=3, home_score=3, interval=FootballInterval.END_OF_QUARTER
    )
    assert strip_panels(tied, None) == (NEXT,)  # overtime's coin toss


def _break(interval: FootballInterval, period: int, away: int = 7, home: int = 3) -> FootballGameState:
    return FootballGameState(period=period, clock_seconds=0, away_score=away, home_score=home, interval=interval)


@pytest.mark.parametrize(
    ("state", "panels"),
    [
        pytest.param(_state(period=3, clock_seconds=300), ALL, id="between plays"),
        pytest.param(_break(FootballInterval.END_OF_QUARTER, 1), ALL, id="end of Q1"),
        pytest.param(_state(FootballInterval.HALFTIME, receiving=HomeAway.HOME), (NEXT, *ALL), id="halftime"),
        pytest.param(_break(FootballInterval.END_OF_QUARTER, 3), ALL, id="end of Q3"),
        pytest.param(_break(FootballInterval.END_OF_QUARTER, 4, 10, 10), (NEXT, *ALL), id="end of regulation"),
        pytest.param(_break(FootballInterval.END_OF_QUARTER, 5, 13, 13), ALL, id="overtime intermission"),
        pytest.param(_break(FootballInterval.FINAL, 4), ALL, id="final"),
        pytest.param(_break(FootballInterval.FINAL, 5, 16, 13), ALL, id="final in overtime"),
    ],
)
def test_every_state_s_strip_turns_through_the_same_panels_what_s_next_first_at_a_break_a_kickoff_ends(
    state: FootballGameState, panels: tuple[StripPanel, ...]
) -> None:
    assert strip_panels(state, FULL) == panels


def test_a_card_can_t_carry_a_panel_its_numbers_don_t_vouch_for() -> None:
    state = _state(period=2, clock_seconds=300)
    assert LiveFootballCardPayload(state=state, box=FULL, panel=PASSERS).panel is PASSERS
    with pytest.raises(ValueError, match="passers"):
        LiveFootballCardPayload(state=state, box=FootballBox(recent=(_LINE,)), panel=PASSERS)


# --- the final's records ---------------------------------------------------------------------------------------------


def test_only_a_final_s_card_carries_the_clubs_records() -> None:
    records = BySide(FootballRecord(wins=7, losses=5), None)
    final = FootballGameState(period=4, clock_seconds=0, away_score=17, home_score=10, interval=FootballInterval.FINAL)
    assert LiveFootballCardPayload(state=final, records=records).records == records
    for interval in (None, FootballInterval.HALFTIME, FootballInterval.END_OF_QUARTER):
        with pytest.raises(ValueError, match="only at the final"):
            LiveFootballCardPayload(state=dataclasses.replace(final, interval=interval), records=records)
