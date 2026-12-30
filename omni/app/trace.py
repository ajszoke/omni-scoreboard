"""Basic decision traces: what the board put up, when, why, and what took it down.

One line per change, so a running board's log reads as a story rather than a heartbeat:

    versions: policy omni-board-policy/1 | config omni-config/1 ee88362b3fae | rules omni-rules/2026.1 | ...
    config ee88362b3fae: delay=45s;favorites=mlb:ATL,mlb:COL;meter=off;odds=on;profile=quad_128x64;...
    refresh 2026-06-17 19:05:12-04:00 in 0.0s: source fresh | next 2026-06-17 19:05:31-04:00
    up 2026-06-17 19:05:12-04:00: mlb:mlb_statsapi:745123:live (rotation) | away COL base tile meter #C4CED4 | ...
    down 2026-06-17 19:05:24-04:00: mlb:mlb_statsapi:745123:live (ran its time, 12.0s)
    frame 2026-06-17 19:31:40-04:00: idle (nothing eligible)

Each time is written with its date and its offset from UTC, in the board's zone (`omni.core.log_line.log_time`); the
examples below show the time of day alone. A line that can't be written (a full disk) is counted and dropped, never
raised, so the trace never stops the board, and the first line written after says how many went (``trace: 3 lines
couldn't be written``).

- A **versions** line names what the run decides with (`omni.app.versions`): when the run starts, and again
  only if any of it changes. A **config** line under it spells out the settings its digest stands for,
  whenever that digest is new.
- A **refresh** line is written when the source's health, the number of games held in the TV delay, or
  the games the schedule calls final that their feed doesn't yet change, and whenever a refresh drops a
  game or a play, misses a card, reveals a final or corrects one, or a league's quota changes. Each one names the
  next refresh due by itself. Under it, a league whose quota now holds its schedule back says why, on a line of
  its own (``nfl quota: NFLMeta Free spent for 2026-11: switch to Builder``), as does one whose quota has let go
  (``nfl quota: clear``): the board's health is its healthiest league's, so a spent account would otherwise sit
  behind another league's healthy one. A card that left without airing is named with why (`unseen`), a final
  with when its game ended and what that rests on, which orders the finals, a final whose result a later answer
  changed (`corrected`), and each game whose result waits for its feed to say final (`unconfirmed`).
- A **field** line under a refresh names a live football card whose field basis changed with an answer the pass
  took (`omni.domain.football_basis.FieldBasis`): what became of the scoreboard's down line, and what the plays put
  in the down's place or beside it, in typed reasons alone (``field: nfl:nflmeta:22920:live unreadable (no spot) |
  kickoff (score)``). No score, down, spot, clock, play or feed word goes into one.
- A **try** line under a refresh names a live football card's touchdown try once it settles
  (`omni.domain.football_basis.SettledTry`): the kind it turned out to be and what told it, then each down line the
  scoreboard showed while it was owed, part by part in our own classes, with how many answers showed it (``try:
  nfl:nflmeta:22920:live kick (plays) | left behind x2; taken: ball scorer, down given, distance kick, spot kick,
  words down x1``). No score, side, yardage, clock, play or feed word goes into one.
- An **up** line is written at a card's first committed frame, with why the queue chose it and how its
  teams were drawn: logo variant, tile or color bar, meter color, and the contrast policy that chose
  them. A **frame** line is written when an explicit frame goes up, with why.
- A **down** line says why a card came down and how long it was up; a **drop** line names a card that
  came down before it ever drew. A **stale** line marks a card going up, or turning, stale. A **note**
  line is something else the board decided, such as finding no base card for the turn it owes one.
- A paint failure is written once when it starts, and once when frames commit again.
- An **interrupted** line is an interruption the board took in (`omni.tower.interruption`): a host suspend (and
  whether its clock is trusted), a process stall or an output loss, how long the gap ran, the display's sessions
  either side, its last confirmed frame and the frames in flight. A **resumed** line names the first frame up after
  it (the up or frame line before it names what), and the display time unknown after output losses so far.
- An **ended** line closes the trace, once, as the run ends (`RunEnd`): stopped, or failed when an error ended it;
  then counts alone: the frames drawn and handed over, those the display confirmed, and the cards put up
  (``ended 23:10:05: stopped | frames drawn 41230, confirmed 41228 | cards up 312``). A trace with no ended line
  was cut off: a kill, a hard crash or a pulled plug, so what came after its last line is unknown.

Under `omni-board-policy/3` the board's decisions (`omni.tower.decisions`) are written too, one line each, with
the policy's factors as fields and the "why this card" sentence last:

    base 19:05:12 omni-board-policy/3: mlb:mlb_statsapi:746:live (weighted) | G 0.620 proxy F 4.00 T 1.000 Q 0.500 | ...
    promotion 19:05:30 omni-board-policy/3: mlb:mlb_statsapi:747:bigplay:9 (major) | I 1.200 late winner on model | ...
    lease 19:05:18: opened mlb:mlb_statsapi:746 mlb mound visit @ m1 | 36.0s left | 1 guest

- A **base** line is a base turn: its game's ``G`` (and what it rests on), ``F`` (marked ``primetime`` or
  ``preseason`` when that set it), ``T`` and ``Q``; its target share of all base airtime, its league's, and its share
  within the league; its actual share so far; its debt and its league's; and any rescue, or the favorites' break it
  fills. A **clamp** line is a debt held at the limit.
- A **promotion** line is a promoted card's confirmed start: its ``I``, the bar and its context, the hold's
  deadline, and the cooldown it starts. A **wait** line is why a candidate didn't start, written when that
  changes; an **unspent** line is a cued promotion rejected at its first frame.
- A **lease** line is a favorite's break lease opened, revoked, ended, lapsed or refused; a **guest** line is a
  card admitted into a break or refused, and a **yield** line one giving the board back when the break closed.
- A **card** line is an ordinary card's turn, and a **cap** line the non-base cap binding.

Beside a shadow (`omni.tower.shadow`, ``--shadow-policy 5``), what the candidate decided is written too, each line
marked ``shadow`` and naming its policy: its base, card and promotion lines, its leases and guests, and the cards it
would have put up and taken down. A **shadow** line names the policy and the one it layers over, the board's own
(``shadow omni-board-policy/5 over omni-board-policy/4: beside the board, for the trace alone``), before its first other
line, and again if that changes. Under `omni-board-policy/5` a base line adds the game's red-zone factor and both its
weights (``RZ 1.19 b 3.21 turn 3.82 mass 3.36``) and its league's target with every factor at 1, and an **rz** line
is a game's factor changing: why it's 1 if it is, the touchdown reference's figures (``W 36.9% -> 46.3%
(+9.4 pp, S 9.4 pp)``), the model, the branch and the release generation, both weights, and the game's and its
league's shares with the factor and without it, before and after the favorite floor.

A shadow never stops the board. A **shadow stopped** line says one was stopped for the rest of the run, why, and on
which of the board's inputs (``shadow stopped 19:05:12 omni-board-policy/5 over omni-board-policy/4: its step failed
(RuntimeError: ...) on input 412 | its comparison is unusable from here; the board carries on``), an overrun in counts
alone (``it ran past its time (its step ran 900 ms, past its 500 ms)``); a **shadow untraced** line, that its lines
couldn't be written, so none of its are from then on. Either way, nothing about the comparison counts from that
instant. A shadow on its worker reports its steps a paint or more after their own, each line at its own instant.

A record of the panel never stops the board either. A **watcher stopped** line says a panel watcher raised and is told
nothing more this run, by its class and the type of what it raised alone (``watcher stopped 19:05:12: NbaPanelRecorder
raised OSError | it hears no more of the panel this run; the board carries on``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, tzinfo
from enum import Enum

from omni.app.loop import Painted, Presentation, Refresh, ShadowStopped
from omni.app.versions import ShadowVersion, Versions
from omni.core.clock import ClockReading, MonotonicTime
from omni.core.colors import RGBColor
from omni.core.enum import League, StrEnumMixin
from omni.core.log_line import log_time, try_log
from omni.policy.ledger import DebtClamp
from omni.renderers.visual_treatment import MarkTreatment
from omni.tower.board import BoardFrame, BoardPayload
from omni.tower.interruption import Interruption
from omni.tower.decisions import (
    BaseTurnNote,
    CapNote,
    CardNote,
    ClampNote,
    GuestNote,
    LeaseEvent,
    LeaseNote,
    PolicyDecision,
    PromotionNote,
    RedZoneNote,
    UnspentNote,
    WaitNote,
    YieldNote,
    aired_words,
    event_words,
    f_words,
    factored_words,
    judged_words,
    red_zone_words,
    refused_guest,
)
from omni.tower.lane import ChangeKind, LaneChange
from omni.tower.shadow import ShadowStep

__all__ = ["DecisionTracer", "RunEnd"]


class RunEnd(StrEnumMixin, str, Enum):
    """How a run's trace ended, on its ended line."""

    STOPPED = "stopped"  # asked to stop: an interrupt, as the owner's stop sends, or an exit
    FAILED = "failed"  # an error ended the run

    @classmethod
    def of(cls, error: BaseException | None) -> RunEnd:
        """How a run that ended with ``error`` ended (None: it returned)."""
        return cls.FAILED if isinstance(error, Exception) else cls.STOPPED


class DecisionTracer:
    """Writes the app's refreshes and the board's changes as one-line traces, each when something changes."""

    def __init__(self, log: Callable[[str], None], *, timezone: tzinfo | None = None) -> None:
        self._write = log
        self._unwritten = 0  # lines dropped since the last one written
        self._timezone = timezone
        self._last_refresh: tuple[object, ...] | None = None
        self._quotas: dict[League, str | None] = {}  # each league's quota word, as last written
        self._stale: bool = False
        self._paint_error: str | None = None
        self._versions: Versions | None = None
        self._shadows: set[ShadowVersion] = set()  # each shadow policy whose name is written
        self._untraced: set[ShadowVersion] = set()  # each shadow policy whose lines couldn't be written
        self._drawn = 0  # for the ended line: frames drawn and handed over, those the display confirmed, cards put up
        self._confirmed = 0
        self._cards = 0

    @property
    def unwritten(self) -> int:
        """How many lines were dropped, unwritten, that no line has yet said went."""
        return self._unwritten

    def _log(self, line: str) -> None:
        """Write ``line``, never raising: a write that fails is counted and dropped, so a full disk never stops the
        thread tracing (the frame loop's, the refresh worker's). The first line written after says how many went."""
        if self._unwritten and try_log(self._write, f"trace: {self._unwritten} lines couldn't be written"):
            self._unwritten = 0
        if not try_log(self._write, line):
            self._unwritten += 1

    def versions(self, versions: Versions) -> None:
        """Write what the run decides with: the first time, and after that only when any of it changed."""
        if versions == self._versions:
            return
        last, self._versions = self._versions, versions
        self._log(versions.line())
        if last is None or last.config.digest != versions.config.digest:
            self._log(versions.config.line())

    def refreshed(self, refresh: Refresh, *, took: timedelta, next_at: datetime | None) -> None:
        health = refresh.health
        pipeline = refresh.pipeline
        key = (health.source, health.reason, health.held, health.unfed, pipeline.unconfirmed)
        dropped = pipeline.skipped + pipeline.warnings
        news = dropped or refresh.unseen or pipeline.ends or pipeline.corrections or pipeline.fields or pipeline.tries
        quotas = [league for league in refresh.leagues if league.quota != self._quotas.get(league.league)]
        if key == self._last_refresh and not news and not quotas:
            return
        self._last_refresh = key
        line = f"refresh {self._clock(refresh.at)} in {took.total_seconds():.1f}s: source {health.source.value}"
        if health.reason:
            line += f" ({health.reason})"
        if health.held:
            line += f" | held {health.held}"
        if health.unfed:
            line += f" | unfed {health.unfed}"
        self._log(line + f" | next {self._clock(next_at) if next_at is not None else '-'}")
        for league in quotas:
            self._quotas[league.league] = league.quota
            self._log(f"  {league.league.value} {league.quota or 'quota: clear'}")
        for note in dropped:
            self._log(f"  dropped: {note}")
        for missed in refresh.unseen:
            self._log(f"  unseen: {missed.card.id.raw} ({missed.reason.value})")
        for card, basis in pipeline.fields:
            self._log(f"  field: {card.raw} {basis.words}")
        for card, settled in pipeline.tries:
            self._log(f"  try: {card.raw} {settled.words}")
        for card, ended in pipeline.ends:
            self._log(f"  final: {card.raw} ended {self._clock(ended.at)} ({ended.basis.value})")
        for card in pipeline.corrections:
            self._log(f"  corrected: {card.raw}")
        for game in pipeline.unconfirmed:
            self._log(f"  unconfirmed: {game} (final on the schedule; its feed hasn't said so)")

    def painted(self, painted: Painted) -> None:
        if painted.render_error is None:
            self._drawn += 1
        self._confirmed += len(painted.confirmed)
        for interruption in painted.interrupted:
            self._log(self._interruption(interruption))
        for change in painted.changes:
            self._changed(change, painted)
        for note in painted.notes:
            self._log(f"note {self._clock(painted.at)}: {note.value}")
        self.decided(painted.decisions)
        for step in painted.shadows:
            self._shadow(step, painted.at)
        for stopped in painted.stopped:
            self._log(self._stopped(stopped))
        for unwatched in painted.watchers_stopped:
            self._log(
                f"watcher stopped {self._clock(painted.at)}: {unwatched.watcher} raised {unwatched.error} | it hears no"
                " more of the panel this run; the board carries on"
            )
        if painted.render_error is not None:
            if painted.render_error != self._paint_error:
                self._paint_error = painted.render_error
                self._log(f"paint failed: {painted.render_error}")
            return
        if self._paint_error is not None:
            self._paint_error = None
            self._log("paint recovered")
        if painted.shown is not None and painted.stale and not self._stale:
            self._log(f"stale {self._clock(painted.at)}: {painted.shown.raw}")
        self._stale = painted.stale
        resumed = painted.resumed
        if resumed is not None:
            unknown = painted.unknown_display.total_seconds()
            self._log(
                f"resumed {self._clock(painted.at)}: the first frame since {resumed.reason.value} {resumed.serial}"
                f" | unknown display {unknown:.1f}s so far"
            )

    def _interruption(self, interruption: Interruption) -> str:
        line = (
            f"interrupted {self._clock(interruption.after.utc)}: {interruption.reason.value} {interruption.serial}"
            f" ({interruption.gap.total_seconds():.1f}s"
        )
        if interruption.host:
            line += ", clock trusted)" if interruption.clock_trusted else ", clock untrusted)"
        else:
            line += f" since its last word) | session {interruption.old_session}->{interruption.new_session}"
        swap = interruption.last_swap
        line += f" | last swap {self._clock(swap.utc) if swap is not None else '-'}"
        return line + f" | {len(interruption.outstanding)} in flight"

    def _shadow(self, step: ShadowStep, at: datetime) -> None:
        """A shadow's lines, unless they couldn't be written before: a shadow's own words never stop the board's
        trace, nor the board. Once they fail, the trace says so, and writes none of that shadow's again."""
        named = ShadowVersion(step.policy, step.base)
        if named in self._untraced:
            return
        try:
            self._shadowed(step)
        except Exception as exc:
            self._untraced.add(named)
            self._log(
                f"shadow untraced {self._clock(at)} {named}: {type(exc).__name__}: {exc} | its lines stop here, so its"
                " comparison is unusable from here; the board carries on"
            )

    def _stopped(self, stopped: ShadowStopped) -> str:
        named = ShadowVersion(stopped.policy, stopped.base)
        return (
            f"shadow stopped {self._clock(stopped.at)} {named}: {stopped.fault.value} ({stopped.error}) on input"
            f" {stopped.generation} | its comparison is unusable from here; the board carries on"
        )

    def _shadowed(self, step: ShadowStep) -> None:
        """What the shadow beside the board would have put up and taken down, and what it decided, each marked; first
        which policy it runs over which, when that's new."""
        if not step:
            return
        named = ShadowVersion(step.policy, step.base)
        if named not in self._shadows:
            self._shadows.add(named)
            self._log(f"shadow {named}: beside the board, for the trace alone")
        for change in step.changes:
            payload = change.segment.frames[0]
            at = self._clock(change.at.utc)
            name = payload.kind.value if isinstance(payload, BoardFrame) else payload.id.raw
            if change.kind is ChangeKind.UP:
                what = f"frame {at} {step.policy.value}: {name}" if isinstance(payload, BoardFrame) else ""
                self._log(f"shadow {what or f'up {at} {step.policy.value}: {name}'}")
                continue
            reason = change.reason.value if change.reason is not None else "-"
            aired = f", {change.aired.total_seconds():.1f}s" if change.aired is not None else ""
            word = "down" if change.kind is ChangeKind.DOWN else "drop"
            self._log(f"shadow {word} {at} {step.policy.value}: {name} ({reason}{aired})")
        for decision in step.decisions:
            self._log(f"shadow {self._decision(decision)}")

    def failed(self, exc: Exception) -> None:
        self._log(f"refresh failed: {type(exc).__name__}: {exc}")

    def ended(self, how: RunEnd, at: datetime) -> None:
        """Close the trace: how the run ended, then counts alone. A trace with this line wasn't cut off."""
        self._log(
            f"ended {self._clock(at)}: {how.value} | frames drawn {self._drawn}, confirmed {self._confirmed}"
            f" | cards up {self._cards}"
        )

    def decided(self, decisions: Iterable[PolicyDecision]) -> None:
        """Write what the board's policy decided, one line each."""
        for decision in decisions:
            self._log(self._decision(decision))

    def _decision(self, note: PolicyDecision) -> str:
        if isinstance(note, BaseTurnNote):
            return self._base(note)
        if isinstance(note, PromotionNote):
            return self._promotion(note)
        when = self._clock(note.at.utc)
        if isinstance(note, CardNote):
            return f"card {when} {note.policy.value}: {note.card.raw} ({note.role.value}){_guest(note.hosts)} | why: {note.why}"
        if isinstance(note, WaitNote):
            bar = (
                f" | bar {note.bar:.2f} {note.context.value}"
                if note.bar is not None and note.context is not None
                else ""
            )
            return f"wait {when}: {note.key} r{note.revision} ({note.reason.value}){bar}"
        if isinstance(note, UnspentNote):
            return f"unspent {when}: {note.card.raw} ({note.reason.value})"
        if isinstance(note, LeaseNote):
            return self._lease(when, note)
        if isinstance(note, GuestNote):
            hosts = ", ".join(str(host) for host in note.hosts)
            if note.refusal is None:
                return f"guest {when}: admitted {note.card.raw} in {hosts}"
            return f"guest {when}: refused {note.card.raw} in {hosts} ({refused_guest(note)})"
        if isinstance(note, YieldNote):
            closed = self._at(note.at, note.closed)
            return f"yield {when}: {note.card.raw} (its host's break closed {closed}{aired_words(note)})"
        if isinstance(note, CapNote):
            return f"cap {when}: the non-base cap is reached; refused {', '.join(rung.name.lower() for rung in note.refused)}"
        if isinstance(note, RedZoneNote):
            return f"rz {when} {note.policy.value}: {red_zone_words(note)}"
        return f"clamp {when}: " + "; ".join(_clamp(clamp) for clamp in note.clamps)

    def _base(self, note: BaseTurnNote) -> str:
        weight = note.weight
        reason = note.reason.value + (", again" if note.continues else "")
        actual = f"{note.actual:.2%}" if note.actual is not None else "-"
        line = (
            f"base {self._clock(note.at.utc)} {note.policy.value}: {note.card.raw} ({reason})"
            f" | G {weight.g:.3f} {weight.status.value} {f_words(weight)}"
            f" T {weight.t:.3f} Q {weight.q:.3f}"
            f" | target {note.target:.2%} (league {note.league_target:.2%}, {note.within_league:.2%} within)"
            f" | actual {actual} | debt {note.debt:+.2f}s (league {note.league_debt:+.2f}s)"
        )
        if note.rescue is not None:
            line += f" | rescue {note.rescue.misses}/{note.rescue.threshold} misses"
        return line + factored_words(note) + _guest(note.hosts) + f" | why: {note.why}"

    def _promotion(self, note: PromotionNote) -> str:
        value = note.value
        worth = (
            "I -" if value is None else f"I {value.value:.3f} {event_words(note.kind, value)} on {value.basis.value}"
        )
        hold = f" | hold until {self._at(note.at, note.hold)}" if note.hold is not None else ""
        return (
            f"promotion {self._clock(note.at.utc)} {note.policy.value}: {note.card.raw} ({note.kind.value})"
            f" | {worth} | bar {note.bar:.2f} {note.context.value}{hold}"
            f" | cooldown until {self._at(note.at, note.cooldown_until)}{_guest(note.hosts)} | why: {note.why}"
        )

    def _lease(self, when: str, note: LeaseNote) -> str:
        line = f"lease {when}: {note.event.value} {note.id}"
        if note.event is LeaseEvent.REFUSED and note.refusal is not None:
            return line + f" ({note.refusal.value})" + judged_words(note)
        if note.event is not LeaseEvent.OPENED:
            return line
        left = f"{note.remaining.total_seconds():.1f}s left" if note.remaining is not None else "open-ended"
        guests = (
            "any guests that fit" if note.turns is None else f"{note.turns} guest" + ("s" if note.turns > 1 else "")
        )
        return line + f" | {left} | {guests}" + (" | provisional" if note.provisional else "")

    def _at(self, reading: ClockReading, instant: MonotonicTime) -> str:
        return self._clock(reading.project(instant))

    def _changed(self, change: LaneChange[BoardPayload], painted: Painted) -> None:
        payload = change.segment.frames[0]
        at = self._clock(change.at.utc)
        name = f"{payload.kind.value}" if isinstance(payload, BoardFrame) else payload.id.raw
        if change.kind is ChangeKind.UP:
            if isinstance(payload, BoardFrame):
                self._log(f"frame {at}: {payload.kind.value} ({payload.reason})")
                return
            self._cards += 1
            self._log(self._presented(painted.presented) if painted.presented is not None else f"up {at}: {name}")
            return
        reason = change.reason.value if change.reason is not None else "-"
        if change.kind is ChangeKind.DOWN:
            aired = f", {change.aired.total_seconds():.1f}s" if change.aired is not None else ""
            self._log(f"down {at}: {name} ({reason}{aired})")
        else:
            self._log(f"drop {at}: {name} ({reason})")

    def _presented(self, presentation: Presentation) -> str:
        line = f"up {self._clock(presentation.at)}: {presentation.card.raw} ({presentation.reason.value})"
        treatment = presentation.treatment
        if treatment is not None:
            line += (
                f" | away {_mark(treatment.away)} | home {_mark(treatment.home)}"
                f" | contrast {presentation.contrast.min_contrast:g}"
                f"/{presentation.contrast.clash_delta_e:g}|{presentation.contrast.clash_de2000:g}"
            )
        return line

    def _clock(self, instant: datetime) -> str:
        return log_time(instant, self._timezone)


def _guest(hosts: tuple[object, ...]) -> str:
    return f" | guest of {', '.join(str(host) for host in hosts)}" if hosts else ""


def _clamp(clamp: DebtClamp) -> str:
    whose = str(clamp.contest) if clamp.contest is not None else f"{clamp.league.value} league"
    return f"{whose} debt {clamp.debt:+.2f}s held at {clamp.limit:+.2f}s"


def _mark(mark: MarkTreatment) -> str:
    drawn = "tile" if mark.is_tile else f"bar {_hex(mark.bar_color)}"
    return f"{mark.variant.value} {drawn} meter {_hex(mark.meter_color)}"


def _hex(color: RGBColor) -> str:
    return f"#{color.r:02X}{color.g:02X}{color.b:02X}"
