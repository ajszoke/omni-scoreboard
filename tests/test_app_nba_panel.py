"""The NBA live card's bottom panel: a play alone holds its turn (with its players' lines for its second half), two
or more run 6 s each with no count drawn on any board, a timeout, a ruling or a foul-out holds a whole turn, the stat
rotation in its order (the stat panels alone through a timeout, the line score alone without the players' lines), the
duel without a player who fouled out (once their foul-out has had its turn, and never mid-showing) until the final,
every change on the card's own half boundaries, a turnover that never holds up another play, and a caption that no
confirmed frame carried by its latest start is dropped, never shown late."""

from __future__ import annotations

import dataclasses
import re
from datetime import timedelta

import pytest

from omni.app.nba_panel import (
    BREAKS,
    BottomPanelQueue,
    PanelPolicy,
    PanelView,
    QueuedCaption,
    StatPanel,
    at_break,
    filler,
    whole_turn,
)
from omni.cards.basketball import (
    BlankPanel,
    BottomPanel,
    BoxLine,
    CaptionPanel,
    LineScorePanel,
    PlayerLinesPanel,
    TeamBoxPanel,
)
from omni.core.clock import MonotonicTime
from omni.core.enum import HomeAway, PanelProfile
from omni.domain.basketball import BasketballPhase, BySide, PlayerLine
from omni.events.basketball import (
    BasketballCaption,
    ChallengeWon,
    FieldGoalMade,
    FoulOut,
    PersonalFoul,
    ShotValue,
    TimeoutTaken,
    Turnover,
)
from omni.panels.geometry import geometry_for
from omni.renderers.canvas import DrawOp, RecordingCanvas
from omni.renderers.context import RenderContext
from omni.renderers.live_basketball import LiveBasketballRenderer
from tests.basketball_fixtures import T, game_card, live, player, side

A, H = HomeAway.AWAY, HomeAway.HOME
S = timedelta(seconds=1)
T0 = MonotonicTime(1000.0)
_AWAY = tuple(player(f"A.Away{n}", 10 - n, n, n + 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1) for n in range(3))
_HOME = tuple(player(f"H.Home{n}", 5 - n, n, n + 2, 0, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0) for n in range(7))
LINES: BySide[tuple[PlayerLine, ...]] = BySide(_AWAY, _HOME)
PLAY = PanelView(live=True, timeout=False, lines=LINES, shown=T0 + 3600 * S)


def _basket(n: int) -> FieldGoalMade:
    return FieldGoalMade(side=A, shooter=f"A.Shooter{n}", value=ShotValue.TWO)


def _queued(caption: BasketballCaption, release: MonotonicTime, order: int = 1, **changes: object) -> QueuedCaption:
    start, end = PanelPolicy().bounds(caption)
    fields: dict[str, object] = {
        "order": order,
        "caption": caption,
        "seen": release,
        "release": release,
        "latest_start": release + start,
        "hard_end": release + end,
    }
    fields.update(changes)
    return QueuedCaption(**fields)  # type: ignore[arg-type]


class _Card:
    """A card's turn on the board, frame by frame: each frame drawn shows the panel's bottom, and is confirmed."""

    def __init__(self, panel: BottomPanelQueue | None = None) -> None:
        self.panel = panel if panel is not None else BottomPanelQueue()
        self.occurrence = 0
        self.shown: list[tuple[float, BottomPanel]] = []

    def up(self) -> None:
        self.occurrence += 1

    def frame(self, at: MonotonicTime, view: PanelView = PLAY) -> BottomPanel:
        """A refresh and a confirmed frame at ``at``: the frame shows what the refresh chose."""
        bottom = self.panel.bottom(at, view)
        self.panel.shown(self.occurrence, at, bottom)
        self.shown.append((at.since(T0).total_seconds(), bottom))
        return bottom

    def run(self, start: float, end: float, view: PanelView = PLAY, every: float = 1.0) -> list[tuple[float, str]]:
        """Frames every ``every`` seconds; each change of the panel, as when and a word for it."""
        changes: list[tuple[float, str]] = []
        last: str | None = None
        at = start
        while at < end:
            word = _word(self.frame(T0 + at * S, view))
            if word != last:
                changes.append((at, word))
            last = word
            at += every
        return changes


_DIVIDER_Y = {PanelProfile.QUAD_128X64: 40, PanelProfile.STACK_64X64: 50}  # blank rows; the single has no panel


def _drawn(bottom: BottomPanel, profile: PanelProfile, at: float) -> list[DrawOp]:
    """A live card carrying ``bottom``, drawn on ``profile`` ``at`` seconds into its turn."""
    payload = live(
        side(58, 4, False, (26, 25, 7)), side(68, 5, True, (26, 33, 9)), 3, 3670, home_win=None, bottom=bottom
    )
    width, height = geometry_for(profile).size
    canvas = RecordingCanvas(width, height)
    LiveBasketballRenderer().render(game_card(payload), RenderContext(profile=profile, now=T + at * S), canvas)
    return canvas.ops


def _word(bottom: BottomPanel) -> str:
    if isinstance(bottom, CaptionPanel):
        return getattr(bottom.caption, "shooter", type(bottom.caption).__name__)
    if isinstance(bottom, PlayerLinesPanel):
        return f"players {bottom.rank}"
    if isinstance(bottom, BlankPanel):
        return "blank"
    if isinstance(bottom, TeamBoxPanel):
        return "team box" if bottom.line is BoxLine.FIRST else "team box 2"
    return "line score"


# --- the rotation ------------------------------------------------------------------------------------------------


def test_with_no_play_waiting_the_rotation_runs_a_turn_each_in_its_order_and_walks_the_players_down() -> None:
    card = _Card()
    card.up()
    assert card.run(0, 120) == [
        (0, "line score"),
        (12, "team box"),
        (24, "team box 2"),
        (36, "players 0"),
        (48, "line score"),
        (60, "team box"),
        (72, "team box 2"),
        (84, "players 1"),
        (96, "line score"),
        (108, "team box"),
    ]


def test_the_players_panel_walks_no_deeper_than_its_policy_or_the_longer_roster() -> None:
    card = _Card(BottomPanelQueue(PanelPolicy(player_ranks=2)))
    card.up()
    ranks = [word for _, word in card.run(0, 12 * 12) if word.startswith("players")]
    assert ranks == ["players 0", "players 1", "players 0"]
    short = _Card(BottomPanelQueue(PanelPolicy(player_ranks=9)))
    short.up()
    view = PanelView(live=True, timeout=False, lines=BySide(_AWAY, _AWAY[:2]), shown=PLAY.shown)
    assert [word for _, word in short.run(0, 12 * 20, view) if word.startswith("players")] == [
        "players 0",
        "players 1",
        "players 2",
        "players 0",
        "players 1",
    ]


def _players(card: _Card, start: float, end: float, view: PanelView = PLAY) -> list[str]:
    return [word for _, word in card.run(start, end, view) if word.startswith("players")]


def _view(lines: BySide[tuple[PlayerLine, ...]], *, live: bool = True) -> PanelView:
    return PanelView(live=live, timeout=False, lines=lines, shown=PLAY.shown)


def _scored(side: HomeAway) -> BySide[tuple[PlayerLine, ...]]:
    """The lines after a basket that moved one of ``side``'s players' plus-minus, the last of them, by two."""
    team = LINES[side]
    moved = (*team[:-1], dataclasses.replace(team[-1], plus_minus=team[-1].plus_minus + 2))
    return BySide(moved, LINES.home) if side is A else BySide(LINES.away, moved)


@pytest.mark.parametrize("live", [True, False], ids=["in-play", "at-a-break"])
@pytest.mark.parametrize("side", [A, H], ids=["away", "home"])
def test_the_duel_walks_down_while_no_plus_minus_changes_and_starts_over_once_one_does(
    side: HomeAway, live: bool
) -> None:
    card = _Card()
    card.up()
    held = _view(LINES, live=live)
    assert _players(card, 0, 96, held) == ["players 0", "players 1"]  # each showing the next rank, the values held
    # Either team's change starts it over at the first, then it walks on from there while the new values hold.
    assert _players(card, 96, 240, _view(_scored(side), live=live)) == ["players 0", "players 1", "players 2"]


def test_a_player_new_to_the_lines_has_no_plus_minus_that_changed() -> None:
    card = _Card()
    card.up()
    assert _players(card, 0, 96) == ["players 0", "players 1"]
    newcomer = dataclasses.replace(_AWAY[0], name="A.Newcomer", plus_minus=0)
    assert _players(card, 96, 144, _view(BySide((*_AWAY, newcomer), _HOME))) == ["players 2"]


def test_a_change_while_the_duel_is_up_starts_the_next_showing_over() -> None:
    """The values a showing is measured against are the ones it went up with, not the ones it ended on."""
    card = _Card()
    card.up()
    assert _players(card, 0, 90) == ["players 0", "players 1"]  # the second showing went up at 84, and runs on
    assert _players(card, 90, 144, _view(_scored(H))) == ["players 1", "players 0"]


def _fouled_out(line: PlayerLine, fouls: int = 6) -> PlayerLine:
    return dataclasses.replace(line, fouls=fouls)


# The away team's player with the largest plus-minus has fouled out: his line reads six fouls.
_OUT = BySide((_fouled_out(_AWAY[0]), *_AWAY[1:]), _HOME)


def _duel(card: _Card, start: float, end: float, view: PanelView) -> list[tuple[int, str | None]]:
    """Each showing of the players' panel from ``start`` to ``end``: its rank and the away player it shows."""
    first = len(card.shown)
    card.run(start, end, view)
    showings: list[tuple[int, str | None]] = []
    previous: BottomPanel | None = card.shown[first - 1][1] if first else None
    for _, bottom in card.shown[first:]:
        if isinstance(bottom, PlayerLinesPanel) and not isinstance(previous, PlayerLinesPanel):
            away = bottom.players.away
            showings.append((bottom.rank, away.name if away is not None else None))
        previous = bottom
    return showings


@pytest.mark.parametrize("live", [True, False], ids=["in-play", "at-a-break"])
def test_a_player_who_fouled_out_with_no_foul_out_on_its_way_is_out_of_the_duel_from_its_first_showing(
    live: bool,
) -> None:
    """A board that began watching after the foul: his line says so, and no caption will."""
    card = _Card()
    card.up()
    view = _view(_OUT, live=live)
    assert _duel(card, 0, 48 * 5, view) == [(0, "A.Away1"), (1, "A.Away2"), (2, None), (3, None), (4, None)]


_FOUL_OUT = FoulOut(side=A, player="A.Away0")


def test_a_player_stays_in_the_duel_until_his_foul_out_takes_the_panel() -> None:
    card = _Card()
    card.up()
    # The rotation from 0 s: the line score, the box score's two lines, then the players.
    assert _duel(card, 0, 48, PLAY) == [(0, "A.Away0")]
    card.panel.offer(_queued(_FOUL_OUT, T0 + 48 * S))
    assert card.run(48, 108, _view(_OUT)) == [
        (48, "FoulOut"),  # a whole turn
        (60, "line score"),
        (72, "team box"),
        (84, "team box 2"),
        (96, "players 0"),  # without him: the duel starts over, the players below him a rank up
    ]
    assert _duel(card, 108, 156, _view(_OUT)) == [(1, "A.Away2")]


def test_a_foul_out_waiting_through_a_break_keeps_its_player_in_the_duel_until_it_is_dropped() -> None:
    card = _Card()
    card.up()
    card.run(0, 24, _view(_OUT, live=False))  # the line score and the box score's first line: no showing yet
    # A break shows no caption: it waits, to its latest start at 144 s, through three showings of the duel.
    card.panel.offer(_queued(_FOUL_OUT, T0 + 24 * S))
    assert _duel(card, 24, 144, _view(_OUT, live=False)) == [(0, "A.Away0"), (1, "A.Away1"), (2, "A.Away2")]
    assert _duel(card, 144, 192, _view(_OUT, live=False)) == [(0, "A.Away1")]  # dropped: it has had its turn
    assert [missed.caption for missed in card.panel.missed()] == [_FOUL_OUT]


def test_a_foul_out_still_on_its_way_to_the_panel_keeps_its_player_in_the_duel() -> None:
    """Told and inside the delay, or held by the deriver with an and-one's basket, while his lines show the foul."""
    card = _Card()
    card.up()
    due = dataclasses.replace(_view(_OUT), foul_outs_due=frozenset({_FOUL_OUT}))
    assert _duel(card, 0, 48, due) == [(0, "A.Away0")]
    other = dataclasses.replace(_view(_OUT), foul_outs_due=frozenset({FoulOut(side=H, player="A.Away0")}))
    assert _duel(card, 48, 96, other) == [(0, "A.Away1")]  # another's: he's out, and the duel starts over


def _away_shown(card: _Card, since: float) -> set[PlayerLine | None]:
    """The away players the players' panel showed from ``since`` on."""
    return {bottom.players.away for at, bottom in card.shown if at >= since and isinstance(bottom, PlayerLinesPanel)}


def test_a_players_showing_keeps_its_players_the_exclusion_starts_at_the_next_one() -> None:
    card = _Card()
    card.up()
    card.run(0, 36, PLAY)
    assert card.run(36, 42, PLAY) == [(36, "players 0")]
    assert _away_shown(card, 36) == {_AWAY[0]}
    card.run(42, 48, _view(_OUT))  # his sixth foul's lines, with no foul-out on its way: no swap mid-showing
    assert _away_shown(card, 42) == {_OUT.away[0]}
    assert _duel(card, 48, 96, _view(_OUT)) == [(0, "A.Away1")]


def test_a_teammate_sharing_a_fouled_out_players_short_name_stays_in_the_duel() -> None:
    twin = dataclasses.replace(_AWAY[2], name="A.Away0")
    card = _Card()
    card.up()
    assert _duel(card, 0, 48 * 3, _view(BySide((*_OUT.away[:2], twin), _HOME))) == [
        (0, "A.Away1"),
        (1, "A.Away0"),
        (2, None),
    ]


def test_the_final_s_duel_ranks_every_player_and_the_team_box_counts_a_fouled_out_one_all_game() -> None:
    final = PanelView(live=False, timeout=False, lines=_OUT, shown=None, final=True)
    card = _Card()
    card.up()
    assert _duel(card, 0, 48 * 3, final) == [(0, "A.Away0"), (1, "A.Away1"), (2, "A.Away2")]
    live = _Card()
    live.up()
    live.run(0, 36, _view(_OUT))
    assert {bottom for at, bottom in live.shown if 12 <= at < 24} == {TeamBoxPanel.of(_OUT.away, _OUT.home)}
    second = TeamBoxPanel.of(_OUT.away, _OUT.home, BoxLine.SECOND)  # his six fouls among the team's
    assert {bottom for at, bottom in live.shown if 24 <= at < 36} == {second}


def test_a_fouled_out_player_no_longer_counts_toward_the_longer_roster() -> None:
    card = _Card(BottomPanelQueue(PanelPolicy(player_ranks=9)))
    card.up()
    lines = BySide((_fouled_out(_AWAY[0]), *_AWAY[1:]), _AWAY[:2])
    assert [rank for rank, _ in _duel(card, 0, 48 * 4, _view(lines))] == [0, 1, 0, 1]


def test_a_correction_back_to_five_fouls_puts_the_player_back_in_the_duel() -> None:
    card = _Card()
    card.up()
    assert _duel(card, 0, 48, _view(_OUT)) == [(0, "A.Away1")]
    corrected = BySide((_fouled_out(_AWAY[0], 5), *_AWAY[1:]), _HOME)
    # Back in the lines with no plus-minus changed, he takes his place in the order as the duel walks on.
    assert _duel(card, 48, 48 * 5, _view(corrected)) == [(1, "A.Away1"), (2, "A.Away2"), (3, None), (4, None)]
    assert _duel(card, 48 * 5, 48 * 6, _view(corrected)) == [(0, "A.Away0")]


def test_through_a_timeout_the_stat_panels_rotate_and_without_lines_the_line_score_is_all() -> None:
    timeout = PanelView(live=True, timeout=True, lines=LINES, shown=PLAY.shown)
    card = _Card()
    card.up()
    assert card.run(0, 72, timeout) == [
        (0, "team box"),
        (12, "team box 2"),
        (24, "players 0"),
        (36, "team box"),
        (48, "team box 2"),
        (60, "players 1"),
    ]
    slate = PanelView(live=True, timeout=False, lines=None, shown=PLAY.shown)
    alone = _Card()
    alone.up()
    assert alone.run(0, 48, slate) == [(0, "line score")]


@pytest.mark.parametrize("line", list(BoxLine))
def test_a_box_score_whose_lines_go_away_mid_turn_shows_the_line_score(line: BoxLine) -> None:
    card = _Card()
    card.up()
    start = 12 if line is BoxLine.FIRST else 24
    card.run(0, start)  # the line score's turn, and the first line's before the second
    assert card.frame(T0 + start * S) == TeamBoxPanel.of(LINES.away, LINES.home, line)
    assert isinstance(
        card.frame(T0 + (start + 1) * S, PanelView(live=True, timeout=False, lines=None, shown=None)), LineScorePanel
    )


def test_the_rotation_picks_up_where_it_left_off_on_the_card_s_next_turn() -> None:
    card = _Card()
    card.up()
    card.run(0, 12)  # its first turn: the line score
    card.panel.off_air()
    card.panel.bottom(T0 + 30 * S, PLAY)  # off the board, the line score's turn ran out
    card.up()
    assert card.run(40, 52) == [(40, "team box")]


# --- the play queue --------------------------------------------------------------------------------------------


def test_one_play_holds_a_whole_turn() -> None:
    card = _Card()
    card.panel.offer(_queued(_basket(1), T0))
    card.up()
    assert card.run(0, 24) == [(0, "A.Shooter1"), (12, "line score")]


def _shooter(n: int) -> PlayerLine:
    return player(f"A.Shooter{n}", 2, 3, 5, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)


def test_a_play_holding_a_whole_turn_carries_its_players_lines_and_one_in_a_run_none() -> None:
    card = _Card()
    card.panel.offer(_queued(_basket(1), T0, players=(_shooter(1),)))
    card.up()
    alone = card.frame(T0)
    assert isinstance(alone, CaptionPanel) and alone.players == (_shooter(1),)
    run = _Card()
    for n in (1, 2):
        run.panel.offer(_queued(_basket(n), T0, order=n, players=(_shooter(n),)))
    run.up()
    first = run.frame(T0)
    assert isinstance(first, CaptionPanel) and first.caption == _basket(1) and first.players == ()


def test_a_run_of_plays_shows_6_s_each_and_no_caption_on_any_profile_draws_a_count_or_a_divider() -> None:
    card = _Card()
    for n in (1, 2):
        card.panel.offer(_queued(_basket(n), T0, order=n))
    card.up()
    assert card.run(0, 3) == [(0, "A.Shooter1")]
    for n in (3, 4):  # two more arrive during the first, and join the run
        card.panel.offer(_queued(_basket(n), T0 + 3 * S, order=n))
    assert card.run(3, 36) == [
        (3, "A.Shooter1"),  # the frame after they arrive: the first is still up
        (6, "A.Shooter2"),
        (12, "A.Shooter3"),
        (18, "A.Shooter4"),
        (24, "line score"),
    ]
    captions = [(at, bottom) for at, bottom in card.shown if isinstance(bottom, CaptionPanel)]
    assert len(captions) == 24
    for profile in PanelProfile:
        for at, bottom in captions:
            ops = _drawn(bottom, profile, at)
            assert not [op.text for op in ops if op.op == "text" and re.fullmatch(r"\d+/\d+", op.text)]
            assert not [op for op in ops if op.op == "fill_rect" and op.y == _DIVIDER_Y.get(profile)]


def test_a_timeout_and_a_ruling_hold_a_whole_turn_even_in_a_run() -> None:
    card = _Card()
    card.panel.offer(_queued(_basket(1), T0, order=1))
    card.panel.offer(_queued(TimeoutTaken(side=H, left=5), T0, order=2))
    card.panel.offer(_queued(ChallengeWon(side=H), T0, order=3))
    card.up()
    assert card.run(0, 36) == [
        (0, "A.Shooter1"),
        (6, "TimeoutTaken"),
        (18, "ChallengeWon"),
        (30, "line score"),
    ]
    assert whole_turn(TimeoutTaken(side=H, left=5)) and not whole_turn(_basket(1))


def test_a_foul_out_holds_a_whole_turn_even_in_a_run_and_carries_the_players_line_for_its_second_half() -> None:
    fouled_out = dataclasses.replace(_shooter(2), fouls=6)
    out = FoulOut(side=A, player=fouled_out.name)
    card = _Card()
    card.panel.offer(_queued(_basket(1), T0, order=1))
    card.panel.offer(_queued(out, T0, order=2, players=(fouled_out,)))
    card.panel.offer(_queued(_basket(3), T0, order=3))
    card.up()
    assert card.run(0, 36) == [(0, "A.Shooter1"), (6, "FoulOut"), (18, "A.Shooter3"), (24, "line score")]
    assert {bottom for at, bottom in card.shown if 6 <= at < 18} == {CaptionPanel(caption=out, players=(fouled_out,))}
    assert whole_turn(out) and not whole_turn(PersonalFoul(side=A, player=fouled_out.name, count=5))


_TURNOVER = Turnover(side=H, player="H.Home1")


def test_a_turnover_with_a_play_waiting_behind_it_is_set_aside_and_said_so() -> None:
    card = _Card()
    turnover = _queued(_TURNOVER, T0, order=1)
    card.panel.offer(turnover)
    card.panel.offer(_queued(_basket(1), T0, order=2))
    card.up()
    assert card.run(0, 24) == [(0, "A.Shooter1"), (12, "line score")]
    assert card.panel.set_aside() == [turnover] and card.panel.set_aside() == []
    assert filler(_TURNOVER) and not filler(_basket(1)) and not whole_turn(_TURNOVER)


def test_a_turnover_alone_holds_its_turn_and_gives_way_to_a_play_at_the_next_half_boundary() -> None:
    alone = _Card()
    alone.panel.offer(_queued(_TURNOVER, T0))
    alone.up()
    assert alone.run(0, 24) == [(0, "Turnover"), (12, "line score")]
    card = _Card()
    card.panel.offer(_queued(_TURNOVER, T0))
    card.up()
    changes = card.run(0, 4)
    card.panel.offer(_queued(_basket(1), T0 + 4 * S, order=2))
    changes += card.run(4, 5)
    assert card.panel.next_change(T0 + 5 * S, PLAY) == T0 + 6 * S  # seen at 4 s, in its first half: at 6 s
    changes += card.run(5, 20)
    assert changes == [(0, "Turnover"), (4, "Turnover"), (5, "Turnover"), (6, "A.Shooter1"), (18, "line score")]
    assert card.panel.set_aside() == []


def test_a_lone_play_whose_run_partner_cant_go_up_holds_a_whole_turn() -> None:
    card = _Card()
    card.panel.offer(_queued(_basket(1), T0, order=1))
    card.panel.offer(_queued(_basket(2), T0, order=2, after=T0 + 99999 * S))  # its slate never catches up
    card.up()
    assert card.run(0, 24) == [(0, "A.Shooter1"), (12, "line score")]  # the second can't go up beside this score


def test_a_stat_panel_gives_way_to_a_play_at_the_first_half_boundary_after_it_has_had_a_half() -> None:
    card = _Card()
    card.up()
    card.run(0, 3)  # the line score went up at 0
    card.panel.offer(_queued(_basket(1), T0 + 3 * S))
    assert card.panel.next_change(T0 + 3 * S, PLAY) == T0 + 12 * S  # not seen waiting yet
    changes = card.run(3, 5)
    assert card.panel.next_change(T0 + 5 * S, PLAY) == T0 + 6 * S  # seen at 3 s, in its first half: at 6 s
    changes += card.run(5, 15)
    assert changes == [(3, "line score"), (5, "line score"), (6, "A.Shooter1")]
    late = _Card()
    late.up()
    late.run(0, 7)
    late.panel.offer(_queued(_basket(1), T0 + 7 * S))
    late.run(7, 8)
    assert late.panel.next_change(T0 + 8 * S, PLAY) == T0 + 12 * S  # seen in its second half: at its end


@pytest.mark.parametrize("phase", list(BasketballPhase), ids=lambda phase: phase.value)
def test_every_break_goes_through_one_rule_play_on_only_while_live(phase: BasketballPhase) -> None:
    breaks = {BasketballPhase.END_OF_PERIOD, BasketballPhase.HALFTIME, BasketballPhase.FINAL}
    assert at_break(phase) is (phase in breaks) and BREAKS == breaks  # a period's end covers Q1, Q3, regulation, OT
    view = PanelView.of(phase, timeout=False, lines=LINES, shown=None)
    final = phase is BasketballPhase.FINAL
    assert view == PanelView(live=not at_break(phase), timeout=False, lines=LINES, shown=None, final=final)


def test_a_play_cut_by_a_break_or_past_its_hard_end_goes_and_the_rotation_takes_over() -> None:
    card = _Card()
    card.panel.offer(_queued(_basket(1), T0))
    card.up()
    card.frame(T0)
    end = PanelView(live=False, timeout=False, lines=LINES, shown=PLAY.shown)
    assert isinstance(card.frame(T0 + 2 * S, end), LineScorePanel)
    hard = _Card()
    hard.panel.offer(_queued(_basket(2), T0, hard_end=T0 + 5 * S))  # a policy whose hard end comes this soon
    hard.up()
    assert hard.run(0, 8) == [(0, "A.Shooter2"), (5, "line score")]


def test_a_caption_waits_for_a_slate_read_no_older_than_the_lines_that_told_it() -> None:
    card = _Card()
    card.panel.offer(_queued(_basket(1), T0, after=T0 + 5 * S))
    card.up()
    old = PanelView(live=True, timeout=False, lines=LINES, shown=T0 + 4 * S)
    assert card.run(0, 12, old) == [(0, "line score")]
    none = PanelView(live=True, timeout=False, lines=LINES, shown=None)
    assert card.run(12, 13, none) == [(12, "team box")]
    assert card.run(18, 25) == [(18, "team box"), (24, "A.Shooter1")]  # first seen waiting at 18 s


def test_the_second_box_line_gives_way_to_a_waiting_play_as_the_first_does() -> None:
    card = _Card()
    card.up()
    assert card.run(0, 25) == [(0, "line score"), (12, "team box"), (24, "team box 2")]
    card.panel.offer(_queued(_basket(1), T0 + 26 * S))
    assert card.run(25, 49) == [(25, "team box 2"), (30, "A.Shooter1"), (42, "players 0")]  # it had its half


# --- a stale play blanked ---------------------------------------------------------------------------------------


def test_the_caption_up_is_the_one_a_frame_carries_and_none_for_a_stat_panel() -> None:
    card = _Card()
    assert card.panel.up() is None
    card.up()
    card.frame(T0)
    assert card.panel.up() is None  # the line score
    foul = _queued(PersonalFoul(side=A, player="A.Fouler", count=2), T0 + 3 * S)
    card.panel.offer(foul)
    card.run(3, 13)
    assert card.panel.up() is foul


def test_a_stale_caption_comes_off_at_once_blank_to_the_half_s_end_then_the_play_behind_it_goes_up_whole() -> None:
    card = _Card()
    card.panel.offer(_queued(PersonalFoul(side=A, player="A.Fouler", count=2), T0))
    card.panel.offer(_queued(Turnover(side=A, player="A.Loser"), T0, order=2))
    card.up()
    assert card.run(0, 8) == [(0, "PersonalFoul"), (6, "Turnover")]  # a run
    card.panel.blank(T0 + 8 * S)
    basket = _queued(_basket(1), T0 + 9 * S, order=3)
    card.panel.offer(basket)
    assert card.run(8, 30) == [(8, "blank"), (12, "A.Shooter1"), (24, "line score")]  # its own whole turn


def test_with_no_play_behind_it_a_blank_gives_way_to_the_rotation_at_the_half_s_end() -> None:
    card = _Card()
    card.panel.offer(_queued(PersonalFoul(side=A, player="A.Fouler", count=2), T0))
    card.up()
    card.run(0, 3)
    card.panel.blank(T0 + 3 * S)
    assert card.panel.next_change(T0 + 3 * S, PLAY) == T0 + 6 * S
    assert card.run(3, 12) == [(3, "blank"), (6, "line score")]


def test_only_a_caption_a_frame_started_is_blanked() -> None:
    stat = _Card()
    stat.up()
    stat.frame(T0)
    stat.panel.blank(T0 + S)
    assert isinstance(stat.frame(T0 + S), LineScorePanel)
    waiting = _Card()
    waiting.panel.offer(_queued(_basket(1), T0))
    waiting.up()
    assert isinstance(waiting.panel.bottom(T0, PLAY), CaptionPanel)  # proposed, no frame yet
    waiting.panel.blank(T0)
    assert isinstance(waiting.frame(T0), CaptionPanel)
    nothing = BottomPanelQueue()
    nothing.blank(T0)
    assert nothing.up() is None


def test_a_blank_never_outlasts_play_or_the_card_s_turn() -> None:
    card = _Card()
    card.panel.offer(_queued(PersonalFoul(side=A, player="A.Fouler", count=2), T0))
    card.up()
    card.frame(T0)
    card.panel.blank(T0 + S)
    assert isinstance(card.frame(T0 + S), BlankPanel)
    end = PanelView(live=False, timeout=False, lines=LINES, shown=PLAY.shown)
    assert isinstance(card.frame(T0 + 2 * S, end), LineScorePanel)  # the break: no blank beside it
    again = _Card()
    again.panel.offer(_queued(PersonalFoul(side=A, player="A.Fouler", count=2), T0))
    again.up()
    again.frame(T0)
    again.panel.blank(T0 + S)
    again.frame(T0 + S)
    again.panel.off_air()
    again.up()  # the card's next turn: the blank went with the last one
    assert again.run(20, 21) == [(20, "line score")]
    soon = _Card()
    soon.panel.offer(_queued(PersonalFoul(side=A, player="A.Fouler", count=2), T0))
    soon.up()
    soon.frame(T0)
    soon.panel.blank(T0 + S)
    soon.up()  # its next turn at once, inside the blank's half: the blank doesn't start again with it
    assert soon.run(2, 4) == [(2, "blank"), (3, "line score")]


# --- staging -------------------------------------------------------------------------------------------------


def test_a_caption_no_confirmed_frame_carried_by_its_latest_start_is_dropped_and_said_so() -> None:
    panel = BottomPanelQueue()
    waiting = _queued(_basket(1), T0)
    panel.offer(waiting)
    panel.bottom(T0, PLAY)  # proposed, but the card isn't up
    assert panel.next_change(T0, PLAY) == T0 + 60 * S
    assert isinstance(panel.bottom(T0 + 60 * S, PLAY), LineScorePanel)
    assert panel.missed() == [waiting] and panel.missed() == []


def test_a_frame_carrying_a_caption_past_its_latest_start_starts_nothing() -> None:
    panel = BottomPanelQueue()
    panel.offer(_queued(_basket(1), T0))
    bottom = panel.bottom(T0 + 59 * S, PLAY)
    panel.shown(1, T0 + 60 * S, bottom)  # confirmed a second too late
    assert isinstance(panel.bottom(T0 + 61 * S, PLAY), LineScorePanel)
    assert len(panel.missed()) == 1


def test_a_frame_of_another_panel_starts_nothing_and_a_slot_up_holds_through_later_frames() -> None:
    panel = BottomPanelQueue()
    panel.offer(_queued(_basket(1), T0))
    panel.bottom(T0, PLAY)
    panel.shown(1, T0, LineScorePanel())  # a frame drawn before the caption was chosen
    panel.shown(1, T0 + S, panel.bottom(T0 + S, PLAY))
    panel.shown(1, T0 + 2 * S, panel.bottom(T0 + 2 * S, PLAY))
    assert isinstance(panel.bottom(T0 + 3 * S, PLAY), CaptionPanel)


def test_the_card_leaving_mid_slot_ends_its_run_and_its_next_turn_starts_the_slot_up_afresh() -> None:
    card = _Card()
    for n in (1, 2, 3):
        card.panel.offer(_queued(_basket(n), T0, order=n))
    card.up()
    card.run(0, 7)  # 1/3, then 2/3 at 6 s
    card.panel.off_air()  # another card's frame
    assert card.panel.next_change(T0 + 8 * S, PLAY) == T0 + 60 * S  # off the board: only the latest starts
    card.panel.bottom(T0 + 20 * S, PLAY)  # a refresh while it's off: 2/3 ran out, the third is next
    card.up()
    assert card.run(24, 37) == [(24, "A.Shooter3"), (36, "line score")]  # alone now, a whole turn


def test_a_host_s_gap_clears_the_waiting_and_the_slot_up_but_keeps_the_rotation_s_place() -> None:
    card = _Card()
    card.up()
    card.run(0, 13)  # the line score's turn, then the team box's
    card.panel.offer(_queued(_basket(1), T0 + 13 * S))
    card.panel.reset()
    assert card.panel.next_change(T0 + 13 * S, PLAY) is None
    card.up()
    assert card.run(14, 15) == [(14, "team box")]


def test_while_the_card_is_up_the_panel_wakes_at_its_slot_s_end_and_with_nothing_up_never() -> None:
    card = _Card()
    assert card.panel.next_change(T0, PLAY) is None
    card.up()
    card.frame(T0)
    assert card.panel.next_change(T0 + S, PLAY) == T0 + 12 * S
    fresh = BottomPanelQueue()
    fresh.bottom(T0, PLAY)
    fresh.shown(1, T0, LineScorePanel())
    fresh.bottom(T0 + 13 * S, PLAY)  # the next slot is proposed, not yet shown: it would start in this half
    assert fresh.next_change(T0 + 13 * S, PLAY) == T0 + 24 * S


def test_each_slot_knows_its_own_frames() -> None:
    panel = BottomPanelQueue()
    panel.bottom(T0, PLAY)
    panel.shown(1, T0, PlayerLinesPanel.ranked(0, _AWAY, _HOME))  # not the line score proposed
    assert panel.next_change(T0, PLAY) == T0 + 12 * S  # still proposed: as if it started now


def test_the_policy_s_bounds_and_the_rotation_s_order() -> None:
    policy = PanelPolicy()
    assert policy.bounds(_basket(1)) == (60 * S, 90 * S)
    assert policy.bounds(PersonalFoul(side=A, player="A.B", count=1)) == (60 * S, 90 * S)
    assert policy.bounds(TimeoutTaken(side=A, left=3)) == (120 * S, 150 * S)
    assert policy.bounds(FoulOut(side=A, player="A.B")) == (120 * S, 150 * S)
    assert [panel.following for panel in StatPanel] == [
        StatPanel.TEAM_BOX,
        StatPanel.TEAM_BOX_SECOND,
        StatPanel.PLAYER_LINES,
        StatPanel.LINE_SCORE,
    ]
    assert BottomPanelQueue(policy).policy is policy


def test_the_card_back_before_its_slot_ran_out_starts_that_slot_afresh() -> None:
    card = _Card()
    card.panel.offer(_queued(_basket(1), T0))
    card.up()
    card.frame(T0)
    card.panel.off_air()
    card.up()
    assert card.run(4, 17) == [(4, "A.Shooter1"), (16, "line score")]  # its whole turn again, from 4 s
