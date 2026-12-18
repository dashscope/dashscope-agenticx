# -*- coding: utf-8 -*-
"""Batch 2: the lost-parcel investigation over the SAME governance skeleton.
A broken chain with a customer loss report advises opening a claim; the claim
is created exactly once behind approval (version 0 -> 1) through the shared
ledger + tickets double. A complete chain is manual-only. A second claim on
the same loss is a CAS conflict; a lost response reconciles by the original
operation_id (the create receipt carries no operation_id of its own)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

from dashscope_agenticx_platform.web.guided.agents import LOSS_EXPERT_ID

HEADERS = {"X-AgenticX-Preview": "1"}
EMPLOYEE = "north-employee"
APPROVER = "north-approver"
ADMIN = "north-admin"


def apply_claim(client, task_id, *, key="c1", expected_version=0):
    response = client.post(
        f"/api/guided/tasks/{task_id}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": key,
            "expected_version": expected_version,
            "params": {"to_team": "claims-hub"},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def decide(client, approval_id, *, approve=True):
    return client.post(
        f"/api/guided/approvals/{approval_id}/decide",
        headers=HEADERS,
        json={"approve": approve},
    )


def test_loss_full_flow_creates_claim_once(
    client,
    guided,
    login,
    submit_loss,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_loss("LST-N-001", "loss-1")
    advice = wait_state(created["task_id"], {"advice_dispatch"})
    assert advice["scenario"] == "lost_trace"
    assert advice["written"] is False
    assert advice["advice"] == {
        "recommendation": "dispatch",
        "to_team": "claims-hub",
    }
    assert advice["chain"]["issue"] == "chain_break"
    assert advice["chain"]["break_node"] == "hub-b"
    assert advice["dispatch"] == {
        "current_version": 0,
        "to_team": "claims-hub",
        "new_ticket_id": "CLM-N-101",
    }
    assert advice["acceptance"]["acceptance_state"] == "UNVERIFIED"

    applied = apply_claim(client, created["task_id"])
    wait_state(applied["task_id"], {"awaiting_approval"})
    login(APPROVER)
    inbox = client.get("/api/guided/approvals").json()["items"]
    approval = next(
        a for a in inbox if a["approval_id"] == applied["approval_id"]
    )
    assert approval["params"] == {
        "ticket_id": "CLM-N-101",
        "to_team": "claims-hub",
        "expected_version": 0,
    }
    assert decide(client, applied["approval_id"]).status_code == 200

    login(EMPLOYEE)
    accepted = wait_state(applied["task_id"], {"accepted"})
    assert accepted["written"] is True
    assert accepted["acceptance"]["acceptance_state"] == "ACCEPTED"
    assert accepted["evidence"]["expert_id"] == LOSS_EXPERT_ID

    north = guided.tenants["north"]
    assert north.tickets["CLM-N-101"] == {
        "ticket_id": "CLM-N-101",
        "owner_team": "claims-hub",
        "version": 1,
    }
    # The lost parcel's own status-center record is untouched by the claim.
    assert north.tickets["LST-N-001"]["owner_team"] == "in_transit"
    assert north.tickets["LST-N-001"]["version"] == 1
    record = north.ledger.get("tickets", f"{EMPLOYEE}:c1")
    assert record["state"] == "COMMITTED"
    assert record["operation_id"] == f"{EMPLOYEE}:c1"
    assert guided.tenants["south"].tickets.get("CLM-S-101") is None


def test_complete_chain_is_manual_only(
    client,
    guided,
    login,
    submit_loss,
    wait_state,
):
    login(EMPLOYEE)
    created = submit_loss("LST-N-002", "loss-2")
    view = wait_state(created["task_id"], {"advice_manual"})
    assert view["advice"]["to_team"] is None
    assert view["chain"]["issue"] == "chain_complete"
    assert "break_node" not in view["chain"]
    response = client.post(
        f"/api/guided/tasks/{created['task_id']}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": "c2",
            "expected_version": 0,
            "params": {"to_team": "claims-hub"},
        },
    )
    assert response.status_code == 409
    assert response.json()["code"] == "manual_only"
    north = guided.tenants["north"]
    assert "CLM-N-101" not in north.tickets
    assert north.ledger.get("tickets", f"{EMPLOYEE}:c2") is None


def test_second_claim_is_version_conflict(
    client,
    guided,
    login,
    submit_loss,
    wait_state,
):
    login(EMPLOYEE)
    first = submit_loss("LST-N-001", "loss-a")
    wait_state(first["task_id"], {"advice_dispatch"})
    applied = apply_claim(client, first["task_id"], key="ca")
    wait_state(applied["task_id"], {"awaiting_approval"})
    login(APPROVER)
    assert decide(client, applied["approval_id"]).status_code == 200
    login(EMPLOYEE)
    wait_state(applied["task_id"], {"accepted"})

    second = submit_loss("LST-N-001", "loss-b")
    wait_state(second["task_id"], {"advice_dispatch"})
    response = client.post(
        f"/api/guided/tasks/{second['task_id']}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": "cb",
            "expected_version": 0,
            "params": {"to_team": "claims-hub"},
        },
    )
    assert response.status_code == 409
    assert response.json()["code"] == "version_conflict"
    north = guided.tenants["north"]
    assert north.tickets["CLM-N-101"]["version"] == 1
    assert north.ledger.get("tickets", f"{EMPLOYEE}:cb") is None


def test_loss_claim_is_tenant_scoped(
    client,
    guided,
    login,
    submit_loss,
    wait_state,
):
    login("south-employee")
    created = submit_loss("LST-S-001", "loss-s")
    wait_state(created["task_id"], {"advice_dispatch"})
    applied = apply_claim(client, created["task_id"], key="cs")
    wait_state(applied["task_id"], {"awaiting_approval"})
    login("south-approver")
    assert decide(client, applied["approval_id"]).status_code == 200
    login("south-employee")
    wait_state(applied["task_id"], {"accepted"})
    assert guided.tenants["south"].tickets["CLM-S-101"]["version"] == 1
    assert "CLM-N-101" not in guided.tenants["north"].tickets


def test_loss_lost_response_reconciles(
    client,
    guided,
    login,
    submit_loss,
    wait_state,
):
    login(ADMIN)
    fault = client.post(
        "/api/guided/admin/fault",
        headers=HEADERS,
        json={"lose_response": True, "idempotency_key": "fault-loss"},
    )
    assert fault.status_code == 201, fault.text
    login(EMPLOYEE)
    created = submit_loss("LST-N-001", "loss-u")
    wait_state(created["task_id"], {"advice_dispatch"})
    applied = apply_claim(client, created["task_id"], key="cu")
    wait_state(applied["task_id"], {"awaiting_approval"})
    login(APPROVER)
    assert decide(client, applied["approval_id"]).status_code == 200
    login(EMPLOYEE)
    unknown = wait_state(applied["task_id"], {"unknown"})
    assert unknown["written"] is False
    north = guided.tenants["north"]
    # The claim DID commit; only the response was lost.
    assert north.tickets["CLM-N-101"]["version"] == 1
    response = client.post(
        f"/api/guided/tasks/{applied['task_id']}/reconcile",
        headers=HEADERS,
        json={"idempotency_key": "rec-loss"},
    )
    assert response.status_code == 201, response.text
    accepted = wait_state(applied["task_id"], {"accepted"})
    assert accepted["acceptance"]["acceptance_state"] == "ACCEPTED"
    assert north.tickets["CLM-N-101"]["version"] == 1
