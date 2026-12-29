"""ShadowLane: a second board policy beside the board, deciding from the board's own input, for the trace alone.

A candidate policy runs in shadow before it may drive the board (`BOARD_POLICY.md` §3.6, `omni-board-policy/5`); a
replay can run the board's own policy in shadow too, as a control decided by the same mechanics. Either way its rules
are the board's own policy's or a layer over them (policy 5 over the board's 4, or 3), never another base's, so what it
decides differs from the board's by the layer alone. The shadow is a second board (`BoardSession`) with a director of
those rules, deciding from the very input the board decides from: its cards, their source's health and the
`PolicyView` of released facts, as one published value.
What it books, credits, owes, holds and cools down is its own:
- **its own queue** (`InterleavedCardQueue.adopt`): the board's published cards, with bookings of its own, so the
  board's turns, reminders and "aired" marks never move because of it;
- **simulated receipts:** every cue is taken as shown the moment it's cued, as a display that confirms at once would;
  nothing is drawn or sent;
- **nothing flows back:** it reads no source, holds nothing in a delay, and tells no pipeline of a frame, so the
  board's cards, credit, captions and requests are the same with it or without it.

**Its time.** Each step first runs the shadow's own deadlines since its last step on the input it had (a turn's end, a
lease running out, a hold), then takes the board's newest input, then decides at the step's instant, so what it decides
doesn't hang on how often the board happens to paint. An interruption the board takes in reaches it too, at the same
point: its deadlines up to the interruption first, then none from inside the gap.

What it decided, and the cards it would have put up and taken down, come back from each step (`ShadowStep`) for the
trace to write beside the board's own, marked as the shadow's, stamped with the generation of the input it decided from
so a trace can check it read the same refresh as the board's cue.

**Its budget.** A step or an interruption can be given ``overdue``, asked before each of its own deadlines it catches up
on: once that says time is up, it stops there (`ShadowOverran`), partway, so what it decides no longer compares with the
board. Keeping a running shadow apart from the board (stepping it after the board's frame, on a worker thread of its
own the frame never waits on, timing each whole step, stopping it when it fails or overruns) is the app loop's
(`omni.app.loop`). A shadow keeps no lock: it's stepped from one thread at a time, in its paints' order, and reads only
the board's published input, which nothing changes once it's published.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from omni.core.clock import ClockReading, MonotonicTime
from omni.core.enum import PanelProfile
from omni.policy.names import PolicyName
from omni.preferences.favorites import Favorites
from omni.queue.scheduler import InterleavedCardQueue
from omni.tower.board import BoardInput, BoardPayload, BoardSession
from omni.tower.decisions import PolicyDecision
from omni.tower.director import DirectorPolicy, PolicyDirector
from omni.tower.interruption import Interruption
from omni.tower.lane import LaneChange

if TYPE_CHECKING:
    from omni.policy.settings import PolicySettings

__all__ = ["Overdue", "ShadowLane", "ShadowOverran", "ShadowStep"]

_CATCH_UP = 100_000  # the most deadlines one step runs: far more than a day's turns, so a bug can't spin forever

Overdue = Callable[[], bool]  # whether a step has run past its time


@dataclass(frozen=True, slots=True)
class ShadowStep:
    """What the shadow did over one step: the cards it would have put up and taken down, and what it decided."""

    policy: PolicyName
    base: PolicyName | None = None  # the policy a layered one sits on
    changes: tuple[LaneChange[BoardPayload], ...] = ()
    decisions: tuple[PolicyDecision, ...] = ()
    generation: int = 0  # the input it decided from (`BoardInput.generation`), to pair it with the board's cue

    def __bool__(self) -> bool:
        return bool(self.changes or self.decisions)


class ShadowOverran(Exception):
    """A shadow ran past its time catching up on its own deadlines, and stopped partway: from here, what it decides no
    longer compares with the board."""


class ShadowLane:
    """A policy's board beside the real one (a candidate, or a control): the same input, its own queue, simulated
    receipts."""

    def __init__(
        self, profile: PanelProfile, settings: PolicySettings, *, favorites: Favorites, rules: DirectorPolicy
    ) -> None:
        if not PolicyDirector.decides(settings):
            raise ValueError(f"a shadow runs beside a ranked policy (3 or 4), not {settings.policy.value}")
        self._policy = rules.name
        self._base = rules.base
        self._session = BoardSession(
            InterleavedCardQueue(), profile, settings=settings, favorites=favorites, rules=rules
        )
        self._followed: BoardInput | None = None
        self._last: ClockReading | None = None  # its last decision

    @property
    def policy(self) -> PolicyName:
        """The policy it runs."""
        return self._policy

    @property
    def base(self) -> PolicyName | None:
        """The policy its own sits on, when it's a layer over one (policy 5 over the board's policy 4)."""
        return self._base

    def step(self, board: BoardInput, at: ClockReading, *, overdue: Overdue | None = None) -> ShadowStep:
        """The board decided from ``board`` at ``at``: run the shadow's own deadlines up to then, take that input,
        and decide at ``at``. Given ``overdue``, the catch-up stops with `ShadowOverran` once it says time is up."""
        self._catch_up(at, overdue)
        if board is not self._followed:
            self._followed = board
            self._session.follow(board)
        self._decide(at)
        changes, decisions = tuple(self._session.changes()), tuple(self._session.decisions())
        return ShadowStep(self._policy, self._base, changes, decisions, generation=board.generation)

    def next_deadline(self, at: ClockReading) -> MonotonicTime | None:
        """When the shadow next decides by itself, as of ``at`` (a step runs it then anyway, catching up)."""
        return self._session.next_deadline(at) if self._last is not None else None

    def interrupted(self, interruption: Interruption, *, overdue: Overdue | None = None) -> None:
        """The board was interrupted: the shadow's deadlines up to the gap run first, then it takes the interruption
        in as the board does, and nothing from inside the gap is decided. ``overdue`` bounds the catch-up as a step's
        does."""
        self._catch_up(interruption.before, overdue)
        self._session.interrupted(interruption)
        if self._last is not None:
            self._last = interruption.after

    def _catch_up(self, at: ClockReading, overdue: Overdue | None) -> None:
        """Decide at each of the shadow's own deadlines after its last decision and before ``at``, while ``overdue``,
        when given, says there's time."""
        last = self._last
        if last is None:
            return
        for count in range(_CATCH_UP):
            deadline = self._session.next_deadline(last)
            if deadline is None or not last.monotonic < deadline < at.monotonic:
                return
            if overdue is not None and overdue():
                raise ShadowOverran(f"out of time after {count} of its own deadlines, still behind")
            last = ClockReading(at.project(deadline), deadline)
            self._decide(last)
        raise RuntimeError("the shadow's deadlines didn't settle")  # pragma: no cover - a policy bug, never a state

    def _decide(self, at: ClockReading) -> None:
        """Cue the shadow's board at ``at``, and take its cue as shown at once."""
        cue = self._session.cue(at)
        self._session.committed(cue, at)
        self._last = at
