# -*- coding: utf-8 -*-
"""T08 external identity / delegated-read enforcement tests (M3-A)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.gateway import (
    ExternalIdentityEnforcer,
    IdentityDenied,
)


def _profile(**kw) -> dict:
    base = {
        "admin_fallback": False,
        "status": "active",
        "delegation_verified": True,
        "source_acl_enforced": True,
    }
    base.update(kw)
    return base


def _binding(**kw) -> dict:
    base = {
        "status": "active",
        "auth_mode": "delegated_user",
        "allowed_operations": ["read"],
        "allowed_resource_scope": ["obj-1"],
        "allowed_purposes": ["business"],
    }
    base.update(kw)
    return base


def _authorize(profile=None, binding=None, **kw):
    args = {"action": "read", "purpose": "business"}
    args.update(kw)
    return ExternalIdentityEnforcer().authorize(
        _profile() if profile is None else profile,
        _binding() if binding is None else binding,
        **args,
    )


def test_authorize_positive():
    assert _authorize()


def test_admin_fallback_forbidden():
    with pytest.raises(IdentityDenied):
        _authorize(profile=_profile(admin_fallback=True))


def test_inactive_profile_rejected():
    with pytest.raises(IdentityDenied):
        _authorize(profile=_profile(status="stale"))


def test_inactive_connection_rejected():
    with pytest.raises(IdentityDenied):
        _authorize(binding=_binding(status="suspended"))


def test_stale_evidence_rejected():
    with pytest.raises(IdentityDenied):
        _authorize(evidence_fresh=False)


def test_unverified_delegation_rejected():
    with pytest.raises(IdentityDenied):
        _authorize(profile=_profile(delegation_verified=False))


def test_service_scoped_unknown_acl_rejected():
    with pytest.raises(IdentityDenied):
        _authorize(
            profile=_profile(source_acl_enforced=False),
            binding=_binding(auth_mode="service_scoped"),
        )


def test_authorized_proxy_unknown_acl_rejected():
    with pytest.raises(IdentityDenied):
        _authorize(
            profile=_profile(source_acl_enforced=False),
            binding=_binding(auth_mode="authorized_proxy"),
        )


def test_action_not_whitelisted_rejected():
    with pytest.raises(IdentityDenied):
        _authorize(action="delete")


def test_low_privilege_cannot_widen_scope():
    with pytest.raises(IdentityDenied):
        _authorize(requested_scope=["obj-1", "obj-2"])


def test_purpose_not_allowed_rejected():
    with pytest.raises(IdentityDenied):
        _authorize(purpose="marketing")
