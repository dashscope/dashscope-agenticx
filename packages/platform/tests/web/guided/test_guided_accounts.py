# -*- coding: utf-8 -*-
"""A3: demo account matrix — trusted claims, role/capability boundaries,
worker service identity, cross-tenant rejection."""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.web.authorization import (
    INDEPENDENT_CAPABILITIES,
)
from dashscope_agenticx_platform.web.dto import WebRejected
from dashscope_agenticx_platform.web.guided.accounts import (
    DEMO_PERSONA,
    GUIDED_TENANTS,
    WORKER_IDENTITY_REF,
    account_claims,
    guided_accounts,
    worker_claims,
)
from dashscope_agenticx_platform.web.session import (
    establish_session,
    switch_tenant,
)

PERSONAS = (
    "employee",
    "employee2",
    "approver",
    "developer",
    "admin",
    "auditor",
)


def test_account_matrix_covers_tenants_and_personas():
    accounts = guided_accounts()
    assert len(accounts) == len(GUIDED_TENANTS) * len(PERSONAS)
    for tenant in GUIDED_TENANTS:
        for persona in PERSONAS:
            assert f"{tenant}-{persona}" in accounts


def test_claims_establish_trusted_sessions():
    for account in guided_accounts().values():
        session = establish_session(
            account_claims(account),
            verified=True,
            source="gateway",
        )
        assert session.scope["tenant_id"] == account.tenant_id
        assert session.scope["workspace_id"] == f"{account.tenant_id}-ops"
        assert session.actor["actor_id"] == account.username
        assert session.actor["actor_type"] == "human"
        assert session.roles == account.roles
        assert session.capabilities == frozenset(account.capabilities)


def test_role_capability_boundaries():
    accounts = guided_accounts()
    admin = accounts["north-admin"]
    assert admin.roles == ("ADMIN",)
    assert "body_read" not in admin.capabilities
    assert admin.capabilities == ("policy_change",)
    approver = accounts["north-approver"]
    assert approver.roles == ("OWNER",)
    assert approver.capabilities == ("body_read",)
    auditor = accounts["north-auditor"]
    assert auditor.roles == ("AUDITOR",)
    assert auditor.capabilities == ("reconciliation_read",)
    assert DEMO_PERSONA not in INDEPENDENT_CAPABILITIES
    assert DEMO_PERSONA in accounts["north-developer"].capabilities


def test_employee2_is_a_distinct_actor():
    accounts = guided_accounts()
    first = establish_session(
        account_claims(accounts["north-employee"]),
        verified=True,
        source="gateway",
    )
    second = establish_session(
        account_claims(accounts["north-employee2"]),
        verified=True,
        source="gateway",
    )
    assert first.actor["actor_id"] != second.actor["actor_id"]
    assert first.scope == second.scope


def test_worker_is_a_service_identity():
    session = establish_session(
        worker_claims("north"),
        verified=True,
        source="mtls",
    )
    assert session.actor_type == "service"
    assert session.principal["service_identity_ref"] == WORKER_IDENTITY_REF


def test_cross_tenant_switch_is_rejected():
    session = establish_session(
        account_claims(guided_accounts()["north-employee"]),
        verified=True,
        source="gateway",
    )
    with pytest.raises(WebRejected) as exc:
        switch_tenant(session, "south")
    assert exc.value.reason == "cross_tenant_context_rejected"
