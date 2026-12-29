"""Live win probability from Polymarket US's public market data.

MLB's own win probability is a model of the game state alone, so it knows nothing of how good the two
clubs are. A traded price does, which is why this is the meter's first choice. The exchange publishes
market data with no key; its public responses sit behind a 30-second cache, so asking more often than
that only re-reads the same answer. With a key, a `QuoteStream` sharpens those readings to real time.

Each game has one moneyline market. It's found in the exchange's listing of the league's events
(``/v2/leagues/{league}/events``), as the moneyline still trading whose two sides are the game's two clubs and
which starts when the game does, never by its name: the exchange renames markets. In December 2026 it relisted
every NBA and NFL moneyline under a new name (``aec-nba-gs-pho-2026-12-28`` became ``...-v2``) and expired the old
ones, which still answer to their names with no price. One read of a league's listing serves all its games for a
refresh interval. A linked market that stops trading (expired, closed, suspended) is looked for again at the next
refresh, so a relisting mid-game costs the meter one interval.

The market's price is for one side of it, so which club that is gets read from the market itself; getting it
backward would show every game's meter leaning the wrong way. A market's sides name each club by a code: its
abbreviation in lower case, but for the clubs a league's markets name their own way (`MarketCodes`: NBA's ``gs``,
``no``, ``ny``, ``pho`` and ``sa``). A game is joined to a market (a `MarketLink`) only when the market starts
within two hours of the game, the nearest such market when the listing has two, and each join is kept under the
game's full identity, so neither another league's game with the same raw id nor the other game of a doubleheader
can read a market that isn't its own.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Any, Protocol
from urllib.error import HTTPError

from omni.core.enum import League
from omni.core.ids import LeagueScopedId
from omni.core.time import DurationSeconds
from omni.domain.baseball import WinProbability
from omni.domain.contest import TeamGame
from omni.domain.teams import Team
from omni.providers.base import ProviderError

__all__ = [
    "MARKET_CODES",
    "MarketCodes",
    "MarketFetcher",
    "MarketLink",
    "MarketQuote",
    "MarketSample",
    "PolymarketUsProvider",
    "QuoteStream",
    "fetch_market_data",
    "market_code",
    "parse_price",
]

_BASE_URL = "https://gateway.polymarket.us"
_OPEN = "MARKET_STATE_OPEN"
_MAX_SPREAD = 0.10  # a wider market than this is too thin for its midpoint to mean much
_MAX_START_SKEW = timedelta(hours=2)  # closer than a doubleheader's two games ever start
_FORGET_AFTER = timedelta(hours=12)
_MONEYLINE = "moneyline"  # the listed market type that says who wins the game
_LISTING_LIMIT = 50  # events in one read of a league's listing: days of its slate, from the games on now

# How the provider reads a path off the API: the parsed response, or None if there is no such thing.
MarketFetcher = Callable[[str], Any]


@dataclass(frozen=True, slots=True)
class MarketCodes:
    """How one league's markets name its clubs: each by its abbreviation in lower case, but for those ``named`` some
    other way (by abbreviation)."""

    league: League
    named: Mapping[str, str]

    def code(self, team: Team) -> str:
        if team.league is not self.league:
            raise ValueError(f"{team.abbreviation} isn't a {self.league.value} club")
        return self.named.get(team.abbreviation, team.abbreviation.lower())


# The leagues whose markets name a club other than by its abbreviation, as the exchange listed every NBA club on the
# 2026-11-16..19 slates. A league not here names each club by its abbreviation in lower case.
MARKET_CODES: Mapping[League, MarketCodes] = MappingProxyType(
    {
        League.NBA: MarketCodes(
            League.NBA, MappingProxyType({"GSW": "gs", "NOP": "no", "NYK": "ny", "PHX": "pho", "SAS": "sa"})
        ),
    }
)


def market_code(team: Team) -> str:
    """A club's code in its league's market names and sides."""
    codes = MARKET_CODES.get(team.league)
    return codes.code(team) if codes is not None else team.abbreviation.lower()


@dataclass(frozen=True, slots=True)
class MarketQuote:
    """A market's best bid and ask; either side can be empty in a lopsided game."""

    bid: float | None
    ask: float | None


@dataclass(frozen=True, slots=True)
class MarketSample:
    """One look at a game's open market: its price, and what that says about the game.

    `probability` is None when the market is too thin for its midpoint to mean much, though the price
    is still worth recording. `streamed` says whether the price came off the stream or from REST.
    """

    slug: str
    quote: MarketQuote
    probability: WinProbability | None
    streamed: bool


class QuoteStream(Protocol):
    """A live feed of quotes, consulted between REST polls."""

    def watch(self, slug: str) -> None: ...

    def quote(self, slug: str) -> MarketQuote | None: ...


@dataclass(frozen=True, slots=True)
class MarketLink:
    """A game joined to its market, as the market itself confirmed it: which game, which market, and
    whether the market's price is for the away club (``away_is_long``) or the home one."""

    contest: LeagueScopedId
    slug: str
    away_is_long: bool


@dataclass(frozen=True, slots=True)
class _Listing:
    """A league's moneylines still trading, as one read of its listing gave them, and when it was read."""

    read_at: datetime
    markets: tuple[dict[str, Any], ...]


@dataclass(slots=True)
class _TrackedGame:
    """What is known of one game's market: its link once confirmed, and its latest quote while open."""

    link: MarketLink | None = None
    quote: MarketQuote | None = None
    read_at: datetime | None = None


class PolymarketUsProvider:
    """Answers "how does the market see this game?", at most once per refresh interval per game."""

    def __init__(
        self,
        *,
        fetch: MarketFetcher | None = None,
        refresh_every: DurationSeconds = DurationSeconds(30),
        stream: QuoteStream | None = None,
    ) -> None:
        self._fetch = fetch if fetch is not None else fetch_market_data
        self._stream = stream
        self._refresh_every = refresh_every.as_timedelta()
        self._games: dict[LeagueScopedId, _TrackedGame] = {}
        self._listings: dict[League, _Listing] = {}

    def win_probability(self, game: TeamGame, now: datetime) -> WinProbability | None:
        """The market's current read on ``game``, or None if it has no open, liquid market.

        Raises `ProviderError` when a due refresh fails, as `sample` does.
        """
        sample = self.sample(game, now)
        return sample.probability if sample is not None else None

    def sample(self, game: TeamGame, now: datetime) -> MarketSample | None:
        """The latest look at ``game``'s market, or None if it has no open market.

        Raises `ProviderError` when a due refresh fails. The quote is cleared first, so a failure can
        never leave an old price looking current, and the next try waits out the full interval.
        """
        tracked = self._games.get(game.id)
        if tracked is None:
            self._forget_old_games(now)
            tracked = self._games[game.id] = _TrackedGame()
        if tracked.read_at is None or now - tracked.read_at >= self._refresh_every:
            self._refresh(game, tracked, now)
        if tracked.link is None or tracked.quote is None:
            return None
        return self._sampled(tracked.link, tracked.quote)

    def _refresh(self, game: TeamGame, tracked: _TrackedGame, now: datetime) -> None:
        tracked.read_at, tracked.quote = now, None
        try:
            if tracked.link is None:
                tracked.link = self._find_market(game, now)
            if tracked.link is None:
                return
            raw = self._fetch(f"/v1/markets/{tracked.link.slug}/bbo")
        except Exception as exc:
            raise ProviderError(f"Polymarket US fetch failed for {game.id}: {exc}") from exc
        tracked.quote = _open_quote(raw)
        if tracked.quote is None:  # not trading: relisted, perhaps, so the next refresh looks again
            tracked.link = None

    def _sampled(self, link: MarketLink, rest_quote: MarketQuote) -> MarketSample:
        """A sample of a market REST calls open, on the stream's newer price if it has a usable one."""
        if self._stream is not None:
            self._stream.watch(link.slug)
            live = self._stream.quote(link.slug)
            reading = _reading_from(live, away_is_long=link.away_is_long) if live is not None else None
            if live is not None and reading is not None:
                return MarketSample(slug=link.slug, quote=live, probability=reading, streamed=True)
        reading = _reading_from(rest_quote, away_is_long=link.away_is_long)
        return MarketSample(slug=link.slug, quote=rest_quote, probability=reading, streamed=False)

    def _find_market(self, game: TeamGame, now: datetime) -> MarketLink | None:
        """This game's market and which club its price is for: the listed moneyline whose sides are the game's two
        clubs and which starts nearest it, within `_MAX_START_SKEW`; None if the listing has none."""
        away, home = market_code(game.away), market_code(game.home)
        found: tuple[timedelta, MarketLink] | None = None
        for market in self._listed(game.league, now):
            sides, skew = _sides(market), _start_skew(market, game)
            if sides not in ((away, home), (home, away)) or skew is None or (found is not None and found[0] <= skew):
                continue
            found = skew, MarketLink(contest=game.id, slug=market["slug"], away_is_long=sides[0] == away)
        return found[1] if found is not None else None

    def _listed(self, league: League, now: datetime) -> tuple[dict[str, Any], ...]:
        """The league's moneylines still trading, its listing read at most once a refresh interval for all its
        games."""
        listing = self._listings.get(league)
        if listing is None or now - listing.read_at >= self._refresh_every:
            raw = self._fetch(f"/v2/leagues/{league.value}/events?limit={_LISTING_LIMIT}")
            listing = self._listings[league] = _Listing(read_at=now, markets=_moneylines(raw))
        return listing.markets

    def _forget_old_games(self, now: datetime) -> None:
        self._games = {
            game_id: tracked
            for game_id, tracked in self._games.items()
            if tracked.read_at is None or now - tracked.read_at < _FORGET_AFTER
        }


def _moneylines(raw: Any) -> tuple[dict[str, Any], ...]:
    """The moneylines a listing names that are still trading, each with its slug, from every event's markets."""
    events = raw.get("events") if isinstance(raw, dict) else None
    found: list[dict[str, Any]] = []
    for event in events if isinstance(events, list) else []:
        markets = event.get("markets") if isinstance(event, dict) else None
        for market in markets if isinstance(markets, list) else []:
            if (
                isinstance(market, dict)
                and market.get("marketType") == _MONEYLINE
                and not market.get("closed")
                and isinstance(market.get("slug"), str)
            ):
                found.append(market)
    return tuple(found)


def _sides(market: dict[str, Any]) -> tuple[str, str] | None:
    """A market's two clubs by their codes, the one its price is for first; None unless it names one of each."""
    sides = market.get("marketSides")
    codes: dict[bool, list[str]] = {True: [], False: []}
    for side in sides if isinstance(sides, list) else []:
        team = side.get("team") if isinstance(side, dict) else None
        code = team.get("abbreviation") if isinstance(team, dict) else None
        if isinstance(code, str):
            codes[bool(side.get("long"))].append(code)
    if len(codes[True]) != 1 or len(codes[False]) != 1:
        return None
    return codes[True][0], codes[False][0]


def _start_skew(market: dict[str, Any], game: TeamGame) -> timedelta | None:
    """How far a market's start is from the game's, if within `_MAX_START_SKEW`; None if further, or if its start is
    unreadable or has no zone, so one club's other game can't stand in for this one."""
    try:
        start = datetime.fromisoformat(str(market.get("gameStartTime")).replace("Z", "+00:00"))
    except ValueError:
        return None
    if start.tzinfo is None:
        return None
    skew = abs(start - game.scheduled_start)
    return skew if skew <= _MAX_START_SKEW else None


def _open_quote(raw: Any) -> MarketQuote | None:
    """An open market's quote from its REST response, or None if the market isn't open."""
    data = (raw or {}).get("marketData") if isinstance(raw, dict) else None
    if not isinstance(data, dict) or data.get("state") != _OPEN:
        return None
    return MarketQuote(bid=parse_price(data.get("bestBid")), ask=parse_price(data.get("bestAsk")))


def _reading_from(quote: MarketQuote, *, away_is_long: bool) -> WinProbability | None:
    """A win probability from a quote: its midpoint, for the side the market prices."""
    bid, ask = quote.bid, quote.ask
    if bid is not None and ask is not None:
        if ask - bid > _MAX_SPREAD:
            return None
        long_price = (bid + ask) / 2
    else:  # a lopsided game can have nothing left on one side, and the side that remains still reads true
        one_side = bid if bid is not None else ask
        if one_side is None:
            return None
        long_price = one_side
    long_pct = min(max(long_price * 100.0, 0.0), 100.0)
    away, home = (long_pct, 100.0 - long_pct) if away_is_long else (100.0 - long_pct, long_pct)
    return WinProbability(home=home, away=away)


def parse_price(raw: Any) -> float | None:
    """A price from the API's ``{"value": "0.55", "currency": "USD"}`` form, or None."""
    try:
        return float(raw["value"])
    except (TypeError, KeyError, ValueError):
        return None


def fetch_market_data(path: str, *, timeout_s: float = 10.0) -> Any:  # pragma: no cover - real network
    """Read a path off the public API: the parsed response, or None if there is no such thing."""
    from urllib.request import Request, urlopen

    request = Request(_BASE_URL + path, headers={"User-Agent": "omni-scoreboard"})
    try:
        with urlopen(request, timeout=timeout_s) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise
