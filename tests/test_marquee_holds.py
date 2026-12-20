"""Every marquee holds at its head before it moves, on the panel, through the shared board as it runs.

The board's loop draws at its frame rate through a display that shows each frame a moment after it's sent and
confirms it a moment later (`tests.marquee_holds`), on the user's policy and scroll speed, its favorite's card often
up turn after turn as one presentation while what's under the score changes:

- the committed NBA night, the Lakers the favorite, twenty minutes of it, and on the quad through a display ten times
  as slow too: the bottom panel rotates through a player panel, the line score, a caption, then the same players again;
- a synthetic NFL game, the Panthers' and alone on the board: a sack's words, then its two players, then its words
  again, every 6 s, and the strip's panels between plays.

Every line too long for its lane shows at its head and holds there for the style's hold before it moves, the lines
that come back to their lanes among them; and every marquee runs off the lane clock, none off the wall clock.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from omni.core.enum import PanelProfile
from tests.marquee_holds import SCROLL, Hold, ShownFrame, holds, nba_night, nfl_game

_FROM, _UNTIL = timedelta(minutes=150), timedelta(minutes=170)  # deep in the night: players' lines on the move
_SLOW = timedelta(milliseconds=150)


def _night(profile: PanelProfile, link: timedelta | None = None) -> list[ShownFrame]:
    if link is None:
        return nba_night(profile, watch_from=_FROM, watch_until=_UNTIL)
    return nba_night(profile, watch_from=_FROM, watch_until=_UNTIL, there=link, back=link)


def _assert_held(frames: list[ShownFrame]) -> list[Hold]:
    """Each line held at its head for the whole hold before it moved, every marquee on the lane clock; the lines."""
    assert sum(frame.unclocked for frame in frames) == 0
    found = holds(frames)
    assert [hold for hold in found if hold.early()] == []
    moved = [hold.seconds for hold in found if hold.seconds is not None]
    assert not found or min(moved) >= SCROLL.hold_s
    return found


@pytest.mark.parametrize(
    ("profile", "link"),
    [
        (PanelProfile.QUAD_128X64, None),
        (PanelProfile.QUAD_128X64, _SLOW),
        (PanelProfile.STACK_64X64, None),
    ],
)
def test_on_the_nba_night_every_line_holds_at_its_head_before_it_moves_those_back_in_their_lanes_too(
    profile: PanelProfile, link: timedelta | None
) -> None:
    found = _assert_held(_night(profile, link))
    # A floor, so the checks above aren't vacuous: lines held, some of them back in their lanes. The stack's lanes are
    # wide enough for most lines, so only a few come back there, and how many depends on the panel's rotation.
    assert len(found) > 20 and len([hold for hold in found if hold.again]) >= 3


def test_the_single_has_no_panel_so_nothing_scrolls_on_an_nba_card() -> None:
    assert _assert_held(_night(PanelProfile.SINGLE_64X32)) == []


def test_on_an_nfl_game_a_play_s_words_back_after_its_players_hold_at_their_head_again() -> None:
    found = _assert_held(nfl_game(PanelProfile.QUAD_128X64))
    words = [hold for hold in found if hold.lane == (0, 55, 128, "5x7") and hold.text.startswith("(Shotgun)")]
    assert len(words) > 5 and all(hold.again for hold in words[1:])  # every 12 s, after the players' 6 s


@pytest.mark.parametrize("profile", [PanelProfile.STACK_64X64, PanelProfile.SINGLE_64X32])
def test_an_nfl_card_without_the_strip_has_nothing_to_scroll(profile: PanelProfile) -> None:
    assert _assert_held(nfl_game(profile)) == []
