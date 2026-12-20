"""Every marquee's hold at its head, measured on the board as it runs.

A marquee holds at its head for `MarqueeStyle.hold_s` when its line goes up, so its start can be read, before it
moves. This harness checks that on the panel, not in the lane's arithmetic:

- `HoldProbe` watches the shared board's loop draw: for each frame, each line too long for its lane, the text, and
  how far its marquee had moved, as the frame's view of the lane clock gave it to the renderer; and each marquee drawn
  without that view, whose cycle would run off the wall clock at an arbitrary phase (there should be none);
- `LatentDisplay` is the board's display across a link, as the physical board's is (`omni.app.frame_stream`): each
  frame is on the panel a moment after it's sent, the app hears so a moment after that, and a frame with the pixels of
  the one handed over last, which the panel is known to show, is vouched for at once. It tells the probe when the
  panel showed each frame;
- `nba_night` drives the shared board's NBA path over the committed night (`tests.balldontlie_replay.RecordedNight`),
  wired as `omni.replay.basketball.run_nba` wires it, with the user's policy and scroll speed: at the replay's own
  steps up to a moment, then at the board's frame rate through the latent display;
- `nfl_game` drives the shared board's NFL path over a synthetic game (NFL's data stays in committed fixtures and
  synthetic plays): the user's favorite alone on the board, a play now and then, some with their two players, and
  its box, whose passers' and players' lines overflow their lanes;
- `holds` reads the frames the panel showed: for each line that scrolls, from when it showed in its lane until it
  left it (or its text changed, or its card's time on the board ended), when it first showed and when it first moved.

A line that moves before `hold_s` has passed since it showed started early.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from unittest import mock

import omni.app.loop as loop_module
import omni.renderers.text_lane as text_lane
from omni.app.contest_store import ContestStore
from omni.app.frame_stream import DisplayReceipt, FrameShown
from omni.app.nfl_pipeline import LiveFootballPipeline
from omni.app.pipeline import LiveBaseballPipeline
from omni.app.poller import Poller
from omni.app.quota import BalldontliePlan, QuotaLedger, account_limits
from omni.app.runner import NbaSource, board_plan, build_planned_loop, planned_nba_source, warm_up
from omni.cards.factory import CardFactory
from omni.core.clock import FakeClock, MonotonicTime
from omni.core.enum import HomeAway, League, PanelProfile
from omni.core.time import DurationSeconds
from omni.domain.basketball import BySide
from omni.domain.contest import TeamGame
from omni.domain.football import PlaySummary, PlayTone
from omni.domain.football_box import FootballBox, MatchupLine, PlayerGameLine, PlayMatchup, PlayRole, TeamGameStats
from omni.events.baseball import LiveBaseballFeed
from omni.events.football import FootballEvent, FootballEventKind
from omni.panels.geometry import geometry_for
from omni.policy.names import PolicyName
from omni.policy.settings import PolicySettings
from omni.preferences.favorites import Favorites
from omni.queue.delay_policy import DelayPolicy
from omni.queue.priority import PriorityScorer
from omni.queue.scheduler import InterleavedCardQueue
from omni.renderers.canvas import Canvas
from omni.renderers.pillow_canvas import PillowCanvas
from omni.renderers.registry import default_registry
from omni.renderers.text import text_width
from omni.renderers.text_lane import DEFAULT_MARQUEE, LaneClock, MarqueePlan, ScrollSpeed, TextLane
from omni.tower.lane import earliest
from tests.balldontlie_replay import RecordedNight
from tests.test_app_loop_nfl import nfl_slate
from tests.test_app_nfl_pipeline import FakeNflFeeds, drive, nfl_game as an_nfl_game

LaneKey = tuple[int, int, int, str]  # where a lane sits, its width and its font: the lane clock's key

FPS = 10.0  # the board's default frame rate (`--fps`)
THERE = timedelta(milliseconds=30)  # from sending a frame to the panel showing it
BACK = timedelta(milliseconds=30)  # from the panel showing it to the app hearing so
LAKERS = Favorites({League.NBA: ["LAL"]})  # the night's favorite, as the NBA replay's tests have it
OWNER = PolicySettings(policy=PolicyName.BOARD_V4)
NBA_DELAY = DurationSeconds(30)
SCROLL = DEFAULT_MARQUEE.at(ScrollSpeed.MEDIUM)  # the user's launch


@dataclass(frozen=True, slots=True)
class LaneDraw:
    """A line too long for its lane, as one frame drew it."""

    lane: LaneKey
    text: str
    offset: int | None  # how far left of its head the marquee had it; None in the beat before it shows


@dataclass(frozen=True, slots=True)
class ShownFrame:
    """A frame the panel showed: when, which presentation it belongs to, and its scrolling lines."""

    shown: float  # seconds on the board's monotonic clock
    presentation: Hashable
    lanes: tuple[LaneDraw, ...]
    unclocked: int = 0  # marquees it drew without the lane clock, off the wall clock


@dataclass(slots=True)
class Hold:
    """One line's time in its lane: when it first showed, and when it first moved."""

    presentation: Hashable
    lane: LaneKey
    text: str
    shown: float
    moved: float | None = None
    again: bool = False  # the same line was up in the same lane earlier in the same presentation

    @property
    def seconds(self) -> float | None:
        """How long it held still at its head once it showed; None if it never moved."""
        return self.moved - self.shown if self.moved is not None else None

    def early(self, hold_s: float = SCROLL.hold_s) -> bool:
        """Whether it moved before its hold at the head had run."""
        return self.moved is not None and self.moved - self.shown < hold_s


class HoldProbe:
    """Watches a board's loop draw its scrolling lines, and keeps each frame the display says the panel showed."""

    def __init__(self) -> None:
        self.frames: list[ShownFrame] = []
        self.recording = True
        self._drawn: tuple[Hashable, list[LaneDraw]] | None = None  # the frame drawn last
        self._moved = 0  # the marquees drawn in it, through its lane clock or not

    @contextmanager
    def watching(self) -> Iterator[None]:
        """While open, every frame the loop draws reports its scrolling lines here."""
        probe = self

        class Watched(loop_module._ShownLines):
            def __init__(self, lanes: LaneClock, presentation: Hashable, at: MonotonicTime) -> None:
                super().__init__(lanes, presentation, at)
                self._draws: list[LaneDraw] = []
                probe._drawn = (presentation, self._draws)
                probe._moved = 0

            def elapsed(self, lane: TextLane, text: str, *, overflows: bool) -> float | None:
                seconds = super().elapsed(lane, text, overflows=overflows)
                if overflows:
                    plan = MarqueePlan(distance=text_width(text, lane.font) - lane.width, style=lane.style)
                    offset = plan.offset_at(seconds) if seconds is not None else None
                    self._draws.append(LaneDraw((lane.x, lane.y, lane.width, lane.font), text, offset))
                return seconds

        class Counted(MarqueePlan):  # every marquee a lane draws, whatever its cycle runs off
            def offset_at(self, clock_s: float) -> int:
                probe._moved += 1
                return super().offset_at(clock_s)

        with mock.patch.object(loop_module, "_ShownLines", Watched), mock.patch.object(
            text_lane, "MarqueePlan", Counted
        ):
            yield

    def shown(self, at: MonotonicTime) -> None:
        """The panel showed the frame drawn last, at ``at``."""
        if self.recording and self._drawn is not None:
            presentation, draws = self._drawn
            clocked = sum(draw.offset is not None for draw in draws)
            self.frames.append(ShownFrame(at.seconds, presentation, tuple(draws), unclocked=self._moved - clocked))


class LatentDisplay:
    """An acknowledging display across a link (`omni.app.frame_stream.AcknowledgingSink`): a frame sent is on the panel
    ``there`` later, and the app hears so ``back`` after that; a frame with the pixels of the one handed over last, when
    the panel is known to show that one, is vouched for at once, as `StreamDisplaySink` does. Each frame the panel
    shows is reported to ``probe``. Both delays may change between frames."""

    def __init__(self, profile: PanelProfile, clock: FakeClock, probe: HoldProbe) -> None:
        self._profile = profile
        self._clock = clock
        self._probe = probe
        self.there = timedelta(0)
        self.back = timedelta(0)
        self._id = 0
        self._pixels: bytes | None = None  # the frame handed over last
        self._showing: int | None = None  # the frame the app last heard the panel show
        self._flying: list[tuple[int, MonotonicTime]] = []  # each frame on its way, and when the app will hear of it
        self._heard: list[DisplayReceipt] = []

    @property
    def profile(self) -> PanelProfile:
        return self._profile

    def new_frame(self) -> PillowCanvas:
        geometry = geometry_for(self._profile)
        return PillowCanvas(geometry.width, geometry.height)

    def send(self, frame: Canvas) -> int:
        assert isinstance(frame, PillowCanvas)  # its own, from `new_frame`
        self._land()
        now = self._clock.monotonic()
        last, self._id = self._id, self._id + 1
        pixels = frame.image().tobytes()
        if pixels == self._pixels and self._showing == last and not self._flying:
            self._showing = self._id  # up already: vouched for, as the link does
            self._heard.append(FrameShown(self._id, 0, heard=now))
            self._probe.shown(now)
            return self._id
        self._pixels = pixels
        self._flying.append((self._id, now + self.there + self.back))
        self._probe.shown(now + self.there)
        return self._id

    def receipts(self) -> list[DisplayReceipt]:
        self._land()
        heard, self._heard = self._heard, []
        return heard

    def _land(self) -> None:
        """Hear of each frame whose word has come back by now."""
        now = self._clock.monotonic()
        while self._flying and self._flying[0][1] <= now:
            frame, heard = self._flying.pop(0)
            self._showing = frame
            self._heard.append(FrameShown(frame, 0, heard=heard))


@dataclass(slots=True)
class _Up:
    """The lines up in the presentation being read, and every line that has been up in it."""

    presentation: Hashable | None = None
    lines: dict[LaneKey, Hold] = field(default_factory=dict)
    seen: set[tuple[LaneKey, str]] = field(default_factory=set)


def holds(frames: list[ShownFrame]) -> list[Hold]:
    """Each scrolling line's time in its lane, in the order they showed, from the frames the panel showed.

    A line's time starts with the first frame that shows it (one in the beat before it shows doesn't) and ends with
    the first frame without it in its lane: its text changed, its lane went undrawn, or its presentation ended."""
    found: list[Hold] = []
    up = _Up()
    for frame in sorted(frames, key=lambda each: each.shown):
        if frame.presentation != up.presentation:
            up = _Up(presentation=frame.presentation)
        showing = {draw.lane: draw for draw in frame.lanes if draw.offset is not None}
        for lane in [lane for lane, hold in up.lines.items() if lane not in showing or showing[lane].text != hold.text]:
            del up.lines[lane]
        for lane, draw in showing.items():
            hold = up.lines.get(lane)
            if hold is None:
                hold = Hold(frame.presentation, lane, draw.text, frame.shown, again=(lane, draw.text) in up.seen)
                up.lines[lane] = hold
                up.seen.add((lane, draw.text))
                found.append(hold)
            if hold.moved is None and draw.offset:
                hold.moved = frame.shown
    return found


_NUDGE = timedelta(milliseconds=1)
_LONGEST_STEP = timedelta(seconds=30)
_POLLER_BEAT = timedelta(milliseconds=250)


def nba_night(
    profile: PanelProfile,
    *,
    watch_from: timedelta,
    watch_until: timedelta,
    there: timedelta = THERE,
    back: timedelta = BACK,
    fps: float = FPS,
) -> list[ShownFrame]:
    """The frames the panel showed of the committed NBA night, from ``watch_from`` into it to ``watch_until``.

    Up to ``watch_from`` the board steps as the NBA replay does (at each deadline, poll and 30 s), its frames shown and
    heard of at once; from then, at ``fps``, through a display ``there`` and ``back`` away, every frame drawn."""
    night = RecordedNight()
    clock = night.clock
    tier = BalldontliePlan.ALL_STAR
    ledger = QuotaLedger(account_limits(balldontlie=tier))
    plan = board_plan(ledger=ledger, mlb=None, nfl=False, nba=tier)
    planned = planned_nba_source(plan, clock, night.fetch, ledger=ledger, tier=tier, log=lambda _: None)
    probe = HoldProbe()
    probe.recording = False
    display = LatentDisplay(profile, clock, probe)
    frame = timedelta(seconds=1.0 / fps)
    with probe.watching():
        loop = build_planned_loop(
            None,
            display,
            favorites=LAKERS,
            nba=NbaSource.of(planned),
            nba_delay=NBA_DELAY,
            settings=OWNER,
            marquee=SCROLL,
        )
        poller = Poller(plan, clock)
        warm_up(loop, poller, clock)
        start = clock.monotonic()
        watching, until = start + watch_from, start + watch_until
        while clock.monotonic() <= until:
            if not probe.recording and clock.monotonic() >= watching:
                probe.recording = True
                display.there, display.back = there, back
            poller.run_due()
            at = clock.read()
            loop.refresh(at)
            loop.paint(at)
            if probe.recording:
                clock.advance(frame)
                continue
            deadline, due = loop.next_deadline(clock.read()), plan.next_due()
            soonest = earliest(
                (
                    deadline + _NUDGE if deadline is not None else None,
                    max(due, at.monotonic + _POLLER_BEAT) if due is not None else None,
                    at.monotonic + _LONGEST_STEP,
                    watching,
                )
            )
            assert soonest is not None
            clock.advance(max(soonest.since(at.monotonic), _NUDGE))
    return probe.frames


PANTHERS = Favorites({League.NFL: ["CAR"]})
_A, _H = HomeAway.AWAY, HomeAway.HOME
_YOUNG = PlayerGameLine(
    name="B.Young", side=_A, completions=18, attempts=27, passing_yards=241, passing_touchdowns=2, times_sacked=2
)
_MAYFIELD = PlayerGameLine(
    name="B.Mayfield", side=_H, completions=22, attempts=31, passing_yards=268, passing_touchdowns=1, times_sacked=3
)
_McMILLAN = PlayerGameLine(name="T.McMillan", side=_A, receptions=6, receiving_yards=88, touchdowns=1)
_WINFIELD = PlayerGameLine(name="A.Winfield Jr.", side=_H, tackles=7, sacks=1.0, interceptions=1)
_BOX = FootballBox(
    line_score=BySide((7, 3), (0, 14)),
    teams=BySide(
        TeamGameStats(passing_yards=241, rushing_yards=88, first_downs=17, turnovers=1, penalties=5, penalty_yards=45),
        TeamGameStats(passing_yards=268, rushing_yards=54, first_downs=15, turnovers=2, penalties=7, penalty_yards=55),
    ),
    passers=BySide(_YOUNG, _MAYFIELD),
    recent=(_McMILLAN, _WINFIELD),
)
_SACK = PlaySummary(
    tone=PlayTone.STANDARD,
    headline="8 YARD SACK",
    detail="(Shotgun) B.Young sacked at CAR 32 for -8 yards (A.Winfield Jr.). Penalty on TB declined.",
    matchup=PlayMatchup(
        first=MatchupLine(won=False, role=PlayRole.SACKED, line=_YOUNG),
        second=MatchupLine(won=True, role=PlayRole.SACKER, line=_WINFIELD),
    ),
)
_RUN = PlaySummary(
    tone=PlayTone.STANDARD,
    headline="6 YARD RUN",
    detail="C.Hubbard up the middle to CAR 46 for 6 yards (A.Winfield Jr., L.David). Hubbard's longest of the day.",
)


def nfl_game(
    profile: PanelProfile,
    *,
    plays: int = 6,
    every: timedelta = timedelta(seconds=75),
    there: timedelta = THERE,
    back: timedelta = BACK,
    fps: float = FPS,
) -> list[ShownFrame]:
    """The frames the panel showed of a synthetic NFL game, the Panthers' and alone on the board, on the user's policy
    and scroll speed: an answer with its box at once, then ``plays`` answers ``every`` apart, each a play, a sack
    with its two players and a run by turns, the field moving on; then ``every`` more. At ``fps``, every frame drawn,
    through a display ``there`` and ``back`` away."""
    start = datetime(2026, 11, 22, 18, 0, tzinfo=timezone.utc)
    clock = FakeClock(start)
    feeds = FakeNflFeeds()
    queue = InterleavedCardQueue()
    game = an_nfl_game("401", away="CAR", home="TB")
    probe = HoldProbe()
    display = LatentDisplay(profile, clock, probe)
    display.there, display.back = there, back
    frame = timedelta(seconds=1.0 / fps)
    with probe.watching():
        loop = loop_module.AppLoop(
            schedules=(nfl_slate(game),),
            store=ContestStore(),
            pipeline=LiveBaseballPipeline(
                scorer=PriorityScorer(favorites=PANTHERS),
                delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(0)),
                factory=CardFactory(),
                queue=queue,
            ),
            queue=queue,
            registry=default_registry(),
            sink=display,
            fetch_feed=_no_baseball,
            football=LiveFootballPipeline(
                feeds=feeds, delay_policy=DelayPolicy(broadcast_lag=DurationSeconds(0)), queue=queue, favorites=PANTHERS
            ),
            settings=OWNER,
            favorites=PANTHERS,
            marquee=SCROLL,
        )
        feeds.answer(game, drive(10, 14, period=3, clock=840, to_go=70), clock.read(), box=_BOX)
        answered = 0
        until = clock.monotonic() + every * (plays + 1)
        due = clock.monotonic() + every
        while clock.monotonic() <= until:
            if answered < plays and clock.monotonic() >= due:
                answered += 1
                summary = _SACK if answered % 2 else _RUN
                state = drive(10, 14, period=3, clock=840 - 30 * answered, down=1 + answered % 3, to_go=70 - answered)
                play = FootballEvent(
                    key=f"play-{answered}", kind=FootballEventKind.PLAY, summary=summary, written_at=clock.now()
                )
                feeds.answer(game, state, clock.read(), events=(play,), box=_BOX)
                due = due + every
            at = clock.read()
            loop.refresh(at)
            loop.paint(at)
            clock.advance(frame)
    return probe.frames


def _no_baseball(game: TeamGame, now: datetime) -> LiveBaseballFeed:  # pragma: no cover - no baseball on this board
    raise AssertionError("no baseball game is on this board")
