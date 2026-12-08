"""The model registry: each model the app can load, pinned, and the checks it passes before it loads.

An entry is immutable and ships with the app. It holds five groups of facts:
- **identity:** the model and its component, league, the stages, seasons and rule tables it supports, its state
  and estimator schemas, what its output means, and its reference population;
- **artifact:** the upstream release, commit and hashes, the compiled artifact's file, size and hash, its manifest's
  hash, the format and compiler, its shape and feature order, its size limits, and the parity checks it must pass
  as it loads;
- **evidence:** the phases, venues and input masks it was checked on, what that check was, its holdouts and
  validation report (none yet), the acceptance gates it must pass, and the reasons that keep a state out;
- **permission:** its lifecycle and the uses granted to it (`omni.models.permissions`);
- **provenance and limits:** its license, notice and authors, the data behind its evidence, its runtime budget,
  and its fallback and rollback.

`load` reads a model's artifact only after its entry and manifest check out, and refuses anything else with a
typed reason: a retired model, rules newer than it was checked for, a missing, oversized or altered file, a
manifest that disagrees with the entry, a malformed forest, or a forest that misses its parity checks. A refusal
leaves the board on its labeled proxy.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any

from omni.core.enum import League, SeasonStage, StrEnumMixin
from omni.domain.rules import RULES, RulesVersion
from omni.models.flat_forest import FLAT_FORMAT, FlatForest, ForestShape, Link, MalformedForest, NonFinite, unpack
from omni.models.permissions import Capability, ModelId, ModelLifecycle, ModelUse, Sha256
from omni.models.results import Coverage, UnavailableReason
from omni.models.states import Venue
from omni.providers.rights import MANIFEST as RIGHTS
from omni.providers.rights import DataSource

__all__ = [
    "ASSETS",
    "MANIFEST_SCHEMA",
    "REGISTRY",
    "AcceptanceGates",
    "ArtifactPins",
    "EstimatorSchema",
    "Fallback",
    "LoadRefused",
    "LoadedModel",
    "ModelComponent",
    "ModelEvidence",
    "ModelIdentity",
    "ModelProvenance",
    "ParityCheck",
    "Phase",
    "RegistryEntry",
    "Refusal",
    "RuntimeBudget",
    "StateSchema",
    "TargetConvention",
    "Venue",
    "load",
    "load_entry",
]

ASSETS = Path(__file__).resolve().parent / "assets"
MANIFEST_SCHEMA = "omni-model-manifest/1"
_KIB = 1024


class ModelComponent(StrEnumMixin, str, Enum):
    """What part of a game model an entry is."""

    WIN_PROBABILITY = "win_probability"


class StateSchema(StrEnumMixin, str, Enum):
    """The state a model reads (`omni.models.states`)."""

    FOOTBALL_RELEASED_V1 = "omni-football-released/1"


class EstimatorSchema(StrEnumMixin, str, Enum):
    """The inputs an estimator takes, in order, and how they're made."""

    NFLFASTR_WP_11 = "nflfastr-wp-11/1"  # nflfastR's 11 win-probability features, in its order


class TargetConvention(StrEnumMixin, str, Enum):
    """What a model's raw output is the chance of."""

    POSSESSION_WINS_IF_DECISIVE = "possession_wins_if_decisive"  # the team with the ball wins, given a winner


class Phase(StrEnumMixin, str, Enum):
    """A part of a game a model's support covers."""

    REGULATION_SCRIMMAGE = "regulation_scrimmage"  # a released next scrimmage snap, in regulation


class Fallback(StrEnumMixin, str, Enum):
    """What the board reads when a model can't answer, or isn't loaded."""

    PROXY = "proxy"  # the labeled proxy (`omni.policy.leverage`)


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelIdentity:
    """Which model an entry is, and where it applies."""

    model: ModelId
    component: ModelComponent
    league: League
    stages: frozenset[SeasonStage]
    seasons: tuple[int, int]  # the first and last season whose rules it was checked for
    rules: frozenset[RulesVersion]  # the rule tables it was checked against
    state_schema: StateSchema
    estimator_schema: EstimatorSchema
    target: TargetConvention
    reference: str  # the population its output is calibrated to

    def __post_init__(self) -> None:
        first, last = self.seasons
        if first > last:
            raise ValueError("a season range runs forward")
        if not self.stages or not self.rules:
            raise ValueError("a model supports at least one stage and one rule table")


@dataclass(frozen=True, slots=True)
class ParityCheck:
    """A row a loaded forest must reproduce: its inputs (None is missing) and the original booster's output."""

    inputs: tuple[float | None, ...]
    output: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ArtifactPins:
    """The artifact an entry loads, pinned from its upstream release to the compiled file."""

    repository: str
    release: str
    commit: str
    path: str
    upstream_sha256: Sha256  # the upstream file as released
    booster_sha256: Sha256  # the booster taken out of it, the parity oracle
    file: str  # the compiled artifact, in the package's assets
    sha256: Sha256
    size: int
    manifest: str  # the manifest beside it
    manifest_sha256: Sha256
    format: str  # the flat format, and so the evaluator, it's read with
    compiler: str  # the script that compiles it, reproducibly
    compiler_version: int
    shape: ForestShape
    features: tuple[str, ...]  # the inputs' upstream names, in order
    max_bytes: int  # the largest artifact the loader reads
    max_manifest_bytes: int
    checks: tuple[ParityCheck, ...]
    tolerance: float = 1e-6  # how far a check's output may be from the booster's

    def __post_init__(self) -> None:
        if len(self.features) != self.shape.features:
            raise ValueError("an artifact names each of its features, in order")
        if not 0 < self.size <= self.max_bytes:
            raise ValueError("an artifact fits its own size limit")
        if not self.checks or any(len(check.inputs) != self.shape.features for check in self.checks):
            raise ValueError("an artifact is checked against at least one full row as it loads")


@dataclass(frozen=True, slots=True, kw_only=True)
class AcceptanceGates:
    """The win-probability gates a model passes before any use is granted, against a score, clock and home baseline
    fitted for the same target and support."""

    brier_margin: float = 0.005  # the game-cluster bootstrap's 95% upper difference in Brier score, at most
    log_loss_margin: float = 0.01  # and in log loss
    calibration_pp: float = 2.5  # ten-bin equal-count weighted calibration error, overall, in percentage points
    slice_calibration_pp: float = 5.0  # in each material slice
    slice_games: int = 40  # the fewest distinct games for a slice to be granted


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelEvidence:
    """What an entry's support rests on, and what it still has to show."""

    phases: frozenset[Phase]
    venues: frozenset[Venue]
    masks: frozenset[Coverage]  # the input masks accepted for any grant; a reduced one waits for its own validation
    structural_missing: bool  # whether a missing input is accepted (never, here: every input is supplied)
    checked: str  # what has been checked so far
    exclusions: frozenset[UnavailableReason]  # what keeps a state out
    gates: AcceptanceGates = AcceptanceGates()
    holdouts: tuple[Sha256, ...] = ()  # the frozen holdout snapshots' hashes
    report: str | None = None  # the validation report
    decided: date | None = None  # when its validation was decided


@dataclass(frozen=True, slots=True, kw_only=True)
class RuntimeBudget:
    """What a model may cost on a board: per slate update, in memory and on disk."""

    games: int = 16  # active games in one slate update
    p95: timedelta = timedelta(milliseconds=5)
    p99: timedelta = timedelta(milliseconds=10)
    resident_bytes: int = 2 * _KIB * _KIB  # the loaded model and its bounded per-contest cache
    disk_bytes: int = 192 * _KIB  # the artifact and its manifest


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelProvenance:
    """Where an entry comes from and what it may cost."""

    license: str  # SPDX
    notice: str
    authors: tuple[str, ...]
    conversion: str
    training: str
    sources: frozenset[DataSource]  # the data behind its evidence and fixtures
    budget: RuntimeBudget = RuntimeBudget()
    fallback: Fallback = Fallback.PROXY
    rollback: ModelId | None = None  # the model to roll back to; None: the fallback

    def __post_init__(self) -> None:
        barred = sorted(source.value for source in self.sources if not RIGHTS[source].train.granted)
        if barred:
            raise ValueError(f"a model's evidence can't rest on {', '.join(barred)}: its terms bar it")


@dataclass(frozen=True, slots=True, kw_only=True)
class RegistryEntry:
    """One registered model."""

    identity: ModelIdentity
    artifact: ArtifactPins
    evidence: ModelEvidence
    permission: Capability
    provenance: ModelProvenance

    def __post_init__(self) -> None:
        if self.artifact.max_bytes + self.artifact.max_manifest_bytes > self.provenance.budget.disk_bytes:
            raise ValueError("an artifact and its manifest fit the model's disk budget")
        if self.provenance.rollback is self.identity.model:
            raise ValueError("a model can't roll back to itself")


_NFL_WP_FEATURES = (
    "receive_2h_ko",
    "home",
    "half_seconds_remaining",
    "game_seconds_remaining",
    "Diff_Time_Ratio",
    "score_differential",
    "down",
    "ydstogo",
    "yardline_100",
    "posteam_timeouts_remaining",
    "defteam_timeouts_remaining",
)

NFL_WP = RegistryEntry(
    identity=ModelIdentity(
        model=ModelId.NFL_WP_FASTR_2_1_0,
        component=ModelComponent.WIN_PROBABILITY,
        league=League.NFL,
        stages=frozenset({SeasonStage.REGULAR}),
        seasons=(2025, 2026),  # the 35-yard touchback and both-possess overtime; a new season needs a fresh check
        rules=frozenset({RulesVersion.V2026_1}),
        state_schema=StateSchema.FOOTBALL_RELEASED_V1,
        estimator_schema=EstimatorSchema.NFLFASTR_WP_11,
        target=TargetConvention.POSSESSION_WINS_IF_DECISIVE,
        reference="nflfastR's training set (fastrmodels data-raw/MODELS.R): regulation plays with a known score,"
        " play type and winner; tied games excluded",
    ),
    artifact=ArtifactPins(
        repository="https://github.com/nflverse/fastrmodels",
        release="2.1.0",
        commit="ca185baf7757c2992e57ce2bdf2f296c515465d8",
        path="data/wp_model.rda",
        upstream_sha256=Sha256("a073049d2e5362d386ce479b5b64b6e2abd58795c723f574eb5e092be20e5ea1"),
        booster_sha256=Sha256("43275017bbec6335bdb2b50c7ca70673c35ba158ce5db4537d1ddc4141b83e1f"),
        file="nfl_wp_fastr_2_1_0.bin",
        sha256=Sha256("f833d26ff10b6e42e5dff4765f5495f042f9d43bbb7f1fff77439e996c0f2696"),
        size=18864,
        manifest="nfl_wp_fastr_2_1_0.json",
        manifest_sha256=Sha256("cd285638f9a4cdc26a53575dc6aa8e8ec6897d0375142ce5a836ea58d52b2899"),
        format=FLAT_FORMAT,
        compiler="tools/models/build_nfl_wp.py",
        compiler_version=1,
        shape=ForestShape(features=11, trees=65, nodes=1871, base_margin=0.0, link=Link.LOGISTIC),
        features=_NFL_WP_FEATURES,
        max_bytes=64 * _KIB,
        max_manifest_bytes=16 * _KIB,
        # Rows the original booster scored (xgboost's own predict): an away offense at the opponent's 15,
        # first-and-10, two timeouts each, at Q4 5:00 and Q1 12:00 tied; a home offense at Q2 2:00 up 3 on
        # third-and-4 at the opponent's 42; and every input missing.
        checks=(
            ParityCheck((0.0, 0.0, 300.0, 300.0, 0.0, 0.0, 1.0, 10.0, 15.0, 2.0, 2.0), 0.6678658),
            ParityCheck((0.0, 0.0, 1620.0, 3420.0, 0.0, 0.0, 1.0, 10.0, 15.0, 2.0, 2.0), 0.5458536),
            ParityCheck((1.0, 1.0, 120.0, 1920.0, 19.40011425208701, 3.0, 3.0, 4.0, 42.0, 1.0, 3.0), 0.7449764),
            ParityCheck((None,) * 11, 0.00056700135),
        ),
    ),
    evidence=ModelEvidence(
        phases=frozenset({Phase.REGULATION_SCRIMMAGE}),
        venues=frozenset({Venue.HOME_SITE}),
        masks=frozenset({Coverage.COMPLETE}),
        structural_missing=False,
        checked="Parity only: the compiled forest's margins match the native booster's bit for bit, and it"
        " reproduces nflverse's stored 2025 wp on complete regulation pass and run rows to within one float32"
        " step. No holdout, calibration or live-mask validation yet.",
        exclusions=frozenset(
            {
                UnavailableReason.UNSUPPORTED_STAGE,
                UnavailableReason.UNSUPPORTED_SEASON,
                UnavailableReason.NEUTRAL_VENUE,
                UnavailableReason.VENUE_UNKNOWN,
                UnavailableReason.OVERTIME,
                UnavailableReason.INTERVAL,
                UnavailableReason.SET_PIECE,
                UnavailableReason.NO_SNAP,
                UnavailableReason.CLOCK_BOUNDARY,
                UnavailableReason.DOWN_INCONSISTENT,
                UnavailableReason.TIMEOUTS_UNKNOWN,
                UnavailableReason.RECEIVER_UNKNOWN,
            }
        ),
    ),
    # In shadow for the red-zone touchdown reference alone (`omni-board-policy/5`, ratified 2026-12-01): its grant
    # reaches the shadow's trace, never a live decision. Rotation, promotion and display wait on validation.
    permission=Capability(lifecycle=ModelLifecycle.SHADOW, grants=frozenset({ModelUse.TD_REFERENCE})),
    provenance=ModelProvenance(
        license="MIT",
        notice="Copyright (c) 2021 Sebastian Carl,Ben Baldwin",
        authors=("Sebastian Carl", "Ben Baldwin"),
        conversion="Omni's conversion: the upstream booster's trees, thresholds, leaves and missing-value directions,"
        " unchanged, repacked into a flat table by tools/models/build_nfl_wp.py.",
        training="Upstream's own: xgboost binary:logistic, 65 rounds, eta 0.2, max depth 4 (fastrmodels"
        " data-raw/MODELS.R). Omni trains nothing for it.",
        sources=frozenset({DataSource.FASTRMODELS, DataSource.NFLVERSE}),
    ),
)

REGISTRY: Mapping[ModelId, RegistryEntry] = MappingProxyType({NFL_WP.identity.model: NFL_WP})


class Refusal(StrEnumMixin, str, Enum):
    """Why a model wasn't loaded."""

    RETIRED = "retired"
    OBSOLETE_RULES = "obsolete_rules"  # the app's rule table is one the model wasn't checked against
    MISSING = "missing"  # a file couldn't be read
    OVERSIZE = "oversize"  # a file past its limit
    DIGEST_MISMATCH = "digest_mismatch"  # a file isn't the one pinned
    SCHEMA_MISMATCH = "schema_mismatch"  # the manifest disagrees with the entry
    MALFORMED = "malformed"  # the forest isn't one the evaluator can trust
    PARITY_MISMATCH = "parity_mismatch"  # the forest misses a pinned row


@dataclass(frozen=True, slots=True, kw_only=True)
class LoadRefused:
    """A model that wasn't loaded, and why."""

    model: ModelId
    reason: Refusal
    detail: str

    def __str__(self) -> str:
        return f"model {self.model} not loaded ({self.reason}: {self.detail}); the board keeps its proxy"


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class LoadedModel:
    """A model whose entry, manifest and artifact all checked out, ready to evaluate."""

    entry: RegistryEntry
    forest: FlatForest = field(repr=False)
    manifest_sha256: Sha256

    @property
    def model(self) -> ModelId:
        return self.entry.identity.model

    @property
    def artifact_sha256(self) -> Sha256:
        return self.entry.artifact.sha256


def load(model: ModelId, *, assets: Path = ASSETS, rules: RulesVersion = RULES) -> LoadedModel | LoadRefused:
    """``model``, from its registry entry and the package's assets, or why it wasn't loaded."""
    return load_entry(REGISTRY[model], assets=assets, rules=rules)


def load_entry(entry: RegistryEntry, *, assets: Path, rules: RulesVersion) -> LoadedModel | LoadRefused:
    """``entry``'s model, after its entry, manifest and artifact check out, or why it wasn't loaded."""
    model = entry.identity.model
    pins = entry.artifact

    def refused(reason: Refusal, detail: str) -> LoadRefused:
        return LoadRefused(model=model, reason=reason, detail=detail)

    if entry.permission.lifecycle is ModelLifecycle.RETIRED:
        return refused(Refusal.RETIRED, "the registry retired it")
    if rules not in entry.identity.rules:
        return refused(Refusal.OBSOLETE_RULES, f"checked against {_rules(entry)}, not {rules}")
    manifest = _read(assets / pins.manifest, pins.max_manifest_bytes, pins.manifest_sha256)
    if isinstance(manifest, tuple):
        return refused(*manifest)
    mismatch = _manifest_mismatch(manifest, entry)
    if mismatch is not None:
        return refused(Refusal.SCHEMA_MISMATCH, mismatch)
    artifact = _read(assets / pins.file, pins.max_bytes, pins.sha256)
    if isinstance(artifact, tuple):
        return refused(*artifact)
    try:
        forest = unpack(artifact, shape=pins.shape)
    except MalformedForest as exc:
        return refused(Refusal.MALFORMED, str(exc))
    for check in pins.checks:
        try:
            output = forest.predict(check.inputs)
        except NonFinite as exc:
            return refused(Refusal.PARITY_MISMATCH, str(exc))
        if abs(output - check.output) > pins.tolerance:
            return refused(Refusal.PARITY_MISMATCH, f"a pinned row gave {output}, not {check.output}")
    return LoadedModel(entry=entry, forest=forest, manifest_sha256=pins.manifest_sha256)


def _rules(entry: RegistryEntry) -> str:
    return ", ".join(sorted(version.value for version in entry.identity.rules))


def _read(path: Path, limit: int, pinned: Sha256) -> bytes | tuple[Refusal, str]:
    """``path``'s bytes, if it's readable, within ``limit`` and the pinned file."""
    try:
        with path.open("rb") as file:
            data = file.read(limit + 1)
    except OSError as exc:
        return Refusal.MISSING, f"{path.name}: {exc.strerror or exc}"
    if len(data) > limit:
        return Refusal.OVERSIZE, f"{path.name} is over its {limit}-byte limit"
    digest = hashlib.sha256(data).hexdigest()
    if digest != pinned.hex:
        return Refusal.DIGEST_MISMATCH, f"{path.name} has SHA-256 {digest[:12]}, pinned {pinned.short}"
    return data


def _manifest_mismatch(data: bytes, entry: RegistryEntry) -> str | None:
    """What the manifest says that the entry doesn't, or None when they agree."""
    pins = entry.artifact
    try:
        manifest: Any = json.loads(data)
        said = {
            "schema": manifest["schema"],
            "model": manifest["model"],
            "artifact": manifest["artifact"]["sha256"],
            "format": manifest["artifact"]["format"],
            "commit": manifest["upstream"]["commit"],
            "booster": manifest["upstream"]["booster_sha256"],
            "features": tuple(feature["name"] for feature in manifest["features"]),
        }
    except (ValueError, KeyError, TypeError) as exc:
        return f"unreadable manifest: {exc!r}"
    pinned = {
        "schema": MANIFEST_SCHEMA,
        "model": entry.identity.model.value,
        "artifact": pins.sha256.hex,
        "format": pins.format,
        "commit": pins.commit,
        "booster": pins.booster_sha256.hex,
        "features": pins.features,
    }
    differing = [key for key in pinned if said[key] != pinned[key]]
    return f"the manifest's {', '.join(differing)} differ from the entry" if differing else None
