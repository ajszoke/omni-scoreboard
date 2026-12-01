"""A gradient-boosted forest of numeric splits, packed flat, and the evaluator that reads it.

A model like nflfastR's win probability is trained offline and shipped as a small table of trees. This module
holds that table's format and a pure-Python evaluator for it, so a board needs neither XGBoost nor R.

**The format** (``omni-xgb-flat/1``, little-endian):

- a 24-byte header: the magic ``OMNIXGBF``, the format version, the feature, tree and node counts, the base
  margin (float32), the link (1, logistic) and three zero bytes;
- each tree's node count (uint16), in tree order;
- each node, 10 bytes, in tree order and, within a tree, in the trainer's node order (the root first):
  - a split: its feature index, a flags byte (bit 0: a missing value goes left), its threshold (float32), and
    its left and right children's indices within the tree;
  - a leaf: feature ``0xFF``, flags 0, its value (float32), and two zero children.

A forest is read only after it's checked whole: the counts match the shape it was pinned to, every value is
finite, and each tree is a proper binary tree whose children come after their parent, so every walk ends.

**Evaluation** is XGBoost's, in its float treatment: each input is rounded to float32, a value goes left when it's
below the threshold and right otherwise (so a value equal to the threshold goes right), and a missing one (None)
follows the node's default direction. The leaves are summed in float32, in tree order, from the base margin, and
the logistic link is taken in float32 steps. A non-finite input, or one float32 can't hold, is refused, never
treated as missing.
"""

from __future__ import annotations

import math
import struct
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from omni.core.enum import StrEnumMixin

__all__ = [
    "FLAT_FORMAT",
    "FlatForest",
    "ForestShape",
    "Leaf",
    "Link",
    "MalformedForest",
    "NonFinite",
    "Split",
    "pack",
    "unpack",
]

FLAT_FORMAT = "omni-xgb-flat/1"
_MAGIC = b"OMNIXGBF"
_VERSION = 1
_HEADER = struct.Struct("<8sHHHHfB3x")
_COUNT = struct.Struct("<H")
_NODE = struct.Struct("<BBfHH")
_LEAF = 0xFF
_DEFAULT_LEFT = 0x01
_FLOAT32_MAX = 3.4028234663852886e38


class Link(StrEnumMixin, str, Enum):
    """How a margin becomes the model's output."""

    LOGISTIC = "logistic"


_LINK_CODES = {Link.LOGISTIC: 1}


class MalformedForest(ValueError):
    """A packed forest that isn't one this evaluator can trust: a wrong shape, a bad value or a broken tree."""


class NonFinite(ValueError):
    """An input or an output that isn't a finite number."""


@dataclass(frozen=True, slots=True)
class Split:
    """A numeric split: below ``threshold`` goes ``left``, else ``right``; a missing value goes left when
    ``default_left``. Children are indices within the tree."""

    feature: int
    threshold: float
    default_left: bool
    left: int
    right: int


@dataclass(frozen=True, slots=True)
class Leaf:
    """A leaf's contribution to the margin."""

    value: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ForestShape:
    """What a forest was pinned to: how many features it reads, how many trees and nodes it has, its base margin
    and its link. A packed forest of any other shape is refused."""

    features: int
    trees: int
    nodes: int
    base_margin: float
    link: Link

    def __post_init__(self) -> None:
        if not 0 < self.features < _LEAF:
            raise ValueError("a forest reads 1..254 features")
        if not 0 < self.trees <= self.nodes <= 0xFFFF:
            raise ValueError("a forest has at least one tree, each with a node, and at most 65535 nodes")
        if not math.isfinite(self.base_margin):
            raise ValueError("a base margin is finite")


def _f32(value: float) -> float:
    """``value`` rounded to float32."""
    return float(struct.unpack("<f", struct.pack("<f", value))[0])


_EXP_CAP = _f32(88.7)  # XGBoost caps the logistic link's exponent here (in float32), so it never overflows


def pack(shape: ForestShape, trees: Sequence[Sequence[Split | Leaf]]) -> bytes:
    """``trees`` in the flat format. The packed forest is checked as `unpack` would check it."""
    header = _HEADER.pack(
        _MAGIC, _VERSION, shape.features, shape.trees, shape.nodes, shape.base_margin, _LINK_CODES[shape.link]
    )
    counts = b"".join(_COUNT.pack(len(tree)) for tree in trees)
    nodes = bytearray()
    for tree in trees:
        for node in tree:
            if isinstance(node, Leaf):
                nodes += _NODE.pack(_LEAF, 0, node.value, 0, 0)
            else:
                flags = _DEFAULT_LEFT if node.default_left else 0
                nodes += _NODE.pack(node.feature, flags, node.threshold, node.left, node.right)
    packed = header + counts + bytes(nodes)
    unpack(packed, shape=shape)
    return packed


def unpack(data: bytes, *, shape: ForestShape) -> FlatForest:
    """The forest ``data`` packs, if it has exactly ``shape`` and every tree is whole; `MalformedForest` if not."""
    if len(data) < _HEADER.size:
        raise MalformedForest("too short for a header")
    magic, version, features, trees, nodes, base_margin, link = _HEADER.unpack_from(data)
    if magic != _MAGIC or version != _VERSION:
        raise MalformedForest(f"not {FLAT_FORMAT}")
    if (features, trees, nodes) != (shape.features, shape.trees, shape.nodes):
        raise MalformedForest(
            f"shape {features} features, {trees} trees, {nodes} nodes; pinned {shape.features}, {shape.trees}, "
            f"{shape.nodes}"
        )
    if base_margin != _f32(shape.base_margin) or link != _LINK_CODES[shape.link]:
        raise MalformedForest("base margin or link differs from the pinned shape")
    expected = _HEADER.size + trees * _COUNT.size + nodes * _NODE.size
    if len(data) != expected:
        raise MalformedForest(f"{len(data)} bytes; the shape packs into {expected}")
    counts = [_COUNT.unpack_from(data, _HEADER.size + index * _COUNT.size)[0] for index in range(trees)]
    if sum(counts) != nodes or min(counts) < 1:
        raise MalformedForest("the trees' node counts don't add up")
    offset = _HEADER.size + trees * _COUNT.size
    forest: list[tuple[Split | Leaf, ...]] = []
    for count in counts:
        tree = tuple(_node(_NODE.unpack_from(data, offset + index * _NODE.size), features) for index in range(count))
        _check_tree(tree)
        forest.append(tree)
        offset += count * _NODE.size
    return FlatForest(shape, tuple(forest))


def _node(fields: tuple[int, int, float, int, int], features: int) -> Split | Leaf:
    feature, flags, value, left, right = fields
    if not math.isfinite(value):
        raise MalformedForest("a threshold or leaf isn't finite")
    if feature == _LEAF:
        if flags or left or right:
            raise MalformedForest("a leaf has no flags or children")
        return Leaf(value)
    if feature >= features or flags & ~_DEFAULT_LEFT:
        raise MalformedForest("a split names a feature the forest doesn't read, or an unknown flag")
    return Split(feature, value, bool(flags & _DEFAULT_LEFT), left, right)


def _check_tree(tree: tuple[Split | Leaf, ...]) -> None:
    """A proper binary tree: each child comes after its parent and is some one node's child exactly once, so the
    root reaches every node and every walk ends at a leaf."""
    parents = [0] * len(tree)
    for index, node in enumerate(tree):
        if isinstance(node, Split):
            for child in (node.left, node.right):
                if not index < child < len(tree):
                    raise MalformedForest("a child must come after its parent, within its tree")
                parents[child] += 1
    if parents[0] != 0 or any(count != 1 for count in parents[1:]):
        raise MalformedForest("every node but the root is one split's child, exactly once")


class FlatForest:
    """A checked forest, ready to evaluate. Build one with `unpack`."""

    __slots__ = ("shape", "trees", "_roots", "_nodes")

    def __init__(self, shape: ForestShape, trees: tuple[tuple[Split | Leaf, ...], ...]) -> None:
        self.shape = shape
        self.trees = trees
        # Every node in one list, children renumbered to it, as (feature, threshold or leaf value, left, right,
        # default left); a leaf's feature is -1. One tuple per node keeps the walk to a single lookup a step.
        nodes: list[tuple[int, float, int, int, bool]] = []
        roots: list[int] = []
        for tree in trees:
            base = len(nodes)
            roots.append(base)
            for node in tree:
                if isinstance(node, Leaf):
                    nodes.append((-1, node.value, 0, 0, False))
                else:
                    nodes.append((node.feature, node.threshold, base + node.left, base + node.right, node.default_left))
        self._roots = tuple(roots)
        self._nodes = tuple(nodes)

    def margin(self, values: Sequence[float | None]) -> float:
        """The summed margin for one row of ``values``, in feature order; None is a missing value."""
        row = self._row(values)
        nodes = self._nodes
        total = array("f", (self.shape.base_margin,))
        for root in self._roots:
            feature, value, left, right, default_left = nodes[root]
            while feature >= 0:
                seen = row[feature]
                if seen is None:
                    step = left if default_left else right
                else:
                    step = left if seen < value else right
                feature, value, left, right, default_left = nodes[step]
            total[0] += value  # float32 accumulation, as the trainer's predictor sums
        return float(total[0])

    def predict(self, values: Sequence[float | None]) -> float:
        """The model's output for one row: the link applied to the margin, in float32 steps. `NonFinite` for an
        input that isn't finite, a margin that overflowed float32, or an output outside 0..1."""
        margin = self.margin(values)
        if not math.isfinite(margin):
            raise NonFinite(f"margin {margin} overflowed float32")
        cell = array("f", (math.exp(min(-margin, _EXP_CAP)),))
        cell[0] = cell[0] + 1.0
        cell[0] = 1.0 / cell[0]
        output = float(cell[0])
        if not (math.isfinite(output) and 0.0 <= output <= 1.0):  # pragma: no cover - a finite margin can't leave 0..1
            raise NonFinite(f"output {output} isn't a probability")
        return output

    def _row(self, values: Sequence[float | None]) -> list[float | None]:
        if len(values) != self.shape.features:
            raise ValueError(f"the forest reads {self.shape.features} features, not {len(values)}")
        row: list[float | None] = []
        cast = array("f", (0.0,))
        for value in values:
            if value is None:
                row.append(None)
                continue
            if not (math.isfinite(value) and abs(value) <= _FLOAT32_MAX):
                raise NonFinite(f"input {value} isn't a finite float32")
            cast[0] = value
            row.append(cast[0])
        return row
