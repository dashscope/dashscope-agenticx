# -*- coding: utf-8 -*-
"""A01/F6 DeliveryManifest: profile capability denials, single source of
truth, verified host ports, vendor authorization and immutable artifact
digest binding."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib

import pytest

from dashscope_agenticx_platform.deploy import (
    DeployRejected,
    bind_artifacts,
    deploy_schema_errors,
    guard_host_replaceable_ports,
    guard_vendor_call,
    validate_delivery_manifest,
    verify_artifact_digest,
)


def _d(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


@pytest.mark.parametrize(
    "profile",
    [
        "customer_sidecar",
        "customer_embedded",
        "reference_full",
        "local_sdk_compat",
    ],
)
def test_factory_schema_valid(make_delivery, profile):
    manifest = make_delivery(profile)
    assert deploy_schema_errors("DeliveryManifest", manifest, "M0-B") == []
    assert validate_delivery_manifest(manifest).valid


def test_schema_invalid_rejected(make_delivery):
    manifest = make_delivery()
    del manifest["version_marker"]
    result = validate_delivery_manifest(manifest)
    assert not result.valid
    assert result.reason == "schema_invalid"
    assert result.errors


def test_sdk_compat_enterprise_claim_without_backend(make_delivery):
    manifest = make_delivery(
        "local_sdk_compat",
        required_services=["task", "auth"],
        capability_denials=[],
    )
    result = validate_delivery_manifest(manifest)
    assert result.reason == "enterprise_claim_without_backend"


def test_sdk_compat_denials_express_gap(make_delivery):
    manifest = make_delivery(
        "local_sdk_compat",
        required_services=["task"],
        capability_denials=[
            {"capability": "enterprise_task", "reason": "no task backend"},
        ],
    )
    assert validate_delivery_manifest(manifest).valid


def test_sdk_compat_partial_denial_still_rejected(make_delivery):
    manifest = make_delivery(
        "local_sdk_compat",
        required_services=["task", "audit"],
        capability_denials=[
            {"capability": "enterprise_task", "reason": "no task backend"},
        ],
    )
    result = validate_delivery_manifest(manifest)
    assert result.reason == "enterprise_claim_without_backend"


def test_reference_full_missing_governance_service(make_delivery):
    manifest = make_delivery(required_services=["task", "auth", "audit"])
    result = validate_delivery_manifest(manifest)
    assert result.reason == "reference_full_missing_service"


def test_duplicate_component_rejected(make_delivery):
    manifest = make_delivery()
    manifest["required_components"].append(
        {"component_ref": "api", "version_range": "==1.1.0"},
    )
    result = validate_delivery_manifest(manifest)
    assert result.reason == "duplicate_component"


def test_second_agent_loop_rejected(make_delivery):
    manifest = make_delivery()
    manifest["required_components"].append(
        {"component_ref": "agent-loop-shadow", "version_range": "==1.1.0"},
    )
    result = validate_delivery_manifest(manifest)
    assert result.reason == "second_agent_loop"


def test_empty_artifact_digests_rejected(make_delivery):
    manifest = make_delivery(artifact_digests={})
    result = validate_delivery_manifest(manifest)
    assert result.reason == "artifact_digests_required"


def test_bind_artifacts_pins_all_kinds(make_delivery):
    manifest = make_delivery()
    digests = {
        kind: _d(f"bound-{kind}")
        for kind in ("image", "package", "schema", "config")
    }
    bound = bind_artifacts(manifest, digests)
    assert bound["artifact_digests"] == digests
    assert manifest["artifact_digests"] != digests  # input untouched
    assert deploy_schema_errors("DeliveryManifest", bound, "M0-B") == []


def test_bind_artifacts_missing_kind(make_delivery):
    with pytest.raises(DeployRejected) as exc:
        bind_artifacts(make_delivery(), {"image": _d("image")})
    assert exc.value.reason == "artifact_digest_missing"


@pytest.mark.parametrize("bad", ["latest", "sha256:abc", "sha256:" + "g" * 64])
def test_bind_artifacts_unpinned_digest(make_delivery, bad):
    digests = {
        kind: _d(kind) for kind in ("image", "package", "schema", "config")
    }
    digests["image"] = bad
    with pytest.raises(DeployRejected) as exc:
        bind_artifacts(make_delivery(), digests)
    assert exc.value.reason == "artifact_digest_not_pinned"


def test_verify_artifact_digest_match():
    assert verify_artifact_digest(_d("img"), _d("img")) is True


def test_verify_artifact_digest_mismatch():
    with pytest.raises(DeployRejected) as exc:
        verify_artifact_digest(_d("img"), _d("other"))
    assert exc.value.reason == "artifact_digest_mismatch"


def test_verify_artifact_digest_unpinned():
    with pytest.raises(DeployRejected) as exc:
        verify_artifact_digest("latest", _d("img"))
    assert exc.value.reason == "artifact_digest_not_pinned"


def test_host_port_requires_same_contract_verification(make_delivery):
    manifest = make_delivery(host_replaceable_ports=["sso", "audit-sink"])
    verified = {
        "sso": {"verified": True, "contract_ref": "HostIntegrationContract"},
        "audit-sink": {
            "verified": True,
            "contract_ref": "HostIntegrationContract",
        },
    }
    guard_host_replaceable_ports(manifest, verified)
    with pytest.raises(DeployRejected) as exc:
        guard_host_replaceable_ports(manifest, {"sso": verified["sso"]})
    assert exc.value.reason == "host_port_not_verified"


def test_host_port_unverified_flag_rejected(make_delivery):
    manifest = make_delivery(host_replaceable_ports=["sso"])
    with pytest.raises(DeployRejected) as exc:
        guard_host_replaceable_ports(
            manifest,
            {"sso": {"verified": False, "contract_ref": "x"}},
        )
    assert exc.value.reason == "host_port_not_verified"


def test_vendor_call_authorized_stays_in_customer_domain(make_delivery):
    guard_vendor_call(
        make_delivery(),
        "aliyun-arms",
        authorized=True,
        model_data_leaves_customer_domain=False,
    )


def test_vendor_call_not_declared(make_delivery):
    with pytest.raises(DeployRejected) as exc:
        guard_vendor_call(make_delivery(), "unknown-vendor", authorized=True)
    assert exc.value.reason == "vendor_not_declared"


def test_vendor_call_unauthorized(make_delivery):
    with pytest.raises(DeployRejected) as exc:
        guard_vendor_call(make_delivery(), "aliyun-sls", authorized=False)
    assert exc.value.reason == "vendor_call_unauthorized"


def test_vendor_call_model_data_egress_rejected(make_delivery):
    with pytest.raises(DeployRejected) as exc:
        guard_vendor_call(
            make_delivery(),
            "aliyun-arms",
            authorized=True,
            model_data_leaves_customer_domain=True,
        )
    assert exc.value.reason == "model_data_left_customer_domain"
