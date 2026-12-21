# -*- coding: utf-8 -*-
"""Shared fixtures for M9 deploy tests (infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib

import pytest

_TS = "2026-12-16T00:00:00Z"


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
def make_delivery(scope):
    """Build a schema-valid DeliveryManifest for any profile."""

    def _make(profile: str = "reference_full", **overrides) -> dict:
        denials = []
        services = ["task", "auth", "audit", "recovery"]
        if profile == "local_sdk_compat":
            services = ["model-gateway"]
            denials = [
                {"capability": f"enterprise_{s}", "reason": "no backend"}
                for s in ("task", "auth", "audit", "recovery")
            ]
        manifest = {
            "schema_version": 1,
            "contract_id": "DeliveryManifest",
            "scope": dict(scope),
            "delivery_id": "del-1",
            "profile": profile,
            "required_components": [
                {"component_ref": "agent-loop", "version_range": "==1.1.0"},
                {"component_ref": "api", "version_range": "==1.1.0"},
                {"component_ref": "worker", "version_range": "==1.1.0"},
            ],
            "required_services": services,
            "required_stores": ["platform-db", "object-store"],
            "host_replaceable_ports": [],
            "optional_management_web": profile == "reference_full",
            "optional_vendor_dependencies": ["aliyun-arms", "aliyun-sls"],
            "capability_denials": denials,
            "artifact_digests": {
                kind: digest_for(kind)
                for kind in ("image", "package", "schema", "config")
            },
            "version_marker": "v1.1.0",
        }
        manifest.update(overrides)
        return manifest

    return _make


@pytest.fixture
def make_recovery(scope):
    """Build a schema-valid RecoveryManifest for any lifecycle state."""

    def _make(state: str = "RECOVERY_LOCKED", **overrides) -> dict:
        normal = state == "NORMAL"
        manifest = {
            "schema_version": 1,
            "contract_id": "RecoveryManifest",
            "scope": dict(scope),
            "manifest_id": "rec-1",
            "recovery_authority_ref": "kms://recovery-authority-1",
            "deployment_recovery_generation": 7,
            "previous_generation": 6,
            "recovery_signature_ref": {
                "ref": "obj://trust/rotated-signing-7",
                "digest": digest_for("sig-7"),
            },
            "trust_material_rotation_ref": "rotation://record-7",
            "state": state,
            "startup_verification": {
                "verified": normal,
                "generation_match": normal,
                "signature_verified": normal,
                "verified_at": _TS if normal else None,
            },
            "db_recovery_point": {
                "db_point_ref": "db://platform/point-42",
                "object_version": 42,
                "content_digest": digest_for("db-42"),
                "retention_ref": "retention://30d",
                "captured_at": _TS,
            },
            "object_store_refs": [
                {
                    "ref": "obj://protected/ledger-1",
                    "digest": digest_for("ledger-1"),
                },
            ],
            "retention_policy_ref": "retention://policy-1",
            "external_receipt_inventory": [
                {
                    "operation_id": "op-1",
                    "original_operation_ref": "biz://op-1",
                    "receipt_ref": "biz://receipt-1",
                    "receipt_status": "FOUND",
                    "execution_ref": "exec-1",
                },
            ],
            "original_operation_missing_exit": "MANUAL_RECONCILIATION",
            "reconciliation_identity_ref": "ram://recovery-inventory",
            "auto_cross_domain_resume": False,
            "authorization_resynced": normal,
            "budget_cursor_reconciled": normal,
            "scheduling_open": normal,
            "admin_signout": {
                "signed_out": normal,
                "admin_actor_ref": "admin-1" if normal else None,
                "signout_ref": "signout://1" if normal else None,
                "signed_out_at": _TS if normal else None,
            },
            "gap_report_ref": (
                "gap://report-1" if state == "RECOVERY_FAILED" else None
            ),
            "created_at": _TS,
            "updated_at": _TS,
        }
        manifest.update(overrides)
        return manifest

    return _make


@pytest.fixture
def artifacts() -> dict:
    """Immutable artifact digests for compose/template binding."""
    return {
        "images": {
            component: digest_for(f"image-{component}")
            for component in ("api", "worker", "web")
        },
        "package": digest_for("package"),
        "schema": digest_for("schema"),
        "config": digest_for("config"),
    }
