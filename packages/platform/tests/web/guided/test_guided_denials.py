# -*- coding: utf-8 -*-
"""A6 script 2: denial fronts over HTTP — cross-tenant reads are
byte-identical to missing objects, foreign actors see nothing, forged
identity fields never reach the records, duty separation and independent
capabilities deny non-sensitively, and denial/expiry/revocation leave zero
business writes. Guard order is the frozen one: capability checks precede
the read-only role check, so an auditor without body_read is denied
capability_required on decide and role_read_only on cap-less writes."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio
import threading

import pytest
from dashscope_agenticx_platform.web.guided import worker as worker_module
from dashscope_agenticx_platform.web.guided.worker import GuidedWorker
from dashscope_agenticx_platform.web.preview import create_preview_app
from fastapi.testclient import TestClient

HEADERS = {"X-AgenticX-Preview": "1"}
EMPLOYEE = "north-employee"
APPROVER = "north-approver"


def apply_dispatch(client, task_id, *, key="d1"):
    response = client.post(
        f"/api/guided/tasks/{task_id}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": key,
            "expected_version": 1,
            "params": {"to_team": "delivered"},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def decide(client, approval_id, *, approve):
    return client.post(
        f"/api/guided/approvals/{approval_id}/decide",
        headers=HEADERS,
        json={"approve": approve},
    )


def pending_approval(client, submit_read, wait_state):
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    applied = apply_dispatch(client, created["task_id"])
    wait_state(applied["task_id"], {"awaiting_approval"})
    return applied


def assert_zero_writes(guided, applied):
    north = guided.tenants["north"]
    intent = north.intents[applied["task_id"]]
    assert north.ledger.get("tickets", intent["operation_id"]) is None
    assert north.tickets["PKG-N-001"]["version"] == 1
    assert north.tickets["PKG-N-001"]["owner_team"] == "in_transit"


def test_cross_tenant_detail_equals_missing(
    client,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    login("south-employee")
    foreign = client.get(f"/api/guided/tasks/{created['task_id']}")
    missing = client.get("/api/guided/tasks/task-does-not-exist")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.content == missing.content
    assert client.get("/api/guided/tasks").json()["items"] == []


def test_other_actor_task_is_not_visible(
    client,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    login("north-employee2")
    response = client.get(f"/api/guided/tasks/{created['task_id']}")
    assert response.status_code == 404
    assert client.get("/api/guided/tasks").json()["items"] == []


def test_forged_identity_fields_are_rejected(client, guided, login):
    login(EMPLOYEE)
    forged = client.post(
        "/api/guided/tasks",
        headers=HEADERS,
        json={
            "scenario": "status_reconcile",
            "ticket_id": "PKG-N-001",
            "idempotency_key": "forge",
            "actor_id": APPROVER,
            "tenant_id": "south",
        },
    )
    assert forged.status_code == 422
    assert forged.json() == {"detail": "invalid_request"}
    assert guided.tenants["north"].tasks.list_tasks() == []
    forged_decide = client.post(
        "/api/guided/approvals/ap-x/decide",
        headers=HEADERS,
        json={"approve": True, "decided_by": "attacker"},
    )
    assert forged_decide.status_code == 422


def test_self_approval_is_denied(client, guided, login, wait_state):
    login(APPROVER)
    created = client.post(
        "/api/guided/tasks",
        headers=HEADERS,
        json={
            "scenario": "status_reconcile",
            "ticket_id": "PKG-N-001",
            "idempotency_key": "read-self",
        },
    )
    assert created.status_code == 201, created.text
    wait_state(created.json()["task_id"], {"advice_dispatch"})
    applied = apply_dispatch(client, created.json()["task_id"])
    wait_state(applied["task_id"], {"awaiting_approval"})
    response = decide(client, applied["approval_id"], approve=True)
    assert response.status_code == 403
    assert response.json()["code"] == "approver_is_requester"
    north = guided.tenants["north"]
    approval = north.approvals.get_approval(applied["approval_id"])
    assert approval["state"] == "REQUESTED"
    assert_zero_writes(guided, applied)


def test_admin_needs_body_read(client, guided, login, submit_read, wait_state):
    login(EMPLOYEE)
    applied = pending_approval(client, submit_read, wait_state)
    login("north-admin")
    inbox = client.get("/api/guided/approvals")
    assert inbox.status_code == 403
    assert inbox.json()["code"] == "capability_required"
    response = decide(client, applied["approval_id"], approve=True)
    assert response.status_code == 403
    assert response.json()["code"] == "capability_required"
    assert_zero_writes(guided, applied)


def test_auditor_is_read_only(client, login, submit_read, wait_state):
    login(EMPLOYEE)
    applied = pending_approval(client, submit_read, wait_state)
    login("north-auditor")
    create = client.post(
        "/api/guided/tasks",
        headers=HEADERS,
        json={
            "scenario": "status_reconcile",
            "ticket_id": "PKG-N-001",
            "idempotency_key": "audit-create",
        },
    )
    assert create.status_code == 403
    assert create.json()["code"] == "role_read_only"
    response = decide(client, applied["approval_id"], approve=True)
    assert response.status_code == 403
    assert response.json()["code"] == "capability_required"
    timeline = client.get(
        "/api/guided/audit",
        params={"task_id": applied["task_id"]},
    )
    assert timeline.status_code == 200
    assert timeline.json()["items"]


def test_employee_cannot_decide_own_approval(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    applied = pending_approval(client, submit_read, wait_state)
    response = decide(client, applied["approval_id"], approve=True)
    assert response.status_code == 403
    assert response.json()["code"] == "capability_required"
    north = guided.tenants["north"]
    approval = north.approvals.get_approval(applied["approval_id"])
    assert approval["state"] == "REQUESTED"
    assert_zero_writes(guided, applied)


def test_policy_change_invalidates_pending_approval(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    applied = pending_approval(client, submit_read, wait_state)
    # Admin policy revision bump while the approval is on screen.
    guided.tenants["north"].policy["revision"] += 1
    login(APPROVER)
    response = decide(client, applied["approval_id"], approve=True)
    assert response.status_code == 403
    assert response.json()["code"] == "approval_policy_mismatch"
    assert_zero_writes(guided, applied)


def test_expiry_sweep_cancels_with_zero_writes(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    applied = pending_approval(client, submit_read, wait_state)
    north = guided.tenants["north"]
    # Age the REQUESTED record past the TTL: the worker sweep must cancel
    # the whole chain with zero business writes (host-side time glue).
    approval = north.approvals.get_approval(applied["approval_id"])
    approval["created_at"] = "2026-01-01T00:00:00Z"
    guided.store.put(
        north.scope,
        "Approval",
        applied["approval_id"],
        approval,
    )
    view = wait_state(applied["task_id"], {"cancelled"})
    assert view["written"] is False
    assert north.approvals.get_approval(applied["approval_id"])["state"] == (
        "EXPIRED"
    )
    intent = north.intents[applied["task_id"]]
    run = north.runs.get_run(applied["run_id"])
    assert run["state"] == "CANCELLED"
    assert run["cancel_reason"] == "approval_expired"
    assert north.tasks.get_task(applied["task_id"])["state"] == "CANCELLED"
    assert north.actions.get_action(intent["action_id"])["state"] == "DENIED"
    assert (
        north.suspensions.get_suspension(intent["suspension_id"])["state"]
        == "CANCELLED"
    )
    assert_zero_writes(guided, applied)


@pytest.fixture
def manual(monkeypatch):
    """App with an idle worker loop; the test drives ticks deterministically
    so revocation can land between approve and resume (no timing race)."""

    async def _idle(self, *, poll_seconds: float = 0.2) -> None:
        while not self._stopped.is_set():  # pylint: disable=protected-access
            await asyncio.sleep(poll_seconds)

    monkeypatch.setattr(GuidedWorker, "run", _idle)
    app = create_preview_app()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client, GuidedWorker(app.state.guided)


def test_revocation_after_approval_cancels_with_zero_writes(manual):
    client, worker = manual
    guided = client.app.state.guided
    north = guided.tenants["north"]

    def tick():
        return client.portal.call(worker.tick)

    def login(username):
        response = client.post(
            "/api/login",
            headers=HEADERS,
            json={"username": username, "password": "demo-only"},
        )
        assert response.status_code == 200, response.text

    login(EMPLOYEE)
    created = client.post(
        "/api/guided/tasks",
        headers=HEADERS,
        json={
            "scenario": "status_reconcile",
            "ticket_id": "PKG-N-001",
            "idempotency_key": "read-1",
        },
    )
    assert created.status_code == 201, created.text
    tick()
    applied = apply_dispatch(client, created.json()["task_id"])
    tick()
    login(APPROVER)
    approved = decide(client, applied["approval_id"], approve=True)
    assert approved.status_code == 200
    assert approved.json()["state"] == "APPROVED"
    # Revocation + policy change AFTER approve, BEFORE resume: the resume
    # re-verification must cancel instead of inheriting the stale allow.
    north.policy["revision"] += 1
    north.authority.revoke(north.scope)
    tick()
    login(EMPLOYEE)
    view = client.get(f"/api/guided/tasks/{applied['task_id']}").json()
    assert view["business_state"] == "cancelled"
    assert view["written"] is False
    intent = north.intents[applied["task_id"]]
    run = north.runs.get_run(applied["run_id"])
    assert run["state"] == "CANCELLED"
    assert run["cancel_reason"] == "approval_invalid_at_resume"
    assert north.tasks.get_task(applied["task_id"])["state"] == "CANCELLED"
    assert north.actions.get_action(intent["action_id"])["state"] == (
        "CANCELLED"
    )
    assert (
        north.suspensions.get_suspension(intent["suspension_id"])["state"]
        == "CANCELLED"
    )
    assert_zero_writes(guided, applied)


def test_cap_queue_reason_is_visible(
    client,
    guided,
    login,
    submit_read,
    wait_state,
    monkeypatch,
):
    north = guided.tenants["north"]
    north.scheduler.set_max_concurrent(1)
    gate = threading.Event()
    original = worker_module.run_status_agent

    async def stalled(*args):
        while not gate.is_set():
            await asyncio.sleep(0.02)
        return await original(*args)

    monkeypatch.setattr(worker_module, "run_status_agent", stalled)
    login(EMPLOYEE)
    first = submit_read("PKG-N-001", "read-1")
    wait_state(first["task_id"], {"executing"})
    second = submit_read("PKG-N-001", "read-2")
    view = client.get(f"/api/guided/tasks/{second['task_id']}").json()
    assert view["business_state"] == "queued"
    assert view["queue"] == {
        "code": "concurrency_cap",
        "running": 1,
        "max_concurrent": 1,
        "position": 1,
    }
    gate.set()
    wait_state(first["task_id"], {"advice_dispatch"})
    wait_state(second["task_id"], {"advice_dispatch"})
