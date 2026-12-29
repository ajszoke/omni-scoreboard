"""Who shows a game: the outlets a listing names, each typed by its scope, its identity and so its medium.

A game's listing (`GameListing`) names every outlet that carries it. Each outlet (`Outlet`) has:
- a **scope** (`OutletScope`): every market; some of them (a network's regional telecast); or one club's own market
  (its local telecast, home or away);
- an **identity**: a national network or service (`Network`); a local over-the-air station by its call sign
  (`Station`); or an outlet the listing names that Omni can't type (`UnknownOutlet`);
- a **medium** (`OutletMedium`) that follows from the identity: a network's own, over the air for a station, and
  unknown for an unknown outlet.

A regional telecast may say which region's stations show it (`BroadcastRegion`): NBC splits some NBA doubleheaders
between its Eastern and Western stations.

A provider's own names stay in its boundary module, which maps each to these types. A name it can't map becomes an
`UnknownOutlet`, which the matcher (`omni.domain.viewing`) counts as unknown carriage. Radio isn't an outlet here,
since a listener isn't watching.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from types import MappingProxyType

from omni.core.enum import League, StrEnumMixin
from omni.core.ids import LeagueScopedId

__all__ = [
    "BroadcastRegion",
    "CallSign",
    "Club",
    "GameListing",
    "Network",
    "Outlet",
    "OutletIdentity",
    "OutletMedium",
    "OutletScope",
    "Station",
    "UnknownOutlet",
    "VirtualChannel",
]


class OutletMedium(StrEnumMixin, str, Enum):
    """How an outlet reaches a viewer."""

    OVER_THE_AIR = "over_the_air"  # a broadcast station, by antenna (and carried on cable)
    CABLE = "cable"  # a cable or satellite network
    STREAMING = "streaming"  # a streaming service


class Network(StrEnumMixin, str, Enum):
    """A national network or streaming service that carries NBA or NFL games."""

    # Broadcast networks, over the air through their local affiliates.
    ABC = "abc"
    CBS = "cbs"
    FOX = "fox"
    NBC = "nbc"
    TELEMUNDO = "telemundo"
    # Cable and satellite networks.
    ESPN = "espn"
    ESPN2 = "espn2"
    NBA_TV = "nba_tv"
    NBCSN = "nbcsn"
    NFL_NETWORK = "nfl_network"
    # Streaming services.
    NETFLIX = "netflix"
    PEACOCK = "peacock"
    PRIME_VIDEO = "prime_video"

    @property
    def medium(self) -> OutletMedium:
        return _NETWORK_MEDIUM[self]

    @property
    def broadcast(self) -> bool:
        """Whether it reaches viewers over the air, through its local affiliates."""
        return self.medium is OutletMedium.OVER_THE_AIR


_NETWORK_MEDIUM: Mapping[Network, OutletMedium] = MappingProxyType(
    {
        **dict.fromkeys(
            (Network.ABC, Network.CBS, Network.FOX, Network.NBC, Network.TELEMUNDO), OutletMedium.OVER_THE_AIR
        ),
        **dict.fromkeys(
            (Network.ESPN, Network.ESPN2, Network.NBA_TV, Network.NBCSN, Network.NFL_NETWORK), OutletMedium.CABLE
        ),
        **dict.fromkeys((Network.NETFLIX, Network.PEACOCK, Network.PRIME_VIDEO), OutletMedium.STREAMING),
    }
)


class OutletScope(StrEnumMixin, str, Enum):
    """Which markets an outlet's telecast reaches."""

    NATIONAL = "national"  # every market
    REGIONAL = "regional"  # some markets: a broadcast network's regional telecast, its region said or not
    HOME = "home"  # the home club's market: its local telecast
    AWAY = "away"  # the away club's market

    @property
    def local(self) -> bool:
        """Whether it reaches one club's market alone."""
        return self in (OutletScope.HOME, OutletScope.AWAY)


class BroadcastRegion(StrEnumMixin, str, Enum):
    """Which of a network's split telecasts a station shows: its Eastern feed or its Western one. Which a station
    takes isn't always its time zone (some Mountain stations take the Eastern game), so a viewer says which."""

    EAST = "east"
    WEST = "west"


_CALL_SIGN = re.compile(r"[KW][A-Z]{2,3}")


@dataclass(frozen=True, slots=True)
class CallSign:
    """A US broadcast station's call sign: K or W and two or three more letters (``KZZA``), with no suffix."""

    value: str

    def __post_init__(self) -> None:
        if not _CALL_SIGN.fullmatch(self.value):
            raise ValueError(f"not a call sign: {self.value!r} (K or W and two or three more capital letters)")

    def __str__(self) -> str:
        return self.value


_MAX_MAJOR = 99  # ATSC's virtual channel numbers: a major 1-99, a minor 1-999
_MAX_MINOR = 999


@dataclass(frozen=True, slots=True, order=True)
class VirtualChannel:
    """An over-the-air channel as a tuner shows it, ``major.minor`` (``4.1``): a station's channel number and one of
    its program streams. A station's main stream is its first; another may copy it or carry something else."""

    major: int
    minor: int

    def __post_init__(self) -> None:
        if not 1 <= self.major <= _MAX_MAJOR or not 1 <= self.minor <= _MAX_MINOR:
            raise ValueError(f"not a channel: {self.major}.{self.minor} (1-{_MAX_MAJOR} . 1-{_MAX_MINOR})")

    @classmethod
    def parse(cls, text: str) -> VirtualChannel:
        """``"4.1"`` as a channel; `ValueError` for anything else."""
        major, dot, minor = text.strip().partition(".")
        if not dot or not major.isdigit() or not minor.isdigit():
            raise ValueError(f"not a channel: {text!r} (a major and a minor, as 4.1)")
        return cls(int(major), int(minor))

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}"


@dataclass(frozen=True, slots=True)
class Station:
    """A local over-the-air station a listing names by its call sign, and the program stream when it gives one
    (``KZZA.2``: the station's second)."""

    call_sign: CallSign
    subchannel: int | None = None

    def __post_init__(self) -> None:
        if self.subchannel is not None and not 1 <= self.subchannel <= _MAX_MINOR:
            raise ValueError(f"not a subchannel: {self.subchannel}")


@dataclass(frozen=True, slots=True)
class UnknownOutlet:
    """An outlet a listing names that Omni can't type, so its carriage is unknown. ``name`` is the listing's own, kept
    only so a log line can say what to add; nothing matches on it."""

    name: str


OutletIdentity = Network | Station | UnknownOutlet


@dataclass(frozen=True, slots=True, kw_only=True)
class Outlet:
    """One outlet carrying a game: who it is, which markets it reaches, and, for a regional telecast, which region's
    stations show it when the listing says."""

    identity: OutletIdentity
    scope: OutletScope
    region: BroadcastRegion | None = None

    def __post_init__(self) -> None:
        if self.region is not None and self.scope is not OutletScope.REGIONAL:
            raise ValueError("only a regional telecast has a region")

    @property
    def medium(self) -> OutletMedium | None:
        """How it reaches a viewer; None for an outlet Omni can't type."""
        identity = self.identity
        if isinstance(identity, Network):
            return identity.medium
        if isinstance(identity, Station):
            return OutletMedium.OVER_THE_AIR
        return None


_ABBREVIATION = re.compile(r"[A-Z]{2,4}")


@dataclass(frozen=True, slots=True)
class Club:
    """A team by its league and the board's canonical abbreviation for it (``Club(League.NBA, "BOS")``). Whoever
    builds one resolves the spelling through the league's club table; this checks only its form."""

    league: League
    abbreviation: str

    def __post_init__(self) -> None:
        if not _ABBREVIATION.fullmatch(self.abbreviation):
            raise ValueError(f"not a club's abbreviation: {self.abbreviation!r}")

    def __str__(self) -> str:
        return f"{self.league}:{self.abbreviation}"


@dataclass(frozen=True, slots=True, kw_only=True)
class GameListing:
    """Who shows one game, as a listing names them: the game, its clubs, its start (UTC) and its outlets. A listing
    with no outlets says nothing about who carries the game."""

    game: LeagueScopedId
    away: Club
    home: Club
    start: datetime
    outlets: tuple[Outlet, ...]

    def __post_init__(self) -> None:
        if self.start.tzinfo is None:
            raise ValueError("a game's start must be timezone-aware")
        if self.away.league is not self.game.league or self.home.league is not self.game.league:
            raise ValueError("a game's clubs are of its own league")
        if self.away == self.home:
            raise ValueError("a game has two clubs")

    @property
    def league(self) -> League:
        return self.game.league

    def club(self, scope: OutletScope) -> Club:
        """The club whose market a local telecast reaches; `ValueError` for a scope that isn't one club's."""
        if scope is OutletScope.HOME:
            return self.home
        if scope is OutletScope.AWAY:
            return self.away
        raise ValueError(f"a {scope} telecast reaches more than one club's market")
