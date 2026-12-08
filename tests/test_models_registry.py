"""The model registry: the NFL entry's pins and permission, the checks a model passes before it loads, and the
typed refusal and fallback when one fails."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any, cast

import pytest

from omni.core.enum import League, SeasonStage
from omni.domain.rules import RULES, RulesVersion
from omni.models.flat_forest import FLAT_FORMAT
from omni.models.permissions import Capability, ModelId, ModelLifecycle, ModelUse, Sha256, UseGrant
from omni.models.registry import (
    ASSETS,
    MANIFEST_SCHEMA,
    NFL_WP,
    REGISTRY,
    LoadedModel,
    LoadRefused,
    ParityCheck,
    Refusal,
    RegistryEntry,
    load,
    load_entry,
)
from omni.models.results import Coverage, UnavailableReason
from omni.providers.rights import DataSource

PINS = NFL_WP.artifact


def _sha(data: bytes) -> Sha256:
    return Sha256(hashlib.sha256(data).hexdigest())


# --- the NFL entry ------------------------------------------------------------------------------------------------


def test_the_nfl_win_probability_entry_is_in_shadow_for_the_touchdown_reference_alone() -> None:
    assert REGISTRY == {ModelId.NFL_WP_FASTR_2_1_0: NFL_WP}
    permission = NFL_WP.permission
    assert permission == Capability(lifecycle=ModelLifecycle.SHADOW, grants=frozenset({ModelUse.TD_REFERENCE}))
    assert str(permission) == "shadow:td-ref"
    model = ModelId.NFL_WP_FASTR_2_1_0
    assert [use for use in ModelUse if permission.grant(model, use) is not None] == [ModelUse.TD_REFERENCE]
    grant = permission.grant(model, ModelUse.TD_REFERENCE)
    assert grant is not None and not grant.permits(model=model, use=ModelUse.TD_REFERENCE)  # never a live decision
    identity = NFL_WP.identity
    assert identity.league is League.NFL and identity.stages == {SeasonStage.REGULAR}
    assert identity.seasons == (2025, 2026) and RULES in identity.rules
    assert NFL_WP.evidence.masks == {Coverage.COMPLETE}  # a guessed receiver waits for its own validation
    assert {UnavailableReason.NEUTRAL_VENUE, UnavailableReason.OVERTIME} <= NFL_WP.evidence.exclusions
    assert NFL_WP.evidence.report is None and NFL_WP.evidence.holdouts == ()  # parity only, so far


def test_the_shipped_files_are_the_pinned_ones_within_the_disk_budget() -> None:
    artifact = (ASSETS / PINS.file).read_bytes()
    manifest = (ASSETS / PINS.manifest).read_bytes()
    assert _sha(artifact) == PINS.sha256 and len(artifact) == PINS.size == 18864
    assert _sha(manifest) == PINS.manifest_sha256
    assert len(artifact) + len(manifest) <= NFL_WP.provenance.budget.disk_bytes == 192 * 1024
    assert PINS.upstream_sha256.hex == "a073049d2e5362d386ce479b5b64b6e2abd58795c723f574eb5e092be20e5ea1"
    assert PINS.booster_sha256.hex == "43275017bbec6335bdb2b50c7ca70673c35ba158ce5db4537d1ddc4141b83e1f"


def test_the_manifest_carries_the_mit_notice_the_authors_and_says_it_s_omni_s_conversion() -> None:
    manifest = json.loads((ASSETS / PINS.manifest).read_text())
    notice = manifest["license"]
    assert notice["spdx"] == "MIT" and notice["authors"] == ["Sebastian Carl", "Ben Baldwin"]
    assert notice["text"].startswith("MIT License\n\nCopyright (c) 2021 Sebastian Carl,Ben Baldwin")
    assert "Permission is hereby granted" in notice["text"] and notice["conversion"].startswith("Omni's conversion")
    assert [feature["name"] for feature in manifest["features"]] == list(PINS.features)
    assert manifest["upstream"]["commit"] == PINS.commit and manifest["base_score"] == 0.5
    assert NFL_WP.provenance.notice == "Copyright (c) 2021 Sebastian Carl,Ben Baldwin"
    assert DataSource.NFLMETA not in NFL_WP.provenance.sources


def test_the_model_loads_after_its_checks() -> None:
    loaded = load(ModelId.NFL_WP_FASTR_2_1_0)
    assert isinstance(loaded, LoadedModel)
    assert loaded.model is ModelId.NFL_WP_FASTR_2_1_0
    assert loaded.artifact_sha256 == PINS.sha256 and loaded.manifest_sha256 == PINS.manifest_sha256


# --- refusals and the fallback ------------------------------------------------------------------------------------


def _copy(tmp_path: Path) -> Path:
    for name in (PINS.file, PINS.manifest):
        shutil.copy(ASSETS / name, tmp_path / name)
    return tmp_path


def _pinned(tmp_path: Path, artifact: bytes, **manifest_changes: Any) -> RegistryEntry:
    """An entry pinning ``artifact`` and a manifest that names it, written into ``tmp_path``."""
    manifest = json.loads((ASSETS / PINS.manifest).read_text())
    manifest["artifact"]["sha256"] = _sha(artifact).hex
    manifest.update(manifest_changes)
    written = json.dumps(manifest).encode()
    (tmp_path / PINS.file).write_bytes(artifact)
    (tmp_path / PINS.manifest).write_bytes(written)
    pins = dataclasses.replace(PINS, sha256=_sha(artifact), size=len(artifact), manifest_sha256=_sha(written))
    return dataclasses.replace(NFL_WP, artifact=pins)


def _refused(entry: RegistryEntry, assets: Path, rules: RulesVersion = RULES) -> LoadRefused:
    result = load_entry(entry, assets=assets, rules=rules)
    assert isinstance(result, LoadRefused)
    return result


def test_a_retired_model_is_never_loaded(tmp_path: Path) -> None:
    retired = dataclasses.replace(NFL_WP, permission=Capability(lifecycle=ModelLifecycle.RETIRED))
    assert _refused(retired, _copy(tmp_path)).reason is Refusal.RETIRED


def test_a_rule_table_the_model_wasn_t_checked_against_is_refused(tmp_path: Path) -> None:
    later = cast(RulesVersion, "omni-rules/2027.1")  # a later table than any the model was checked against
    refused = _refused(NFL_WP, _copy(tmp_path), later)
    assert refused.reason is Refusal.OBSOLETE_RULES and "omni-rules/2026.1" in refused.detail


def test_a_missing_manifest_or_artifact_is_refused(tmp_path: Path) -> None:
    assert _refused(NFL_WP, tmp_path).reason is Refusal.MISSING
    shutil.copy(ASSETS / PINS.manifest, tmp_path / PINS.manifest)
    refused = _refused(NFL_WP, tmp_path)
    assert refused.reason is Refusal.MISSING and PINS.file in refused.detail


def test_an_oversized_file_is_refused_before_it_s_read_whole(tmp_path: Path) -> None:
    _copy(tmp_path)
    (tmp_path / PINS.manifest).write_bytes(b" " * (PINS.max_manifest_bytes + 1))
    assert _refused(NFL_WP, tmp_path).reason is Refusal.OVERSIZE
    _copy(tmp_path)
    (tmp_path / PINS.file).write_bytes(b"\x00" * (PINS.max_bytes + 1))
    refused = _refused(NFL_WP, tmp_path)
    assert refused.reason is Refusal.OVERSIZE and str(PINS.max_bytes) in refused.detail


@pytest.mark.parametrize("name", [PINS.manifest, PINS.file])
def test_a_tampered_file_is_refused_by_its_digest(tmp_path: Path, name: str) -> None:
    _copy(tmp_path)
    data = bytearray((tmp_path / name).read_bytes())
    data[-2] ^= 0x01
    (tmp_path / name).write_bytes(bytes(data))
    refused = _refused(NFL_WP, tmp_path)
    assert refused.reason is Refusal.DIGEST_MISMATCH and name in refused.detail


@pytest.mark.parametrize(
    "changes, said",
    [
        ({"schema": "omni-model-manifest/0"}, "schema"),
        ({"model": "wp-fastr-2.0.0"}, "model"),
        ({"features": [{"name": "home"}]}, "features"),
        ({"upstream": {"commit": "0" * 40, "booster_sha256": PINS.booster_sha256.hex}}, "commit"),
        ({"upstream": {"commit": PINS.commit, "booster_sha256": "0" * 64}}, "booster"),
        ({"artifact": {"sha256": "0" * 64, "format": FLAT_FORMAT}}, "artifact"),
        ({"artifact": {"sha256": PINS.sha256.hex, "format": "omni-xgb-flat/2"}}, "format"),
    ],
)
def test_a_manifest_that_disagrees_with_its_entry_is_refused(
    tmp_path: Path, changes: dict[str, Any], said: str
) -> None:
    artifact = (ASSETS / PINS.file).read_bytes()
    entry = _pinned(tmp_path, artifact)
    manifest = json.loads((tmp_path / PINS.manifest).read_text())
    manifest.update(changes)
    written = json.dumps(manifest).encode()
    (tmp_path / PINS.manifest).write_bytes(written)
    entry = dataclasses.replace(entry, artifact=dataclasses.replace(entry.artifact, manifest_sha256=_sha(written)))
    refused = _refused(entry, tmp_path)
    assert refused.reason is Refusal.SCHEMA_MISMATCH and said in refused.detail


@pytest.mark.parametrize("written", [b"not json", b"{}", b"[]"])
def test_an_unreadable_manifest_is_refused(tmp_path: Path, written: bytes) -> None:
    _copy(tmp_path)
    (tmp_path / PINS.manifest).write_bytes(written)
    entry = dataclasses.replace(NFL_WP, artifact=dataclasses.replace(PINS, manifest_sha256=_sha(written)))
    refused = _refused(entry, tmp_path)
    assert refused.reason is Refusal.SCHEMA_MISMATCH and "unreadable manifest" in refused.detail


def test_a_malformed_forest_is_refused_even_when_its_digest_is_pinned(tmp_path: Path) -> None:
    artifact = (ASSETS / PINS.file).read_bytes()[:-10]
    refused = _refused(_pinned(tmp_path, artifact), tmp_path)
    assert refused.reason is Refusal.MALFORMED and "the shape packs into" in refused.detail


def test_a_forest_that_misses_a_pinned_row_is_refused(tmp_path: Path) -> None:
    entry = dataclasses.replace(
        NFL_WP, artifact=dataclasses.replace(PINS, checks=(ParityCheck(PINS.checks[0].inputs, 0.25),))
    )
    refused = _refused(entry, _copy(tmp_path))
    assert refused.reason is Refusal.PARITY_MISMATCH and "not 0.25" in refused.detail


def test_a_pinned_row_the_evaluator_refuses_is_a_parity_failure(tmp_path: Path) -> None:
    row = (float("nan"),) + PINS.checks[0].inputs[1:]
    entry = dataclasses.replace(NFL_WP, artifact=dataclasses.replace(PINS, checks=(ParityCheck(row, 0.5),)))
    refused = _refused(entry, _copy(tmp_path))
    assert refused.reason is Refusal.PARITY_MISMATCH and "isn't a finite float32" in refused.detail


def test_a_refusal_says_which_model_why_and_that_the_board_keeps_its_proxy() -> None:
    refused = LoadRefused(model=ModelId.NFL_WP_FASTR_2_1_0, reason=Refusal.MISSING, detail="x.bin: gone")
    assert str(refused) == "model wp-fastr-2.1.0 not loaded (missing: x.bin: gone); the board keeps its proxy"


# --- an entry refuses what can't be ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "build, message",
    [
        (lambda: dataclasses.replace(NFL_WP.identity, seasons=(2026, 2025)), "runs forward"),
        (lambda: dataclasses.replace(NFL_WP.identity, stages=frozenset()), "at least one stage"),
        (lambda: dataclasses.replace(PINS, features=PINS.features[:-1]), "each of its features"),
        (lambda: dataclasses.replace(PINS, size=PINS.max_bytes + 1), "its own size limit"),
        (lambda: dataclasses.replace(PINS, checks=()), "at least one full row"),
        (lambda: dataclasses.replace(PINS, checks=(ParityCheck((0.0,), 0.5),)), "at least one full row"),
        (
            lambda: dataclasses.replace(NFL_WP.provenance, sources=frozenset({DataSource.NFLMETA})),
            "can't rest on nflmeta",
        ),
        (
            lambda: dataclasses.replace(NFL_WP, artifact=dataclasses.replace(PINS, max_bytes=190 * 1024)),
            "disk budget",
        ),
        (
            lambda: dataclasses.replace(
                NFL_WP, provenance=dataclasses.replace(NFL_WP.provenance, rollback=ModelId.NFL_WP_FASTR_2_1_0)
            ),
            "roll back to itself",
        ),
    ],
)
def test_a_registry_entry_refuses_what_can_t_be(build: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        build()


# --- permissions ----------------------------------------------------------------------------------------------


def test_a_capability_reads_its_lifecycle_and_grants_in_a_fixed_order() -> None:
    shadow = Capability(lifecycle=ModelLifecycle.SHADOW, grants=frozenset({ModelUse.TD_REFERENCE}))
    assert str(shadow) == "shadow:td-ref"
    approved = Capability(lifecycle=ModelLifecycle.APPROVED, grants=frozenset(ModelUse))
    assert str(approved) == "approved:rotation,td-ref,promotion,display"
    grant = shadow.grant(ModelId.NFL_WP_FASTR_2_1_0, ModelUse.TD_REFERENCE)
    assert grant == UseGrant(
        model=ModelId.NFL_WP_FASTR_2_1_0, use=ModelUse.TD_REFERENCE, lifecycle=ModelLifecycle.SHADOW
    )
    assert not grant.permits(model=ModelId.NFL_WP_FASTR_2_1_0, use=ModelUse.TD_REFERENCE)  # shadow traces only
    assert shadow.grant(ModelId.NFL_WP_FASTR_2_1_0, ModelUse.BASE_ROTATION) is None


@pytest.mark.parametrize("lifecycle", [ModelLifecycle.CANDIDATE, ModelLifecycle.RETIRED])
def test_a_candidate_or_retired_model_grants_nothing(lifecycle: ModelLifecycle) -> None:
    with pytest.raises(ValueError, match="has no grants"):
        Capability(lifecycle=lifecycle, grants=frozenset({ModelUse.BASE_ROTATION}))
    with pytest.raises(ValueError, match="only a model in shadow or approved grants a use"):
        UseGrant(model=ModelId.NFL_WP_FASTR_2_1_0, use=ModelUse.BASE_ROTATION, lifecycle=lifecycle)


def test_a_digest_is_64_lowercase_hex_characters() -> None:
    digest = Sha256("ab" * 32)
    assert digest.short == "abababababab" and str(digest) == "ab" * 32
    for bad in ("AB" * 32, "ab" * 31, "zz" * 32):
        with pytest.raises(ValueError, match="64 lowercase hex"):
            Sha256(bad)


def test_the_manifest_schema_is_named() -> None:
    assert json.loads((ASSETS / PINS.manifest).read_text())["schema"] == MANIFEST_SCHEMA
