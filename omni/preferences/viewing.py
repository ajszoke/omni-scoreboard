"""A viewer's sources from their settings: the typed `ViewerSources` a JSON object describes.

The object, every part of it optional (an invented viewer's)::

    {
      "region": "west",
      "market": {"nba": ["BOS"], "nfl": []},
      "antenna": [
        {"call_sign": "KZZA", "channel": "4.1", "network": "nbc"},
        {"call_sign": "KZZA", "channel": "4.4", "network": "nbc", "delay": 1},
        {"call_sign": "KZZB", "channel": "20.1"}
      ],
      "apps": [{"app": "peacock"}, {"app": "prime_video", "delay": 25}],
      "cable": {"networks": ["espn", "nbc"]},
      "website": {}
    }

- ``region``: which of a network's split telecasts the viewer's stations show, ``east`` or ``west``.
- ``market``: for each league the viewer describes, the clubs whose home market they're in, each spelled as the
  league's club table knows it; an empty list for none. A league left out is unknown.
- ``antenna``: each channel the antenna receives, by call sign and channel, with the broadcast network it carries
  (none for an independent station). Two channels of one station are two entries.
- ``apps``, ``cable`` and ``website``: the viewer's other sources; ``website`` is the one generic website source.
- ``delay`` (seconds, on any source): the viewer's own measure of how far it runs behind a live antenna picture.
  Left out, or null, it's unset, and the source takes its class's default, whatever that is then.

Every key is checked, so a misspelled one is an error naming it rather than a setting silently ignored.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TypeVar

from omni.core.enum import League
from omni.core.time import DurationSeconds
from omni.domain.broadcast import BroadcastRegion, CallSign, Club, Network, VirtualChannel
from omni.domain.viewing import AntennaStation, CableLineup, Market, StreamingApp, ViewerApp, ViewerSources, Website
from omni.preferences.favorites import _CLUBS, _canonical

__all__ = ["MAX_SOURCE_DELAY", "parse_viewing"]

# A source's delay is seconds: anything past this is a slip (milliseconds, say), never a measure.
MAX_SOURCE_DELAY = DurationSeconds(300)

_E = TypeVar("_E", Network, StreamingApp, BroadcastRegion, League)


def parse_viewing(data: object, *, where: str = "viewing") -> ViewerSources:
    """The `ViewerSources` ``data`` describes; `ValueError` naming the field (under ``where``) for anything else."""
    fields = _object(data, where, {"region", "market", "antenna", "apps", "cable", "website"})
    region = fields.get("region")
    return _checked(
        where,
        lambda: ViewerSources(
            antenna=tuple(_station(each, f"{where}.antenna[{i}]") for i, each in _list(fields, "antenna", where)),
            apps=tuple(_app(each, f"{where}.apps[{i}]") for i, each in _list(fields, "apps", where)),
            cable=_cable(fields["cable"], f"{where}.cable") if fields.get("cable") is not None else None,
            website=_website(fields["website"], f"{where}.website") if fields.get("website") is not None else None,
            region=_enum(BroadcastRegion, region, f"{where}.region") if region is not None else None,
            market=_market(fields["market"], f"{where}.market") if fields.get("market") is not None else Market(),
        ),
    )


def _station(data: object, where: str) -> AntennaStation:
    fields = _object(data, where, {"call_sign", "channel", "network", "delay"})
    network = fields.get("network")
    return _checked(
        where,
        lambda: AntennaStation(
            call_sign=_checked(f"{where}.call_sign", lambda: CallSign(_text(fields, "call_sign", where))),
            channel=_checked(f"{where}.channel", lambda: VirtualChannel.parse(_text(fields, "channel", where))),
            network=_enum(Network, network, f"{where}.network") if network is not None else None,
            delay=_delay(fields, where),
        ),
    )


def _app(data: object, where: str) -> ViewerApp:
    fields = _object(data, where, {"app", "delay"})
    return ViewerApp(app=_enum(StreamingApp, _text(fields, "app", where), f"{where}.app"), delay=_delay(fields, where))


def _cable(data: object, where: str) -> CableLineup:
    fields = _object(data, where, {"networks", "delay"})
    networks = frozenset(_enum(Network, each, f"{where}.networks[{i}]") for i, each in _list(fields, "networks", where))
    return _checked(where, lambda: CableLineup(networks=networks, delay=_delay(fields, where)))


def _website(data: object, where: str) -> Website:
    return Website(delay=_delay(_object(data, where, {"delay"}), where))


def _market(data: object, where: str) -> Market:
    fields = _object(data, where, None)
    clubs: set[Club] = set()
    said: set[League] = set()
    for name in fields:
        league = _enum(League, name, f"{where} key")
        if league not in _CLUBS:
            raise ValueError(f"{where}.{name}: {league.value.upper()} has no club table yet")
        said.add(league)
        for i, team in _list(fields, name, where):
            if not isinstance(team, str):
                raise ValueError(f"{where}.{name}[{i}]: a club's abbreviation, not {_kind(team)}")
            try:
                clubs.add(Club(league, _canonical(league, team)))
            except ValueError as exc:
                raise ValueError(f"{where}.{name}[{i}]: {exc}") from None
    return Market(clubs=frozenset(clubs), said=frozenset(said))


def _delay(fields: Mapping[str, object], where: str) -> DurationSeconds | None:
    value = fields.get("delay")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_SOURCE_DELAY.value:
        raise ValueError(f"{where}.delay: whole seconds from 0 to {MAX_SOURCE_DELAY.value}, not {value!r}")
    return DurationSeconds(value)


def _object(data: object, where: str, keys: set[str] | None) -> dict[str, object]:
    if not isinstance(data, dict):
        raise ValueError(f"{where}: an object, not {_kind(data)}")
    unknown = sorted(str(key) for key in data if keys is not None and key not in keys)
    if unknown:
        raise ValueError(f"{where}: unknown {', '.join(unknown)} (known: {', '.join(sorted(keys or ()))})")
    return {str(key): value for key, value in data.items()}


def _list(fields: Mapping[str, object], key: str, where: str) -> list[tuple[int, object]]:
    value = fields.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{where}.{key}: a list, not {_kind(value)}")
    return list(enumerate(value))


def _text(fields: Mapping[str, object], key: str, where: str) -> str:
    value = fields.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{where}.{key}: required text, not {_kind(value)}")
    return value


def _enum(kind: type[_E], value: object, where: str) -> _E:
    try:
        return kind(value)
    except ValueError:
        known = ", ".join(str(each) for each in kind)
        raise ValueError(f"{where}: unknown {value!r} (one of {known})") from None


_T = TypeVar("_T")


def _checked(where: str, build: Callable[[], _T]) -> _T:
    """``build()``, with any `ValueError` it raises naming ``where`` unless it names a field already."""
    try:
        return build()
    except ValueError as exc:
        message = str(exc)
        if message.startswith(where):
            raise
        raise ValueError(f"{where}: {message}") from None


def _kind(value: object) -> str:
    return "nothing" if value is None else type(value).__name__
