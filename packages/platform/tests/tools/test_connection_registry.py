# -*- coding: utf-8 -*-
"""T03 scope-isolated connection binding tests (M3-A, credential refs only)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.tools import (
    ConnectionRegistry,
    ConnectionRejected,
)


def _binding(scope, **kw) -> dict:
    base = {
        "scope": dict(scope),
        "binding_id": "bind-1",
        "credential_ref": "vault://cred-1",
        "endpoint_ref": "https://crm.internal",
    }
    base.update(kw)
    return base


def test_bind_credential_ref_only(scope):
    registry = ConnectionRegistry()
    record = registry.bind(_binding(scope))
    assert record["credential_ref"] == "vault://cred-1"
    assert record["requires_reapproval"] is False


def test_credential_value_rejected(scope):
    registry = ConnectionRegistry()
    with pytest.raises(ConnectionRejected):
        registry.bind(_binding(scope, credential_value="plaintext-secret"))


def test_secret_field_rejected(scope):
    registry = ConnectionRegistry()
    with pytest.raises(ConnectionRejected):
        registry.bind(_binding(scope, secret="plaintext-secret"))


def test_cross_tenant_get_rejected(scope):
    registry = ConnectionRegistry()
    registry.bind(_binding(scope))
    other = dict(scope, tenant_id="t-2")
    with pytest.raises(ConnectionRejected):
        registry.get(other, "bind-1")


def test_resolve_returns_ref_not_value(scope):
    registry = ConnectionRegistry()
    registry.bind(_binding(scope))
    assert registry.resolve_credential_ref(scope, "bind-1") == "vault://cred-1"


def test_endpoint_change_bumps_revision_and_reapproval(scope):
    registry = ConnectionRegistry()
    registry.bind(_binding(scope))
    record = registry.change_endpoint(
        scope,
        "bind-1",
        "https://crm-new.internal",
    )
    assert record["revision"] == 1
    assert record["requires_reapproval"] is True


def test_suspend_and_revoke_status(scope):
    registry = ConnectionRegistry()
    registry.bind(_binding(scope))
    assert (
        registry.set_status(scope, "bind-1", "suspended")["status"]
        == "suspended"
    )
    assert (
        registry.set_status(scope, "bind-1", "revoked")["status"] == "revoked"
    )
