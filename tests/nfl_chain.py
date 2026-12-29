"""The shared board's NFL chain end to end, for tests that drive it a second at a time: a fake NFLMeta over HTTP
(`tests.test_planned_nfl._NflMeta`), the real provider behind the metered fetch, `PlannedNfl` on the real
`PollPlan`, the real `Poller`, `build_loop`'s loop with the live football pipeline, and `DecisionTracer`.

Its input is invented alone: two made-up clubs, AAA and BBB (`invented_clubs` puts them in the club tables for one
test), and made-up plays and times. Each second is taken as the runner's refresh and paint threads would interleave
it (`Chain.step`), and what an onlooker could see of it is kept (`Second`): the trace, the pass's report, the live
card and the newest frame.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, fields
from datetime import datetime, timedelta
from typing import Any

import pytest

from omni.app.display import RecordingDisplaySink
from omni.app.loop import AppLoop
from omni.app.planned_nfl import NFL_POLICIES, PlannedNfl, nfl_accounts
from omni.app.poll_plan import PollPlan
from omni.app.poller import Poller
from omni.app.quota import (
    HttpAnswer,
    Meter,
    MeteredHttp,
    NflMetaPlan,
    ProviderAccount,
    QuotaLedger,
    account_limits,
    nflmeta_billed,
)
from omni.app.runner import NflSource, build_loop
from omni.app.trace import DecisionTracer
from omni.core.clock import FakeClock
from omni.core.colors import RGBColor
from omni.core.enum import League, PanelProfile
from omni.core.time import DurationSeconds
from omni.domain.contest import TeamGame
from omni.events.baseball import LiveBaseballFeed
from omni.policy.settings import PolicySettings
from omni.preferences.favorites import Favorites
from omni.providers import nfl_palette, nfl_teams
from omni.providers.nfl_teams import NflTeamRegistry
from omni.providers.nflmeta import NFLMETA_SOURCE, NflMetaLiveProvider
from omni.renderers.canvas import RecordingCanvas
from tests.test_planned_nfl import SUNDAY, _et, _NflMeta, _row

GAME_ID = 901
KICKOFF = _et(SUNDAY, 13)
S = timedelta(seconds=1)
LIVE_CARD = f"nfl:nflmeta:{GAME_ID}:live"


@pytest.fixture
def invented_clubs(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """AAA and BBB in the club tables the provider, the registry and the renderers read, for one test."""
    monkeypatch.setitem(nfl_teams.NFL_TEAMS, "AAA", ("Aaa Club", "Aaas", "AFC", "AFC East"))
    monkeypatch.setitem(nfl_teams.NFL_TEAMS, "BBB", ("Bbb Club", "Bbbs", "NFC", "NFC West"))
    monkeypatch.setitem(nfl_palette.LOGO_BASE_COLOR, "AAA", RGBColor(200, 40, 40))
    monkeypatch.setitem(nfl_palette.LOGO_BASE_COLOR, "BBB", RGBColor(30, 60, 200))
    monkeypatch.setitem(nfl_palette.LOGO_ALT_COLOR, "AAA", RGBColor(250, 250, 250))
    monkeypatch.setitem(nfl_palette.LOGO_ALT_COLOR, "BBB", RGBColor(240, 200, 0))
    yield


def line(possession: str, down: int | None, distance: int | None, text: str, to_goal: int | None) -> dict[str, Any]:
    """A scoreboard row's down line."""
    return {"possession_abbr": possession, "down": down, "distance": distance, "text": text, "yardline_100": to_goal}


class Feed(_NflMeta):
    """The fake NFLMeta, with each live-scores row observed at ``stamp(now)`` (None for a row with no time)."""

    def __init__(self, clock: FakeClock, stamp: Callable[[datetime], datetime | None]) -> None:
        super().__init__(clock)
        self.stamp = stamp

    def __call__(self, path: str, query: Mapping[str, str | int]) -> HttpAnswer:
        if not path.endswith("/play-changes"):
            observed = self.stamp(self.clock.now())
            for row in self.rows.values():
                if observed is None:
                    row.pop("observed_at", None)
                else:
                    row["observed_at"] = observed.isoformat().replace("+00:00", "Z")
        return super().__call__(path, query)

    def play(
        self,
        number: int,
        text: str,
        *,
        written: datetime | None = None,
        revision: int = 1,
        play_type: str = "rush",
        offense: str | None = "AAA",
        latest: bool = True,
        **columns: Any,
    ) -> None:
        """A play change, written at ``written`` (now, by default); the row's newest play when ``latest``."""
        play = {"play_number": number, "play_type": play_type, "quarter": 1, "description": text}
        when = written if written is not None else self.clock.now()
        entry = {
            "source_play_id": f"p{number}",
            "revision": revision,
            "changed_at": when.isoformat(),
            "play": {**play, "posteam_abbr": offense, **columns},
        }
        self.plays.setdefault(GAME_ID, []).append(entry)
        if latest:
            synced = {"status": "matched", "last_play_id": entry["source_play_id"], "last_play_number": number}
            self.set(GAME_ID, play_sync=synced)


@dataclass(frozen=True, slots=True)
class Second:
    """What an onlooker could see of one second: the trace's lines, the pass's report, the live card as the queue
    holds it, and the newest frame."""

    at: int
    trace: tuple[str, ...]
    warnings: tuple[str, ...]
    skipped: tuple[str, ...]
    held: tuple[str, ...]
    releases: tuple[str, ...]
    unconfirmed: tuple[str, ...]
    fields: tuple[str, ...]
    tries: tuple[str, ...]
    card: str  # the live card's payload (repr), or "-"
    stale: str
    frame: str  # a digest of the newest frame's draw ops
    texts: tuple[str, ...]  # the newest frame's words


def _never(game: TeamGame, now: datetime) -> LiveBaseballFeed:  # pragma: no cover - no baseball on this board
    raise AssertionError("no baseball here")


@dataclass
class Chain:
    """The chain, its clock at ``KICKOFF`` + ``start`` seconds, for NFL's ``delay``."""

    delay: int
    stamp: Callable[[datetime], datetime | None] = lambda now: now - S
    start: int = -10
    seconds: list[Second] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.clock = FakeClock(KICKOFF + self.start * S)
        self.feed = Feed(self.clock, self.stamp)
        self.feed.rows[GAME_ID] = _row(GAME_ID, "AAA", "BBB", KICKOFF)
        ledger = QuotaLedger(account_limits(NflMetaPlan.BUILDER))
        plan = PollPlan(NFL_POLICIES, ledger=ledger, accounts=nfl_accounts())
        meter = Meter(ledger, ProviderAccount.NFLMETA, self.clock, billed=nflmeta_billed)
        registry = NflTeamRegistry.default(source=NFLMETA_SOURCE)
        self.provider = NflMetaLiveProvider(registry, fetch=MeteredHttp(self.feed, meter))
        favorites = Favorites({League.NFL: ["AAA"]})
        self.planned = PlannedNfl(plan, self.clock, self.provider, favorites=favorites)
        self.sink = RecordingDisplaySink(PanelProfile.QUAD_128X64)
        self.loop: AppLoop = build_loop(
            None,
            _never,
            self.sink,
            favorites=favorites,
            nfl=NflSource(self.planned, self.planned),
            nfl_delay=DurationSeconds(self.delay),
            settings=PolicySettings(),
        )
        self.poller = Poller(plan, self.clock)
        self.lines: list[str] = []
        self.tracer = DecisionTracer(self.lines.append)

    @property
    def now(self) -> int:
        """The clock, in seconds from kickoff."""
        return int((self.clock.now() - KICKOFF) / S)

    def step(self) -> Second:
        """One second of the running board: a refresh, the reads due, a paint; then the clock moves on."""
        before = len(self.lines)
        refresh = self.loop.refresh(self.clock.read())
        self.tracer.refreshed(refresh, took=timedelta(0), next_at=None)
        self.poller.run_due()
        self.tracer.painted(self.loop.paint(self.clock.read()))
        card = self.loop._queue.card(LIVE_CARD)
        frame = self.sink.frames[-1] if self.sink.frames else None
        ops = tuple(frame.ops) if isinstance(frame, RecordingCanvas) else ()
        result = refresh.pipeline
        second = Second(
            at=self.now,
            trace=tuple(self.lines[before:]),
            warnings=result.warnings,
            skipped=result.skipped,
            held=tuple(str(game) for game in result.held),
            releases=tuple(f"{game} {release.seconds}" for game, release in result.releases),
            unconfirmed=tuple(str(game) for game in result.unconfirmed),
            fields=tuple(f"{card.raw} {basis.words}" for card, basis in result.fields),
            tries=tuple(f"{card.raw} {settled.words}" for card, settled in result.tries),
            card=repr(card.payload) if card is not None else "-",
            stale=str(card.stale_since) if card is not None else "-",
            frame=hashlib.sha1(repr(ops).encode()).hexdigest()[:12],
            texts=tuple(op.text for op in ops if op.op == "text"),
        )
        self.seconds.append(second)
        self.clock.advance(S)
        return second

    def run(self, until: int, script: Callable[[Chain, int], None]) -> Chain:
        """Each second to ``until``, ``script`` setting the feed first."""
        while self.now < until:
            script(self, self.now)
            self.step()
        return self

    def first(self, found: Callable[[Second], bool]) -> int | None:
        """The first second ``found`` holds of, if any."""
        return next((second.at for second in self.seconds if found(second)), None)


def differences(one: Chain, other: Chain, before: int) -> list[tuple[int, str]]:
    """Each second before ``before`` and what an onlooker could tell apart in it, between two runs."""
    told: list[tuple[int, str]] = []
    for mine, theirs in zip(one.seconds, other.seconds):
        if mine.at >= before:
            break
        told += [
            (mine.at, part.name) for part in fields(Second) if getattr(mine, part.name) != getattr(theirs, part.name)
        ]
    return told
