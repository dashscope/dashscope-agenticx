# -*- coding: utf-8 -*-
"""A5 scripts 1+3: north full-flow HTTP E2E (advice -> approval -> receipt
-> acceptance), conflict/manual and version-drift negatives, denial with
zero writes, independent-recheck failure. Business assertions read the
authoritative objects (app.state.guided), never HTTP alone."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

from dashscope_agenticx_platform.web.guided.agents import (
    EXPERT_VERSION,
)

HEADERS = {"X-AgenticX-Preview": "1"}
EMPLOYEE = "north-employee"
APPROVER = "north-approver"


def apply_dispatch(
    client,
    task_id,
    *,
    key="d1",
    to_team="delivered",
    expected_version=1,
):
    response = client.post(
        f"/api/guided/tasks/{task_id}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": key,
            "expected_version": expected_version,
            "params": {"to_team": to_team},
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


def test_north_full_flow(client, guided, login, submit_read, wait_state):
    login(EMPLOYEE)
    me = client.get("/api/guided/me").json()
    assert me["persona"] == "employee"
    names = {item["name"] for item in me["navigation"]}
    assert "guided_create_task" in names
    assert "guided_decide_approval" not in names
    assert "重启即失" in me["disclosure"]

    created = submit_read("PKG-N-001", "read-1")
    advice = wait_state(created["task_id"], {"advice_dispatch"})
    assert advice["written"] is False
    assert advice["advice"] == {
        "recommendation": "dispatch",
        "to_team": "delivered",
    }
    # A read task never carries a business receipt: acceptance stays
    # UNVERIFIED even though the execution itself passed verification.
    assert advice["acceptance"]["acceptance_state"] == "UNVERIFIED"
    assert advice["summary"]["kind"] == "success"
    assert "advice_detail" in advice["withheld"]

    applied = apply_dispatch(client, created["task_id"])
    waiting = wait_state(applied["task_id"], {"awaiting_approval"})
    assert waiting["written"] is False

    login(APPROVER)
    inbox = client.get("/api/guided/approvals").json()["items"]
    approval = next(
        a for a in inbox if a["approval_id"] == applied["approval_id"]
    )
    assert approval["state"] == "REQUESTED"
    assert approval["requested_by"] == EMPLOYEE
    assert approval["params"] == {
        "ticket_id": "PKG-N-001",
        "to_team": "delivered",
        "expected_version": 1,
    }
    decided = decide(client, applied["approval_id"], approve=True)
    assert decided.status_code == 200
    assert decided.json()["state"] == "APPROVED"

    login(EMPLOYEE)
    accepted = wait_state(applied["task_id"], {"accepted"})
    assert accepted["written"] is True
    assert accepted["acceptance"]["acceptance_state"] == "ACCEPTED"
    assert accepted["acceptance"]["receipt_ref"] == (
        f"obj://tickets/{EMPLOYEE}:d1/receipt"
    )
    assert accepted["summary"]["success"] is True
    assert accepted["evidence"]["expert_version"] == EXPERT_VERSION
    assert accepted["evidence"]["execution_identity"] == "guided-worker"
    assert accepted["evidence"]["receipt_ref"] == (
        f"obj://tickets/{EMPLOYEE}:d1/receipt"
    )

    north = guided.tenants["north"]
    assert north.tickets["PKG-N-001"] == {
        "ticket_id": "PKG-N-001",
        "owner_team": "delivered",
        "version": 2,
    }
    record = north.ledger.get("tickets", f"{EMPLOYEE}:d1")
    assert record["state"] == "COMMITTED"
    assert guided.tenants["south"].tickets["PKG-S-001"]["owner_team"] == (
        "in_transit"
    )
    audits = north.audit.list_audits()
    events = {a["event_type"] for a in audits}
    assert {
        "task_submitted",
        "run_claimed",
        "approval_requested",
        "approval_decided",
        "dispatch_claimed",
        "dispatch_confirmed",
    } <= events
    by_event = {a["event_type"]: a for a in audits}
    assert by_event["task_submitted"]["actor_id"] == EMPLOYEE
    assert by_event["approval_decided"]["actor_id"] == APPROVER
    assert by_event["run_claimed"]["actor_type"] == "service"
    assert by_event["run_claimed"]["actor_id"] == "guided-worker"


def test_conflict_parcel_is_manual_only(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_read("PKG-N-002", "read-1")
    view = wait_state(created["task_id"], {"advice_manual"})
    assert view["advice"]["to_team"] is None
    assert view["written"] is False
    response = client.post(
        f"/api/guided/tasks/{created['task_id']}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": "d1",
            "expected_version": 1,
            "params": {"to_team": "delivered"},
        },
    )
    assert response.status_code == 409
    assert response.json()["code"] == "manual_only"
    north = guided.tenants["north"]
    assert north.tickets["PKG-N-002"]["version"] == 1
    assert north.ledger.get("tickets", f"{EMPLOYEE}:d1") is None


def test_version_drift_requires_new_application(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    # An external change while the advice was on screen: no inherited allow.
    guided.tenants["north"].tickets["PKG-N-001"]["version"] = 2
    response = client.post(
        f"/api/guided/tasks/{created['task_id']}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": "d1",
            "expected_version": 1,
            "params": {"to_team": "delivered"},
        },
    )
    assert response.status_code == 409
    assert response.json()["code"] == "version_conflict"


def test_dispatch_view_prefills_live_parcel_version(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    first = submit_read("PKG-N-001", "read-1")
    view1 = wait_state(first["task_id"], {"advice_dispatch"})
    assert view1["dispatch"] == {"current_version": 1, "to_team": "delivered"}
    # The parcel advances (e.g. a prior dispatch committed) while a new
    # application is prepared: the view must surface the live version so the
    # form pre-fills it instead of a stale 1 that would 409 on submit.
    guided.tenants["north"].tickets["PKG-N-001"]["version"] = 2
    second = submit_read("PKG-N-001", "read-2")
    view2 = wait_state(second["task_id"], {"advice_dispatch"})
    assert view2["dispatch"]["current_version"] == 2
    applied = apply_dispatch(
        client,
        second["task_id"],
        key="d2",
        expected_version=view2["dispatch"]["current_version"],
    )
    assert applied["task_id"]


def test_denial_cancels_with_zero_writes(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    applied = apply_dispatch(client, created["task_id"])
    wait_state(applied["task_id"], {"awaiting_approval"})
    login(APPROVER)
    denied = decide(client, applied["approval_id"], approve=False)
    assert denied.status_code == 200
    assert denied.json()["state"] == "DENIED"
    login(EMPLOYEE)
    view = wait_state(applied["task_id"], {"cancelled"})
    assert view["written"] is False
    assert view["label"] == "已拒绝、已取消（未写入）"

    north = guided.tenants["north"]
    intent = north.intents[applied["task_id"]]
    assert north.ledger.get("tickets", intent["operation_id"]) is None
    assert north.tickets["PKG-N-001"]["version"] == 1
    run = north.runs.get_run(applied["run_id"])
    assert run["state"] == "CANCELLED"
    assert run["cancel_reason"] == "approval_denied"
    assert north.tasks.get_task(applied["task_id"])["state"] == "CANCELLED"
    assert north.actions.get_action(intent["action_id"])["state"] == ("DENIED")
    assert (
        north.suspensions.get_suspension(intent["suspension_id"])["state"]
        == "CANCELLED"
    )


def test_independent_recheck_failure_is_not_acceptance(
    client,
    guided,
    login,
    submit_read,
    wait_state,
    monkeypatch,
):
    login(EMPLOYEE)
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    applied = apply_dispatch(client, created["task_id"])
    wait_state(applied["task_id"], {"awaiting_approval"})
    login(APPROVER)
    north = guided.tenants["north"]
    # The independent recheck disagrees with the claimed effect: the run
    # must fail verification even though the business double committed.
    monkeypatch.setattr(
        north.read_target,
        "query",
        lambda ticket_id: {
            "ticket_id": ticket_id,
            "owner_team": "lost",
            "version": 2,
        },
    )
    approved = decide(client, applied["approval_id"], approve=True)
    assert approved.status_code == 200
    login(EMPLOYEE)
    view = wait_state(applied["task_id"], {"failed"})
    assert view["acceptance"]["acceptance_state"] == "FAILED"
    assert view["summary"]["success"] is False
    assert view["written"] is False
    intent = north.intents[applied["task_id"]]
    assert north.ledger.get("tickets", intent["operation_id"]) is not None


def test_auditor_sees_redacted_timeline(
    client,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    login("north-auditor")
    response = client.get(
        "/api/guided/audit",
        params={"task_id": created["task_id"]},
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert items
    assert all(item["task_id"] == created["task_id"] for item in items)
    assert {item["event_type"] for item in items} >= {
        "task_submitted",
        "run_claimed",
        "run_verified",
    }
    assert all("api_key" not in item for item in items)
