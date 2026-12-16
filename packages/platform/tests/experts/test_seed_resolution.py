# -*- coding: utf-8 -*-
"""E00a controlled seed resolution: fail-closed rejection, fixed seed content,
no workspace override, never PUBLISHED, read-only (no execution/publication).
"""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest
from dashscope_agenticx_platform.experts import (
    ControlledSeedCatalog,
    SeedResolver,
    default_reference_catalog,
)

DIGEST = (
    "sha256:fedcba9876543210fedcba9876543210"
    "fedcba9876543210fedcba9876543210"
)
OTHER_DIGEST = "sha256:" + "ab" * 32


def _seed_ref(**overrides) -> dict:
    ref = {
        "schema_version": 1,
        "contract_id": "ExpertExecutionRef",
        "scope": {
            "deployment_id": "dep-1",
            "tenant_id": "t-1",
            "workspace_id": "ws-1",
        },
        "expert_id": "expert-seed-crm",
        "expert_version": "0.1.0",
        "expert_digest": DIGEST,
        "artifact_ref": {
            "ref": "obj://artifacts/expert-seed-crm-0.1.0",
            "digest": DIGEST,
        },
        "compatibility": {
            "runtime_version_range": ">=1.1.0,<2.0.0",
            "python_range": ">=3.10,<3.14",
        },
        "build_ref": "build://plans/bp-0001",
        "seed": True,
        "status": "SEEDED",
    }
    ref.update(overrides)
    return ref


@pytest.fixture
def resolver() -> SeedResolver:
    return SeedResolver(
        default_reference_catalog(),
        runtime_version="1.1.0",
        python_version="3.13.3",
    )


def test_resolves_controlled_seed(resolver):
    result = resolver.resolve(_seed_ref())
    assert result.resolved
    assert result.status == "RESOLVED"
    assert result.ref["status"] == "RESOLVED"
    assert result.seed is not None
    assert result.seed.system_prompt.startswith("You are the AgenticX seeded")


def test_resolution_is_read_only(resolver):
    ref = _seed_ref()
    resolver.resolve(ref)
    assert ref["status"] == "SEEDED"  # input not mutated


def test_digest_mismatch_rejected(resolver):
    result = resolver.resolve(_seed_ref(expert_digest=OTHER_DIGEST))
    assert result.status == "REJECTED"
    assert result.reason == "digest_mismatch"


def test_artifact_mismatch_rejected(resolver):
    result = resolver.resolve(
        _seed_ref(
            artifact_ref={
                "ref": "obj://artifacts/tampered",
                "digest": DIGEST,
            },
        ),
    )
    assert result.status == "REJECTED"
    assert result.reason == "artifact_mismatch"


def test_unknown_seed_rejected(resolver):
    result = resolver.resolve(_seed_ref(expert_id="expert-unknown"))
    assert result.status == "REJECTED"
    assert result.reason == "unknown_seed"


def test_non_seed_rejected(resolver):
    result = resolver.resolve(_seed_ref(seed=False))
    assert result.status == "REJECTED"
    assert result.reason == "not_a_controlled_seed"


def test_already_rejected_rejected(resolver):
    result = resolver.resolve(_seed_ref(status="REJECTED"))
    assert result.status == "REJECTED"
    assert result.reason == "already_rejected"


def test_incompatible_runtime_rejected():
    resolver = SeedResolver(
        default_reference_catalog(),
        runtime_version="2.5.0",
        python_version="3.13.3",
    )
    result = resolver.resolve(_seed_ref())
    assert result.status == "REJECTED"
    assert result.reason == "incompatible"


def test_incompatible_python_rejected():
    resolver = SeedResolver(
        default_reference_catalog(),
        runtime_version="1.1.0",
        python_version="3.9.0",
    )
    result = resolver.resolve(_seed_ref())
    assert result.status == "REJECTED"
    assert result.reason == "incompatible"


def test_published_fakery_rejected(resolver):
    result = resolver.resolve(_seed_ref(status="PUBLISHED"))
    assert result.status == "REJECTED"
    assert result.reason == "schema_invalid"


def test_plaintext_secret_rejected(resolver):
    result = resolver.resolve(_seed_ref(api_key="sk-plaintext"))
    assert result.status == "REJECTED"
    assert result.reason == "schema_invalid"


def test_seed_content_not_workspace_overridable(resolver):
    # Forged build_ref in the request is ignored; the catalog is the authority.
    result = resolver.resolve(_seed_ref(build_ref="build://forged"))
    assert result.resolved
    assert result.ref["build_ref"] == "build://plans/bp-0001"
    assert result.seed.build_ref == "build://plans/bp-0001"


def test_workspace_cannot_self_author_seed():
    # An empty catalog (no host authoring) rejects even the reference seed.
    resolver = SeedResolver(
        ControlledSeedCatalog(),
        runtime_version="1.1.0",
        python_version="3.13.3",
    )
    result = resolver.resolve(_seed_ref())
    assert result.status == "REJECTED"
    assert result.reason == "unknown_seed"
