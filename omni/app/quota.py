"""The quota ledger: what each provider account allows, what the board has spent of it, and what may go next.

Each provider account the board spends has limits (`AccountLimits`), any of which may be absent: requests a
minute, requests a month, rows a month, and asks running at once. One `QuotaLedger` counts every account,
whichever of the board's sources asks it, so two sources that hit one account share its limits.
- **A minute** is a sliding window of the last 60 seconds on the monotonic clock. A provider that counts a
  fixed UTC minute (NFLMeta does) never sees more in its minute than the window allowed.
- **A month** is the UTC calendar month (`BillingMonth`), which is NFLMeta's: its quota headers count "the
  current UTC month". Its requests and rows start at zero when a new month begins.

Three calls keep it:
- **`admit`**, before an ask goes out, with the ask's class (a `PollPriority`) and the rows it's expected to
  bill. A refusal says why (`Refusal`). An admitted ask holds its place in the minute for its first request,
  so asks handed out together can't overrun the minute between them.
- **`admit_request`**, before each HTTP request. One ask can make several (a game's scores and its plays'
  pages, a retry), and each is admitted on its own against the minute and the month: an ask's first request
  takes the place its admission holds, so the ask isn't counted twice, and each one after it is admitted as
  the ask's class, expecting the rows the ask hasn't billed yet. An ask's requests are known as its own while
  they run inside `Admission.asking`. A request outside any ask is admitted on its own.
- **`charge`**, after each request, with the rows it billed when the response says. Pages, retries and failed
  requests cost what they cost, and a request that got no answer at all is counted too, since it may have
  reached the server. When a response carries the provider's own count of what's left (`ProviderBalance`),
  the ledger takes it if it shows more spent than its own count, never less, and a provider that says nothing
  is left has exhausted the account.

One process at a time polls an account whose counts the ledger can't share with another process (NFLMeta's): given
`AccountLocks`, the ledger holds the account for its process before it admits the first ask, and while another
process holds it, refuses every ask with that reason (`Refusal.ELSEWHERE`). Taking it over, it first counts on from
what the other process saved.

What is admitted as the month runs down is one declared table (`QuotaPolicy`, by default `SHEDDING`), read
against the tighter of the month's requests and rows, as a share of each left once the ask is spent:
backfill goes first, then background slows to half its pace and then stops, then normal, and focus runs
until the account is exhausted. The last fifth of each minute is kept for normal and focus asks, so a
burst of background work always leaves room for recovery.

The network code admits and charges each request through a `Meter`, the seam each fetcher is wrapped in. While an
ask runs inside `tallying`, its charges are tallied too, so whoever asked learns what the ask cost.
"""

from __future__ import annotations

import functools
import threading
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from fractions import Fraction
from types import MappingProxyType
from typing import Any, ParamSpec, Protocol, TypeVar

from omni.app.poll_plan import Demand, PollPriority
from omni.core.clock import Clock, ClockReading, MonotonicTime
from omni.core.enum import StrEnumMixin
from omni.providers.base import ProviderError

__all__ = [
    "AccountLocks",
    "BALLDONTLIE_ALL_STAR",
    "BALLDONTLIE_FREE",
    "NFLMETA_BUILDER",
    "NFLMETA_FREE",
    "POLYMARKET_US_PUBLIC",
    "SHEDDING",
    "UNLIMITED",
    "AccountLimits",
    "Admission",
    "BalldontliePlan",
    "Billed",
    "BillingMonth",
    "ClassRule",
    "HttpAnswer",
    "Measure",
    "MeteredHttp",
    "Meter",
    "MonthUsage",
    "NflMetaPlan",
    "Permit",
    "ProviderAccount",
    "ProviderBalance",
    "QuotaExhausted",
    "QuotaLedger",
    "QuotaPolicy",
    "QuotaRefused",
    "Refusal",
    "Tally",
    "UsageStore",
    "account_limits",
    "larger_usage",
    "nflmeta_billed",
    "polled_elsewhere",
    "spent_notice",
    "tallying",
    "usage_line",
]

P = ParamSpec("P")
R = TypeVar("R")

_MINUTE = timedelta(minutes=1)
SAVE_EVERY = timedelta(minutes=1)  # the usage is written at most this often, and at shutdown


class ProviderAccount(StrEnumMixin, str, Enum):
    """An account the board spends: one provider's key, or its public endpoints as this board reaches them."""

    MLB_STATSAPI = "mlb_statsapi"
    NFLMETA = "nflmeta"
    BALLDONTLIE = "balldontlie"
    POLYMARKET_US = "polymarket_us"
    BOVADA = "bovada"
    MARKET_SERVICE = "market_service"  # Omni's own market service (`cloud/`)
    NFLVERSE = "nflverse"  # nflverse's public release files on GitHub
    NBA_COM = "nba_com"  # NBA.com's team schedule pages, read once a day

    @property
    def label(self) -> str:
        """The account's name, as a reason or a log line reads it."""
        return _LABELS[self]


_LABELS = {
    ProviderAccount.MLB_STATSAPI: "MLB StatsAPI",
    ProviderAccount.NFLMETA: "NFLMeta",
    ProviderAccount.BALLDONTLIE: "BALLDONTLIE",
    ProviderAccount.POLYMARKET_US: "Polymarket US",
    ProviderAccount.BOVADA: "Bovada",
    ProviderAccount.MARKET_SERVICE: "the market service",
    ProviderAccount.NFLVERSE: "nflverse",
    ProviderAccount.NBA_COM: "NBA.com",
}


@dataclass(frozen=True, slots=True)
class AccountLimits:
    """What one account allows; None for a limit it doesn't have."""

    per_minute: int | None = None
    requests_a_month: int | None = None
    rows_a_month: int | None = None
    at_once: int | None = None  # asks running at the same time, across the whole account

    def __post_init__(self) -> None:
        limits = (self.per_minute, self.requests_a_month, self.rows_a_month, self.at_once)
        if any(limit is not None and limit < 1 for limit in limits):
            raise ValueError("an account's limits must each allow at least one")


UNLIMITED = AccountLimits()  # counted, never held back
NFLMETA_FREE = AccountLimits(per_minute=20, requests_a_month=5_000, rows_a_month=25_000)
NFLMETA_BUILDER = AccountLimits(per_minute=120, requests_a_month=75_000, rows_a_month=250_000)
BALLDONTLIE_FREE = AccountLimits(per_minute=5)
BALLDONTLIE_ALL_STAR = AccountLimits(per_minute=60)
POLYMARKET_US_PUBLIC = AccountLimits(per_minute=25 * 60)  # 25 a second per IP


class NflMetaPlan(StrEnumMixin, str, Enum):
    """The NFLMeta plan the board's key is on. The user chooses it; the board never assumes a paid one.

    Free comes first, and Builder once Free's month is spent: the user switches the account, and restarts
    the board with the new plan. The month's counts carry over, since they're what NFLMeta bills.
    """

    FREE = "free"
    BUILDER = "builder"  # $12 a month

    @property
    def limits(self) -> AccountLimits:
        return NFLMETA_BUILDER if self is NflMetaPlan.BUILDER else NFLMETA_FREE

    @property
    def every_game(self) -> bool:
        """Whether the plan's month carries each live game read on its own, plays and all (strategy F of
        `omni.replay.nfl_budget`): Builder's does, with room to spare; Free's carries a favorite's alone."""
        return self is NflMetaPlan.BUILDER

    @property
    def label(self) -> str:
        """The plan's name, as NFLMeta writes it: "Free", "Builder"."""
        return str(self).capitalize()

    @property
    def upgrade(self) -> NflMetaPlan | None:
        """The plan to switch to once this one's month is spent, if there is one."""
        return NflMetaPlan.BUILDER if self is NflMetaPlan.FREE else None

    @classmethod
    def on(cls, limits: AccountLimits) -> NflMetaPlan | None:
        """The plan whose limits these are, if any is."""
        return next((plan for plan in cls if plan.limits == limits), None)

    def spent_notice(self, month: BillingMonth) -> str | None:
        """What a log says, once, when this plan's month is spent and a bigger plan is the next step."""
        upgrade = self.upgrade
        if upgrade is None:
            return None
        return (
            f"NFLMeta {self.label} is spent for {month}: switch the account to {upgrade.label}"
            f" and restart with --nflmeta-plan {upgrade.value}"
        )


class BalldontliePlan(StrEnumMixin, str, Enum):
    """The BALLDONTLIE tier the board's key is on. The user chooses it; the board never assumes a paid one.

    Free reads the day's games alone. ALL-STAR adds every player's line so far (``/v1/stats``), which Free's tier
    can't read: the captions, the box scores and the players' lines come from it.

    The ledger keeps a twelfth of a plan's minute in hand (`limits`), so a clock that disagrees with the provider's
    about where a minute starts never spends the last of it: ALL-STAR's 60 a minute are asked at 55, the pace a
    whole recorded night kept without a 429. Free's 5 have none to spare, and its reads are paced to fit them.
    """

    FREE = "free"
    ALL_STAR = "all-star"  # $9.99 a month

    @property
    def published(self) -> AccountLimits:
        """What the tier allows, as BALLDONTLIE publishes it."""
        return BALLDONTLIE_ALL_STAR if self is BalldontliePlan.ALL_STAR else BALLDONTLIE_FREE

    @property
    def limits(self) -> AccountLimits:
        """What the ledger holds the account to: the tier's minute less a twelfth of it."""
        per_minute = self.published.per_minute
        assert per_minute is not None  # each tier is limited by the minute
        return AccountLimits(per_minute=per_minute - per_minute // 12)

    @property
    def lines(self) -> bool:
        """Whether the tier reads the players' lines."""
        return self is BalldontliePlan.ALL_STAR

    @property
    def label(self) -> str:
        """The tier's name, as BALLDONTLIE writes it: "Free", "ALL-STAR"."""
        return "ALL-STAR" if self is BalldontliePlan.ALL_STAR else "Free"


def account_limits(
    nflmeta: NflMetaPlan = NflMetaPlan.FREE, balldontlie: BalldontliePlan = BalldontliePlan.FREE
) -> dict[ProviderAccount, AccountLimits]:
    """Every account the board spends, with today's known limits: NFLMeta's and BALLDONTLIE's by their plans,
    Polymarket US's per-IP rate, and the rest unlimited."""
    limits = dict.fromkeys(ProviderAccount, UNLIMITED)
    limits[ProviderAccount.NFLMETA] = nflmeta.limits
    limits[ProviderAccount.BALLDONTLIE] = balldontlie.limits
    limits[ProviderAccount.POLYMARKET_US] = POLYMARKET_US_PUBLIC
    return limits


class Measure(StrEnumMixin, str, Enum):
    """What a month counts."""

    REQUESTS = "requests"
    ROWS = "rows"


class Refusal(StrEnumMixin, str, Enum):
    """Why an ask was held back."""

    PER_MINUTE = "per_minute"  # the minute's share open to its class is used up
    REQUESTS_RESERVE = "requests_reserve"  # the month's requests left are held for more important asks
    ROWS_RESERVE = "rows_reserve"  # the month's rows left are held for more important asks
    EXHAUSTED = "exhausted"  # nothing is left this month
    ELSEWHERE = "elsewhere"  # another process on this machine is polling the account
    PROVIDER_WAIT = "provider_wait"  # the provider said to wait: its own minute is spent, or a 429 said how long


@dataclass(frozen=True, slots=True, kw_only=True)
class ClassRule:
    """When one class of ask is admitted, by the share of the month that would be left once it's spent."""

    above: int  # a percent: at its own cadence while more than this is left; 0 for as long as the ask fits
    slowed_above: int | None = None  # a percent: below `above` and above this, at a slower cadence
    uses_minute_reserve: bool = False  # whether it may use the last share of the minute

    def __post_init__(self) -> None:
        if not 0 <= self.above <= 100:
            raise ValueError("a class's threshold is a percent")
        if self.slowed_above is not None and not 0 <= self.slowed_above < self.above:
            raise ValueError("a class slows down above a lower threshold than the one it runs at")


@dataclass(frozen=True, slots=True, kw_only=True)
class QuotaPolicy:
    """The shedding order as the month runs down, and how much of each minute is kept back."""

    rules: Mapping[PollPriority, ClassRule]
    slowed_by: int = 2  # a slowed class asks this many times its cadence apart
    minute_reserve: int = 20  # a percent of the minute's capacity, kept for the classes that may use it

    def __post_init__(self) -> None:
        if set(self.rules) != set(PollPriority):
            raise ValueError("a quota policy has a rule for every class")
        if self.slowed_by < 2 or not 0 <= self.minute_reserve < 100:
            raise ValueError("a slowed class goes at least twice as slowly, and a minute's reserve is a percent")


# The month's shedding order: backfill (pregame details, odds, records) first, then background (finals settling,
# other dates), then normal; focus (a favorite's live game, a decisive or terminal read) runs until it's gone.
SHEDDING = QuotaPolicy(
    rules=MappingProxyType(
        {
            PollPriority.BACKFILL: ClassRule(above=50),
            PollPriority.BACKGROUND: ClassRule(above=25, slowed_above=10),
            PollPriority.NORMAL: ClassRule(above=5, uses_minute_reserve=True),
            PollPriority.FOCUS: ClassRule(above=0, uses_minute_reserve=True),
        }
    )
)


@dataclass(slots=True, eq=False)
class Permit:
    """An admitted ask's standing with its account while its requests go out: its class, the rows it's expected to
    bill and has billed so far, and whether the place its admission holds in the minute is still there for its first
    request."""

    account: ProviderAccount
    priority: PollPriority
    rows: int  # what the whole ask is expected to bill
    billed: int = 0  # what its requests have billed so far
    held: bool = True  # its first request hasn't gone yet

    @property
    def unbilled(self) -> int:
        """What the ask is still expected to bill: a request after the first expects no more than this."""
        return max(self.rows - self.billed, 0)


_ASKING: ContextVar[Permit | None] = ContextVar("omni_quota_asking", default=None)


@dataclass(frozen=True, slots=True, kw_only=True)
class Admission:
    """The ledger's answer to an ask: admitted (perhaps at a slower cadence), or refused and why."""

    account: ProviderAccount
    priority: PollPriority
    refusal: Refusal | None = None
    slowed_by: int = 1  # admitted at this many times its cadence
    measure: Measure | None = None  # the tighter of the month's measures, when the month has a limit
    left: int | None = None  # what's left of that measure this month, as a whole percent
    used: int | None = None  # requests in the last minute, when the minute refused it
    per_minute: int | None = None
    retry_at: MonotonicTime | None = None  # when the minute has room again, when the minute refused it
    plan: NflMetaPlan | None = None  # NFLMeta's plan, when the month is spent on it
    month: BillingMonth | None = None  # the month that's spent
    holder: str | None = None  # the process polling the account, when it's another
    permit: Permit | None = field(default=None, compare=False, repr=False)  # an admitted ask's, for its requests

    @property
    def admitted(self) -> bool:
        return self.refusal is None

    @contextmanager
    def asking(self) -> Iterator[None]:
        """Make the requests inside the block as this admitted ask's: the first takes the place it holds in the
        minute, and each one after is admitted on its own, as its class (`QuotaLedger.admit_request`)."""
        if self.permit is None:
            raise ValueError("only an admitted ask makes requests")
        token = _ASKING.set(self.permit)
        try:
            yield
        finally:
            _ASKING.reset(token)

    @property
    def notice(self) -> str | None:
        """When the month is spent on a plan with a bigger one next, what a log says once, with the next step."""
        if self.refusal is not Refusal.EXHAUSTED or self.plan is None or self.month is None:
            return None
        return self.plan.spent_notice(self.month)

    @property
    def slowed(self) -> bool:
        return self.slowed_by > 1

    @property
    def held_back(self) -> bool:
        """Whether the ledger is holding this ask back: refused, or slowed."""
        return not self.admitted or self.slowed

    @property
    def reason(self) -> str:
        """A short phrase for a log or a health line, e.g. "quota: NFLMeta rows 8% left, background slowed"."""
        name, kind = self.account.label, self.priority.name.lower()
        if self.refusal is Refusal.ELSEWHERE:
            return polled_elsewhere(self.account, self.holder or "another process")
        if self.refusal is Refusal.PER_MINUTE:
            return f"quota: {name} {self.used} of {self.per_minute} a minute used, {kind} waiting"
        if self.refusal is Refusal.PROVIDER_WAIT:
            return f"quota: {name} said to wait, {kind} waiting"
        if self.refusal is Refusal.EXHAUSTED:
            upgrade = self.plan.upgrade if self.plan is not None else None
            if self.plan is not None and upgrade is not None:
                return f"quota: {name} {self.plan.label} spent for {self.month}: switch to {upgrade.label}"
            return f"quota: {name} {self.measure.value} exhausted" if self.measure else f"quota: {name} exhausted"
        if not self.held_back:
            return f"quota: {name} {kind} admitted"
        state = "slowed" if self.admitted else "held back"
        return f"quota: {name} {self.measure} {self.left}% left, {kind} {state}"


@dataclass(frozen=True, slots=True, order=True)
class BillingMonth:
    """A UTC calendar month, which a provider's monthly quota counts."""

    year: int
    month: int

    def __post_init__(self) -> None:
        if not 1 <= self.month <= 12:
            raise ValueError("a month is 1 to 12")

    @classmethod
    def of(cls, instant: datetime) -> BillingMonth:
        utc = instant if instant.tzinfo is timezone.utc else instant.astimezone(timezone.utc)
        return cls(utc.year, utc.month)

    @classmethod
    def parse(cls, text: str) -> BillingMonth:
        """A month written as ``2026-11``."""
        year, _, month = text.partition("-")
        return cls(int(year), int(month))

    def __str__(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


@dataclass(frozen=True, slots=True)
class MonthUsage:
    """What one account has spent in one billing month."""

    month: BillingMonth
    requests: int = 0
    rows: int = 0
    exhausted: bool = False  # the provider said nothing is left

    def __post_init__(self) -> None:
        if self.requests < 0 or self.rows < 0:
            raise ValueError("usage can't be negative")


@dataclass(frozen=True, slots=True)
class ProviderBalance:
    """What a provider's response says is left of the month; None for what it doesn't say."""

    requests_left: int | None = None
    rows_left: int | None = None


class UsageStore(Protocol):
    """Where the month's usage is kept between runs."""

    def load(self) -> dict[ProviderAccount, MonthUsage]:
        """What was last written; nothing when nothing can be read."""
        ...

    def save(self, usage: Mapping[ProviderAccount, MonthUsage]) -> bool:
        """Write ``usage``; whether it was written."""
        ...


class AccountLocks(Protocol):
    """Which accounts this process holds, so that one process at a time polls each account that needs it."""

    def claim(self, account: ProviderAccount) -> str | None:
        """Hold ``account`` for this process, if it needs holding: None once it's held (or needs no holding), else
        which process holds it, e.g. "pid 4242, omni.app.football"."""
        ...

    def release(self) -> None:
        """Let go of every account this process holds."""
        ...


def larger_usage(
    saved: Mapping[ProviderAccount, MonthUsage], usage: Mapping[ProviderAccount, MonthUsage]
) -> dict[ProviderAccount, MonthUsage]:
    """Each account's later month of the two, and in the same month the larger counts: what two counts of one month
    agree was spent at least."""
    merged = dict(saved)
    for account, ours in usage.items():
        theirs = merged.get(account)
        if theirs is None or ours.month > theirs.month:
            merged[account] = ours
        elif ours.month == theirs.month:
            merged[account] = MonthUsage(
                ours.month,
                requests=max(ours.requests, theirs.requests),
                rows=max(ours.rows, theirs.rows),
                exhausted=ours.exhausted or theirs.exhausted,
            )
    return merged


def polled_elsewhere(account: ProviderAccount, holder: str) -> str:
    """Why this process doesn't ask ``account``: ``holder`` polls it."""
    return f"quota: {account.label} is polled by another process ({holder}); not asking here"


@dataclass(slots=True)
class Tally:
    """What the charges made inside `tallying` added up to: requests, and rows if any response said."""

    requests: int = 0
    rows: int | None = None

    def add(self, requests: int, rows: int | None) -> None:
        self.requests += requests
        if rows is not None:
            self.rows = (self.rows or 0) + rows


_TALLY: ContextVar[Tally | None] = ContextVar("omni_quota_tally", default=None)


@contextmanager
def tallying() -> Iterator[Tally]:
    """Tally what's charged on this thread until the block ends: what one ask cost."""
    tally = Tally()
    token = _TALLY.set(tally)
    try:
        yield tally
    finally:
        _TALLY.reset(token)


@dataclass(slots=True)
class _Account:
    """One account's counts: the month's, and the last minute's requests on the monotonic clock."""

    limits: AccountLimits
    month: BillingMonth
    requests: int = 0
    rows: int = 0
    exhausted: bool = False
    minute: deque[MonotonicTime] = field(default_factory=deque)
    unspent: int = 0  # admitted requests not charged yet: each already holds its place in the minute

    def usage(self) -> MonthUsage:
        return MonthUsage(self.month, requests=self.requests, rows=self.rows, exhausted=self.exhausted)


@dataclass(frozen=True, slots=True)
class _Left:
    """One measure's limit, and what's left of it before and after an ask."""

    measure: Measure
    limit: int
    before: int
    after: int

    @property
    def share(self) -> Fraction:
        return Fraction(self.after, self.limit)

    @property
    def percent(self) -> int:
        return max(0, self.before) * 100 // self.limit


class QuotaLedger:
    """Every account's counts, admissions and charges. Thread-safe."""

    def __init__(
        self,
        limits: Mapping[ProviderAccount, AccountLimits],
        *,
        policy: QuotaPolicy = SHEDDING,
        usage: Mapping[ProviderAccount, MonthUsage] | None = None,
        store: UsageStore | None = None,
        save_every: timedelta = SAVE_EVERY,
        locks: AccountLocks | None = None,
    ) -> None:
        self._limits = dict(limits)
        self._policy = policy
        self._usage = dict(usage or {})
        self._accounts: dict[ProviderAccount, _Account] = {}
        self._store = store
        self._locks = locks
        self._claimed: set[ProviderAccount] = set()
        self._paused: dict[ProviderAccount, MonotonicTime] = {}  # until when a provider said to wait
        self._save_every = save_every
        self._saved_at: MonotonicTime | None = None
        self._dirty = False
        self._lock = threading.Lock()
        self._writing = threading.Lock()

    @property
    def accounts(self) -> frozenset[ProviderAccount]:
        return frozenset(self._limits)

    def limits(self, account: ProviderAccount) -> AccountLimits:
        return self._limits[account]

    def usage(self, account: ProviderAccount, at: ClockReading) -> MonthUsage:
        """What ``account`` has spent in the month of ``at``."""
        with self._lock:
            return self._account(account, at).usage()

    def exhausted(self, account: ProviderAccount, at: ClockReading) -> bool:
        """Whether nothing is left of ``account`` this month: no ask of any class is admitted."""
        with self._lock:
            held = self._account(account, at)
            return _exhausted(held, self._left(held, Demand(PollPriority.FOCUS))) is not None

    def claim(self, account: ProviderAccount) -> str | None:
        """Hold ``account`` for this process, as its first admission would: None once held, else why not (another
        process polls it). Taking it over, the ledger counts on from what was saved since this run began."""
        with self._lock:
            refused = self._claim(account)
        return refused.reason if refused is not None else None

    def close(self) -> None:
        """Let go of the accounts this process holds, as its end would."""
        with self._lock:
            if self._locks is not None:
                self._locks.release()
            self._claimed.clear()

    def pause(self, account: ProviderAccount, until: MonotonicTime) -> None:
        """The provider said to wait until ``until`` (its own minute spent, or a 429's ``retry-after``): no ask or
        request of ``account`` is admitted before then, whatever its class. A later pause extends it; an earlier one
        changes nothing."""
        with self._lock:
            paused = self._paused.get(account)
            if paused is None or until > paused:
                self._paused[account] = until

    def admit(self, account: ProviderAccount, demand: Demand, at: ClockReading) -> Admission:
        """Whether an ask of ``demand``'s class may go out now. An admitted one holds its place in the minute for its
        first request, and its requests run inside `Admission.asking`."""
        with self._lock:
            return self._admit(account, demand, at)

    def admit_request(
        self, account: ProviderAccount, at: ClockReading, *, unasked: PollPriority = PollPriority.FOCUS
    ) -> Admission:
        """Whether one HTTP request may go to ``account`` now, as part of the ask running here (`Admission.asking`).

        The ask's first request takes the place its admission holds, unless the month has run out since. Each one
        after it (a page, a retry) is admitted on its own as the ask's class, expecting the rows the ask hasn't
        billed yet. A request outside any ask of this account's is admitted on its own, as its ask's class or as
        ``unasked``.
        """
        permit = _ASKING.get()
        own = permit if permit is not None and permit.account is account else None
        with self._lock:
            if own is not None and own.held:
                held = self._account(account, at)
                refused = _exhausted(held, self._left(held, Demand(own.priority, own.unbilled)))
                if refused is not None:
                    return self._spent(account, held, own.priority, refused)
                own.held = False
                return Admission(account=account, priority=own.priority, permit=own)
            priority = permit.priority if permit is not None else unasked
            return self._admit(account, Demand(priority, own.unbilled if own is not None else 1), at)

    def _admit(self, account: ProviderAccount, demand: Demand, at: ClockReading) -> Admission:
        elsewhere = self._claim(account, demand.priority)
        if elsewhere is not None:
            return elsewhere
        rule = self._policy.rules[demand.priority]
        held = self._account(account, at)
        lefts = self._left(held, demand)
        refused = _exhausted(held, lefts)
        if refused is not None:
            return self._spent(account, held, demand.priority, refused)
        paused = self._paused.get(account)
        if paused is not None and at.monotonic < paused:
            return Admission(account=account, priority=demand.priority, refusal=Refusal.PROVIDER_WAIT, retry_at=paused)
        tighter = min(lefts, key=lambda left: left.share, default=None)
        slowed_by = 1
        if tighter is not None and not _keeps(tighter, rule.above):
            if rule.slowed_above is None or not _keeps(tighter, rule.slowed_above):
                refusal = Refusal.ROWS_RESERVE if tighter.measure is Measure.ROWS else Refusal.REQUESTS_RESERVE
                return Admission(
                    account=account,
                    priority=demand.priority,
                    refusal=refusal,
                    measure=tighter.measure,
                    left=tighter.percent,
                )
            slowed_by = self._policy.slowed_by
        measure = tighter.measure if tighter is not None else None
        left = tighter.percent if tighter is not None else None
        per_minute = held.limits.per_minute
        if per_minute is not None:
            self._prune(held, at.monotonic)
            cap = (
                per_minute if rule.uses_minute_reserve else per_minute - per_minute * self._policy.minute_reserve // 100
            )
            used = len(held.minute)
            if used >= cap:
                return Admission(
                    account=account,
                    priority=demand.priority,
                    refusal=Refusal.PER_MINUTE,
                    measure=measure,
                    left=left,
                    used=used,
                    per_minute=per_minute,
                    retry_at=held.minute[used - cap] + _MINUTE,
                )
            held.minute.append(at.monotonic)
            held.unspent += 1
        return Admission(
            account=account,
            priority=demand.priority,
            slowed_by=slowed_by,
            measure=measure,
            left=left,
            permit=Permit(account, demand.priority, demand.rows),
        )

    def _claim(self, account: ProviderAccount, priority: PollPriority = PollPriority.FOCUS) -> Admission | None:
        """Hold ``account`` for this process if it isn't yet; the refusal when another process holds it."""
        if self._locks is None or account in self._claimed:
            return None
        holder = self._locks.claim(account)
        if holder is not None:
            return Admission(account=account, priority=priority, refusal=Refusal.ELSEWHERE, holder=holder)
        self._claimed.add(account)
        saved = self._store.load().get(account) if self._store is not None else None
        if saved is not None:
            self._count_on(account, saved)
        return None

    def _count_on(self, account: ProviderAccount, saved: MonthUsage) -> None:
        """Take what another process saved of ``account``'s month, where it counted more than this one has."""
        held = self._accounts.get(account)
        if held is None:
            self._usage = larger_usage(self._usage, {account: saved})
        elif saved.month == held.month:
            held.requests, held.rows = max(held.requests, saved.requests), max(held.rows, saved.rows)

    @staticmethod
    def _spent(account: ProviderAccount, held: _Account, priority: PollPriority, refused: _Exhausted) -> Admission:
        return Admission(
            account=account,
            priority=priority,
            refusal=Refusal.EXHAUSTED,
            measure=refused.measure,
            left=0,
            plan=NflMetaPlan.on(held.limits) if account is ProviderAccount.NFLMETA else None,
            month=held.month,
        )

    def charge(
        self,
        account: ProviderAccount,
        *,
        at: ClockReading,
        requests: int = 1,
        rows: int | None = None,
        balance: ProviderBalance | None = None,
    ) -> None:
        """Count ``requests`` that went to ``account``'s server, and the ``rows`` they billed when known. Each takes
        a place an admission holds in the minute, while one is held; the rest take places of their own. The
        provider's ``balance``, when its response gave one, raises the count to it, and never lowers it."""
        with self._lock:
            held = self._account(account, at)
            held.requests += requests
            held.rows += rows or 0
            if held.limits.per_minute is not None:
                placed = min(held.unspent, requests)
                held.unspent -= placed
                held.minute.extend([at.monotonic] * (requests - placed))
            if balance is not None:
                _reconcile(held, balance)
            self._dirty = True
        tally = _TALLY.get()
        if tally is not None:
            tally.add(requests, rows)
        self.save(at)

    def save(self, at: ClockReading, *, force: bool = False) -> None:
        """Write the month's usage to the store, if it changed: at most once a `save_every`, or now with
        ``force`` (at shutdown)."""
        if self._store is None:
            return
        with self._writing:
            with self._lock:
                saved = self._saved_at
                due = saved is None or at.monotonic.since(saved) >= self._save_every
                if not self._dirty or not (force or due):
                    return
                usage = {**self._usage, **{account: held.usage() for account, held in self._accounts.items()}}
                self._dirty, self._saved_at = False, at.monotonic
            if not self._store.save(usage):
                with self._lock:
                    self._dirty = True  # try again at the next chance

    def _account(self, account: ProviderAccount, at: ClockReading) -> _Account:
        """The account's counts for the month of ``at``. A new month starts from zero; a clock set back into
        an earlier month counts on into the later one, since nothing spent is ever given back.

        Usage carried over from an earlier run is judged against this run's limits: a provider's word that
        nothing was left already raised the counts to the limit it was given under, so an account the ledger
        limits by the month keeps only the counts, and a bigger plan since (Free, then Builder) has room
        again. An account with no monthly limit has only the word, and keeps it.
        """
        month = BillingMonth.of(at.utc)
        held = self._accounts.get(account)
        if held is None:
            limits = self._limits[account]  # an account the ledger doesn't know fails here, loudly
            usage = self._usage.pop(account, None)
            if usage is not None and usage.month >= month:
                counted = limits.requests_a_month is not None or limits.rows_a_month is not None
                exhausted = usage.exhausted and not counted
                held = _Account(limits, usage.month, usage.requests, usage.rows, exhausted)
            else:
                held = _Account(limits, month)
            self._accounts[account] = held
        elif month > held.month:
            held.month, held.requests, held.rows, held.exhausted = month, 0, 0, False
            self._dirty = True
        return held

    def _left(self, held: _Account, demand: Demand) -> list[_Left]:
        """What's left of each of the month's limited measures, before and after the ask."""
        lefts: list[_Left] = []
        limits = held.limits
        if limits.requests_a_month is not None:
            before = limits.requests_a_month - held.requests
            lefts.append(_Left(Measure.REQUESTS, limits.requests_a_month, before, before - 1))
        if limits.rows_a_month is not None:
            before = limits.rows_a_month - held.rows
            lefts.append(_Left(Measure.ROWS, limits.rows_a_month, before, before - demand.rows))
        return lefts

    @staticmethod
    def _prune(held: _Account, now: MonotonicTime) -> None:
        while held.minute and now.since(held.minute[0]) >= _MINUTE:
            held.minute.popleft()


@dataclass(frozen=True, slots=True)
class _Exhausted:
    measure: Measure | None  # None: the provider said so, of a measure the ledger has no limit for


def _exhausted(held: _Account, lefts: list[_Left]) -> _Exhausted | None:
    """Why nothing is left this month, if nothing is."""
    for left in lefts:
        if left.before <= 0:
            return _Exhausted(left.measure)
    return _Exhausted(None) if held.exhausted else None


def _keeps(left: _Left, percent: int) -> bool:
    """Whether what's left after the ask stays above ``percent`` of the month; at 0, whether the ask fits."""
    return left.after >= 0 if percent == 0 else left.after * 100 > left.limit * percent


def _reconcile(held: _Account, balance: ProviderBalance) -> None:
    """Raise the counts to what the provider says is spent; a provider saying none is left exhausts the month."""
    limits = held.limits
    if balance.requests_left is not None:
        if limits.requests_a_month is not None:
            held.requests = max(held.requests, limits.requests_a_month - balance.requests_left)
        held.exhausted = held.exhausted or balance.requests_left <= 0
    if balance.rows_left is not None:
        if limits.rows_a_month is not None:
            held.rows = max(held.rows, limits.rows_a_month - balance.rows_left)
        held.exhausted = held.exhausted or balance.rows_left <= 0


def spent_notice(ledger: QuotaLedger, at: ClockReading) -> str | None:
    """When NFLMeta's month is spent on a plan with a bigger one next, what a log says, with the next step."""
    account = ProviderAccount.NFLMETA
    plan = NflMetaPlan.on(ledger.limits(account))
    if plan is None or not ledger.exhausted(account, at):
        return None
    return plan.spent_notice(ledger.usage(account, at).month)


def usage_line(ledger: QuotaLedger, account: ProviderAccount, at: ClockReading) -> str:
    """One line for a log: the month's requests and rows so far, against the account's limits."""
    usage, limits = ledger.usage(account, at), ledger.limits(account)

    def against(spent: int, limit: int | None, what: str) -> str:
        return f"{spent:,} of {limit:,} {what}" if limit is not None else f"{spent:,} {what} (no limit)"

    minute = f", {limits.per_minute:,} a minute" if limits.per_minute is not None else ""
    return (
        f"quota: {account.label} in {usage.month}: {against(usage.requests, limits.requests_a_month, 'requests')},"
        f" {against(usage.rows, limits.rows_a_month, 'rows')}{minute}"
    )


# --- the metering seam -----------------------------------------------------------------------------------


class QuotaRefused(ProviderError):
    """An account's quota held a request back, so it was never made; ``admission`` says why."""

    def __init__(self, admission: Admission) -> None:
        super().__init__(admission.reason)
        self.admission = admission


class QuotaExhausted(QuotaRefused):
    """An account has nothing left this month, so the request was never made."""


@dataclass(frozen=True, slots=True)
class Billed:
    """What one response says it cost, and what it says is left."""

    rows: int | None = None
    balance: ProviderBalance | None = None


@dataclass(frozen=True, slots=True)
class HttpAnswer:
    """An HTTP response's parsed body, with its headers (names lowercased)."""

    body: Any
    headers: Mapping[str, str]


def nflmeta_billed(headers: Mapping[str, str]) -> Billed:
    """What an NFLMeta response billed (``x-nflmeta-response-rows``) and what it says is left of the UTC month
    (``x-monthly-quota-remaining`` for requests, ``x-monthly-row-remaining`` for rows, absent on a plan with no
    row ceiling). A header that's missing or unreadable says nothing."""
    requests_left = _count(headers.get("x-monthly-quota-remaining"))
    rows_left = _count(headers.get("x-monthly-row-remaining"))
    balance = ProviderBalance(requests_left, rows_left) if (requests_left, rows_left) != (None, None) else None
    return Billed(rows=_count(headers.get("x-nflmeta-response-rows")), balance=balance)


def _count(raw: str | None) -> int | None:
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


def _unbilled(headers: Mapping[str, str]) -> Billed:
    return Billed()


class Meter:
    """Admits each request its fetcher is about to make on one account of the ledger, and charges it once made,
    from its response's headers.

    A request made outside any ask (a lookup at start) is admitted as ``unasked``: focus by default, since it's made
    once, for what the board can't run without.
    """

    def __init__(
        self,
        ledger: QuotaLedger,
        account: ProviderAccount,
        clock: Clock,
        *,
        billed: Callable[[Mapping[str, str]], Billed] = _unbilled,
        unasked: PollPriority = PollPriority.FOCUS,
    ) -> None:
        if account not in ledger.accounts:
            raise ValueError(f"the ledger has no {account.label} account to charge")
        self._ledger = ledger
        self._account = account
        self._clock = clock
        self._billed = billed
        self._unasked = unasked

    @property
    def account(self) -> ProviderAccount:
        return self._account

    def admit(self) -> None:
        """Admit one request about to go out (`QuotaLedger.admit_request`), or raise `QuotaRefused` (`QuotaExhausted`
        when the month is spent) so it's never made."""
        admission = self._ledger.admit_request(self._account, self._clock.read(), unasked=self._unasked)
        if admission.refusal is Refusal.EXHAUSTED:
            raise QuotaExhausted(admission)
        if not admission.admitted:
            raise QuotaRefused(admission)

    def pause(self, span: timedelta) -> None:
        """The provider said to wait ``span`` from now: the account's asks and requests wait it out
        (`QuotaLedger.pause`)."""
        self._ledger.pause(self._account, self._clock.monotonic() + span)

    def charge(self, headers: Mapping[str, str] | None = None) -> None:
        """One request went out: charge it, with what its response's headers say it billed and left (nothing, for a
        request that got no response)."""
        billed = self._billed(headers) if headers is not None else Billed()
        self._ledger.charge(self._account, at=self._clock.read(), rows=billed.rows, balance=billed.balance)
        asking = _ASKING.get()
        if asking is not None and asking.account is self._account:
            asking.billed += billed.rows or 0

    def counted(self, fetch: Callable[P, R]) -> Callable[P, R]:
        """``fetch``, admitted and made one request a call with rows unknown. A fetcher this plain can't tell whether
        a failure reached the server, so each call counts, answered or not."""

        @functools.wraps(fetch)
        def call(*args: P.args, **kwargs: P.kwargs) -> R:
            self.admit()
            try:
                return fetch(*args, **kwargs)
            finally:
                self.charge()

        return call


class MeteredHttp:
    """A fetcher that reads an `HttpAnswer` and returns its body. The meter admits each request before it's made,
    and charges it after: an answer or an HTTP error the server sent by its headers, and a failure with no response
    (a timeout, a dropped connection) as one request with rows unknown, since it may have reached the server. The
    provider's own count of what's left catches the rows up at its next answer."""

    def __init__(self, get: Callable[[str, Mapping[str, str | int]], HttpAnswer], meter: Meter) -> None:
        self._get = get
        self._meter = meter

    def __call__(self, path: str, query: Mapping[str, str | int]) -> Any:
        self._meter.admit()
        try:
            answer = self._get(path, query)
        except Exception as exc:
            headers = getattr(exc, "headers", None)
            self._meter.charge(_lowered(headers) if headers is not None else None)
            raise
        self._meter.charge(_lowered(answer.headers))
        return answer.body


def _lowered(headers: Any) -> dict[str, str]:
    """Headers with their names lowercased, from a mapping or an HTTP message."""
    return {str(name).lower(): str(value) for name, value in headers.items()}
