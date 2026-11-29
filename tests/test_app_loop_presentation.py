"""What the leagues' pipelines hear of the board's frames: only a confirmed frame the board lets stand.

The loop tells NFL's pipeline and NBA's of each frame the display shows (`presented`), so a final's caption starts
on the first frame that carried it, and an NBA card's bottom panel times its turn. It tells them only of a frame the
receiver confirmed, and only once the board has said the frame put its card up or continued it: never of one the
board voided (a landing too late, a card that changed while it was drawn), nor of one an older receiver is credited
with on its own say-so.

Each board here shows its frames on a receiver the test answers for (`_Display`), on the board's fake clock.
"""

from __future__ import annotations

from datetime import timedelta

from omni.app.contest_store import ContestStore
from omni.app.frame_stream import DisplayLink, StreamDisplaySink, StreamFrame
from omni.app.loop import AppLoop, Painted
from omni.app.nba_panel import StatPanel
from omni.app.nfl_pipeline import LiveFootballPipeline, NflCardPolicy
from omni.app.pipeline import LiveBaseballPipeline
from omni.app.poller import Poller
from omni.app.quota import QuotaLedger, account_limits
from omni.app.runner import NbaSource, board_plan, build_planned_loop, planned_nba_source, warm_up
from omni.cards.factory import CardFactory
from omni.core.clock import ClockReading, FakeClock, MonotonicTime
from omni.core.enum import PanelProfile
from omni.core.time import DurationSeconds
from omni.domain.football import PlaySummary, PlayTone
from omni.events.football import FootballEvent, FootballEventKind
from omni.providers.nflmeta import NflPhase
from omni.queue.delay_policy import DelayPolicy
from omni.queue.priority import PriorityScorer
from omni.queue.scheduler import InterleavedCardQueue
from omni.renderers.registry import default_registry
from omni.tower.lane import ChangeKind, EndReason
from tests.test_app_loop_nba import ALL_STAR, LIVE_KEY as NBA_LIVE_KEY
from tests.test_app_loop_nfl import _mlb_feed, nfl_slate
from tests.test_app_nfl_final_drain import GAME, TIED, WON
from tests.test_app_nfl_pipeline import LAG, T, FakeNflFeeds
from tests.test_planned_nba import WEDNESDAY, _Bdl, _et, _line, _live, _tip

S = timedelta(seconds=1)


class _Display:
    """A board's receiver, on the board's clock: the frames sent to it are kept, and the test says which it showed.
    An older one never confirms: once frames have gone to it for 5 s, each is credited on its own say-so."""

    def __init__(self, clock: FakeClock, *, confirms: bool = True) -> None:
        self.link = DisplayLink(monotonic=lambda: clock.monotonic().seconds)
        self.link.started(1)
        if confirms:
            self.link.ready(1)
        self.sent: list[StreamFrame] = []
        self.sink = StreamDisplaySink(
            PanelProfile.QUAD_128X64, self._write, self.link, monotonic=lambda: clock.monotonic().seconds
        )

    def _write(self, frame: StreamFrame) -> bool:
        self.sent.append(frame)
        self.link.written(1, frame.id)
        return True

    def shows(self, frame: int) -> None:
        """The receiver says it showed ``frame``, now."""
        self.link.shown(1, frame)

    @property
    def last(self) -> int:
        return self.sent[-1].id


def _changes(painted: Painted) -> list[tuple[ChangeKind, EndReason | None]]:
    return [(change.kind, change.reason) for change in painted.changes]


# --- NFL: a final's caption ------------------------------------------------------------------------------------------


class _Nfl:
    """A board with NFL alone on it, behind NFL's 45 s delay: a tied game is called final at 60 (revealed at 105),
    and the drain brings its deciding field goal at 110, which goes on the final as its caption at 155 (its latest
    start 273). The final's window is 100 s, so its own latest start is 197."""

    def __init__(self, *, confirms: bool = True) -> None:
        self.clock = FakeClock(T)
        self.feeds = FakeNflFeeds()
        self.queue = InterleavedCardQueue()
        self.football = LiveFootballPipeline(
            feeds=self.feeds,
            delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(LAG)),
            queue=self.queue,
            policy=NflCardPolicy(postgame_window=timedelta(seconds=100)),
        )
        self.display = _Display(self.clock, confirms=confirms)
        self.loop = AppLoop(
            schedules=(nfl_slate(GAME),),
            store=ContestStore(),
            pipeline=LiveBaseballPipeline(
                scorer=PriorityScorer(),
                delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(0)),
                factory=CardFactory(),
                queue=self.queue,
            ),
            queue=self.queue,
            registry=default_registry(),
            sink=self.display.sink,
            fetch_feed=_mlb_feed,
            football=self.football,
        )

    def to(self, seconds: float) -> ClockReading:
        self.clock.advance(T + timedelta(seconds=seconds) - self.clock.now())
        return self.clock.read()

    def refresh(self, seconds: float) -> None:
        self.loop.refresh(self.to(seconds))

    def paint(self, seconds: float) -> Painted:
        return self.loop.paint(self.to(seconds))

    def final(self, *, up: bool = False) -> None:
        """Run the game to its final with its caption staged, at 155. With ``up``, the final goes up at its reveal,
        on its first confirmed frame, before the caption is on it; otherwise nothing has been painted."""
        self.feeds.answer(GAME, TIED, self.clock.read())
        self.refresh(0)
        self.refresh(45)
        self.to(60)
        self.feeds.answer(GAME, WON, self.clock.read(), phase=NflPhase.POST)
        self.refresh(105)
        if up:
            self.paint(105)
            self.display.shows(self.display.last)
            assert _changes(self.paint(105.1)) == [(ChangeKind.UP, None)]
        self.to(110)
        kick = FootballEvent(
            key="88:play",
            kind=FootballEventKind.PLAY,
            summary=PlaySummary(tone=PlayTone.SCORE, headline="KICK 88"),
            play=88,
            written_at=self.clock.now() - 2 * S,
        )
        self.feeds.answer(GAME, WON, self.clock.read(), phase=NflPhase.POST, events=(kick,))
        self.refresh(110)
        self.refresh(155)
        final = self.football._finals[GAME.id]
        assert final.caption is not None and final.caption.staged.latest_start == MonotonicTime(273)

    def caption_started(self) -> bool:
        caption = self.football._finals[GAME.id].caption
        assert caption is not None
        return caption.started


def test_a_final_s_first_frame_that_lands_after_its_latest_start_starts_none_of_its_caption() -> None:
    nfl = _Nfl()
    nfl.final()
    nfl.paint(160)  # the final, caption and all, drawn and sent
    nfl.to(200)
    nfl.display.shows(nfl.display.last)  # its word comes after the final's latest start
    assert _changes(nfl.paint(200.1)) == [(ChangeKind.DOWN, EndReason.LANDED_LATE)]
    nfl.refresh(201)
    assert not nfl.caption_started()  # its pixels were up, but the board voided it


def test_a_final_s_first_frame_confirmed_in_time_starts_its_caption() -> None:
    nfl = _Nfl()
    nfl.final()
    nfl.paint(160)
    nfl.to(190)
    nfl.display.shows(nfl.display.last)
    assert _changes(nfl.paint(190.1)) == [(ChangeKind.UP, None)]
    nfl.refresh(191)
    assert nfl.caption_started()


def test_a_final_already_up_starts_the_caption_its_next_confirmed_frame_carries() -> None:
    nfl = _Nfl()
    nfl.final(up=True)
    assert not nfl.caption_started()
    nfl.paint(156)  # the final's frame now carries the caption: it continues the final
    nfl.display.shows(nfl.display.last)
    assert _changes(nfl.paint(156.1)) == []
    nfl.refresh(157)
    assert nfl.caption_started()


def test_an_older_receiver_s_frames_credited_on_its_say_so_start_none_of_the_final_s_caption() -> None:
    nfl = _Nfl(confirms=False)
    nfl.final()
    ups = []
    for tenth in range(1600, 1700):  # frames go to it for 5 s and more
        ups += [change for change in _changes(nfl.paint(tenth / 10)) if change[0] is ChangeKind.UP]
    assert ups == [(ChangeKind.UP, None)]  # policy 1 puts the final up on that word
    nfl.refresh(171)
    assert not nfl.caption_started()


# --- NBA: a live card's bottom panel ---------------------------------------------------------------------------------


class _Nba:
    """A board with NBA alone on it and no delay: UTA at LAL under way, its live card up on its first confirmed
    frame, its bottom panel on the line score."""

    def __init__(self) -> None:
        self.clock = FakeClock(_et(WEDNESDAY, 19, 30))
        self.bdl = _Bdl(self.clock, days={WEDNESDAY.isoformat(): [_live(1, "UTA", "LAL", _tip(WEDNESDAY, 19))]})
        self.bdl.stats[1] = [_line(10, 100, 1, 2)]
        ledger = QuotaLedger(account_limits(balldontlie=ALL_STAR))
        plan = board_plan(ledger=ledger, mlb=None, nfl=False, nba=ALL_STAR)
        source = planned_nba_source(plan, self.clock, self.bdl, ledger=ledger, tier=ALL_STAR, log=lambda line: None)
        self.display = _Display(self.clock)
        self.loop = build_planned_loop(None, self.display.sink, nba=NbaSource.of(source))
        self.poller = Poller(plan, self.clock)
        warm_up(self.loop, self.poller, self.clock)
        self.step(S)

    def step(self, by: timedelta) -> None:
        """Move the clock on, poll what's due, and refresh."""
        self.clock.advance(by)
        self.poller.run_due()
        self.loop.refresh(self.clock.read())

    def paint(self) -> Painted:
        return self.loop.paint(self.clock.read())

    def slot(self) -> tuple[int | None, MonotonicTime | None, StatPanel | None, MonotonicTime | None]:
        """The panel's turn (the card's occurrence, from when) and its slot (what, started when)."""
        basketball = self.loop._basketball
        assert basketball is not None
        (live,) = basketball._live.values()
        panel = live.panel
        slot = panel._slot
        assert slot is not None
        return panel._occurrence, panel._since, slot.stat, slot.started


def test_a_frame_of_the_nba_card_voided_as_it_changed_while_drawn_doesn_t_restart_its_panel_s_slot() -> None:
    nba = _Nba()
    nba.paint()
    up = nba.clock.monotonic()
    nba.display.shows(nba.display.last)
    nba.clock.advance(S / 10)
    assert _changes(nba.paint()) == [(ChangeKind.UP, None)]
    nba.step(S / 10)
    occurrence, since, stat, started = nba.slot()
    assert (since, stat, started) == (up, StatPanel.LINE_SCORE, up)
    nba.bdl.days[WEDNESDAY.isoformat()] = [_live(1, "UTA", "LAL", _tip(WEDNESDAY, 19), scores=(72, 66))]
    nba.clock.advance(S)
    nba.display.link.blanked(1, 1)  # the receiver blanked: the card comes down, and is cued again
    assert _changes(nba.paint()) == [(ChangeKind.DOWN, EndReason.INTERRUPTED)]
    in_flight = nba.display.last
    drawn = nba.loop._queue.card(NBA_LIVE_KEY)
    for _ in range(40):  # the basket lands while its first frame is in flight
        if nba.loop._queue.card(NBA_LIVE_KEY) != drawn:
            break
        nba.step(S / 2)
    assert nba.slot() == (occurrence, up, StatPanel.LINE_SCORE, up)  # the line score's turn still runs
    nba.display.shows(in_flight)
    nba.clock.advance(S / 10)
    assert _changes(nba.paint()) == []  # it changed while it was drawn: the frame counts for nothing
    nba.step(S / 10)
    assert nba.slot() == (occurrence, up, StatPanel.LINE_SCORE, up)
    nba.paint()
    again = nba.clock.monotonic()
    nba.display.shows(nba.display.last)
    nba.clock.advance(S / 10)
    assert _changes(nba.paint()) == [(ChangeKind.UP, None)]
    nba.step(S / 10)
    occurrence_again, since, stat, started = nba.slot()
    assert occurrence_again != occurrence and (since, stat, started) == (again, StatPanel.LINE_SCORE, again)
