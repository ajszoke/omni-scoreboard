"""NBA.com's team schedule pages, read for who shows each game: typed `GameListing`s for one US Eastern day.

A team's page (``https://www.nba.com/<team>/schedule``) is a rendered HTML page that carries its data in an embedded
``__NEXT_DATA__`` JSON block: the team's season, each game with its clubs, its start and its ``broadcasters``. A game's
broadcasters come in blocks: national, the home club's TV and radio, the away club's TV and radio. Each TV entry is
read as an outlet:
- a national entry is a `Network` by its abbreviation (``Amazon`` is Prime Video), national or regional by its
  ``localizationRegion`` (NBC's split doubleheaders say ``West``); one not known here is an `UnknownOutlet`;
- a local entry may name several outlets at once (``KZZA/ABC+``): each call sign (with its subchannel, ``KZZA.2``) is a
  `Station`, and anything else (a regional sports network, a team's own app) an `UnknownOutlet`, scoped to its club;
- radio isn't read.

The rules for reading (the terms are typed in `omni.providers.rights`):
- **One read per team a day, at most `MAX_READS_A_DAY`:** the day's home clubs, each read once (`TeamPageReader`).
  Their pages hold every game of the day, each home club's own.
- **Plainly:** an honest ``User-Agent`` naming Omni (`USER_AGENT`), no cookies, no browser headers and no retries.
  NBA's JSON feeds refuse scripted reads, and nothing here works around that, or around any refusal.
- **The first refusal ends the day:** a status other than 200, a page this can't read (a challenge or a redesign),
  or no answer at all stops the day's reads, and the stop is kept, so a restart doesn't read again.
- **Only the day's listings are kept** (`TeamPageCache`): the typed outlets of the day's games, never the page. The
  next day's first read replaces them.

Raw HTML and JSON stay in this module.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any

from omni.core.enum import League, StrEnumMixin
from omni.core.ids import LeagueScopedId, SourceRef
from omni.core.log_line import log_line
from omni.domain.broadcast import (
    BroadcastRegion,
    CallSign,
    Club,
    GameListing,
    Network,
    Outlet,
    OutletIdentity,
    OutletScope,
    Station,
    UnknownOutlet,
)
from omni.providers.base import ProviderError
from omni.providers.nba_teams import canonical_abbreviation

__all__ = [
    "MAX_READS_A_DAY",
    "NBA_COM_SOURCE",
    "TEAM_SLUGS",
    "USER_AGENT",
    "DayListings",
    "NbaComHttp",
    "PageAnswer",
    "PageGet",
    "ReadOutcome",
    "TeamPageCache",
    "TeamPageRead",
    "TeamPageReader",
    "page_url",
    "parse_team_page",
]

NBA_COM_SOURCE = SourceRef("nba_com", "https://www.nba.com/")
USER_AGENT = "omni-scoreboard (a home LED scoreboard; one schedule read a day)"
MAX_READS_A_DAY = 15  # the most games one NBA day has, each read at its home club's page

# Each club's page, by the board's canonical abbreviation.
TEAM_SLUGS: Mapping[str, str] = MappingProxyType(
    {
        "ATL": "hawks",
        "BKN": "nets",
        "BOS": "celtics",
        "CHA": "hornets",
        "CHI": "bulls",
        "CLE": "cavaliers",
        "DAL": "mavericks",
        "DEN": "nuggets",
        "DET": "pistons",
        "GSW": "warriors",
        "HOU": "rockets",
        "IND": "pacers",
        "LAC": "clippers",
        "LAL": "lakers",
        "MEM": "grizzlies",
        "MIA": "heat",
        "MIL": "bucks",
        "MIN": "timberwolves",
        "NOP": "pelicans",
        "NYK": "knicks",
        "OKC": "thunder",
        "ORL": "magic",
        "PHI": "sixers",
        "PHX": "suns",
        "POR": "blazers",
        "SAC": "kings",
        "SAS": "spurs",
        "TOR": "raptors",
        "UTA": "jazz",
        "WAS": "wizards",
    }
)

# National broadcasters by the abbreviation the pages give them.
_NATIONAL: Mapping[str, Network] = MappingProxyType(
    {
        "ABC": Network.ABC,
        "Amazon": Network.PRIME_VIDEO,
        "ESPN": Network.ESPN,
        "ESPN2": Network.ESPN2,
        "NBA TV": Network.NBA_TV,
        "NBC": Network.NBC,
        "NBCSN": Network.NBCSN,
        "Peacock": Network.PEACOCK,
        "Telemundo": Network.TELEMUNDO,
    }
)
_REGIONS: Mapping[str, BroadcastRegion] = MappingProxyType({"East": BroadcastRegion.EAST, "West": BroadcastRegion.WEST})
_NATIONWIDE = frozenset({"", "National"})
_LOCAL_BLOCKS = (("homeTvBroadcasters", OutletScope.HOME), ("awayTvBroadcasters", OutletScope.AWAY))
_STATION = re.compile(r"(?P<call>[KW][A-Z]{2,3})(?:-(?:TV|DT|CD|LD))?(?:\.(?P<sub>[0-9]{1,3}))?")
_NEXT_DATA = re.compile(rb"<script\b[^>]*\bid=\"__NEXT_DATA__\"[^>]*>(?P<json>.*?)</script>", re.DOTALL)
_UTC = "%Y-%m-%dT%H:%M:%SZ"


def page_url(club: Club) -> str:
    """The NBA.com schedule page of ``club``; `ValueError` for a club that has none."""
    if not _has_page(club):
        raise ValueError(f"no NBA.com schedule page for {club}")
    return f"https://www.nba.com/{TEAM_SLUGS[club.abbreviation]}/schedule"


def _has_page(club: Club) -> bool:
    return club.league is League.NBA and club.abbreviation in TEAM_SLUGS


# --- one page -----------------------------------------------------------------------------------------------------


class _Unreadable(Exception):
    """The page isn't in the shape this reads."""


def parse_team_page(body: bytes, day: date) -> tuple[tuple[GameListing, ...], int]:
    """The listings of a page's games on ``day`` (US Eastern), and how many of that day's games couldn't be read.
    Raises `ValueError` when the page isn't a schedule page in the shape this reads."""
    found = _NEXT_DATA.search(body)
    if found is None:
        raise ValueError("no embedded schedule data on the page")
    try:
        games = json.loads(found.group("json"))["props"]["pageProps"]["scheduleData"]["schedule"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"the page's data isn't a schedule ({type(exc).__name__})") from None
    if not isinstance(games, list):
        raise ValueError("the page's schedule isn't a list of games")
    listings: list[GameListing] = []
    skipped = 0
    for game in games:
        try:
            if _eastern_day(game) != day:
                continue
            listings.append(_listing(game))
        except (_Unreadable, ValueError, KeyError, TypeError, AttributeError):
            skipped += 1
    return tuple(listings), skipped


def _eastern_day(game: Any) -> date:
    # The Eastern date and clock time, though it's written as UTC.
    return datetime.strptime(game["gameDateEst"], _UTC).date()


def _listing(game: Any) -> GameListing:
    away, home = _club(game["awayTeam"]), _club(game["homeTeam"])
    start = datetime.strptime(game["gameTimeUTC"], _UTC).replace(tzinfo=timezone.utc)
    broadcasters = game["broadcasters"]
    outlets = [_national(entry) for entry in broadcasters["nationalBroadcasters"] if _tv(entry)]
    for block, scope in _LOCAL_BLOCKS:
        for entry in broadcasters[block]:
            if _tv(entry):
                outlets.extend(Outlet(identity=_local(token), scope=scope) for token in _tokens(entry))
    game_id = game["gameId"]
    if not isinstance(game_id, str) or not game_id.isdigit():
        raise _Unreadable("a game's id is digits")
    return GameListing(
        game=LeagueScopedId(League.NBA, NBA_COM_SOURCE, game_id),
        away=away,
        home=home,
        start=start,
        outlets=tuple(dict.fromkeys(outlets)),  # one outlet once, in the page's order
    )


def _club(team: Any) -> Club:
    try:
        return Club(League.NBA, canonical_abbreviation(team["teamTricode"]))
    except KeyError:
        raise _Unreadable("a club the board doesn't know") from None


def _tv(entry: Any) -> bool:
    return entry["broadcasterMedia"] in ("tv", "ott")


def _national(entry: Any) -> Outlet:
    name = entry["broadcasterAbbreviation"]
    identity: OutletIdentity = _NATIONAL.get(name) or UnknownOutlet(str(name))
    region = entry.get("localizationRegion") or ""
    if region in _NATIONWIDE:
        return Outlet(identity=identity, scope=OutletScope.NATIONAL)
    return Outlet(identity=identity, scope=OutletScope.REGIONAL, region=_REGIONS.get(region))


def _tokens(entry: Any) -> list[str]:
    return [token.strip() for token in str(entry["broadcasterAbbreviation"]).split("/") if token.strip()]


def _local(token: str) -> OutletIdentity:
    station = _STATION.fullmatch(token)
    if station is None:
        return UnknownOutlet(token)
    sub = station.group("sub")
    return Station(CallSign(station.group("call")), int(sub) if sub is not None else None)


def _split_nights(listings: Iterable[GameListing]) -> tuple[GameListing, ...]:
    """The day's listings, with a nationwide NBC game made the other half of a split night: when another game that
    day is NBC's in one region, a nationwide one is the other region's, since one NBC station shows one game."""
    games = tuple(listings)
    regions = {
        outlet.region
        for listing in games
        for outlet in listing.outlets
        if outlet.identity is Network.NBC and outlet.scope is OutletScope.REGIONAL
    }
    if len(regions) != 1 or None in regions:
        return games
    (seen,) = regions
    other = BroadcastRegion.EAST if seen is BroadcastRegion.WEST else BroadcastRegion.WEST
    split = Outlet(identity=Network.NBC, scope=OutletScope.REGIONAL, region=other)
    nationwide = Outlet(identity=Network.NBC, scope=OutletScope.NATIONAL)
    return tuple(
        replace(listing, outlets=tuple(split if outlet == nationwide else outlet for outlet in listing.outlets))
        for listing in games
    )


# --- the day's reads ----------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PageAnswer:
    """What a page read got back: its status, and its body when it's 200."""

    status: int
    body: bytes = b""


PageGet = Callable[[str], PageAnswer]


class ReadOutcome(StrEnumMixin, str, Enum):
    """How one page read went. Every outcome but `READ` ends the day's reads."""

    READ = "read"
    REFUSED = "refused"  # a status other than 200
    CHANGED = "changed"  # a 200 page this can't read: a challenge, or a redesign
    FAILED = "failed"  # no answer: the network, or a read that was held back and never made


@dataclass(frozen=True, slots=True)
class TeamPageRead:
    """One club's page read on a day, how it went, and how many of the day's games on it couldn't be read."""

    club: Club
    outcome: ReadOutcome
    skipped: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class DayListings:
    """One US Eastern day's reads: each club's page read, and the listings they gave."""

    day: date
    reads: tuple[TeamPageRead, ...] = ()
    listings: tuple[GameListing, ...] = ()

    @property
    def stopped(self) -> ReadOutcome | None:
        """The outcome that ended the day's reads; None while they may go on."""
        return next((read.outcome for read in self.reads if read.outcome is not ReadOutcome.READ), None)

    def due(self, homes: Iterable[Club]) -> tuple[Club, ...]:
        """The clubs of ``homes`` whose pages are still to read today: none once the reads stopped, and never more
        than the day's `MAX_READS_A_DAY` in all."""
        if self.stopped is not None:
            return ()
        read = {each.club for each in self.reads}
        due = [club for club in dict.fromkeys(homes) if club not in read and _has_page(club)]
        return tuple(due[: max(MAX_READS_A_DAY - len(self.reads), 0)])

    def find(self, away: Club, home: Club) -> GameListing | None:
        """The day's listing of the game between ``away`` and ``home``, if a read found it."""
        return next((each for each in self.listings if each.away == away and each.home == home), None)


class TeamPageReader:
    """Reads the day's home clubs' pages, each once, through ``get`` (metered by its caller), keeping the day in
    ``cache`` when there is one."""

    def __init__(
        self, get: PageGet, *, cache: TeamPageCache | None = None, log: Callable[[str], None] = log_line
    ) -> None:
        self._get = get
        self._cache = cache
        self._log = log
        self._day: DayListings | None = None

    def read(self, day: date, homes: Iterable[Club]) -> DayListings:
        """``day``'s listings, after reading each of ``homes``' pages that's due, until one read fails."""
        current = self._current(day)
        due = current.due(homes)
        if not due:
            return current
        reads, listings = list(current.reads), {listing.game: listing for listing in current.listings}
        for club in due:
            outcome, found, skipped = self._read(club, day)
            reads.append(TeamPageRead(club, outcome, skipped))
            for listing in found:  # a game two of the clubs share is on both their pages: keep the first read
                listings.setdefault(listing.game, listing)
            if outcome is not ReadOutcome.READ:
                self._log(f"nba.com: {club.abbreviation}'s schedule page was {outcome}; no more reads today")
                break
        self._day = DayListings(day=day, reads=tuple(reads), listings=_split_nights(listings.values()))
        if self._cache is not None:
            self._cache.save(self._day)
        return self._day

    def _current(self, day: date) -> DayListings:
        if self._day is None and self._cache is not None:
            self._day = self._cache.load()
        if self._day is None or self._day.day != day:
            self._day = DayListings(day=day)
        return self._day

    def _read(self, club: Club, day: date) -> tuple[ReadOutcome, tuple[GameListing, ...], int]:
        try:
            answer = self._get(page_url(club))
        except (OSError, ProviderError):
            return ReadOutcome.FAILED, (), 0
        if answer.status != 200:
            return ReadOutcome.REFUSED, (), 0
        try:
            found, skipped = parse_team_page(answer.body, day)
        except ValueError:
            return ReadOutcome.CHANGED, (), 0
        return ReadOutcome.READ, found, skipped


class NbaComHttp:  # pragma: no cover - real network
    """Reads a page plainly: the one header, no cookies, no retries. A refusal comes back as its status."""

    def __init__(self, *, timeout: float = 30.0) -> None:
        self._timeout = timeout

    def get(self, url: str) -> PageAnswer:
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen

        try:
            with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=self._timeout) as response:
                body: bytes = response.read()
                return PageAnswer(response.status, body)
        except HTTPError as refused:
            return PageAnswer(refused.code)


# --- the day's cache ----------------------------------------------------------------------------------------------

_CACHE_VERSION = 1


class TeamPageCache:
    """The day's reads and listings, kept as compact JSON so a restart neither reads a page again nor loses the day:
    the typed outlets only, never a page. Written atomically after each day's reads."""

    def __init__(self, path: Path, *, log: Callable[[str], None] = log_line) -> None:
        self._path = path
        self._log = log

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> DayListings | None:
        """The day the cache holds; None when there's none, or one it can't read (said once in the log)."""
        try:
            return _from_document(json.loads(self._path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
        except (OSError, _Unreadable, ValueError, KeyError, TypeError) as exc:
            self._log(f"nba.com: {self._path} is unreadable ({type(exc).__name__}); starting the day's reads anew")
            return None

    def save(self, day: DayListings) -> bool:
        """Write ``day``; whether it was written. A failure is logged and leaves the old file as it was."""
        written: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            handle, written = tempfile.mkstemp(dir=self._path.parent, prefix=f".{self._path.name}.", suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(_document(day), out, separators=(",", ":"))
                out.write("\n")
            os.replace(written, self._path)
        except OSError as exc:
            self._log(f"nba.com: couldn't keep the day's listings in {self._path}: {exc}")
            if written is not None:
                Path(written).unlink(missing_ok=True)
            return False
        return True


def _document(day: DayListings) -> dict[str, Any]:
    return {
        "version": _CACHE_VERSION,
        "day": day.day.isoformat(),
        "reads": [[read.club.abbreviation, read.outcome.value, read.skipped] for read in day.reads],
        "listings": [
            [
                listing.game.raw,
                listing.away.abbreviation,
                listing.home.abbreviation,
                listing.start.isoformat(),
                [_outlet_document(outlet) for outlet in listing.outlets],
            ]
            for listing in day.listings
        ],
    }


def _outlet_document(outlet: Outlet) -> list[Any]:
    identity = outlet.identity
    region = outlet.region.value if outlet.region is not None else None
    if isinstance(identity, Network):
        return ["network", identity.value, None, outlet.scope.value, region]
    if isinstance(identity, Station):
        return ["station", identity.call_sign.value, identity.subchannel, outlet.scope.value, region]
    return ["unknown", identity.name, None, outlet.scope.value, region]


def _from_document(document: Any) -> DayListings:
    if not isinstance(document, dict) or document.get("version") != _CACHE_VERSION:
        raise _Unreadable("not a listings cache this version reads")
    return DayListings(
        day=date.fromisoformat(document["day"]),
        reads=tuple(
            TeamPageRead(Club(League.NBA, club), ReadOutcome(outcome), skipped)
            for club, outcome, skipped in document["reads"]
        ),
        listings=tuple(
            GameListing(
                game=LeagueScopedId(League.NBA, NBA_COM_SOURCE, game_id),
                away=Club(League.NBA, away),
                home=Club(League.NBA, home),
                start=datetime.fromisoformat(start),
                outlets=tuple(_outlet_from(each) for each in outlets),
            )
            for game_id, away, home, start, outlets in document["listings"]
        ),
    )


def _outlet_from(document: Any) -> Outlet:
    kind, value, subchannel, scope, region = document
    identity: OutletIdentity
    if kind == "network":
        identity = Network(value)
    elif kind == "station":
        identity = Station(CallSign(value), subchannel)
    elif kind == "unknown":
        identity = UnknownOutlet(str(value))
    else:
        raise _Unreadable(f"an outlet of no kind this reads: {kind!r}")
    return Outlet(
        identity=identity, scope=OutletScope(scope), region=BroadcastRegion(region) if region is not None else None
    )
