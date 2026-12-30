"""How long a game's news is held for one viewer: the sources they watch on, which of them carry the game, and the
sum of terms that makes the hold.

**The terms.** Each league's feed runs a signed offset from a live antenna picture (`ANTENNA_OFFSETS`): a positive one
leads the picture, a negative one trails it. Each of a viewer's sources runs behind live by its own delay: the
viewer's measured one where they set it, else its class's default (`ViewingSource.default_delay`). The two always add,
and the sum is clamped at zero last (`hold_of`), so a term added later combines the same way.

**The entries** (`ViewerSources`) are each over-the-air channel the viewer's antenna receives (`AntennaStation`, by
call sign and channel), each streaming app (`ViewerApp`), a cable lineup (`CableLineup`), and one generic website
(`Website`), which carries any game. An entry's delay is unset until the viewer sets it, so a changed default reaches
every entry that never chose one.

**Carriage** (`carriage`). Against a game's listing, each entry surely carries the game, may carry it, or doesn't
(`Carries`). The hold (`game_hold`) is then, by each candidate's summed hold:
- the fastest entry that surely carries the game;
- with none, the slowest entry that may carry it (every entry when nothing is known, the website among them), so
  the board never runs ahead of whichever of them the viewer is watching;
- with neither, no source term: the viewer can't be watching, so the league's offset alone, clamped.

It assumes a viewer watches a game on the fastest of their sources that carries it. What may carry it:
- a local telecast reaches only its own club's market, and the viewer's market (`Market`) says whether they're in
  it; for a league they haven't described, they may be;
- a cable or streaming network's national telecast may be blacked out in a club's market when that club's own
  telecast is on too;
- a broadcast network's regional telecast is surely on a viewer's affiliate only when its region is the viewer's
  (`ViewerSources.region`): a station may take the other region's game, so a mismatch is a maybe, never a no;
- an app streams a network's telecasts nationwide, or the viewer's local station of one (`StreamingApp.feeds`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum, IntEnum
from types import MappingProxyType

from omni.core.enum import IntEnumMixin, League, StrEnumMixin
from omni.core.time import DurationSeconds, OffsetSeconds
from omni.domain.broadcast import (
    BroadcastRegion,
    CallSign,
    Club,
    GameListing,
    Network,
    Outlet,
    OutletMedium,
    OutletScope,
    Station,
    UnknownOutlet,
    VirtualChannel,
)

__all__ = [
    "ANTENNA_OFFSETS",
    "AntennaStation",
    "AppFeeds",
    "CableLineup",
    "Carriage",
    "Carries",
    "GameHold",
    "HoldBasis",
    "HoldPart",
    "HoldTerm",
    "Market",
    "StreamingApp",
    "ViewerApp",
    "ViewerEntry",
    "ViewerSources",
    "ViewingSource",
    "Website",
    "carriage",
    "game_hold",
    "hold_of",
    "league_term",
    "source_delay",
    "source_term",
]

# Each league's feed against a live antenna picture (the owner's rulings, 2026-12-28). NBA's 2 s is the worst spoil
# seen against an antenna; NFL's plays never came within 5 s of one, so each is at least that old when it arrives.
# MLB's is unmeasured.
ANTENNA_OFFSETS: Mapping[League, OffsetSeconds] = MappingProxyType(
    {League.NBA: OffsetSeconds(2), League.NFL: OffsetSeconds(-5)}
)


class ViewingSource(StrEnumMixin, str, Enum):
    """A class of source a viewer watches on, with its default delay behind a live antenna picture."""

    ANTENNA = "antenna"
    CABLE = "cable"
    STREAMING_APP = "streaming_app"
    WEBSITE = "website"  # any unofficial streaming site, one generic source

    @property
    def default_delay(self) -> DurationSeconds:
        return _DEFAULT_DELAYS[self]


_DEFAULT_DELAYS: Mapping[ViewingSource, DurationSeconds] = MappingProxyType(
    {
        ViewingSource.ANTENNA: DurationSeconds(0),  # live: what the league offsets are measured against
        ViewingSource.CABLE: DurationSeconds(0),  # as the antenna, until a cable viewer measures it
        ViewingSource.STREAMING_APP: DurationSeconds(20),
        ViewingSource.WEBSITE: DurationSeconds(60),
    }
)


@dataclass(frozen=True, slots=True)
class AppFeeds:
    """What an app streams of the networks a listing names: a network's own telecasts nationwide, its regional ones
    included (``national``), or the viewer's local station of a broadcast network, showing what that station shows
    (``local``). A network in neither isn't streamed by the app."""

    national: frozenset[Network] = frozenset()
    local: frozenset[Network] = frozenset()

    def __post_init__(self) -> None:
        if any(not network.broadcast for network in self.local):
            raise ValueError("only a broadcast network has a local station to stream")
        if self.national & self.local:
            raise ValueError("an app streams a network nationwide or its local station, not both")


class StreamingApp(StrEnumMixin, str, Enum):
    """A streaming app a viewer may watch on."""

    ESPN = "espn"  # the ESPN app's Unlimited tier, which streams ESPN's networks
    FOX_ONE = "fox_one"
    HBO_MAX = "hbo_max"
    NETFLIX = "netflix"
    NFL = "nfl"  # the NFL app as a whip-around (RedZone) viewer has it: no individual game
    PARAMOUNT_PLUS = "paramount_plus"
    PEACOCK = "peacock"
    PRIME_VIDEO = "prime_video"

    @property
    def feeds(self) -> AppFeeds:
        return _APP_FEEDS[self]


# What each app streams for NBA and NFL games, as checked on 2026-12-28; the design record names each fact's page.
_APP_FEEDS: Mapping[StreamingApp, AppFeeds] = MappingProxyType(
    {
        # Its Unlimited tier carries ESPN's cable networks and "ESPN on ABC programming", and NFL Network since 2026.
        StreamingApp.ESPN: AppFeeds(
            national=frozenset({Network.ESPN, Network.ESPN2, Network.ABC, Network.NFL_NETWORK})
        ),
        StreamingApp.FOX_ONE: AppFeeds(local=frozenset({Network.FOX})),  # the NFL games the local FOX station airs
        StreamingApp.HBO_MAX: AppFeeds(),  # TNT's NBA rights ended with the 2024-25 season; no NFL
        StreamingApp.NETFLIX: AppFeeds(national=frozenset({Network.NETFLIX})),  # its NFL games
        StreamingApp.NFL: AppFeeds(),  # a whip-around of plays, never one game whole
        StreamingApp.PARAMOUNT_PLUS: AppFeeds(local=frozenset({Network.CBS})),  # in-market NFL games on CBS
        # NBC's NBA and Sunday-night NFL games, both halves of a split doubleheader, and NBCSN's simulcasts.
        StreamingApp.PEACOCK: AppFeeds(national=frozenset({Network.NBC, Network.NBCSN, Network.PEACOCK})),
        StreamingApp.PRIME_VIDEO: AppFeeds(national=frozenset({Network.PRIME_VIDEO})),  # its NBA and NFL games
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class AntennaStation:
    """One channel the viewer's antenna receives: the station's call sign and the channel a tuner shows it on, the
    broadcast network it carries (None for an independent station), and the viewer's measured delay for it, if set.
    Two channels of one station are two entries: a copy of the main channel may run its own delay."""

    call_sign: CallSign
    channel: VirtualChannel
    network: Network | None = None
    delay: DurationSeconds | None = None

    def __post_init__(self) -> None:
        if self.network is not None and not self.network.broadcast:
            raise ValueError(f"{self.network} isn't a broadcast network, so no station carries it over the air")

    @property
    def source(self) -> ViewingSource:
        return ViewingSource.ANTENNA

    @property
    def label(self) -> str:
        return f"antenna {self.channel} {self.call_sign}"


@dataclass(frozen=True, slots=True, kw_only=True)
class ViewerApp:
    """A streaming app the viewer has, and their measured delay for it, if set."""

    app: StreamingApp
    delay: DurationSeconds | None = None

    @property
    def source(self) -> ViewingSource:
        return ViewingSource.STREAMING_APP

    @property
    def label(self) -> str:
        return f"app {self.app}"


@dataclass(frozen=True, slots=True, kw_only=True)
class CableLineup:
    """The networks a viewer's cable or satellite lineup carries (its local broadcast stations by their networks),
    and their measured delay for it, if set."""

    networks: frozenset[Network]
    delay: DurationSeconds | None = None

    def __post_init__(self) -> None:
        streaming = sorted(str(network) for network in self.networks if network.medium is OutletMedium.STREAMING)
        if streaming:
            raise ValueError(f"a cable lineup carries no streaming service: {', '.join(streaming)}")

    @property
    def source(self) -> ViewingSource:
        return ViewingSource.CABLE

    @property
    def label(self) -> str:
        return "cable"


@dataclass(frozen=True, slots=True, kw_only=True)
class Website:
    """The one generic website source: whatever unofficial streaming site the viewer uses, never named. It carries
    any game. The viewer's measured delay for it, if set."""

    delay: DurationSeconds | None = None

    @property
    def source(self) -> ViewingSource:
        return ViewingSource.WEBSITE

    @property
    def label(self) -> str:
        return "website"


ViewerEntry = AntennaStation | ViewerApp | CableLineup | Website


def source_delay(entry: ViewerEntry) -> DurationSeconds:
    """How far an entry runs behind live: the viewer's own measure when set, else its class's default."""
    return entry.delay if entry.delay is not None else entry.source.default_delay


@dataclass(frozen=True, slots=True)
class Market:
    """Where a viewer is, for local telecasts and blackouts: the leagues they've described (``said``), and in each of
    those, the clubs whose home market they're in (``clubs``, perhaps none). A league not described is unknown, so its
    local telecasts may reach the viewer."""

    clubs: frozenset[Club] = frozenset()
    said: frozenset[League] = frozenset()

    def __post_init__(self) -> None:
        unsaid = sorted(str(club) for club in self.clubs if club.league not in self.said)
        if unsaid:
            raise ValueError(f"a club's market is of a league the viewer describes: {', '.join(unsaid)}")

    def holds(self, club: Club) -> bool | None:
        """Whether the viewer is in ``club``'s home market; None when they haven't described its league."""
        return club in self.clubs if club.league in self.said else None


@dataclass(frozen=True, slots=True, kw_only=True)
class ViewerSources:
    """Everything one viewer watches on, and where they are.

    - ``antenna``: each channel the antenna receives;
    - ``apps``, ``cable`` and ``website``: the rest of their sources;
    - ``region``: which of a split network telecast their stations show; None when unsaid;
    - ``market``: the clubs whose home markets they're in, by league.
    """

    antenna: tuple[AntennaStation, ...] = ()
    apps: tuple[ViewerApp, ...] = ()
    cable: CableLineup | None = None
    website: Website | None = None
    region: BroadcastRegion | None = None
    market: Market = Market()

    def __post_init__(self) -> None:
        channels = [(station.call_sign, station.channel) for station in self.antenna]
        if len(set(channels)) != len(channels):
            raise ValueError("each antenna channel is one entry: a call sign and channel appear twice")
        apps = [entry.app for entry in self.apps]
        if len(set(apps)) != len(apps):
            raise ValueError("each app is one entry: an app appears twice")

    @property
    def entries(self) -> tuple[ViewerEntry, ...]:
        """Every entry, in the order declared: the antenna's channels, the apps, the cable lineup, the website."""
        cable = (self.cable,) if self.cable is not None else ()
        website = (self.website,) if self.website is not None else ()
        return (*self.antenna, *self.apps, *cable, *website)


class Carries(IntEnumMixin, IntEnum):
    """Whether an entry carries a game, ordered from no to yes."""

    NO = 0
    MAYBE = 1
    YES = 2


@dataclass(frozen=True, slots=True)
class Carriage:
    """Which of a viewer's entries carry a game: surely, or perhaps; each in the order declared."""

    sure: tuple[ViewerEntry, ...]
    perhaps: tuple[ViewerEntry, ...]


def carriage(viewer: ViewerSources, listing: GameListing | None) -> Carriage:
    """Which of ``viewer``'s entries carry the game ``listing`` describes. Without a listing, or with one that names
    no outlet, carriage is unknown: every entry may carry it, so the slowest sets the hold."""
    if listing is None or not listing.outlets:
        verdicts = [(entry, Carries.MAYBE) for entry in viewer.entries]
    else:
        reach = _Reach(viewer, listing)
        verdicts = [(entry, reach.entry(entry)) for entry in viewer.entries]
    return Carriage(
        sure=tuple(entry for entry, carries in verdicts if carries is Carries.YES),
        perhaps=tuple(entry for entry, carries in verdicts if carries is Carries.MAYBE),
    )


class _Reach:
    """One game's outlets against one viewer: which of them each of the viewer's entries carries."""

    def __init__(self, viewer: ViewerSources, listing: GameListing) -> None:
        self._viewer = viewer
        self._listing = listing
        # A club's own telecast in a market the viewer may be in: a national cable or streaming telecast may be
        # blacked out there.
        self._blackout = any(
            outlet.scope.local and self.local(outlet.scope) is not Carries.NO for outlet in listing.outlets
        )

    def entry(self, entry: ViewerEntry) -> Carries:
        if isinstance(entry, Website):
            return Carries.YES
        return max(self._outlet(entry, outlet) for outlet in self._listing.outlets)

    def local(self, scope: OutletScope) -> Carries:
        """Whether the viewer is in the market of the club a local telecast reaches."""
        inside = self._viewer.market.holds(self._listing.club(scope))
        if inside is None:
            return Carries.MAYBE
        return Carries.YES if inside else Carries.NO

    def gated(self, carries: Carries, scope: OutletScope) -> Carries:
        """``carries``, for a telecast that reaches only its own club's market when it's local."""
        return min(carries, self.local(scope)) if scope.local else carries

    def affiliate(self, outlet: Outlet) -> Carries:
        """Whether the viewer's local station of a broadcast network shows its telecast."""
        if outlet.scope is OutletScope.NATIONAL:
            return Carries.YES
        if outlet.scope is OutletScope.REGIONAL:
            region = self._viewer.region
            return Carries.YES if region is not None and outlet.region is region else Carries.MAYBE
        return self.local(outlet.scope)

    def national(self, outlet: Outlet) -> Carries:
        """Whether a cable or streaming network's telecast reaches the viewer through it."""
        if outlet.scope is OutletScope.NATIONAL:
            return Carries.MAYBE if self._blackout else Carries.YES
        return self.gated(Carries.MAYBE, outlet.scope)

    def _outlet(self, entry: AntennaStation | ViewerApp | CableLineup, outlet: Outlet) -> Carries:
        identity = outlet.identity
        if isinstance(identity, UnknownOutlet):
            return self.gated(Carries.MAYBE, outlet.scope)
        if isinstance(identity, Station):
            if isinstance(entry, AntennaStation):
                return _station(entry, identity)
            if isinstance(entry, CableLineup) or self._streams(entry.app.feeds, identity):
                return self.gated(Carries.MAYBE, outlet.scope)  # it shows some of its market's stations
            return Carries.NO
        if isinstance(entry, AntennaStation):
            return self.affiliate(outlet) if entry.network is identity else Carries.NO
        if isinstance(entry, CableLineup):
            if identity not in entry.networks:
                return Carries.NO
            return self.affiliate(outlet) if identity.broadcast else self.national(outlet)
        feeds = entry.app.feeds
        if identity in feeds.local:
            return self.affiliate(outlet)
        if identity not in feeds.national:
            return Carries.NO
        if identity.broadcast:  # no blackout: the network's own local stations show it too
            return self.gated(Carries.MAYBE, outlet.scope) if outlet.scope.local else Carries.YES
        return self.national(outlet)

    def _streams(self, feeds: AppFeeds, station: Station) -> bool:
        """Whether an app may stream a station a listing names: it streams the viewer's local station of some network,
        and the viewer's channel map doesn't give that call sign another network (or none)."""
        known = {each.network for each in self._viewer.antenna if each.call_sign == station.call_sign}
        return bool(feeds.local) and (not known or bool(known & feeds.local))


def _station(entry: AntennaStation, station: Station) -> Carries:
    """Whether an antenna channel shows what a listing names by call sign: the stream it names, or with none, the
    station's main channel. Another of its channels may copy the main one, or carry something else."""
    if entry.call_sign != station.call_sign:
        return Carries.NO
    if station.subchannel is not None:
        return Carries.YES if entry.channel.minor == station.subchannel else Carries.NO
    return Carries.YES if entry.channel.minor == 1 else Carries.MAYBE


# --- the hold ---------------------------------------------------------------------------------------------------


class HoldPart(StrEnumMixin, str, Enum):
    """A term of a game's hold. Every term adds, signed."""

    LEAGUE_OFFSET = "league_offset"  # how far the league's feed runs ahead of a live antenna picture
    SOURCE_DELAY = "source_delay"  # how far the viewer's source runs behind live


@dataclass(frozen=True, slots=True)
class HoldTerm:
    """One signed term of a game's hold."""

    part: HoldPart
    seconds: OffsetSeconds


def league_term(offset: OffsetSeconds) -> HoldTerm:
    """A league's offset from a live antenna picture, as a term."""
    return HoldTerm(HoldPart.LEAGUE_OFFSET, offset)


def source_term(entry: ViewerEntry) -> HoldTerm:
    """An entry's delay behind live, as a term: the viewer's own when set, else its class's default."""
    return HoldTerm(HoldPart.SOURCE_DELAY, OffsetSeconds.of(source_delay(entry)))


def _total(terms: Iterable[HoldTerm]) -> OffsetSeconds:
    return sum((term.seconds for term in terms), OffsetSeconds(0))


def hold_of(terms: Iterable[HoldTerm]) -> DurationSeconds:
    """A hold from its terms: each added, signed, and the clamp at zero last. Every hold is summed here, so a term
    added later (a per-game one, say) combines the same way."""
    return _total(terms).clamped()


class HoldBasis(StrEnumMixin, str, Enum):
    """Which of a viewer's entries a game's hold is for."""

    CARRIED = "carried"  # the fastest that surely carries the game
    PERHAPS = "perhaps"  # none surely does: the slowest that may
    NOT_CARRIED = "not_carried"  # none does or may, so the viewer can't be watching it


@dataclass(frozen=True, slots=True, kw_only=True)
class GameHold:
    """One game's hold for one viewer: its terms, why, and the entry it's for (None when no entry carries it)."""

    terms: tuple[HoldTerm, ...]
    basis: HoldBasis
    via: ViewerEntry | None = None

    @property
    def total(self) -> OffsetSeconds:
        """The terms' signed sum, before the clamp."""
        return _total(self.terms)

    @property
    def seconds(self) -> DurationSeconds:
        """How long the game's news is held: the terms' sum, clamped at zero."""
        return hold_of(self.terms)


def game_hold(found: Carriage, *game_terms: HoldTerm) -> GameHold:
    """A game's hold from the entries that carry it and the game's own terms (its league's offset), each candidate
    judged by its summed hold: the fastest sure carrier, else the slowest that may carry it, else no source term.
    A tie goes to the entry declared first."""
    if found.sure:
        via = min(found.sure, key=lambda entry: _total((*game_terms, source_term(entry))))
        return GameHold(terms=(*game_terms, source_term(via)), basis=HoldBasis.CARRIED, via=via)
    if found.perhaps:
        via = max(found.perhaps, key=lambda entry: _total((*game_terms, source_term(entry))))
        return GameHold(terms=(*game_terms, source_term(via)), basis=HoldBasis.PERHAPS, via=via)
    return GameHold(terms=game_terms, basis=HoldBasis.NOT_CARRIED)
