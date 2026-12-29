"""The NBA live card's bottom panel: the play queue and the stat rotation, timed by the card's own turns on the board.

A live card's turn is 12 s in two 6 s halves, counted from the card's first frame on the board (the renderer's
`turn_half` reads the same count). The panel changes only on those half boundaries, so its plays line up with the
halves and the team rows keep alternating underneath. What it shows, in order:

- **The play queue.** A caption released through the delay waits its turn. One alone holds a whole 12 s turn. While
  two or more wait, they run, each for 6 s, and the run lasts until nothing eligible waits; plays that arrive during
  it join it. A timeout's caption, a ruling (a won challenge, a call taken back, a technical) and a foul-out hold a
  whole turn even in a run. A play that holds a whole turn carries its players' lines, for its second half: a
  foul-out's is the fouled-out player's, the last of it the live player panels show.
- **A turnover never holds up another play.** It goes up only with no other caption waiting beside it: one with a
  play waiting behind it is set aside, and said so (`set_aside`). Up, it gives way to a play that comes along as a
  stat panel does, at the next half boundary once it has had a half.
- **The rotation**, once no play waits: the line score, the two teams' box scores (their first line, then their
  second), then one player a team, a whole turn each, in that order, picking up where it left off whenever the card
  comes back. While a timeout lasts the line score sits out, so the stat panels rotate; without the players' lines
  (Free) the line score is the whole rotation. A stat panel gives way to a waiting play at its next half boundary, once
  it has had a half.
- **The players' duel**: each team's players go by the size of their plus-minus, largest first whichever way it
  points (`by_plus_minus_size`). The players' panel first shows each team's first, then the next rank each time while
  no player's plus-minus has changed since the last showing; a change on either team (a basket, a free throw) starts
  it over at the first, as does going past `PanelPolicy.player_ranks` or the longer roster.
- **A player who has fouled out** leaves the duel, but never ahead of the caption that says so: their line shows six
  fouls, and their foul-out has had its turn (taken the panel, or been dropped) or none is on its way
  (`PanelView.foul_outs_due`, or waiting here). So a board that began watching after the foul leaves them out from
  its first showing, and a correction back to five fouls brings them back. A showing keeps the players it went up
  with: the exclusion starts at the next one, which starts the duel over, as a plus-minus change does. A final's
  panel ranks every player: their lines are the game's story.
- **A break** (`at_break`): the end of a quarter, the half, the end of regulation, an overtime's intermission, and the
  final. Every one goes through the same rule: no caption shows, and the rotation runs on as in play, the line score
  included. A final's card has a panel of its own, its rotation starting at the line score (the stack's best
  players) and picking up where it left off on each of its turns, so its short repeats show the next panel.

**Staging**, as the NFL caption's: a caption starts only when a frame carrying it is confirmed shown (`shown`), and
only before its latest start (60 s after its release for a routine play, 120 s for a timeout, a ruling or a
foul-out); one no confirmed frame carried by then is dropped, never shown late, and said so (`missed`). One shown is
gone by its hard end (90 s, 150 s), and at a break, which shows no caption. A caption the players' lines told waits
for a slate read that arrived no earlier than those lines, so the score beside it has caught up with it.

A turn the card spends off the board spends nothing: a slot starts only on a confirmed frame, and the card's next
turn on the board starts its halves afresh, its run anew.

**A stale play** comes off at once when the score beside it rises (`blank`, by `omni.app.nba_score_hold`'s rule):
the panel stays blank to the next half boundary, and the play behind it goes up as if first.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum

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
from omni.core.enum import HomeAway
from omni.domain.basketball import BasketballPhase, BySide, PlayerLine
from omni.events.basketball import (
    BasketballCaption,
    CallReversed,
    ChallengeWon,
    FoulOut,
    TechnicalFoul,
    TimeoutTaken,
    Turnover,
)

__all__ = [
    "BREAKS",
    "BottomPanelQueue",
    "PanelPolicy",
    "PanelView",
    "QueuedCaption",
    "StatPanel",
    "at_break",
    "filler",
    "whole_turn",
]

_WHOLE_TURN = (TimeoutTaken, ChallengeWon, CallReversed, TechnicalFoul, FoulOut)

# The phases a carded game rests in between plays: a period's end (the quarters', regulation's, an overtime's), the
# half, and the final. A timeout isn't one: play is on around it, and its captions still show.
BREAKS = frozenset({BasketballPhase.END_OF_PERIOD, BasketballPhase.HALFTIME, BasketballPhase.FINAL})


def at_break(phase: BasketballPhase) -> bool:
    """Whether a game in ``phase`` is at a break: its panel shows no caption, and the stat panels rotate as in play."""
    return phase in BREAKS


def whole_turn(caption: BasketballCaption) -> bool:
    """Whether a caption holds a whole turn even in a run, and has the longer bounds: a timeout, a ruling, or a
    foul-out, which stays true for the rest of the game and whose second half is the player's last line on the live
    panels."""
    return isinstance(caption, _WHOLE_TURN)


def filler(caption: BasketballCaption) -> bool:
    """Whether a caption only fills a quiet moment, never holding up another play: a turnover."""
    return isinstance(caption, Turnover)


class StatPanel(Enum):
    """A stat panel of the rotation, in its order."""

    LINE_SCORE = "line score"
    TEAM_BOX = "team box"
    TEAM_BOX_SECOND = "team box, second line"
    PLAYER_LINES = "player lines"

    @property
    def following(self) -> StatPanel:
        return _ORDER[(_ORDER.index(self) + 1) % len(_ORDER)]


_ORDER = (StatPanel.LINE_SCORE, StatPanel.TEAM_BOX, StatPanel.TEAM_BOX_SECOND, StatPanel.PLAYER_LINES)
_BOX_PANEL = {BoxLine.FIRST: StatPanel.TEAM_BOX, BoxLine.SECOND: StatPanel.TEAM_BOX_SECOND}


@dataclass(frozen=True, slots=True, kw_only=True)
class PanelPolicy:
    """How the panel is timed: a half of the card's turn, how deep the players' panel goes, and a caption's latest
    start and hard end after its release, routine or for a timeout or a ruling."""

    half: timedelta = timedelta(seconds=6)
    player_ranks: int = 5
    routine_start_within: timedelta = timedelta(seconds=60)
    routine_hard_end: timedelta = timedelta(seconds=90)
    major_start_within: timedelta = timedelta(seconds=120)
    major_hard_end: timedelta = timedelta(seconds=150)

    def bounds(self, caption: BasketballCaption) -> tuple[timedelta, timedelta]:
        """How long after its release a caption may first go up, and when it's gone."""
        if whole_turn(caption):
            return self.major_start_within, self.major_hard_end
        return self.routine_start_within, self.routine_hard_end


@dataclass(frozen=True, slots=True, kw_only=True)
class QueuedCaption:
    """A caption released through the delay, staged for the panel: its place among the game's captions, the arrival
    of the read that first showed its play (``seen``), its bounds, the arrival a slate read beside it must have
    reached (the players' lines that told it), when it has one, and the lines of the players it features, as the
    read that told it had them."""

    order: int
    caption: BasketballCaption
    seen: MonotonicTime
    release: MonotonicTime
    latest_start: MonotonicTime
    hard_end: MonotonicTime
    after: MonotonicTime | None = None
    players: tuple[PlayerLine, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class PanelView:
    """What the card shows beside the panel this pass: whether play is on (a caption shows only then), whether a
    timeout is on, each team's players' lines (None without them), the arrival of the slate read on the card,
    whether the game is final, and the foul-outs on their way to the panel, not yet waiting here (told and still inside
    the delay, or held by the deriver with an and-one's basket): each keeps its player in the duel until it has had its
    turn."""

    live: bool
    timeout: bool
    lines: BySide[tuple[PlayerLine, ...]] | None
    shown: MonotonicTime | None
    final: bool = False
    foul_outs_due: frozenset[FoulOut] = frozenset()

    @classmethod
    def of(
        cls,
        phase: BasketballPhase,
        *,
        timeout: bool,
        lines: BySide[tuple[PlayerLine, ...]] | None,
        shown: MonotonicTime | None,
        foul_outs_due: frozenset[FoulOut] = frozenset(),
    ) -> PanelView:
        """The view of a card in ``phase``: play is on unless it's at a break (`at_break`), the one rule every break
        goes through."""
        final = phase is BasketballPhase.FINAL
        return cls(
            live=not at_break(phase),
            timeout=timeout,
            lines=lines,
            shown=shown,
            final=final,
            foul_outs_due=foul_outs_due,
        )


_NONE_OUT: BySide[frozenset[str]] = BySide(frozenset(), frozenset())


def _in_game(lines: BySide[tuple[PlayerLine, ...]], out: BySide[frozenset[str]]) -> BySide[tuple[PlayerLine, ...]]:
    """Each team's players the duel ranks: all but those ``out`` names who have fouled out. A name and a line both, so
    a teammate sharing the short name stays, and a correction back to five fouls puts the player back."""

    def kept(side: HomeAway) -> tuple[PlayerLine, ...]:
        return tuple(line for line in lines[side] if not (line.fouled_out and line.name in out[side]))

    return BySide(kept(HomeAway.AWAY), kept(HomeAway.HOME))


_Standing = dict[str, tuple[int, ...]]  # a team's plus-minus by name: a tuple, for players sharing a short name


def _standing(lines: Sequence[PlayerLine]) -> _Standing:
    found: dict[str, list[int]] = {}
    for line in lines:
        found.setdefault(line.name, []).append(line.plus_minus)
    return {name: tuple(sorted(values)) for name, values in found.items()}


def _standings(lines: BySide[tuple[PlayerLine, ...]]) -> BySide[_Standing]:
    return BySide(_standing(lines.away), _standing(lines.home))


def _moved(before: BySide[_Standing], lines: BySide[tuple[PlayerLine, ...]]) -> bool:
    """Whether the duel has changed since ``before``, on either team: a player's plus-minus, or a player gone from it
    (fouled out), which moves those below up a rank. A player new to it (a first line, or one back from a correction)
    has none that changed."""
    now = _standings(lines)
    return any(now[side].get(name) != values for side in HomeAway for name, values in before[side].items())


@dataclass(slots=True)
class _Slot:
    """What the panel shows for one or two halves: a caption (with its place in a run), a stat panel, or neither,
    blank to the half's end once a caption up went stale (`BottomPanelQueue.blank`)."""

    halves: int
    caption: QueuedCaption | None = None
    place: int | None = None
    stat: StatPanel | None = None
    rank: int = 0
    standing: BySide[_Standing] | None = None  # the players' panel's: each player's plus-minus as it went up
    out: BySide[frozenset[str]] = _NONE_OUT  # the players' panel's: those out of the game as it went up
    started: MonotonicTime | None = None
    occurrence: int | None = None

    @property
    def gives_way(self) -> bool:
        """Whether a play waiting behind the slot ends it at the next half boundary: a stat panel's, or a filler's."""
        return self.caption is None or filler(self.caption.caption)

    @property
    def blank(self) -> bool:
        return self.caption is None and self.stat is None

    def carried_by(self, bottom: BottomPanel) -> bool:
        """Whether a frame's bottom panel is this slot's."""
        if self.blank:
            return False  # it starts when the caption up goes stale, never from a later frame: the card's next turn
        if self.caption is not None:
            return isinstance(bottom, CaptionPanel) and bottom.caption == self.caption.caption
        if self.stat is StatPanel.PLAYER_LINES:
            return isinstance(bottom, PlayerLinesPanel) and bottom.rank == self.rank
        if self.stat is StatPanel.LINE_SCORE:
            return isinstance(bottom, LineScorePanel)
        return isinstance(bottom, TeamBoxPanel) and _BOX_PANEL[bottom.line] is self.stat


class BottomPanelQueue:
    """One game's bottom panel: its waiting captions, the slot up, the run and the rotation's place."""

    def __init__(self, policy: PanelPolicy = PanelPolicy()) -> None:
        self._policy = policy
        self._waiting: list[QueuedCaption] = []
        self._slot: _Slot | None = None
        self._occurrence: int | None = None  # the card's latest turn on the board
        self._since: MonotonicTime | None = None  # its first confirmed frame
        self._on_air = False  # the latest confirmed frame was the card's
        self._run = 0  # captions started in the current run
        self._next = StatPanel.LINE_SCORE
        self._rank = 0  # the players' panel's next rank, while no plus-minus changes
        self._standing: BySide[_Standing] | None = None  # each player's plus-minus as the last players' panel went up
        self._ready: MonotonicTime | None = None  # when a play was first seen waiting behind the slot up
        self._missed: list[QueuedCaption] = []
        self._set_aside: list[QueuedCaption] = []

    @property
    def policy(self) -> PanelPolicy:
        return self._policy

    def offer(self, caption: QueuedCaption) -> None:
        """A caption cleared the delay: it waits its turn."""
        self._waiting.append(caption)

    def shown(self, occurrence: int, at: MonotonicTime, bottom: BottomPanel) -> None:
        """A frame of the card was confirmed shown at ``at``, in its turn ``occurrence``, carrying ``bottom``: a new turn
        starts its halves; the slot it carried starts, if it hadn't (a caption only before its latest start)."""
        self._on_air = True
        slot = self._slot
        if occurrence != self._occurrence:
            self._occurrence, self._since, self._run = occurrence, at, 0
            if slot is not None and slot.started is not None:
                slot.started, slot.place = None, None  # cut short by the card's leaving: it starts again with it
        if slot is None or slot.started is not None or not slot.carried_by(bottom):
            return
        caption = slot.caption
        if caption is not None and at >= caption.latest_start:
            return  # too late: dropped at the next pass
        slot.started, slot.occurrence, self._ready = at, occurrence, None
        if caption is not None:
            self._waiting = [each for each in self._waiting if each is not caption]
            self._run = slot.place if slot.place is not None else 0

    def off_air(self) -> None:
        """Another card's frame was confirmed: this card's turn on the board is over, and its run with it."""
        self._on_air, self._run = False, 0

    def bottom(self, now: MonotonicTime, view: PanelView) -> BottomPanel:
        """What the panel shows as of ``now``: the slot up, or once it's over the next one."""
        self._expire(now)
        slot = self._slot
        if slot is not None and slot.started is not None and not self._over(slot, now, view):
            return self._draw(slot, view)
        if slot is not None and slot.started is not None:
            self._finish(slot)
        self._slot = slot = self._propose(view)
        return self._draw(slot, view)

    def up(self) -> QueuedCaption | None:
        """The caption the panel shows, as of its last `bottom`; None for a stat panel or a blank."""
        return self._slot.caption if self._slot is not None else None

    def behind(self, view: PanelView) -> list[QueuedCaption]:
        """The captions waiting to go up beside the card as it is, in their order, after the one up: those the next
        slots would take."""
        up = self.up()
        return [caption for caption in self._eligible(view) if caption is not up]

    def drawn(self, view: PanelView) -> BottomPanel:
        """The panel up, as of its last `bottom`, drawn beside ``view``: a stat panel from its lines."""
        assert self._slot is not None  # `bottom` always leaves a slot up
        return self._draw(self._slot, view)

    def blank(self, now: MonotonicTime) -> None:
        """The caption up went stale (`omni.app.nba_score_hold`): it comes off at once, and the panel stays blank to the
        next half boundary. Only a caption a confirmed frame started is up; one still waiting for a frame is left to
        the next pass. The blank ends a run: the play that follows it goes up as if first."""
        slot = self._slot
        if slot is None or slot.caption is None or slot.started is None:
            return
        self._slot, self._run = _Slot(halves=1, started=now, occurrence=slot.occurrence), 0

    def missed(self) -> list[QueuedCaption]:
        """The captions dropped unseen since the last ask: past their latest start before a frame carried them."""
        missed, self._missed = self._missed, []
        return missed

    def set_aside(self) -> list[QueuedCaption]:
        """The fillers set aside since the last ask, for a play waiting behind them."""
        set_aside, self._set_aside = self._set_aside, []
        return set_aside

    def next_change(self, now: MonotonicTime, view: PanelView) -> MonotonicTime | None:
        """When the panel next changes by itself, as of ``now``: a waiting caption's latest start, and while the card
        is up, the slot's end and, for a play waiting behind a stat panel or a filler, the next half boundary."""
        instants = [caption.latest_start for caption in self._waiting]
        slot, since = self._slot, self._since
        if self._on_air and slot is not None and since is not None:
            start = slot.started if slot.started is not None and slot.occurrence == self._occurrence else now
            half = self._half(start)
            instants.append(self._boundary(half + slot.halves))
            if slot.gives_way and self._ready is not None:
                instants.append(self._boundary(max(half, self._half(self._ready)) + 1))
        return min((instant for instant in instants if instant > now), default=None)

    def reset(self) -> None:
        """A host's gap: the waiting captions, the slot up and the card's turn are history. The rotation's place
        stays."""
        self._waiting, self._slot, self._occurrence, self._since, self._run = [], None, None, None, 0
        self._on_air, self._ready = False, None

    # --- choosing ---------------------------------------------------------------------------------------------

    def _expire(self, now: MonotonicTime) -> None:
        """Waiting captions past their latest start are dropped, and said so; so is a proposed caption no frame
        carried in time."""
        late = [caption for caption in self._waiting if now >= caption.latest_start]
        self._waiting = [caption for caption in self._waiting if now < caption.latest_start]
        self._missed += late
        slot = self._slot
        if slot is not None and slot.started is None and slot.caption is not None and slot.caption in late:
            self._slot = None

    def _over(self, slot: _Slot, now: MonotonicTime, view: PanelView) -> bool:
        """Whether the slot up is done: its turn on the board ended, its halves ran, a caption at a break or past its
        hard end, or a stat panel or a filler at the first half boundary after it has had a half and a play was seen
        waiting."""
        started = slot.started
        assert started is not None
        if slot.occurrence != self._occurrence or now >= self._boundary(self._half(started) + slot.halves):
            return True
        caption = slot.caption
        if caption is not None and (not view.live or now >= caption.hard_end):
            return True
        if slot.blank and not view.live:
            return True
        if not slot.gives_way:
            return False
        if self._ready is None and self._eligible(view):
            self._ready = now
        return self._ready is not None and self._half(now) > max(self._half(started), self._half(self._ready))

    def _finish(self, slot: _Slot) -> None:
        """A slot that ran: a stat panel moves the rotation on, and the players' panel its next rank."""
        if slot.stat is None:
            return
        self._next = slot.stat.following
        if slot.stat is StatPanel.PLAYER_LINES:
            self._rank, self._standing = slot.rank + 1, slot.standing

    def _propose(self, view: PanelView) -> _Slot:
        """The next slot: the first eligible caption, in a run while two or more wait; otherwise the rotation's next
        stat panel. A filler first in line with another caption behind it is set aside."""
        eligible = self._eligible(view)
        while len(eligible) > 1 and filler(eligible[0].caption):
            passed = eligible.pop(0)
            self._waiting.remove(passed)
            self._set_aside.append(passed)
        if eligible:
            caption = eligible[0]
            running = self._run > 0 or len(eligible) >= 2
            halves = 2 if whole_turn(caption.caption) or not running else 1
            return _Slot(halves=halves, caption=caption, place=self._run + 1 if running else None)
        self._run = 0
        stat = self._next
        while stat not in self._cycle(view):
            stat = stat.following
        self._next = stat
        if stat is not StatPanel.PLAYER_LINES:
            return _Slot(halves=2, stat=stat)
        assert view.lines is not None  # the players' panel is in the rotation only with the lines
        out = self._out(view.lines, view)
        lines = _in_game(view.lines, out)
        depth = min(self._policy.player_ranks, max(len(lines.away), len(lines.home)))
        moved = self._standing is not None and _moved(self._standing, lines)
        rank = self._rank = 0 if moved or self._rank >= depth else self._rank
        return _Slot(halves=2, stat=stat, rank=rank, standing=_standings(lines), out=out)

    def _out(self, lines: BySide[tuple[PlayerLine, ...]], view: PanelView) -> BySide[frozenset[str]]:
        """Each team's players out of the duel as a showing goes up: until the final, those whose ``lines`` show they've
        fouled out, but for one whose foul-out is still to have its turn, on its way (`PanelView.foul_outs_due`) or
        waiting here. A foul-out that took the panel, or was dropped, has had it; so has one never told, for a board
        that began watching after the foul."""
        if view.final:
            return _NONE_OUT
        due = view.foul_outs_due | {each.caption for each in self._waiting if isinstance(each.caption, FoulOut)}

        def out(side: HomeAway) -> frozenset[str]:
            return frozenset(
                line.name for line in lines[side] if line.fouled_out and FoulOut(side=side, player=line.name) not in due
            )

        return BySide(out(HomeAway.AWAY), out(HomeAway.HOME))

    def _eligible(self, view: PanelView) -> list[QueuedCaption]:
        """The waiting captions that may go up beside the card as it is: only while play is on, and one the players'
        lines told only beside a slate read no older than those lines."""
        if not view.live:
            return []
        return [
            caption
            for caption in self._waiting
            if caption.after is None or (view.shown is not None and view.shown >= caption.after)
        ]

    @staticmethod
    def _cycle(view: PanelView) -> Sequence[StatPanel]:
        """The stat panels the rotation runs through now."""
        if view.lines is None:
            return (StatPanel.LINE_SCORE,)
        if view.timeout:
            return _ORDER[1:]
        return _ORDER

    def _draw(self, slot: _Slot, view: PanelView) -> BottomPanel:
        """The slot as the payload carries it: a caption (with its players' lines when it holds a whole turn) or a
        stat panel."""
        caption = slot.caption
        if caption is not None:
            return CaptionPanel.of(caption.caption, caption.players if slot.halves == 2 else ())
        if slot.blank:
            return BlankPanel()
        if slot.stat is StatPanel.TEAM_BOX_SECOND and view.lines is not None:
            return TeamBoxPanel.of(view.lines.away, view.lines.home, BoxLine.SECOND)
        if slot.stat is StatPanel.LINE_SCORE or view.lines is None:
            return LineScorePanel()
        if slot.stat is StatPanel.TEAM_BOX:
            return TeamBoxPanel.of(view.lines.away, view.lines.home)
        players = _in_game(view.lines, slot.out)  # the players out as it went up: none goes mid-showing
        return PlayerLinesPanel.ranked(slot.rank, players.away, players.home)

    # --- the card's halves ------------------------------------------------------------------------------------

    def _half(self, at: MonotonicTime) -> int:
        """Which half of the card's time on the board ``at`` falls in."""
        since = self._since
        assert since is not None
        return int(max(at.since(since), timedelta(0)) // self._policy.half)

    def _boundary(self, half: int) -> MonotonicTime:
        """When the card's ``half``-th half begins."""
        since = self._since
        assert since is not None
        return since + self._policy.half * half
