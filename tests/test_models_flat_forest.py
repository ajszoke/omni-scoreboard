"""The flat forest: its format, the checks it passes before it's read, and parity with the original booster.

The parity vectors are XGBoost's own outputs for the pinned booster (fastrmodels 2.1.0 ``wp_model``), written by
``tools/models/build_nfl_wp.py --vectors``. The stock sample is nflverse's 2025 play-by-play.
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from omni.models.flat_forest import (
    FLAT_FORMAT,
    FlatForest,
    ForestShape,
    Leaf,
    Link,
    MalformedForest,
    NonFinite,
    Split,
    pack,
    unpack,
)
from omni.models.registry import ASSETS, NFL_WP

DATA = Path(__file__).resolve().parent / "data" / "models"
SHAPE = NFL_WP.artifact.shape
TINY = ForestShape(features=2, trees=2, nodes=4, base_margin=0.0, link=Link.LOGISTIC)
# Two trees: the first splits feature 0 at 1.5 (missing goes right), the second is a single leaf.
TINY_TREES: tuple[tuple[Split | Leaf, ...], ...] = (
    (Split(0, 1.5, False, 1, 2), Leaf(-1.0), Leaf(2.0)),
    (Leaf(0.25),),
)


def _f32(value: float) -> float:
    return float(struct.unpack("<f", struct.pack("<f", value))[0])


def _forest() -> FlatForest:
    return unpack((ASSETS / NFL_WP.artifact.file).read_bytes(), shape=SHAPE)


def _row(values: Sequence[Any]) -> list[float | None]:
    return [None if value is None else float(value) for value in values]


# --- parity with the original booster -------------------------------------------------------------------------------


def test_the_compiled_forest_matches_the_native_booster_on_every_committed_vector() -> None:
    document = json.loads((DATA / "nfl_wp_parity.json").read_text())
    assert document["booster_sha256"] == NFL_WP.artifact.booster_sha256.hex
    forest = _forest()
    vectors = document["vectors"]
    errors = [abs(forest.predict(_row(vector["x"])) - _f32(vector["p"])) for vector in vectors]
    assert len(vectors) > 3000 and max(errors) <= 1e-6
    assert sum(error == 0.0 for error in errors) == len(vectors)  # bit for bit, as they were written


def _walk(forest: FlatForest, row: Sequence[float | None]) -> list[tuple[int, int, float | None]]:
    """Each split ``row`` reaches, as (tree, node, the value it compared)."""
    reached = []
    for number, tree in enumerate(forest.trees):
        at = 0
        while isinstance(node := tree[at], Split):
            value = row[node.feature]
            reached.append((number, at, value))
            if value is None:
                at = node.left if node.default_left else node.right
            else:
                at = node.left if value < node.threshold else node.right
    return reached


def _below(value: float) -> float:
    bits = struct.unpack("<i", struct.pack("<f", value))[0]
    bits = bits - 1 if value > 0 else (bits + 1 if value < 0 else -0x7FFFFFFF)
    return float(struct.unpack("<f", struct.pack("<i", bits))[0])


def test_the_vectors_reach_every_split_at_its_threshold_just_below_it_and_missing_wherever_missing_can_reach() -> None:
    forest = _forest()
    at, below, missing = set(), set(), set()
    for vector in json.loads((DATA / "nfl_wp_parity.json").read_text())["vectors"]:
        row = [None if value is None else _f32(float(value)) for value in vector["x"]]
        for number, node, value in _walk(forest, row):
            split = forest.trees[number][node]
            assert isinstance(split, Split)
            if value is None:
                missing.add((number, node))
            elif value == split.threshold:
                at.add((number, node))
            elif value == _below(split.threshold):
                below.add((number, node))
    splits = {(n, i) for n, tree in enumerate(forest.trees) for i, node in enumerate(tree) if isinstance(node, Split)}
    assert len(splits) == 903 and at == splits and below == splits
    # A missing value follows each split's default (left, in every split here), so it can only reach a split
    # whose path never turned right on that same feature.
    reachable: set[tuple[int, int]] = set()
    for number, tree in enumerate(forest.trees):
        stack: list[tuple[int, list[tuple[int, bool]]]] = [(0, [])]
        while stack:
            index, path = stack.pop()
            split = tree[index]
            if isinstance(split, Split):
                if all(left for feature, left in path if feature == split.feature):
                    reachable.add((number, index))
                stack += [(split.left, [*path, (split.feature, True)]), (split.right, [*path, (split.feature, False)])]
    assert missing == reachable and len(missing) == 747


def test_the_evaluator_reproduces_nflverse_s_stored_win_probability_on_its_2025_sample() -> None:
    document = json.loads((DATA / "nfl_wp_nflverse_2025_sample.json").read_text())
    assert document["attribution"] == "Data from nflverse (https://github.com/nflverse), CC BY 4.0."
    forest = _forest()
    errors = [abs(forest.predict(row["x"]) - row["wp"]) for row in document["rows"]]
    assert len(errors) == 240 and max(errors) <= 1e-6


# --- evaluation ---------------------------------------------------------------------------------------------------


def test_a_value_at_the_threshold_goes_right_below_it_left_and_a_missing_one_its_default_way() -> None:
    forest = unpack(pack(TINY, TINY_TREES), shape=TINY)
    assert forest.margin([1.5, 0.0]) == 2.25  # equal to the threshold: right
    assert forest.margin([_below(1.5), 0.0]) == -0.75  # a float32 step below: left
    assert forest.margin([None, 0.0]) == 2.25  # missing: this split's default, right
    assert forest.margin([1.4999999999, None]) == 2.25  # rounds to 1.5 in float32 first, as the booster reads it
    assert forest.predict([0.0, 0.0]) == pytest.approx(1.0 / (1.0 + math.exp(0.75)), abs=1e-7)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, 1e39])
def test_an_input_that_isn_t_a_finite_float32_is_refused_never_read_as_missing(bad: float) -> None:
    forest = unpack(pack(TINY, TINY_TREES), shape=TINY)
    with pytest.raises(NonFinite):
        forest.predict([bad, 0.0])


def test_a_margin_that_overflows_float32_is_refused() -> None:
    shape = ForestShape(features=1, trees=2, nodes=2, base_margin=0.0, link=Link.LOGISTIC)
    forest = unpack(pack(shape, ((Leaf(3e38),), (Leaf(3e38),))), shape=shape)
    assert forest.margin([0.0]) == math.inf
    with pytest.raises(NonFinite, match="overflowed"):
        forest.predict([0.0])


def test_a_row_of_the_wrong_length_is_refused() -> None:
    with pytest.raises(ValueError, match="reads 2 features, not 3"):
        unpack(pack(TINY, TINY_TREES), shape=TINY).margin([0.0, 0.0, 0.0])


# --- the format and its checks --------------------------------------------------------------------------------------


def test_the_shipped_artifact_is_the_pinned_shape_and_packs_back_to_the_same_bytes() -> None:
    data = (ASSETS / NFL_WP.artifact.file).read_bytes()
    forest = unpack(data, shape=SHAPE)
    assert pack(SHAPE, forest.trees) == data
    assert sum(len(tree) for tree in forest.trees) == 1871 and len(forest.trees) == 65
    assert data[:8] == b"OMNIXGBF" and FLAT_FORMAT == "omni-xgb-flat/1"


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"features": 0}, "1..254 features"),
        ({"features": 255}, "1..254 features"),
        ({"trees": 0}, "at least one tree"),
        ({"trees": 5}, "at least one tree"),
        ({"nodes": 70000}, "at most 65535"),
        ({"base_margin": math.nan}, "finite"),
    ],
)
def test_a_forest_shape_refuses_what_can_t_be(changes: dict[str, Any], message: str) -> None:
    fields = {"features": 2, "trees": 2, "nodes": 4, "base_margin": 0.0, "link": Link.LOGISTIC, **changes}
    with pytest.raises(ValueError, match=message):
        ForestShape(**fields)


def _tiny() -> bytearray:
    return bytearray(pack(TINY, TINY_TREES))


def _node_at(index: int) -> int:
    return 24 + 2 * TINY.trees + 10 * index


def _corrupt(data: bytearray, offset: int, layout: str, *values: Any) -> bytes:
    struct.pack_into(layout, data, offset, *values)
    return bytes(data)


@pytest.mark.parametrize(
    "data, message",
    [
        (b"OMNI", "too short"),
        (_corrupt(_tiny(), 0, "<8s", b"NOTXGBF!"), "not omni-xgb-flat/1"),
        (_corrupt(_tiny(), 8, "<H", 2), "not omni-xgb-flat/1"),
        (_corrupt(_tiny(), 10, "<H", 3), "shape 3 features"),
        (_corrupt(_tiny(), 16, "<f", 0.5), "base margin or link"),
        (_corrupt(_tiny(), 20, "<B", 2), "base margin or link"),
        (bytes(_tiny()) + b"\x00", "the shape packs into"),
        (_corrupt(_tiny(), 24, "<HH", 4, 0), "don't add up"),
        (_corrupt(_tiny(), 24, "<HH", 2, 2), "a child must come after its parent"),
        (_corrupt(_tiny(), _node_at(1) + 2, "<f", math.inf), "isn't finite"),
        (_corrupt(_tiny(), _node_at(1) + 1, "<B", 1), "a leaf has no flags"),
        (_corrupt(_tiny(), _node_at(0), "<B", 2), "a feature the forest doesn't read"),
        (_corrupt(_tiny(), _node_at(0) + 1, "<B", 4), "an unknown flag"),
        (_corrupt(_tiny(), _node_at(0) + 6, "<HH", 0, 2), "a child must come after its parent"),
        (_corrupt(_tiny(), _node_at(0) + 6, "<HH", 3, 2), "a child must come after its parent"),
        (_corrupt(_tiny(), _node_at(0) + 6, "<HH", 2, 2), "exactly once"),
    ],
)
def test_a_packed_forest_is_refused_unless_it_s_whole_and_the_pinned_shape(data: bytes, message: str) -> None:
    with pytest.raises(MalformedForest, match=message):
        unpack(data, shape=TINY)


def test_packing_checks_the_forest_as_reading_would() -> None:
    with pytest.raises(MalformedForest, match="exactly once"):
        pack(TINY, ((Split(0, 1.5, False, 1, 1), Leaf(-1.0), Leaf(2.0)), (Leaf(0.25),)))
