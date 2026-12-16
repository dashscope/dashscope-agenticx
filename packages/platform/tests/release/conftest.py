# -*- coding: utf-8 -*-
"""Shared fixtures for M10 release-readiness tests (infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib

import pytest

_TS = "2026-12-16T00:00:00Z"
_KINDS = ("image", "package", "schema", "config")
_MILESTONES = tuple(f"M{i}" for i in range(11))


def digest_for(label: str) -> str:
    """A pinned sha256 ContentDigest derived from a stable label."""
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def make_build_manifest():
    """Build the R01 Core/Platform/Web/Experts component declarations."""

    def _make(**overrides) -> list:
        versions = {
            "core": "1.0.2",
            "platform": "1.1.0.dev0",
            "web": "1.1.0.dev0",
            "experts": "1.0.2",
        }
        components = [
            {
                "component": name,
                "version": versions[name],
                "artifact_ref": f"dist://{name}-1.1.0-rc.whl",
                "artifact_digest": digest_for(f"artifact-{name}"),
                "install_source": "built_artifact",
            }
            for name in ("core", "platform", "web", "experts")
        ]
        for component in components:
            component.update(overrides.get(component["component"], {}))
        return components

    return _make


@pytest.fixture
def make_interfaces():
    """A frozen public interface surface (id/version/signature digest)."""

    def _make(*names: str) -> list:
        return [
            {
                "id": name,
                "version": "1.0.2",
                "signature_digest": digest_for(f"iface-{name}"),
            }
            for name in (names or ("sdk.run_once", "sdk.load_config"))
        ]

    return _make


@pytest.fixture
def make_release_candidate():
    """An R06 final candidate with M0..M10 evidence + matching digests."""

    def _make(**overrides) -> dict:
        digests = {kind: digest_for(f"candidate-{kind}") for kind in _KINDS}
        candidate = {
            "required_milestones": list(_MILESTONES),
            "evidence": {
                m: {"evidence_ref": f"evidence://{m}/acceptance"}
                for m in _MILESTONES
            },
            "acceptance_artifacts": dict(digests),
            "final_candidate": dict(digests),
        }
        candidate.update(overrides)
        return candidate

    return _make


@pytest.fixture
def declaration() -> dict:
    """A complete bounded maintenance-window declaration."""
    return {
        "window_minutes": 120,
        "rpo": "15m",
        "rto": "60m",
        "human_owner_ref": "oncall://release-owner",
    }


@pytest.fixture
def make_delivery(scope):
    """A schema-valid M0-B DeliveryManifest (mirrors tests/deploy)."""

    def _make(**overrides) -> dict:
        manifest = {
            "schema_version": 1,
            "contract_id": "DeliveryManifest",
            "scope": dict(scope),
            "delivery_id": "del-1",
            "profile": "reference_full",
            "required_components": [
                {"component_ref": "agent-loop", "version_range": "==1.1.0"},
                {"component_ref": "api", "version_range": "==1.1.0"},
                {"component_ref": "worker", "version_range": "==1.1.0"},
            ],
            "required_services": ["task", "auth", "audit", "recovery"],
            "required_stores": ["platform-db", "object-store"],
            "host_replaceable_ports": [],
            "optional_management_web": True,
            "optional_vendor_dependencies": ["aliyun-arms", "aliyun-sls"],
            "capability_denials": [],
            "artifact_digests": {kind: digest_for(kind) for kind in _KINDS},
            "version_marker": "v1.1.0",
        }
        manifest.update(overrides)
        return manifest

    return _make
