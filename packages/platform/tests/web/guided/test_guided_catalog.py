# -*- coding: utf-8 -*-
"""A3: guided catalog — frozen-schema validation, pin/drift guard, and
persona navigation derived from the frozen AuthorizationMatrix semantics."""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.repositories.base import MemoryStore
from dashscope_agenticx_platform.web.dto import WebRejected
from dashscope_agenticx_platform.web.guided.accounts import (
    account_claims,
    guided_accounts,
)
from dashscope_agenticx_platform.web.guided.catalog import (
    CATALOG_ID,
    guided_catalog,
    interface_errors,
    pin_guided_snapshot,
)
from dashscope_agenticx_platform.web.navigation import navigation_for_session
from dashscope_agenticx_platform.web.session import establish_session
from dashscope_agenticx_platform.web.snapshot import (
    SnapshotRegistry,
    validate_catalog,
)

SCOPE = {
    "deployment_id": "preview",
    "tenant_id": "north",
    "workspace_id": "north-ops",
}


def test_every_interface_passes_frozen_schema():
    for interface in guided_catalog()["interfaces"]:
        assert not interface_errors(interface), interface["name"]


def test_catalog_is_valid():
    assert validate_catalog(guided_catalog()).valid


@pytest.mark.asyncio
async def test_pin_and_drift_guard():
    store = MemoryStore()
    registry = SnapshotRegistry(store, SCOPE)
    uow = InMemoryUnitOfWork()
    await uow.begin(SCOPE)
    snapshot = pin_guided_snapshot(uow, registry)
    await uow.commit()
    assert snapshot.catalog_id == CATALOG_ID
    assert registry.require(CATALOG_ID).digest == snapshot.digest

    drifted = guided_catalog()
    drifted["interfaces"][-1]["description"] = "changed without bump"
    stale = InMemoryUnitOfWork()
    await stale.begin(SCOPE)
    with pytest.raises(WebRejected) as exc:
        registry.pin(stale, drifted)
    assert exc.value.reason == "contract_drift"

    bump = InMemoryUnitOfWork()
    await bump.begin(SCOPE)
    bumped = pin_guided_snapshot(bump, registry, revision=2)
    await bump.commit()
    assert bumped.revision == 2


@pytest.mark.asyncio
async def test_persona_navigation_visibility():
    store = MemoryStore()
    registry = SnapshotRegistry(store, SCOPE)
    uow = InMemoryUnitOfWork()
    await uow.begin(SCOPE)
    snapshot = pin_guided_snapshot(uow, registry)
    await uow.commit()
    accounts = guided_accounts()

    def visible(persona: str) -> set[str]:
        session = establish_session(
            account_claims(accounts[f"north-{persona}"]),
            verified=True,
            source="gateway",
        )
        return {
            item.name for item in navigation_for_session(session, snapshot)
        }

    employee = visible("employee")
    assert "guided_create_task" in employee
    assert "guided_dispatch_apply" in employee
    assert "guided_decide_approval" not in employee
    assert "guided_list_approvals" not in employee
    assert "guided_audit_timeline" not in employee
    assert "guided_admin_concurrency" not in employee

    approver = visible("approver")
    assert "guided_decide_approval" in approver
    assert "guided_list_approvals" in approver
    assert "guided_audit_timeline" not in approver

    auditor = visible("auditor")
    assert "guided_audit_timeline" in auditor
    assert "guided_decide_approval" not in auditor
    assert "guided_dispatch_apply" not in auditor

    admin = visible("admin")
    assert "guided_decide_approval" not in admin
    assert "guided_audit_timeline" not in admin
    assert "guided_admin_concurrency" in admin

    developer = visible("developer")
    assert "guided_decide_approval" not in developer
    assert "guided_admin_concurrency" not in developer
