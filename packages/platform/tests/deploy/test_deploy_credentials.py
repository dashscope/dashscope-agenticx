# -*- coding: utf-8 -*-
"""A03 credential adapter guards: no long-term full-permission key, secrets
never in artifacts/logs, short-lived scoped STS/RRSA, tenant binding and
independent recovery trust rotation."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.deploy import (
    DeployRejected,
    guard_credential,
    guard_credential_generation,
    guard_trust_rotation,
    redact_credential,
)
from dashscope_agenticx_platform.identity.stores import ScopeViolation

_NOW = "2026-12-16T00:00:00Z"
_SCOPE = {
    "deployment_id": "dep-1",
    "tenant_id": "t-1",
    "workspace_id": "ws-1",
}
_FAKE_AK = "LTAI5tFakeAkForTestsOnly"


def _cred(**overrides) -> dict:
    credential = {
        "mode": "sts",
        "credential_id": "cred-1",
        "scope": dict(_SCOPE),
        "expires_at": "2026-12-16T01:00:00Z",
        "policy": {
            "actions": ["oss:GetObject"],
            "resources": ["acs:oss:*:*:bucket/prefix/*"],
        },
        "long_term": False,
        "inline_material": None,
        "secret_ref": "kms://secret/cred-1",
        "deployment_recovery_generation": 7,
    }
    credential.update(overrides)
    return credential


def _guard(credential, **kwargs):
    return guard_credential(credential, now=_NOW, **kwargs)


@pytest.mark.parametrize("mode", ["sts", "rrsa"])
def test_short_lived_scoped_modes_pass(mode):
    _guard(_cred(mode=mode))


def test_kms_mode_requires_reference():
    _guard(_cred(mode="kms"))
    with pytest.raises(DeployRejected) as exc:
        _guard(_cred(mode="kms", secret_ref="vault://other"))
    assert exc.value.reason == "kms_secret_ref_required"


def test_scoped_long_term_ram_allowed():
    _guard(_cred(mode="ram", long_term=True, expires_at=None))


def test_long_term_full_permission_flag_rejected():
    with pytest.raises(DeployRejected) as exc:
        _guard(
            _cred(
                mode="ram",
                long_term=True,
                expires_at=None,
                policy={"full_permission": True},
            ),
        )
    assert exc.value.reason == "long_term_full_permission_key"


def test_long_term_wildcard_policy_rejected():
    with pytest.raises(DeployRejected) as exc:
        _guard(
            _cred(
                mode="ram",
                long_term=True,
                expires_at=None,
                policy={"actions": ["*"], "resources": ["*"]},
            ),
        )
    assert exc.value.reason == "long_term_full_permission_key"


def test_short_lived_full_policy_still_not_minimal():
    with pytest.raises(DeployRejected) as exc:
        _guard(_cred(policy={"actions": ["*"], "resources": ["*"]}))
    assert exc.value.reason == "policy_not_minimal"


def test_inline_material_rejected():
    with pytest.raises(DeployRejected) as exc:
        _guard(_cred(inline_material="secret-value"))
    assert exc.value.reason == "secret_in_artifact"


def test_embedded_access_key_rejected():
    with pytest.raises(DeployRejected) as exc:
        _guard(_cred(secret_ref=_FAKE_AK))
    assert exc.value.reason == "secret_in_artifact"


def test_sts_requires_expiry():
    with pytest.raises(DeployRejected) as exc:
        _guard(_cred(expires_at=None))
    assert exc.value.reason == "short_lived_credential_requires_expiry"


def test_expired_credential_rejected():
    with pytest.raises(DeployRejected) as exc:
        _guard(_cred(expires_at=_NOW))
    assert exc.value.reason == "credential_expired"


def test_unknown_mode_rejected():
    with pytest.raises(DeployRejected) as exc:
        _guard(_cred(mode="static-ak"))
    assert exc.value.reason == "unsupported_credential_mode"


def test_missing_scope_rejected():
    with pytest.raises(DeployRejected) as exc:
        _guard(_cred(scope=None))
    assert exc.value.reason == "credential_scope_required"


def test_cross_tenant_use_denied():
    other = {**_SCOPE, "tenant_id": "t-2"}
    with pytest.raises(ScopeViolation):
        _guard(_cred(), acting_scope=other)


def test_same_tenant_binding_passes():
    _guard(_cred(), acting_scope=dict(_SCOPE))


def test_redact_credential_never_mutates_input():
    credential = _cred(secret_ref=_FAKE_AK)
    cleaned = redact_credential(credential)
    assert _FAKE_AK not in str(cleaned)
    assert "[REDACTED]" in str(cleaned)
    assert credential["secret_ref"] == _FAKE_AK


def test_credential_generation_match():
    guard_credential_generation(_cred(), 7)


@pytest.mark.parametrize("generation", [6, 8, None])
def test_stale_credential_generation_cannot_revive(generation):
    with pytest.raises(DeployRejected) as exc:
        guard_credential_generation(_cred(), generation)
    assert exc.value.reason == "stale_credential_generation"


def test_trust_rotation_increasing():
    guard_trust_rotation(
        6,
        7,
        rotation_record_ref="rotation://record-7",
        signature_ref="obj://trust/rotated-signing-7",
    )


def test_trust_rotation_first_activation():
    guard_trust_rotation(
        None,
        0,
        rotation_record_ref="rotation://record-0",
        signature_ref="obj://trust/rotated-signing-0",
    )


@pytest.mark.parametrize("new", [6, 5])
def test_trust_rotation_must_increase(new):
    with pytest.raises(DeployRejected) as exc:
        guard_trust_rotation(
            6,
            new,
            rotation_record_ref="rotation://record",
            signature_ref="obj://trust/signing",
        )
    assert exc.value.reason == "generation_not_increasing"


def test_trust_rotation_requires_record():
    with pytest.raises(DeployRejected) as exc:
        guard_trust_rotation(
            6,
            7,
            rotation_record_ref=None,
            signature_ref="obj://trust/signing",
        )
    assert exc.value.reason == "rotation_record_required"


def test_trust_rotation_requires_signature_ref():
    with pytest.raises(DeployRejected) as exc:
        guard_trust_rotation(
            6,
            7,
            rotation_record_ref="rotation://record",
            signature_ref=None,
        )
    assert exc.value.reason == "signature_ref_required"
