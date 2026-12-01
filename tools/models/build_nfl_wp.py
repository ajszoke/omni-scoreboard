"""Compile nflfastR's pinned win-probability model into Omni's flat artifact, and write its parity fixtures.

The model is fastrmodels 2.1.0's ``wp_model``, the non-spread one, by Sebastian Carl and Ben Baldwin, under the MIT
license. This is Omni's conversion of it: the same 65 trees, their thresholds, leaves and missing-value directions,
repacked into ``omni-xgb-flat/1`` (`omni.models.flat_forest`), so a board evaluates it without XGBoost or R.

What it does, in order:

1. reads the pinned R archive (``data/wp_model.rda`` at fastrmodels ``ca185ba``), downloaded unless ``--rda`` names a
   copy, and checks its SHA-256;
2. takes the booster out of it (an XGBoost UBJSON raw vector) and checks that hash too;
3. checks the booster is the shape Omni pins (binary logistic, base score 0.5, 11 numeric features, 65 trees,
   1,871 nodes, no categorical splits) and writes ``omni/models/assets/nfl_wp_fastr_2_1_0.bin`` with its manifest.
   Both are byte-for-byte reproducible: the same inputs write the same files;
4. with ``--vectors``, writes ``tests/data/models/nfl_wp_parity.json``: feature vectors that reach every split at
   its threshold, just below it and missing, plus random ones, each with the native booster's output;
5. with ``--pbp``, checks stock parity on nflverse's 2025 play-by-play: the native booster and Omni's evaluator
   against the ``wp`` nflverse stored, on every complete regulation scrimmage row, and writes a small sample of
   those rows (CC BY 4.0, attributed) to ``tests/data/models/nfl_wp_nflverse_2025_sample.json``.

Optional dependencies, tool time only (never the app's, and never on a board):
- steps 1-3 need only the standard library;
- ``--vectors`` needs ``xgboost`` (the parity oracle) and ``numpy``;
- ``--pbp`` also needs ``pyarrow``.

Install them into an environment of their own, outside the project's, e.g.:

    uv venv /tmp/model-tools && uv pip install --python /tmp/model-tools/bin/python xgboost pyarrow
    /tmp/model-tools/bin/python tools/models/build_nfl_wp.py --vectors --pbp /tmp/pbp/play_by_play_2025.parquet

The 2025 play-by-play is https://github.com/nflverse/nflverse-data/releases/download/pbp/play_by_play_2025.parquet.
No NFLMeta data goes into training, evaluation or any fixture: its terms bar it.

Run from the repo root.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import math
import os
import random
import struct
import sys
import tempfile
import urllib.request
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # the repo root

from omni.models.flat_forest import FLAT_FORMAT, ForestShape, Leaf, Link, Split, pack, unpack  # noqa: E402

COMPILER_VERSION = 1
UPSTREAM_REPOSITORY = "https://github.com/nflverse/fastrmodels"
UPSTREAM_RELEASE = "2.1.0"
UPSTREAM_COMMIT = "ca185baf7757c2992e57ce2bdf2f296c515465d8"
UPSTREAM_PATH = "data/wp_model.rda"
LICENSE_COMMIT = "75c7b68bc49535370236c38c9826265da075bd71"  # the checked package commit; its asset bytes match
RDA_URL = f"https://raw.githubusercontent.com/nflverse/fastrmodels/{UPSTREAM_COMMIT}/{UPSTREAM_PATH}"
RDA_SHA256 = "a073049d2e5362d386ce479b5b64b6e2abd58795c723f574eb5e092be20e5ea1"
BOOSTER_SHA256 = "43275017bbec6335bdb2b50c7ca70673c35ba158ce5db4537d1ddc4141b83e1f"
FEATURE_HELPER = (
    "https://github.com/nflverse/nflfastR/blob/c4beefd3db939834c9bec14079a0c4e0ce961271/R/helper_add_ep_wp.R"
)
TRAINING_CODE = f"https://github.com/nflverse/fastrmodels/blob/{LICENSE_COMMIT}/data-raw/MODELS.R"
PBP_URL = "https://github.com/nflverse/nflverse-data/releases/download/pbp/play_by_play_2025.parquet"
NFLVERSE_ATTRIBUTION = "Data from nflverse (https://github.com/nflverse), CC BY 4.0."

MODEL_ID = "wp-fastr-2.1.0"
SHAPE = ForestShape(features=11, trees=65, nodes=1871, base_margin=0.0, link=Link.LOGISTIC)
BASE_SCORE = 0.5
FEATURES = (
    ("receive_2h_ko", "1 when the period is 1 or 2 and the possession team receives the second half's kickoff, else 0"),
    ("home", "1 when the possession team is the designated home team, else 0"),
    ("half_seconds_remaining", "(period mod 2) * 900 + clock seconds"),
    ("game_seconds_remaining", "(4 - period) * 900 + clock seconds"),
    ("Diff_Time_Ratio", "score_differential / exp(-4 * (3600 - game_seconds_remaining) / 3600)"),
    ("score_differential", "the possession team's score minus the defense's"),
    ("down", "the next snap's down, 1-4"),
    ("ydstogo", "yards to gain for a first down; the yards to goal when it's goal to go"),
    ("yardline_100", "yards from the possession team to the opponent's goal line"),
    ("posteam_timeouts_remaining", "the possession team's timeouts left in the half, 0-3"),
    ("defteam_timeouts_remaining", "the defense's timeouts left in the half, 0-3"),
)

REPO = Path(__file__).resolve().parents[2]
ASSETS = REPO / "omni" / "models" / "assets"
ARTIFACT = ASSETS / "nfl_wp_fastr_2_1_0.bin"
MANIFEST = ASSETS / "nfl_wp_fastr_2_1_0.json"
PARITY = REPO / "tests" / "data" / "models" / "nfl_wp_parity.json"
PBP_SAMPLE = REPO / "tests" / "data" / "models" / "nfl_wp_nflverse_2025_sample.json"
MIT_TEXT = """MIT License

Copyright (c) 2021 Sebastian Carl,Ben Baldwin

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


# --- the R archive ----------------------------------------------------------------------------------------


def read_rda(raw: bytes) -> bytes:
    """The booster in the archive: an xz-compressed ``RDX3`` file holding exactly one object, ``wp_model``, a raw
    vector with no attributes. Anything else is refused, so the extraction can't pick up the wrong bytes."""
    data = lzma.decompress(raw)
    if not data.startswith(b"RDX3\nX\n"):
        raise ValueError("not an XDR-serialized R data file")
    at = 7
    version, _, _ = struct.unpack_from(">iii", data, at)
    at += 12
    if version != 3:
        raise ValueError(f"serialization version {version}, expected 3")
    (encoding_length,) = struct.unpack_from(">i", data, at)
    at += 4 + encoding_length
    pairlist, symbol, name_flags, name_length = struct.unpack_from(">iiii", data, at)
    at += 16
    name = data[at : at + name_length]
    at += name_length
    if (pairlist, symbol, name_flags & 0xFF, name) != (0x402, 0x1, 0x09, b"wp_model"):
        raise ValueError("expected one tagged object named wp_model")
    raw_flags, length = struct.unpack_from(">ii", data, at)
    at += 8
    if raw_flags != 0x18:  # RAWSXP without attributes
        raise ValueError(f"wp_model isn't a plain raw vector (flags {raw_flags:#x})")
    booster = data[at : at + length]
    if data[at + length :] != struct.pack(">i", 0xFE):  # the pairlist ends: NILVALUE
        raise ValueError("unexpected bytes after wp_model")
    return booster


# --- UBJSON -----------------------------------------------------------------------------------------------

_UBJ_NUMBERS = {
    b"i": ">b",
    b"U": ">B",
    b"I": ">h",
    b"l": ">i",
    b"L": ">q",
    b"d": ">f",
    b"D": ">d",
}


class _Ubjson:
    """A reader for the UBJSON subset XGBoost writes: objects, arrays (plain and typed), integers, floats, strings."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.at = 0

    def read(self) -> Any:
        value = self._value(self._marker())
        if self.at != len(self.data):
            raise ValueError("trailing bytes after the document")
        return value

    def _marker(self) -> bytes:
        marker = self.data[self.at : self.at + 1]
        self.at += 1
        return marker

    def _number(self, marker: bytes) -> int | float:
        layout = _UBJ_NUMBERS[marker]
        (value,) = struct.unpack_from(layout, self.data, self.at)
        self.at += struct.calcsize(layout)
        return value  # type: ignore[no-any-return]

    def _length(self) -> int:
        length = self._number(self._marker())
        if not isinstance(length, int) or length < 0:
            raise ValueError("a length is a non-negative integer")
        return length

    def _string(self) -> str:
        length = self._length()
        text = self.data[self.at : self.at + length].decode("utf-8")
        self.at += length
        return text

    def _value(self, marker: bytes) -> Any:
        if marker in _UBJ_NUMBERS:
            return self._number(marker)
        if marker == b"S":
            return self._string()
        if marker == b"T":
            return True
        if marker == b"F":
            return False
        if marker == b"[":
            return self._array()
        if marker == b"{":
            return self._object()
        raise ValueError(f"unsupported UBJSON marker {marker!r} at {self.at - 1}")

    def _array(self) -> list[Any]:
        if self.data[self.at : self.at + 1] == b"$":
            self.at += 1
            typed = self._marker()
            if self._marker() != b"#":
                raise ValueError("a typed array gives its count")
            return [self._value(typed) for _ in range(self._length())]
        if self.data[self.at : self.at + 1] == b"#":
            self.at += 1
            return [self._value(self._marker()) for _ in range(self._length())]
        items = []
        while (marker := self._marker()) != b"]":
            items.append(self._value(marker))
        return items

    def _object(self) -> dict[str, Any]:
        if self.data[self.at : self.at + 1] == b"#":
            self.at += 1
            return {self._string(): self._value(self._marker()) for _ in range(self._length())}
        members: dict[str, Any] = {}
        while self.data[self.at : self.at + 1] != b"}":
            key = self._string()
            members[key] = self._value(self._marker())
        self.at += 1
        return members


# --- the compile ------------------------------------------------------------------------------------------


def compile_booster(document: dict[str, Any]) -> tuple[list[list[Split | Leaf]], dict[str, Any]]:
    """The booster's trees as flat nodes, and the facts the manifest records about them. Refuses any booster that
    isn't the pinned shape."""
    learner = document["learner"]
    params = learner["learner_model_param"]
    if learner["objective"]["name"] != "binary:logistic":
        raise ValueError(f"objective {learner['objective']['name']}, expected binary:logistic")
    if float(params["base_score"].strip("[]")) != BASE_SCORE:
        raise ValueError(f"base score {params['base_score']}, expected {BASE_SCORE}")
    if (params["num_feature"], params["num_target"], params["num_class"]) != (str(SHAPE.features), "1", "0"):
        raise ValueError("expected 11 features, one target and no classes")
    booster = learner["gradient_booster"]
    model = booster["model"]
    if booster["name"] != "gbtree" or model["gbtree_model_param"]["num_parallel_tree"] != "1":
        raise ValueError("expected a gbtree booster, one tree an iteration")
    trees = model["trees"]
    if len(trees) != SHAPE.trees or any(group != 0 for group in model["tree_info"]):
        raise ValueError(f"expected {SHAPE.trees} trees in one output group")
    compiled: list[list[Split | Leaf]] = []
    default_left = default_right = depth = 0
    for tree in trees:
        param = tree["tree_param"]
        if param["num_deleted"] != "0" or param["size_leaf_vector"] not in ("0", "1"):
            raise ValueError("expected no deleted nodes and scalar leaves")
        if any(kind != 0 for kind in tree["split_type"]) or tree["categories"]:
            raise ValueError("expected numeric splits only")
        nodes: list[Split | Leaf] = []
        for index, left in enumerate(tree["left_children"]):
            value = tree["split_conditions"][index]
            if left == -1:
                nodes.append(Leaf(value))
                continue
            goes_left = bool(tree["default_left"][index])
            default_left += goes_left
            default_right += not goes_left
            nodes.append(Split(tree["split_indices"][index], value, goes_left, left, tree["right_children"][index]))
        compiled.append(nodes)
        depth = max(depth, _depth(nodes))
    if sum(len(tree) for tree in compiled) != SHAPE.nodes:
        raise ValueError(f"expected {SHAPE.nodes} nodes")
    facts = {
        "splits": default_left + default_right,
        "leaves": SHAPE.nodes - default_left - default_right,
        "default_left_splits": default_left,
        "default_right_splits": default_right,
        "max_depth": depth,
        "saved_by_xgboost": ".".join(str(part) for part in document["version"]),
    }
    return compiled, facts


def _depth(nodes: Sequence[Split | Leaf], at: int = 0) -> int:
    node = nodes[at]
    if isinstance(node, Leaf):
        return 0
    return 1 + max(_depth(nodes, node.left), _depth(nodes, node.right))


def manifest(artifact: bytes, facts: dict[str, Any], rda_size: int, booster_size: int) -> dict[str, Any]:
    """The manifest that ships beside the artifact: where it came from, what it is, and how to read it."""
    return {
        "schema": "omni-model-manifest/1",
        "model": MODEL_ID,
        "league": "nfl",
        "output": "the possession team's chance to win, given that the game has a winner (ties excluded in training)",
        "artifact": {
            "file": ARTIFACT.name,
            "format": FLAT_FORMAT,
            "bytes": len(artifact),
            "sha256": hashlib.sha256(artifact).hexdigest(),
            "evaluator": FLAT_FORMAT,
            "compiler": "tools/models/build_nfl_wp.py",
            "compiler_version": COMPILER_VERSION,
        },
        "upstream": {
            "repository": UPSTREAM_REPOSITORY,
            "release": UPSTREAM_RELEASE,
            "commit": UPSTREAM_COMMIT,
            "path": UPSTREAM_PATH,
            "rda_bytes": rda_size,
            "rda_sha256": RDA_SHA256,
            "booster_format": f"XGBoost UBJSON, saved by XGBoost {facts['saved_by_xgboost']}",
            "booster_bytes": booster_size,
            "booster_sha256": BOOSTER_SHA256,
            "feature_helper": FEATURE_HELPER,
            "training_code": TRAINING_CODE,
        },
        "shape": {
            "features": SHAPE.features,
            "trees": SHAPE.trees,
            "nodes": SHAPE.nodes,
            "splits": facts["splits"],
            "leaves": facts["leaves"],
            "max_depth": facts["max_depth"],
        },
        "objective": "binary:logistic",
        "base_score": BASE_SCORE,
        "base_margin": SHAPE.base_margin,
        "link": SHAPE.link.value,
        "float": "inputs, thresholds and leaves in float32; leaves summed in float32 in tree order; the logistic link"
        " in float32 steps",
        "missing": {
            "rule": "a missing input follows its split's default direction",
            "default_left_splits": facts["default_left_splits"],
            "default_right_splits": facts["default_right_splits"],
            "omni_supplies_missing": False,
        },
        "features": [
            {"index": index, "name": name, "transform": transform} for index, (name, transform) in enumerate(FEATURES)
        ],
        "license": {
            "spdx": "MIT",
            "copyright": "Copyright (c) 2021 Sebastian Carl,Ben Baldwin",
            "authors": ["Sebastian Carl", "Ben Baldwin"],
            "source": f"{UPSTREAM_REPOSITORY}/blob/{LICENSE_COMMIT}/LICENSE.md",
            "conversion": "Omni's conversion: the upstream booster's trees, thresholds, leaves and missing-value"
            " directions, unchanged, repacked into a flat table by tools/models/build_nfl_wp.py.",
            "text": MIT_TEXT,
        },
    }


def _fetch(url: str, into: Path) -> Path:
    """``url`` saved into ``into``, a directory of its own."""
    target = into / url.rsplit("/", 1)[-1]
    request = urllib.request.Request(url, headers={"User-Agent": "omni-scoreboard-model-build/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - a pinned https URL
        target.write_bytes(response.read())
    return target


def build(rda_path: Path | None) -> tuple[bytes, list[list[Split | Leaf]], bytes]:
    """The compiled artifact, its trees and the booster, written into the package with the manifest."""
    if rda_path is None:
        rda_path = _fetch(RDA_URL, Path(tempfile.mkdtemp(prefix="omni-wp-rda-")))
    raw = rda_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != RDA_SHA256:
        raise SystemExit(f"{rda_path}: not the pinned archive (SHA-256 {hashlib.sha256(raw).hexdigest()})")
    booster = read_rda(raw)
    if hashlib.sha256(booster).hexdigest() != BOOSTER_SHA256:
        raise SystemExit("the archive's booster isn't the pinned one")
    trees, facts = compile_booster(_Ubjson(booster).read())
    artifact = pack(SHAPE, trees)
    ASSETS.mkdir(parents=True, exist_ok=True)
    ARTIFACT.write_bytes(artifact)
    document = manifest(artifact, facts, len(raw), len(booster))
    MANIFEST.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(f"{ARTIFACT.relative_to(REPO)}: {len(artifact)} bytes, sha256 {hashlib.sha256(artifact).hexdigest()}")
    print(f"{MANIFEST.relative_to(REPO)}: sha256 {hashlib.sha256(MANIFEST.read_bytes()).hexdigest()}")
    return artifact, trees, booster


# --- parity fixtures --------------------------------------------------------------------------------------


def _f32(value: float) -> float:
    return float(struct.unpack("<f", struct.pack("<f", value))[0])


def _below(value: float) -> float:
    """The float32 just below ``value``."""
    bits = struct.unpack("<i", struct.pack("<f", value))[0]
    bits = bits - 1 if value > 0 else (bits + 1 if value < 0 else -0x7FFFFFFF)  # 0's neighbor below is -min subnormal
    return float(struct.unpack("<f", struct.pack("<i", bits))[0])


def _realistic(rng: random.Random) -> list[float | None]:
    """A plausible regulation scrimmage state's features."""
    period = rng.randint(1, 4)
    clock = rng.randint(1, 900)
    game = (4 - period) * 900 + clock
    half = (period % 2) * 900 + clock
    diff = rng.choice([0, 0, 3, -3, 7, -7, rng.randint(-35, 35)])
    to_goal = rng.randint(1, 99)
    down = rng.randint(1, 4)
    distance = to_goal if rng.random() < 0.1 else min(rng.randint(1, 20), to_goal)
    receives = rng.randint(0, 1) if period <= 2 else 0
    return [
        float(receives),
        float(rng.randint(0, 1)),
        float(half),
        float(game),
        diff / math.exp(-4 * ((3600 - game) / 3600)),
        float(diff),
        float(down),
        float(distance),
        float(to_goal),
        float(rng.randint(0, 3)),
        float(rng.randint(0, 3)),
    ]


def _wide(rng: random.Random) -> list[float | None]:
    """Values past any plausible state, missing ones among them: parity holds for any row."""
    row: list[float | None] = [rng.uniform(-5000.0, 5000.0) for _ in range(SHAPE.features)]
    for index in rng.sample(range(SHAPE.features), rng.randint(0, 3)):
        row[index] = None
    return row


def _paths(tree: Sequence[Split | Leaf]) -> Iterator[tuple[int, list[tuple[int, float, bool]]]]:
    """Each split in ``tree``, with the conditions on the way to it: (feature, threshold, went left)."""
    stack: list[tuple[int, list[tuple[int, float, bool]]]] = [(0, [])]
    while stack:
        at, path = stack.pop()
        node = tree[at]
        if isinstance(node, Leaf):
            continue
        yield at, path
        stack.append((node.left, [*path, (node.feature, node.threshold, True)]))
        stack.append((node.right, [*path, (node.feature, node.threshold, False)]))


def _edge_rows(trees: Sequence[Sequence[Split | Leaf]], rng: random.Random) -> list[list[float | None]]:
    """For every split: a row that reaches it with its feature at the threshold, just below it, and missing."""
    rows: list[list[float | None]] = []
    for tree in trees:
        for at, path in _paths(tree):
            node = tree[at]
            assert isinstance(node, Split)
            low = [-math.inf] * SHAPE.features
            high = [math.inf] * SHAPE.features
            for feature, threshold, went_left in path:
                if went_left:
                    high[feature] = min(high[feature], threshold)
                else:
                    low[feature] = max(low[feature], threshold)
            base = _realistic(rng)
            for feature in range(SHAPE.features):
                value = base[feature]
                assert value is not None
                if not low[feature] <= value < high[feature]:
                    value = low[feature] if math.isfinite(low[feature]) else _below(high[feature])
                base[feature] = value
            for variant in (node.threshold, _below(node.threshold), None):
                if variant is not None and not low[node.feature] <= variant < high[node.feature]:
                    continue
                row = list(base)
                row[node.feature] = variant
                rows.append(row)
    return rows


def _native(booster: bytes, rows: Sequence[Sequence[float | None]]) -> list[float]:
    import numpy as np
    import xgboost as xgb

    model = xgb.Booster()
    model.load_model(bytearray(booster))
    matrix = np.array([[math.nan if value is None else value for value in row] for row in rows], dtype=np.float64)
    return [float(value) for value in model.predict(xgb.DMatrix(matrix, missing=math.nan))]


def _short(value: float | None) -> float | int | None:
    """``value`` as the shortest decimal that reads back as the same float32; a whole number as an integer."""
    if value is None:
        return None
    import numpy as np

    shortest = float(str(np.float32(value)))
    return int(shortest) if shortest.is_integer() and abs(shortest) < 2**24 else shortest


def write_vectors(trees: list[list[Split | Leaf]], booster: bytes) -> None:
    """The committed parity vectors: every split's edges, random plausible and wide rows, each with the native
    booster's output. Inputs are written as float32 values, as the booster reads them."""
    import xgboost as xgb

    rng = random.Random(20261130)
    rows = _edge_rows(trees, rng)
    rows += [_realistic(rng) for _ in range(300)]
    rows += [_wide(rng) for _ in range(120)]
    rows += [[None] * SHAPE.features]
    rounded = [[_short(value) for value in row] for row in rows]
    unique = list({json.dumps(row): row for row in rounded}.values())
    expected = _native(booster, unique)
    forest = unpack(ARTIFACT.read_bytes(), shape=SHAPE)
    errors = [abs(forest.predict(row) - want) for row, want in zip(unique, expected)]
    exact = sum(forest.predict(row) == _f32(want) for row, want in zip(unique, expected))
    document = {
        "about": "Feature vectors and XGBoost's own output for each, from the pinned booster (fastrmodels 2.1.0"
        " wp_model). Inputs are float32 values in the manifest's feature order; null is a missing value.",
        "oracle": f"xgboost {xgb.__version__} Booster.predict, missing = NaN",
        "booster_sha256": BOOSTER_SHA256,
        "vectors": [{"x": row, "p": _short(want)} for row, want in zip(unique, expected)],
    }
    PARITY.parent.mkdir(parents=True, exist_ok=True)
    PARITY.write_text(json.dumps(document, separators=(",", ":")) + "\n", encoding="utf-8")
    print(
        f"{PARITY.relative_to(REPO)}: {len(unique)} vectors, max |Omni - native| {max(errors):.3g},"
        f" {exact} bit-exact, {PARITY.stat().st_size} bytes"
    )


# --- stock parity on nflverse's 2025 play-by-play ---------------------------------------------------------

_PBP_COLUMNS = (
    "game_id",
    "play_id",
    "season_type",
    "location",
    "home_team",
    "posteam",
    "defteam",
    "qtr",
    "down",
    "ydstogo",
    "yardline_100",
    "half_seconds_remaining",
    "game_seconds_remaining",
    "score_differential",
    "posteam_timeouts_remaining",
    "defteam_timeouts_remaining",
    "play_type",
    "wp",
)


def stock_parity(parquet: Path, booster: bytes) -> None:
    """The native booster and Omni's evaluator against nflverse's stored ``wp``, with upstream's feature
    conventions, on every complete regulation scrimmage row; and a small attributed sample for the tests."""
    import pyarrow.parquet as pq

    raw = parquet.read_bytes()
    table = pq.read_table(parquet, columns=list(_PBP_COLUMNS)).to_pylist()
    first_defense: dict[str, str] = {}
    for row in table:  # upstream: the game's first non-missing defteam receives the second half's kickoff
        if row["defteam"] is not None:
            first_defense.setdefault(row["game_id"], row["defteam"])
    eligible = []
    for row in table:
        needed = [row[name] for name in _PBP_COLUMNS[7:]]
        if any(value is None for value in needed) or row["qtr"] > 4 or row["play_type"] not in ("pass", "run"):
            continue
        game = row["game_seconds_remaining"]
        diff = row["score_differential"]
        features = [
            float(row["qtr"] <= 2 and row["posteam"] == first_defense[row["game_id"]]),
            float(row["posteam"] == row["home_team"]),
            row["half_seconds_remaining"],
            game,
            diff / math.exp(-4 * ((3600 - game) / 3600)),
            diff,
            row["down"],
            row["ydstogo"],
            row["yardline_100"],
            row["posteam_timeouts_remaining"],
            row["defteam_timeouts_remaining"],
        ]
        eligible.append((row, [float(value) for value in features]))
    native = _native(booster, [features for _, features in eligible])
    forest = unpack(ARTIFACT.read_bytes(), shape=SHAPE)
    ours = [forest.predict(features) for _, features in eligible]
    stored = [row["wp"] for row, _ in eligible]
    for label, rows in (
        ("all", range(len(eligible))),
        ("home-field", [i for i, (row, _) in enumerate(eligible) if row["location"] != "Neutral"]),
        ("neutral", [i for i, (row, _) in enumerate(eligible) if row["location"] == "Neutral"]),
    ):
        native_exact = sum(native[i] == stored[i] for i in rows)
        ours_exact = sum(ours[i] == stored[i] for i in rows)
        worst = max((abs(ours[i] - stored[i]) for i in rows), default=0.0)
        print(
            f"stock parity ({label}): {len(rows)} rows; native == stored {native_exact};"
            f" Omni == stored {ours_exact}; max |Omni - stored| {worst:.3g}"
        )
    rng = random.Random(2025)
    regular = [i for i, (row, _) in enumerate(eligible) if row["season_type"] == "REG" and row["location"] == "Home"]
    sample = sorted(rng.sample(regular, 240))
    document = {
        "about": "A sample of complete regulation pass and run rows from nflverse's 2025 play-by-play: the model's"
        " 11 features, computed with upstream nflfastR's conventions, and the wp nflverse stored for the row.",
        "attribution": NFLVERSE_ATTRIBUTION,
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "source": PBP_URL,
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "changes": "Selected game_id, play_id and the feature columns; derived receive_2h_ko, home and"
        " Diff_Time_Ratio as nflfastR does; kept 240 seeded-random regular-season home-site rows.",
        "rows": [
            {"game": eligible[i][0]["game_id"], "play": eligible[i][0]["play_id"], "x": eligible[i][1], "wp": stored[i]}
            for i in sample
        ],
    }
    PBP_SAMPLE.write_text(json.dumps(document, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{PBP_SAMPLE.relative_to(REPO)}: {len(sample)} rows, {PBP_SAMPLE.stat().st_size} bytes")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rda", type=Path, help="a local copy of the pinned wp_model.rda (else it's downloaded)")
    parser.add_argument("--vectors", action="store_true", help="write the parity vectors (needs xgboost)")
    parser.add_argument("--pbp", type=Path, help="nflverse's 2025 play-by-play parquet: check stock parity")
    args = parser.parse_args(argv)
    _, trees, booster = build(args.rda)
    if args.vectors:
        write_vectors(trees, booster)
    if args.pbp is not None:
        stock_parity(args.pbp, booster)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
