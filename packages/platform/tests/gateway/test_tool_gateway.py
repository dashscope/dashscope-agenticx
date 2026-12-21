# -*- coding: utf-8 -*-
"""T06 ToolGateway monotonic guard + rate/output-budget tests (M3-A)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.gateway import (
    ALLOW,
    DENY,
    REQUIRE_APPROVAL,
    OutputBudgetExceeded,
    RateLimited,
    ToolGateway,
    ToolGatewayDenied,
)


def _admit(gw, scope, **kw):
    args = {
        "policy_decision": ALLOW,
        "effect": "read",
        "scope": scope,
        "epoch": 0,
    }
    args.update(kw)
    return gw.admit(**args)


def test_allow_positive(authority, scope):
    assert _admit(ToolGateway(authority), scope) == ALLOW


def test_deny_cannot_be_overridden_by_auto(authority, scope):
    gw = ToolGateway(authority)
    with pytest.raises(ToolGatewayDenied):
        _admit(gw, scope, policy_decision=DENY, auto_approve=True)


def test_unknown_effect_requires_approval(authority, scope):
    gw = ToolGateway(authority)
    assert _admit(gw, scope, effect="unknown") == REQUIRE_APPROVAL


def test_unknown_effect_with_approval_allowed(authority, scope):
    gw = ToolGateway(authority)
    assert _admit(gw, scope, effect="unknown", approval_valid=True) == ALLOW


def test_require_approval_without_approval(authority, scope):
    gw = ToolGateway(authority)
    decision = _admit(gw, scope, policy_decision=REQUIRE_APPROVAL)
    assert decision == REQUIRE_APPROVAL


def test_require_approval_with_approval_allowed(authority, scope):
    gw = ToolGateway(authority)
    decision = _admit(
        gw,
        scope,
        policy_decision=REQUIRE_APPROVAL,
        approval_valid=True,
    )
    assert decision == ALLOW


def test_missing_identity_fail_closed(authority, scope):
    gw = ToolGateway(authority)
    with pytest.raises(ToolGatewayDenied):
        _admit(gw, scope, identity_ok=False)


def test_audit_fail_closed(authority, scope):
    gw = ToolGateway(authority)
    with pytest.raises(ToolGatewayDenied):
        _admit(gw, scope, audit_ok=False)


def test_stale_epoch_fail_closed(authority, scope):
    gw = ToolGateway(authority)
    authority.revoke(scope)
    with pytest.raises(ToolGatewayDenied):
        _admit(gw, scope, epoch=0)


def test_rate_limit_enforced(authority):
    gw = ToolGateway(authority)
    gw.check_rate("tenant:t-1", limit=2)
    gw.check_rate("tenant:t-1", limit=2)
    with pytest.raises(RateLimited):
        gw.check_rate("tenant:t-1", limit=2)


def test_output_budget_enforced(authority):
    gw = ToolGateway(authority)
    gw.check_output_budget(100, limit=200)
    with pytest.raises(OutputBudgetExceeded):
        gw.check_output_budget(300, limit=200)
