"""The board session: one card at a time from the queue, held by its dwell from its first committed frame."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from omni.cards.attention import AttentionMode, AttentionPolicy
from omni.cards.base import CardPriority, ScoreboardCard
from omni.cards.baseball import LiveBaseballCardPayload
from omni.cards.factory import CardFactory
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import DisplayPriority, GameStatus, League, PanelProfile
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.time import DurationSeconds
from omni.domain.baseball import BaseballBaseState, BaseballCount, BaseballGameState, InningPhase
from omni.domain.contest import TeamGame
from omni.panels.geometry import geometry_for
from omni.providers.mlb_teams import MlbTeamRegistry
from omni.queue.scheduler import InterleavedCardQueue, SelectionReason
from omni.renderers.board_frame import BoardFrameRenderer
from omni.renderers.canvas import RecordingCanvas
from omni.renderers.context import RenderContext
from omni.tower.board import (
    BoardCue,
    BoardFrame,
    BoardHealth,
    BoardPolicy,
    BoardSession,
    CommitOutcome,
    FrameKind,
    SourceHealth,
)
from omni.tower.lane import ChangeKind, EndReason

T0 = datetime(2026, 6, 17, 23, 0, tzinfo=timezone.utc)
QUAD = PanelProfile.QUAD_128X64
SOURCE = SourceRef("mlb_statsapi", "https://statsapi.mlb.com")
_REG = MlbTeamRegistry.from_color_file()
_STATE = BaseballGameState(
    away_score=1,
    home_score=2,
    inning=5,
    phase=InningPhase.TOP,
    count=BaseballCount(balls=0, strikes=0, outs=0),
    bases=BaseballBaseState(),
    away_hits=4,
    home_hits=5,
)
_BURST = AttentionPolicy(mode=AttentionMode.BURST, takeover_for=DurationSeconds(12))
_REMINDER = AttentionPolicy(mode=AttentionMode.RECURRING, cooldown=DurationSeconds(60))


def _at(seconds: float) -> ClockReading:
    """``seconds`` after T0, read both ways."""
    return ClockReading(T0 + timedelta(seconds=seconds), MonotonicTime(seconds))


def _card(
    gid: str,
    *,
    attention: AttentionPolicy | None = None,
    band: DisplayPriority = DisplayPriority.NORMAL,
    minimum: int = 8,
    maximum: int = 30,
    expires: float | None = None,
) -> ScoreboardCard[LiveBaseballCardPayload]:
    game = TeamGame(
        id=LeagueScopedId(League.MLB, SOURCE, gid),
        league=League.MLB,
        status=GameStatus.LIVE,
        scheduled_start=T0,
        away=_REG.resolve(115),
        home=_REG.resolve(119),
    )
    factory = CardFactory(live_min_display=DurationSeconds(minimum), live_max_display=DurationSeconds(maximum))
    card = factory.live_baseball(game, _STATE, now=T0, priority=CardPriority(band=band, score=0.0))
    if expires is not None:
        card = dataclasses.replace(
            card, timing=dataclasses.replace(card.timing, expires_at=T0 + timedelta(seconds=expires))
        )
    if attention is not None:
        card = dataclasses.replace(card, attention=attention)
    return card


def _board(*cards: ScoreboardCard[LiveBaseballCardPayload], policy: BoardPolicy = BoardPolicy()) -> BoardSession:
    queue = InterleavedCardQueue()
    queue.ingest_all(cards, _at(0))
    board = BoardSession(queue, QUAD, policy=policy)
    _refreshed(board)
    return board


def _refreshed(board: BoardSession) -> None:
    """A refresh is done: the queue's cards, with the health as it stands, become the board's."""
    board.publish(board.health)


def _air(board: BoardSession, seconds: float) -> BoardCue:
    """After a refresh, cue the board at ``seconds`` and commit what it cued, as a display that drew it would."""
    _refreshed(board)
    cue = board.cue(_at(seconds))
    board.committed(cue, _at(seconds))
    return cue


def _name(cue: BoardCue) -> str:
    payload = cue.payload
    return payload.kind.value if isinstance(payload, BoardFrame) else payload.contest.id.raw


def test_a_lone_card_stays_up_past_its_turn_and_maximum() -> None:
    board = _board(_card("g1"))
    first = _air(board, 0)
    assert _name(first) == "g1" and first.reason is SelectionReason.ROTATION and not first.stale
    for seconds in (12, 30, 120):
        assert _air(board, seconds).occurrence == first.occurrence  # nothing else wants the board
    assert [change.kind for change in board.changes()] == [ChangeKind.UP]


def test_cards_take_turns_of_the_rotation_slot() -> None:
    board = _board(_card("g1"), _card("g2"))
    first = _air(board, 0)
    assert _name(_air(board, 11.9)) == _name(first)  # short of its turn
    second = _air(board, 12)
    assert _name(second) != _name(first)
    up, down, up_again = board.changes()
    assert (up.kind, down.kind, up_again.kind) == (ChangeKind.UP, ChangeKind.DOWN, ChangeKind.UP)
    assert down.reason is EndReason.RAN_ITS_TIME and down.aired == timedelta(seconds=12)


def test_a_turn_is_held_within_the_card_s_own_minimum_and_maximum() -> None:
    long_minimum = _board(_card("g1", minimum=15, maximum=30), _card("g2", minimum=15, maximum=30))
    first = _air(long_minimum, 0)
    assert (
        _air(long_minimum, 12).occurrence == first.occurrence and _air(long_minimum, 15).occurrence != first.occurrence
    )
    short_maximum = _board(_card("g1", minimum=4, maximum=10), _card("g2", minimum=4, maximum=10))
    first = _air(short_maximum, 0)
    assert _air(short_maximum, 10).occurrence != first.occurrence


def test_dwell_runs_from_the_first_committed_frame() -> None:
    board = _board(_card("g1"), _card("g2"))
    cue = board.cue(_at(0))  # cued, but the display never drew it
    assert board.next_deadline(_at(0)) is None  # its dwell waits on a commit
    assert board.cue(_at(20)).occurrence == cue.occurrence  # still its turn: none of it has run
    assert board.committed(cue, _at(20)) is CommitOutcome.UP
    assert board.committed(cue, _at(25)) is CommitOutcome.CONTINUED  # a later frame of it changes nothing
    assert board.cue(_at(31.9)).occurrence == cue.occurrence and board.cue(_at(32)).occurrence != cue.occurrence


def test_a_takeover_waits_for_the_minimum_then_takes_the_board() -> None:
    queue = InterleavedCardQueue()
    queue.ingest(_card("g1"), _at(0))
    board = BoardSession(queue, QUAD)
    _air(board, 0)
    queue.ingest(_card("bang", attention=_BURST, band=DisplayPriority.ALERT), _at(0))
    assert _name(_air(board, 5)) == "g1"  # ordinary priority never cuts a visible minimum
    takeover = _air(board, 8)
    assert _name(takeover) == "bang" and takeover.reason is SelectionReason.TAKEOVER
    down = [change for change in board.changes() if change.kind is ChangeKind.DOWN]
    assert down[0].reason is EndReason.NEXT_WAITING and down[0].aired == timedelta(seconds=8)
    assert _name(_air(board, 19.9)) == "bang" and _name(_air(board, 20)) == "g1"  # its 12 s, then rotation


def test_a_reminder_takes_the_board_from_rotation_and_yields_to_nothing_once_its_turn_is_over() -> None:
    queue = InterleavedCardQueue()
    queue.ingest(_card("g1"), _at(0))
    board = BoardSession(queue, QUAD)
    _air(board, 0)
    queue.ingest(_card("nono", attention=_REMINDER, band=DisplayPriority.ALERT), _at(0))
    assert _name(_air(board, 8)) == "nono"  # due on first sight: after the live card's minimum
    queue.remove("mlb:mlb_statsapi:g1:live")
    assert _name(_air(board, 19.9)) == "nono"
    idle = _air(board, 20)  # its beat has passed, and nothing else is eligible
    assert isinstance(idle.payload, BoardFrame) and idle.payload == BoardFrame(FrameKind.IDLE, "nothing eligible")


def test_a_card_that_leaves_the_queue_or_expires_comes_down_at_once() -> None:
    queue = InterleavedCardQueue()
    queue.ingest(_card("g1"), _at(0))
    board = BoardSession(queue, QUAD)
    _air(board, 0)
    queue.ingest(_card("g2", expires=40), _at(0))
    queue.remove("mlb:mlb_statsapi:g1:live")
    assert _name(_air(board, 1)) == "g2"  # factual invalidation doesn't wait for a minimum
    assert _name(_air(board, 40)) == "idle"  # expired, and nothing else
    reasons = [change.reason for change in board.changes() if change.kind is ChangeKind.DOWN]
    assert reasons == [EndReason.INVALIDATED, EndReason.EXPIRED]


def test_a_card_on_air_expires_when_its_pinned_window_ends_though_the_wall_clock_steps_past_it() -> None:
    board = _board(_card("g1", expires=40))
    first = _air(board, 0)
    ahead = ClockReading(T0 + timedelta(minutes=10, seconds=20), MonotonicTime(20))  # ten minutes past its expiry
    assert board.cue(ahead).occurrence == first.occurrence
    assert board.next_deadline(ahead) == MonotonicTime(32.0)  # when too little is left to start it again
    ended = ClockReading(T0 + timedelta(minutes=10, seconds=40), MonotonicTime(40))
    assert board.cue(ended).payload == BoardFrame(FrameKind.IDLE, "nothing eligible")
    [up, down] = board.changes()
    assert up.kind is ChangeKind.UP
    assert (down.kind, down.reason, down.aired) == (ChangeKind.DOWN, EndReason.EXPIRED, timedelta(seconds=40))


def test_a_newer_version_of_the_card_up_with_a_longer_window_stays_up_through_its_old_expiry() -> None:
    queue = InterleavedCardQueue()
    card = _card("g1", expires=40)
    queue.ingest(card, _at(0))
    board = BoardSession(queue, QUAD)
    first = _air(board, 0)
    ahead = ClockReading(T0 + timedelta(minutes=10, seconds=10), MonotonicTime(10))  # the wall clock stepped ahead
    timing = dataclasses.replace(card.timing, expires_at=ahead.utc + timedelta(seconds=50))
    longer = dataclasses.replace(card, timing=timing)
    queue.ingest(longer, ahead)  # its new window is pinned as of then: it ends at 60 s
    _refreshed(board)
    assert board.cue(ahead).payload is longer
    past = ClockReading(T0 + timedelta(minutes=10, seconds=45), MonotonicTime(45))
    assert board.cue(past).occurrence == first.occurrence and board.changes()[1:] == []


def test_a_card_cued_but_gone_before_it_drew_is_dropped_unbooked() -> None:
    queue = InterleavedCardQueue()
    queue.ingest_all((_card("g1"), _card("g2")), _at(0))
    board = BoardSession(queue, QUAD)
    _refreshed(board)
    card = board.cue(_at(0)).payload
    assert not isinstance(card, BoardFrame)
    queue.remove(card.dedupe_key.raw)
    _refreshed(board)
    board.cue(_at(1))
    dropped = board.changes()
    assert [change.kind for change in dropped] == [ChangeKind.DROPPED] and dropped[0].aired is None


def test_a_card_the_display_cant_draw_is_set_aside_and_the_next_one_airs() -> None:
    queue = InterleavedCardQueue()
    queue.ingest_all((_card("g1"), _card("g2")), _at(0))
    board = BoardSession(queue, QUAD)
    _refreshed(board)
    bad = board.cue(_at(0))
    board.failed(bad, _at(0))
    [dropped] = board.changes()
    assert (dropped.kind, dropped.reason, dropped.aired) == (ChangeKind.DROPPED, EndReason.UNDRAWN, None)
    other = _air(board, 0)
    assert _name(other) != _name(bad)
    assert board.next_deadline(_at(0)) == MonotonicTime(8)  # its minimum; the retry (60 s) is later
    assert _air(board, 12).occurrence == other.occurrence  # the set-aside card can't take its turn: a lone card stays
    assert _name(_air(board, 60)) == _name(bad)  # a minute on, it is tried again


def test_a_card_up_that_stops_drawing_comes_down_and_a_changed_one_is_tried_again() -> None:
    queue = InterleavedCardQueue()
    queue.ingest_all((_card("g1"), _card("g2")), _at(0))
    board = BoardSession(queue, QUAD)
    first = _air(board, 0)
    board.failed(first, _at(3))
    up, down = board.changes()
    assert down.kind is ChangeKind.DOWN and down.reason is EndReason.UNDRAWN and down.aired == timedelta(seconds=3)
    board.failed(first, _at(3))  # no longer on air: nothing more happens
    assert board.changes() == []
    card = first.payload
    assert not isinstance(card, BoardFrame)
    second = _air(board, 3)
    assert _name(second) != _name(first)
    queue.ingest(dataclasses.replace(card, priority=CardPriority(band=DisplayPriority.NORMAL, score=1.0)), _at(3))
    assert _name(_air(board, 15)) == _name(first)  # a new version gets its chance at once


def test_a_frame_that_fails_to_draw_is_tried_again() -> None:
    board = _board()
    idle = board.cue(_at(0))
    board.failed(idle, _at(0))
    assert board.changes() == [] and board.cue(_at(1)).occurrence == idle.occurrence


def test_a_newer_version_of_the_card_up_swaps_in_and_keeps_its_dwell() -> None:
    queue = InterleavedCardQueue()
    queue.ingest_all((_card("g1"), _card("g2")), _at(0))
    board = BoardSession(queue, QUAD)
    first = _air(board, 0)
    card = first.payload
    assert not isinstance(card, BoardFrame)
    newer = dataclasses.replace(card, priority=CardPriority(band=DisplayPriority.NORMAL, score=9.0))
    queue.ingest(newer, _at(0))
    edited = _air(board, 5)
    assert edited.occurrence == first.occurrence and edited.payload is newer and edited.segment.revision == 1
    assert _air(board, 12).occurrence != first.occurrence  # its turn still ends 12 s after it first drew


def test_takeovers_back_to_back_stop_at_the_cap_for_a_full_rotation_turn() -> None:
    queue = InterleavedCardQueue()
    queue.ingest(_card("g1"), _at(0))
    board = BoardSession(queue, QUAD, policy=BoardPolicy(takeover_cap=timedelta(seconds=20)))
    _air(board, 0)
    queue.ingest_all((_card(f"b{n}", attention=_BURST, band=DisplayPriority.ALERT) for n in range(3)), _at(0))
    assert _air(board, 8).reason is SelectionReason.TAKEOVER  # 12 s
    assert _air(board, 20).reason is SelectionReason.TAKEOVER  # 24 s: past the cap
    base = _air(board, 32)
    assert _name(base) == "g1" and base.reason is SelectionReason.ROTATION
    assert _air(board, 40).occurrence == base.occurrence  # no takeover cuts the base turn short
    resumed = _air(board, 44)
    assert resumed.reason is SelectionReason.TAKEOVER  # the run starts over once that turn has run


def test_a_rotation_card_cut_short_does_not_restart_the_takeover_run() -> None:
    queue = InterleavedCardQueue()
    queue.ingest_all((_card("g1"), _card("g2")), _at(0))
    board = BoardSession(queue, QUAD, policy=BoardPolicy(takeover_cap=timedelta(seconds=20)))
    _air(board, 0)
    queue.ingest_all((_card(f"b{n}", attention=_BURST, band=DisplayPriority.ALERT) for n in range(3)), _at(0))
    _air(board, 8)
    _air(board, 20)  # two takeovers: 24 s, past the cap
    base = _air(board, 32)
    assert base.reason is SelectionReason.ROTATION
    card = base.payload
    assert not isinstance(card, BoardFrame)
    queue.remove(card.dedupe_key.raw)  # its game moved on 3 s into its turn
    after = _air(board, 35)
    assert after.reason is SelectionReason.ROTATION and _name(after) != _name(base)  # still owed a full turn


def test_with_nothing_to_show_the_board_says_why() -> None:
    board = _board()
    assert board.cue(_at(0)).payload == BoardFrame(FrameKind.IDLE, "nothing eligible")
    board.publish(BoardHealth(held=2))
    waiting_since = MonotonicTime(1)  # no end known yet: its bar shows an empty track
    assert board.cue(_at(1)).payload == BoardFrame(FrameKind.HELD, "2 games in the TV delay", waiting_since)
    board.publish(BoardHealth(held=1))
    assert board.cue(_at(2)).payload == BoardFrame(FrameKind.HELD, "a game in the TV delay", waiting_since)
    board.publish(BoardHealth(source=SourceHealth.OFFLINE, reason="no schedule yet: down"))
    assert board.cue(_at(3)).payload == BoardFrame(FrameKind.OFFLINE, "no schedule yet: down")
    assert board.health.source is SourceHealth.OFFLINE


def test_a_frame_with_a_new_reason_is_revised_in_place() -> None:
    board = _board()
    board.publish(BoardHealth(held=1))
    first = _air(board, 0)
    board.publish(BoardHealth(held=2, held_until=MonotonicTime(45)))
    revised = board.cue(_at(1))
    assert revised.occurrence == first.occurrence and revised.segment.revision == 1
    assert [change.kind for change in board.changes()] == [ChangeKind.UP]
    # The wait it shows runs from when the board began waiting, whatever has changed since.
    assert revised.payload == BoardFrame(FrameKind.HELD, "2 games in the TV delay", MonotonicTime(0), MonotonicTime(45))
    assert board.cue(_at(2)).segment.revision == 1  # the same wait, still due at 45: nothing to revise


def _held(seconds: float, *, wall: float = 0.0) -> ClockReading:
    """``seconds`` on the monotonic clock, its wall clock stepped ``wall`` seconds off ``_at``'s."""
    reading = _at(seconds)
    return ClockReading(reading.utc + timedelta(seconds=wall), reading.monotonic)


def _bar(board: BoardSession, at: ClockReading) -> int:
    """How many of the quad's 72 bar columns the held frame cued at ``at`` fills, drawn as the loop draws it: with the
    same reading, its UTC to label the clock and its monotonic time to time the wait."""
    frame = board.cue(at).payload
    assert isinstance(frame, BoardFrame) and frame.kind is FrameKind.HELD
    canvas = RecordingCanvas(*geometry_for(QUAD).size)
    BoardFrameRenderer().render(frame, RenderContext(profile=QUAD, now=at.utc, monotonic=at.monotonic), canvas)
    track, *fill = canvas.rects()
    assert track.w == 72
    return sum(rect.w for rect in fill)


@pytest.mark.parametrize("step", [-7.0, 7.0])
def test_a_wall_step_mid_wait_moves_the_held_bar_neither_way(step: float) -> None:
    board = _board()
    board.publish(BoardHealth(held=1, held_until=MonotonicTime(18)))
    wall = 0.0
    bars = []
    for tenth in range(0, 181):  # ten frames a second through an 18 s wait
        seconds = tenth / 10
        if seconds == 12:  # two thirds through, the wall clock is stepped
            wall = step
        if tenth % 10 == 0:
            board.publish(board.health)  # a refresh each second: the due instant stands, whatever the wall clock did
        bars.append(_bar(board, _held(seconds, wall=wall)))
    assert bars == sorted(bars)  # never back, at the step or the refresh after it
    assert bars[120] == 48 and bars[121] == 48  # two thirds: the step moved nothing
    assert bars[-1] == 72 and bars[-2] < 72  # full at the due instant, not before


def test_a_due_instant_that_moves_later_keeps_the_fill_and_fills_the_rest_toward_it() -> None:
    board = _board()
    board.publish(BoardHealth(held=1, held_until=MonotonicTime(20)))
    assert _bar(board, _at(0)) == 0
    assert _bar(board, _at(10)) == 36  # halfway
    board.publish(BoardHealth(held=1, held_until=MonotonicTime(30)))  # the state it waited for was superseded
    bars = [_bar(board, _at(seconds)) for seconds in range(10, 31)]
    assert bars == sorted(bars) and bars[0] == 36  # it holds half rather than dropping to a third
    assert bars[10] == 54 and bars[-2] < 72 and bars[-1] == 72  # and fills the other half by the new due instant


def test_a_due_instant_that_moves_earlier_may_jump_the_bar_forward() -> None:
    board = _board()
    board.publish(BoardHealth(held=1, held_until=MonotonicTime(30)))
    assert _bar(board, _at(0)) == 0
    assert _bar(board, _at(10)) == 24  # a third
    board.publish(BoardHealth(held=2, held_until=MonotonicTime(20)))  # a second game, due sooner
    bars = [_bar(board, _at(seconds)) for seconds in range(10, 21)]
    assert bars == sorted(bars) and bars[0] == 36  # halfway through the shorter wait at once
    assert bars[-2] < 72 and bars[-1] == 72


def test_a_due_instant_no_longer_known_holds_the_fill_until_one_is() -> None:
    board = _board()
    board.publish(BoardHealth(held=1, held_until=MonotonicTime(20)))
    assert [_bar(board, _at(seconds)) for seconds in (0, 10)] == [0, 36]
    board.publish(BoardHealth(held=1))  # held, but when it clears isn't known
    assert [_bar(board, _at(seconds)) for seconds in (10, 15, 20, 25)] == [36] * 4
    # Known again: the rest runs from when it began to hold (half full at 10, full at 35), so it may jump forward.
    board.publish(BoardHealth(held=1, held_until=MonotonicTime(35)))
    assert [_bar(board, _at(seconds)) for seconds in (25, 30, 34, 35)] == [57, 64, 70, 72]


def test_a_full_bar_whose_due_instant_moves_later_stays_full() -> None:
    board = _board()
    board.publish(BoardHealth(held=1, held_until=MonotonicTime(20)))
    assert [_bar(board, _at(seconds)) for seconds in (0, 21)] == [0, 72]  # due, but its card isn't in yet
    board.publish(BoardHealth(held=1, held_until=MonotonicTime(40)))
    assert _bar(board, _at(22)) == 72 and _bar(board, _at(39)) == 72


def test_a_frame_gives_way_to_a_card_at_once() -> None:
    queue = InterleavedCardQueue()
    board = BoardSession(queue, QUAD)
    _air(board, 0)
    queue.ingest(_card("g1"), _at(0))
    assert _name(_air(board, 0.1)) == "g1"
    down = [change for change in board.changes() if change.kind is ChangeKind.DOWN]
    assert down[0].reason is EndReason.NEXT_WAITING


def test_offline_clears_the_card_and_the_frame_before_it() -> None:
    queue = InterleavedCardQueue()
    queue.ingest(_card("g1"), _at(0))
    board = BoardSession(queue, QUAD)
    _air(board, 0)
    board.publish(BoardHealth(source=SourceHealth.OFFLINE, reason="no schedule for over 10m: down"))
    offline = _air(board, 1)
    assert isinstance(offline.payload, BoardFrame) and offline.payload.kind is FrameKind.OFFLINE
    board.publish(BoardHealth())
    queue.remove("mlb:mlb_statsapi:g1:live")
    _air(board, 2)  # idle: the offline frame comes down for it
    downs = [change.reason for change in board.changes() if change.kind is ChangeKind.DOWN]
    assert downs == [EndReason.CLEARED, EndReason.NEXT_WAITING]
    board.publish(BoardHealth(source=SourceHealth.OFFLINE, reason="again"))
    _air(board, 3)
    assert [change.reason for change in board.changes() if change.kind is ChangeKind.DOWN] == [EndReason.CLEARED]


def test_a_card_is_marked_stale_when_its_source_or_its_own_data_is() -> None:
    queue = InterleavedCardQueue()
    queue.ingest(_card("g1"), _at(0))
    board = BoardSession(queue, QUAD)
    assert not _air(board, 0).stale
    board.publish(BoardHealth(source=SourceHealth.STALE, reason="no schedule for over 2m: down"))
    assert _air(board, 1).stale
    board.publish(BoardHealth())
    queue.ingest(dataclasses.replace(_card("g1"), stale_since=T0), _at(1))
    assert _air(board, 2).stale


def test_the_next_deadline_is_the_soonest_of_minimum_turn_expiry_and_the_queue() -> None:
    queue = InterleavedCardQueue()
    queue.ingest_all((_card("g1", expires=20), _card("g2", expires=20)), _at(0))
    board = BoardSession(queue, QUAD)
    assert board.next_deadline(_at(0)) == MonotonicTime(0.0)  # nothing cued yet
    _air(board, 0)
    assert board.next_deadline(_at(0)) == MonotonicTime(8.0)  # its minimum
    assert board.next_deadline(_at(9)) == MonotonicTime(12.0)  # its turn (the queue: 12 s too, as 8 s remain)
    lone = _board()
    _air(lone, 0)
    assert lone.next_deadline(_at(0)) is None  # a frame, and a queue with nothing coming


def test_a_board_s_slot_and_cap_are_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        BoardPolicy(slot=timedelta(0))
    with pytest.raises(ValueError, match="positive"):
        BoardPolicy(takeover_cap=timedelta(seconds=-1))


def test_a_stale_cue_commits_nothing() -> None:
    board = _board(_card("g1"), _card("g2"))
    old = board.cue(_at(0))
    board.committed(old, _at(0))
    _air(board, 12)
    board.changes()
    assert board.committed(old, _at(13)) is CommitOutcome.VOID  # a frame of what was up before: too late to start
    assert board.changes() == []
