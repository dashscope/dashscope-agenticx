# -*- coding: utf-8 -*-
"""A5 idempotency front: same key replays the ORIGINAL own task, a changed
payload conflicts, different actors never collide, repeated decide is a
terminal 409 with exactly one business effect, and a grant jti is single
use. Record-level assertions read app.state.guided authorities."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import time

import pytest
from dashscope_agenticx_platform.gateway import GrantRejected
from dashscope_agenticx_platform.web.guided.composition import (
    DISPATCH_TOOL_REF,
)

HEADERS = {"X-AgenticX-Preview": "1"}
EMPLOYEE = "north-employee"
APPROVER = "north-approver"


def read_payload(ticket_id, key):
    return {
        "scenario": "status_reconcile",
        "ticket_id": ticket_id,
        "idempotency_key": key,
    }


def apply_payload(key="d1", expected_version=1):
    return {
        "idempotency_key": key,
        "expected_version": expected_version,
        "params": {"to_team": "delivered"},
    }


def test_same_key_same_payload_replays_own_task(
    client,
    guided,
    login,
    submit_read,
):
    login(EMPLOYEE)
    first = submit_read("PKG-N-001", "dup")
    replay = client.post(
        "/api/guided/tasks",
        headers=HEADERS,
        json=read_payload("PKG-N-001", "dup"),
    )
    assert replay.status_code == 200
    assert replay.json() == first
    north = guided.tenants["north"]
    assert len(north.tasks.list_tasks()) == 1
    assert len(north.runs.list_runs()) == 1


def test_same_key_changed_payload_conflicts(
    client,
    guided,
    login,
    submit_read,
):
    login(EMPLOYEE)
    submit_read("PKG-N-001", "dup")
    conflict = client.post(
        "/api/guided/tasks",
        headers=HEADERS,
        json=read_payload("PKG-N-002", "dup"),
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "idempotency_payload_conflict"
    assert len(guided.tenants["north"].tasks.list_tasks()) == 1


def test_same_key_different_actor_is_independent(
    client,
    guided,
    login,
    submit_read,
):
    login(EMPLOYEE)
    first = submit_read("PKG-N-001", "shared")
    login("north-employee2")
    second = submit_read("PKG-N-001", "shared")
    assert second["task_id"] != first["task_id"]
    mine = client.get("/api/guided/tasks").json()["items"]
    assert [t["task_id"] for t in mine] == [second["task_id"]]
    assert len(guided.tenants["north"].tasks.list_tasks()) == 2


def test_dispatch_apply_replay_creates_one_approval(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    url = f"/api/guided/tasks/{created['task_id']}/dispatch-apply"
    first = client.post(url, headers=HEADERS, json=apply_payload())
    assert first.status_code == 201
    replay = client.post(url, headers=HEADERS, json=apply_payload())
    assert replay.status_code == 200
    assert replay.json() == first.json()
    # The approval record is created by the worker's suspend step.
    wait_state(first.json()["task_id"], {"awaiting_approval"})
    north = guided.tenants["north"]
    assert len(north.approvals.list_approvals()) == 1
    assert len(north.actions.list_actions()) == 1
    assert len(north.tasks.list_tasks()) == 2


def test_repeat_decide_conflicts_and_effect_is_once(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    applied = client.post(
        f"/api/guided/tasks/{created['task_id']}/dispatch-apply",
        headers=HEADERS,
        json=apply_payload(),
    ).json()
    wait_state(applied["task_id"], {"awaiting_approval"})
    login(APPROVER)
    url = f"/api/guided/approvals/{applied['approval_id']}/decide"
    first = client.post(url, headers=HEADERS, json={"approve": True})
    assert first.status_code == 200
    again = client.post(url, headers=HEADERS, json={"approve": True})
    assert again.status_code == 409
    assert again.json()["code"] == "conflict"
    login(EMPLOYEE)
    wait_state(applied["task_id"], {"accepted"})
    # Extra worker ticks after the terminal state: never a second effect.
    time.sleep(0.5)
    north = guided.tenants["north"]
    assert north.tickets["PKG-N-001"]["version"] == 2
    intent = north.intents[applied["task_id"]]
    assert (
        north.ledger.get("tickets", intent["operation_id"])["state"]
        == "COMMITTED"
    )
    assert north.claims.get_claim(intent["claim_id"])["state"] == (
        "SEND_CONFIRMED"
    )


def test_grant_jti_is_single_use(guided):
    north = guided.tenants["north"]
    grant = north.grants.issue(
        jti="jti-replay-1",
        scope=north.scope,
        actor={"actor_id": EMPLOYEE, "actor_type": "human"},
        root_task_id="task-x",
        run_id="run-x",
        sandbox_id="sandbox://guided-local",
        sender_binding="guided-worker",
        allowed_tool_refs=[DISPATCH_TOOL_REF],
        allowed_binding_refs=[north.binding_id],
        backend_execution_profile_ref="profile://guided-local",
        budget={
            "quota_ref": "quota://guided-demo",
            "unit": "calls",
            "amount": 1,
        },
        expires_at="2027-01-01T00:00:00Z",
        environment_generation=0,
        fencing_token=1,
        deployment_recovery_generation=0,
    )
    checks = {
        "sender_binding": "guided-worker",
        "now": "2026-12-17T00:00:00Z",
        "tool_ref": DISPATCH_TOOL_REF,
        "binding_ref": north.binding_id,
    }
    assert north.grants.verify(grant, **checks) is True
    with pytest.raises(GrantRejected):
        north.grants.verify(grant, **checks)
