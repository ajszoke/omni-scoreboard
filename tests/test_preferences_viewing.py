"""A viewer's sources from their settings: every part optional, every key checked, and each error naming its field.

The viewer, stations and channels here are invented.
"""

from __future__ import annotations

import json

import pytest

from omni.core.enum import League
from omni.core.time import DurationSeconds
from omni.domain.broadcast import BroadcastRegion, CallSign, Club, Network, VirtualChannel
from omni.domain.viewing import AntennaStation, CableLineup, Market, StreamingApp, ViewerApp, ViewerSources, Website
from omni.preferences.viewing import MAX_SOURCE_DELAY, parse_viewing

EXAMPLE = """
{
  "region": "west",
  "market": {"nba": ["bos"], "nfl": []},
  "antenna": [
    {"call_sign": "KZZA", "channel": "4.1", "network": "nbc"},
    {"call_sign": "KZZA", "channel": "4.4", "network": "nbc", "delay": 1},
    {"call_sign": "KZZB", "channel": "20.1"}
  ],
  "apps": [{"app": "peacock"}, {"app": "prime_video", "delay": 25}],
  "cable": {"networks": ["espn", "nbc"]},
  "website": {}
}
"""


def test_the_documented_example_reads_as_typed_sources() -> None:
    viewer = parse_viewing(json.loads(EXAMPLE))
    assert viewer == ViewerSources(
        antenna=(
            AntennaStation(call_sign=CallSign("KZZA"), channel=VirtualChannel(4, 1), network=Network.NBC),
            AntennaStation(
                call_sign=CallSign("KZZA"), channel=VirtualChannel(4, 4), network=Network.NBC, delay=DurationSeconds(1)
            ),
            AntennaStation(call_sign=CallSign("KZZB"), channel=VirtualChannel(20, 1)),
        ),
        apps=(
            ViewerApp(app=StreamingApp.PEACOCK),
            ViewerApp(app=StreamingApp.PRIME_VIDEO, delay=DurationSeconds(25)),
        ),
        cable=CableLineup(networks=frozenset({Network.ESPN, Network.NBC})),
        website=Website(),
        region=BroadcastRegion.WEST,
        market=Market(clubs=frozenset({Club(League.NBA, "BOS")}), said=frozenset({League.NBA, League.NFL})),
    )


def test_the_module_s_own_example_is_the_one_tested() -> None:
    from omni.preferences import viewing

    documented = (viewing.__doc__ or "").split("::", 1)[1].split("\n\n- ", 1)[0]
    assert json.loads(documented) == json.loads(EXAMPLE.replace('"bos"', '"BOS"'))


def test_every_part_is_optional_and_nothing_said_is_nothing_declared() -> None:
    assert parse_viewing({}) == ViewerSources()
    nulls = {"region": None, "market": None, "antenna": None, "apps": None, "cable": None, "website": None}
    assert parse_viewing(nulls) == ViewerSources()


def test_a_delay_left_out_or_null_is_unset_and_one_given_is_set() -> None:
    viewer = parse_viewing({"apps": [{"app": "peacock", "delay": None}, {"app": "espn", "delay": 0}]})
    assert [entry.delay for entry in viewer.apps] == [None, DurationSeconds(0)]
    assert parse_viewing({"website": {"delay": MAX_SOURCE_DELAY.value}}).website == Website(delay=MAX_SOURCE_DELAY)


@pytest.mark.parametrize("delay", [-1, MAX_SOURCE_DELAY.value + 1, 1.5, "20", True])
def test_a_delay_is_whole_seconds_within_bounds(delay: object) -> None:
    with pytest.raises(ValueError, match=r"^viewing\.apps\[0\]\.delay: whole seconds from 0 to 300"):
        parse_viewing({"apps": [{"app": "peacock", "delay": delay}]})


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], r"^viewing: an object, not list"),
        ({"antena": []}, r"^viewing: unknown antena \(known: antenna, apps, cable, market, region, website\)"),
        ({"antenna": {}}, r"^viewing\.antenna: a list, not dict"),
        ({"antenna": ["KZZA"]}, r"^viewing\.antenna\[0\]: an object, not str"),
        ({"antenna": [{"channel": "4.1"}]}, r"^viewing\.antenna\[0\]\.call_sign: required text, not nothing"),
        ({"antenna": [{"call_sign": "kzza", "channel": "4.1"}]}, r"^viewing\.antenna\[0\]\.call_sign: not a call sign"),
        ({"antenna": [{"call_sign": "KZZA", "channel": "4"}]}, r"^viewing\.antenna\[0\]\.channel: not a channel"),
        ({"antenna": [{"call_sign": "KZZA", "channel": 4.1}]}, r"^viewing\.antenna\[0\]\.channel: required text"),
        (
            {"antenna": [{"call_sign": "KZZA", "channel": "4.1", "network": "espn"}]},
            r"^viewing\.antenna\[0\]: espn isn't a broadcast network",
        ),
        (
            {"antenna": [{"call_sign": "KZZA", "channel": "4.1", "network": "nbcc"}]},
            r"^viewing\.antenna\[0\]\.network: unknown 'nbcc' \(one of abc, cbs, fox, nbc,",
        ),
        (
            {"antenna": [{"call_sign": "KZZA", "channel": "4.1", "subchannel": 1}]},
            r"^viewing\.antenna\[0\]: unknown subchannel \(known: call_sign, channel, delay, network\)",
        ),
        (
            {"antenna": [{"call_sign": "KZZA", "channel": "4.1"}, {"call_sign": "KZZA", "channel": "4.1"}]},
            r"^viewing: each antenna channel is one entry",
        ),
        ({"apps": [{"app": "tubi"}]}, r"^viewing\.apps\[0\]\.app: unknown 'tubi' \(one of espn, fox_one,"),
        ({"apps": [{}]}, r"^viewing\.apps\[0\]\.app: required text, not nothing"),
        ({"apps": [{"app": "espn"}, {"app": "espn"}]}, r"^viewing: each app is one entry"),
        ({"cable": {"networks": ["espn", "peacock"]}}, r"^viewing\.cable: a cable lineup carries no streaming service"),
        ({"cable": {"networks": ["tnt"]}}, r"^viewing\.cable\.networks\[0\]: unknown 'tnt'"),
        ({"cable": []}, r"^viewing\.cable: an object, not list"),
        ({"website": {"url": "x"}}, r"^viewing\.website: unknown url \(known: delay\)"),
        ({"region": "central"}, r"^viewing\.region: unknown 'central' \(one of east, west\)"),
        ({"market": ["BOS"]}, r"^viewing\.market: an object, not list"),
        ({"market": {"nbaa": []}}, r"^viewing\.market key: unknown 'nbaa'"),
        ({"market": {"nhl": []}}, r"^viewing\.market\.nhl: NHL has no club table yet"),
        ({"market": {"nba": "BOS"}}, r"^viewing\.market\.nba: a list, not str"),
        ({"market": {"nba": [7]}}, r"^viewing\.market\.nba\[0\]: a club's abbreviation, not int"),
        ({"market": {"nba": ["ZZZ"]}}, r"^viewing\.market\.nba\[0\]: no NBA team 'ZZZ'"),
    ],
)
def test_each_error_names_its_field(data: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_viewing(data)


def test_the_errors_name_the_settings_own_place() -> None:
    with pytest.raises(ValueError, match=r"^settings\.viewing\.region: unknown"):
        parse_viewing({"region": "north"}, where="settings.viewing")
