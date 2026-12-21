# -*- coding: utf-8 -*-
"""SEC04 EgressGuard release tests (M3-A, infra-free)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.gateway import EgressBlocked, EgressGuard


def _release(guard, binding, env, **kw):
    args = {"destination_ref": "dest-1", "verified": True}
    args.update(kw)
    return guard.release(binding, env, **args)


def test_release_positive(authority, egress_binding, envelope):
    guard = EgressGuard(authority)
    assert _release(guard, egress_binding(), envelope())


def test_direct_send_blocked(authority, egress_binding, envelope):
    guard = EgressGuard(authority)
    with pytest.raises(EgressBlocked):
        _release(guard, egress_binding(), envelope(), direct_send=True)


def test_binding_direct_send_allowed_blocked(
    authority,
    egress_binding,
    envelope,
):
    guard = EgressGuard(authority)
    binding = egress_binding(direct_send_allowed=True)
    with pytest.raises(EgressBlocked):
        _release(guard, binding, envelope())


def test_stale_epoch_blocked(authority, egress_binding, envelope, scope):
    guard = EgressGuard(authority)
    binding = egress_binding()
    authority.revoke(scope)
    with pytest.raises(EgressBlocked):
        _release(guard, binding, envelope())


def test_cross_scope_envelope_blocked(authority, egress_binding, envelope):
    guard = EgressGuard(authority)
    other = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-1",
    }
    with pytest.raises(EgressBlocked):
        _release(guard, egress_binding(), envelope(scope=other))


def test_envelope_issued_before_revocation_blocked(
    authority,
    egress_binding,
    envelope,
    scope,
):
    guard = EgressGuard(authority)
    env = envelope()
    authority.revoke(scope)
    binding = egress_binding(revocation_epoch=1)
    with pytest.raises(EgressBlocked):
        _release(guard, binding, env)


def test_destination_not_allowlisted(authority, egress_binding, envelope):
    guard = EgressGuard(authority)
    with pytest.raises(EgressBlocked):
        _release(
            guard,
            egress_binding(),
            envelope(),
            destination_ref="dest-evil",
        )


def test_classification_not_releasable(authority, egress_binding, envelope):
    guard = EgressGuard(authority)
    env = envelope(classification="restricted")
    with pytest.raises(EgressBlocked):
        _release(guard, egress_binding(), env)


def test_envelope_does_not_permit_binding(authority, egress_binding, envelope):
    guard = EgressGuard(authority)
    env = envelope(allowed_egress_binding_refs=["egress-other"])
    with pytest.raises(EgressBlocked):
        _release(guard, egress_binding(), env)


def test_unverified_content_blocked(authority, egress_binding, envelope):
    guard = EgressGuard(authority)
    with pytest.raises(EgressBlocked):
        _release(guard, egress_binding(), envelope(), verified=False)


def test_audit_fail_closed(authority, egress_binding, envelope):
    guard = EgressGuard(authority)
    with pytest.raises(EgressBlocked):
        _release(
            guard,
            egress_binding(),
            envelope(),
            audit_sink=lambda _: False,
        )
