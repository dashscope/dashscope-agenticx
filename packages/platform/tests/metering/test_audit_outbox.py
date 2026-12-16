# -*- coding: utf-8 -*-
"""U05 authoritative audit + idempotent outbox tests (M5-A, infra-free)."""

# pylint: disable=use-implicit-booleaness-not-comparison
from __future__ import annotations

import pytest
from dashscope_agenticx_platform.metering import (
    AuditRepository,
    OutboxRepository,
)


def _audit(**kw):
    base = {
        "audit_id": "au-1",
        "idempotency_key": "ak-1",
        "event_type": "tool_dispatch",
        "actor_id": "user-1",
        "actor_type": "human",
        "decision": "ALLOW",
        "audit_required": True,
        "policy_ref": "policy-1",
        "policy_revision": 1,
    }
    base.update(kw)
    return base


async def test_audit_idempotent(store, scope, tx):
    audit = AuditRepository(store, scope)
    async with tx() as uow:
        audit.record(uow, **_audit())
    async with tx() as uow:
        audit.record(uow, **_audit(audit_id="au-dup"))
    assert len(audit.list_audits()) == 1


async def test_fail_closed_rollback_drops_action_and_audit(store, scope, tx):
    audit = AuditRepository(store, scope)
    with pytest.raises(RuntimeError):
        async with tx() as uow:
            uow.stage(
                lambda: store.put(scope, "ToolAction", "a-1", {"id": "a-1"}),
            )
            audit.record(uow, **_audit(action_ref="a-1"))
            raise RuntimeError("commit failed")
    assert audit.get_audit("au-1") is None
    assert store.get(scope, "ToolAction", "a-1") is None


async def test_required_audit_commits_with_action(store, scope, tx):
    audit = AuditRepository(store, scope)
    async with tx() as uow:
        uow.stage(
            lambda: store.put(scope, "ToolAction", "a-1", {"id": "a-1"}),
        )
        audit.record(uow, **_audit(action_ref="a-1"))
    assert audit.get_audit("au-1")["audit_required"] is True
    assert store.get(scope, "ToolAction", "a-1") is not None


async def test_outbox_enqueue_idempotent(store, scope, tx):
    ob = OutboxRepository(store, scope)
    async with tx() as uow:
        ob.enqueue(
            uow,
            outbox_id="ob-1",
            idempotency_key="ok-1",
            aggregate_ref="au-1",
            event_type="tool_dispatch",
            payload_ref="obj://audit/au-1",
        )
    async with tx() as uow:
        ob.enqueue(
            uow,
            outbox_id="ob-dup",
            idempotency_key="ok-1",
            aggregate_ref="au-1",
            event_type="tool_dispatch",
            payload_ref="obj://audit/au-1",
        )
    assert ob.get_message("ob-1") is not None
    assert ob.get_message("ob-dup") is None


async def test_deliver_sets_cursor(store, scope, tx):
    ob = OutboxRepository(store, scope)
    async with tx() as uow:
        ob.enqueue(
            uow,
            outbox_id="ob-1",
            idempotency_key="ok-1",
            aggregate_ref="au-1",
            event_type="tool_dispatch",
            payload_ref="obj://audit/au-1",
        )
    calls = []
    async with tx() as uow:
        ob.deliver(
            uow,
            "ob-1",
            cursor=5,
            sink=lambda r: calls.append(r) or True,
        )
    msg = ob.get_message("ob-1")
    assert msg["state"] == "DELIVERED"
    assert msg["delivery_cursor"] == 5
    assert len(calls) == 1


async def test_restart_resume_no_redelivery_below_cursor(store, scope, tx):
    ob = OutboxRepository(store, scope)
    async with tx() as uow:
        ob.enqueue(
            uow,
            outbox_id="ob-1",
            idempotency_key="ok-1",
            aggregate_ref="au-1",
            event_type="tool_dispatch",
            payload_ref="obj://audit/au-1",
        )
    async with tx() as uow:
        ob.deliver(uow, "ob-1", cursor=5, sink=lambda r: True)
    resumed = OutboxRepository(store, scope)
    calls = []
    async with tx() as uow:
        resumed.deliver(
            uow,
            "ob-1",
            cursor=5,
            sink=lambda r: calls.append(r) or True,
        )
    assert calls == []
    assert resumed.get_message("ob-1")["delivery_cursor"] == 5


async def test_sink_failure_retryable(store, scope, tx):
    ob = OutboxRepository(store, scope)
    async with tx() as uow:
        ob.enqueue(
            uow,
            outbox_id="ob-1",
            idempotency_key="ok-1",
            aggregate_ref="au-1",
            event_type="tool_dispatch",
            payload_ref="obj://audit/au-1",
        )
    async with tx() as uow:
        ob.deliver(uow, "ob-1", cursor=5, sink=lambda r: False)
    msg = ob.get_message("ob-1")
    assert msg["state"] == "FAILED"
    assert msg["attempt_count"] == 1
    assert msg["delivery_cursor"] == 0
    assert len(ob.pending()) == 1
    async with tx() as uow:
        ob.deliver(uow, "ob-1", cursor=5, sink=lambda r: True)
    msg = ob.get_message("ob-1")
    assert msg["state"] == "DELIVERED"
    assert msg["attempt_count"] == 2
    assert ob.pending() == []


async def test_audit_cross_scope_isolation(store, scope, tx):
    audit = AuditRepository(store, scope)
    async with tx() as uow:
        audit.record(uow, **_audit())
    other = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-1",
    }
    other_audit = AuditRepository(store, other)
    assert other_audit.get_audit("au-1") is None
    assert other_audit.list_audits() == []
