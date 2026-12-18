# -*- coding: utf-8 -*-
"""B3: lost-response fault injection -> NEEDS_RECONCILIATION -> trusted
reconciliation by the ORIGINAL operation_id (never a replay). Exactly-once
business effect; past-window ReceiptExpired and lookup-miss OperationUnknown
both stay unknown; owner or reconciliation_read may reconcile."""

# pylint: disable=redefined-outer-name

from dashscope_agenticx_platform.web.guided import worker as worker_module
from dashscope_agenticx_platform.web.guided.worker import BUSINESS_DOMAIN

HEADERS = {"X-AgenticX-Preview": "1"}
ADMIN = "north-admin"
APPROVER = "north-approver"
EMPLOYEE = "north-employee"


def set_fault(client, lose_response, key="fault-1"):
    return client.post(
        "/api/guided/admin/fault",
        headers=HEADERS,
        json={
            "lose_response": lose_response,
            "idempotency_key": key,
        },
    )


def reconcile(client, task_id, key="rec-1"):
    return client.post(
        f"/api/guided/tasks/{task_id}/reconcile",
        headers=HEADERS,
        json={"idempotency_key": key},
    )


def dispatch_to_unknown(client, login, submit_read, wait_state, suffix):
    """Read -> apply -> approve with lose_response on => unknown outcome."""
    login(ADMIN)
    assert set_fault(client, True, key=f"fault-{suffix}").status_code == 201
    login(EMPLOYEE)
    read = submit_read("PKG-N-001", f"read-{suffix}")
    wait_state(read["task_id"], {"advice_dispatch"})
    applied = client.post(
        f"/api/guided/tasks/{read['task_id']}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": f"apply-{suffix}",
            "expected_version": 1,
            "params": {"to_team": "delivered"},
        },
    )
    assert applied.status_code == 201, applied.text
    write_id = applied.json()["task_id"]
    wait_state(write_id, {"awaiting_approval"})
    login(APPROVER)
    decided = client.post(
        f"/api/guided/approvals/{applied.json()['approval_id']}/decide",
        headers=HEADERS,
        json={"approve": True},
    )
    assert decided.status_code == 200, decided.text
    login(EMPLOYEE)
    view = wait_state(write_id, {"unknown"})
    return write_id, view


def test_lost_response_is_unknown_but_committed(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    write_id, view = dispatch_to_unknown(
        client,
        login,
        submit_read,
        wait_state,
        "u1",
    )
    assert view["label"] == "结果未知（待对账）"
    assert view["written"] is False
    assert view["summary"]["kind"] == "unverified"
    assert view["summary"]["success"] is False
    north = guided.tenants["north"]
    # The business effect DID commit; only the response was lost.
    assert north.tickets["PKG-N-001"]["owner_team"] == "delivered"
    assert north.tickets["PKG-N-001"]["version"] == 2
    intent = north.intents[write_id]
    action = north.actions.get_action(intent["action_id"])
    assert action["state"] == "UNKNOWN"
    claim = north.claims.get_claim(intent["claim_id"])
    assert claim["state"] == "UNKNOWN"
    assert intent["receipt_valid_until"]
    events = {e["event_type"] for e in north.audit.list_audits()}
    assert "dispatch_uncertain" in events


def test_reconcile_by_original_operation_accepts(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    write_id, _ = dispatch_to_unknown(
        client,
        login,
        submit_read,
        wait_state,
        "u2",
    )
    response = reconcile(client, write_id)
    assert response.status_code == 201, response.text
    view = wait_state(write_id, {"accepted"})
    assert view["written"] is True
    assert view["acceptance"]["acceptance_state"] == "ACCEPTED"
    north = guided.tenants["north"]
    intent = north.intents[write_id]
    action = north.actions.get_action(intent["action_id"])
    assert action["state"] == "SUCCEEDED"
    assert action["receipt_ref"] == (
        f"obj://{BUSINESS_DOMAIN}/{intent['operation_id']}/receipt"
    )
    claim = north.claims.get_claim(intent["claim_id"])
    assert claim["state"] == "SEND_CONFIRMED"
    # Exactly-once: one ledger record, version bumped exactly once.
    records = [
        key
        for key in north.ledger._records  # pylint: disable=protected-access
        if key[0] == BUSINESS_DOMAIN
    ]
    assert len(records) == 1
    assert north.tickets["PKG-N-001"]["version"] == 2
    replay = reconcile(client, write_id)
    assert replay.status_code == 200
    assert replay.json() == response.json()
    again = reconcile(client, write_id, key="rec-2")
    assert again.status_code == 409
    assert again.json()["code"] == "conflict"
    assert north.tickets["PKG-N-001"]["version"] == 2


def test_expired_receipt_never_replays(
    client,
    guided,
    login,
    submit_read,
    wait_state,
    monkeypatch,
):
    monkeypatch.setattr(worker_module, "RECEIPT_WINDOW_SECONDS", -1)
    write_id, _ = dispatch_to_unknown(
        client,
        login,
        submit_read,
        wait_state,
        "u3",
    )
    response = reconcile(client, write_id)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "receipt_expired"
    north = guided.tenants["north"]
    run = next(r for r in north.runs.list_runs() if r["task_id"] == write_id)
    assert run["state"] == "NEEDS_RECONCILIATION"
    intent = north.intents[write_id]
    assert north.actions.get_action(intent["action_id"])["state"] == (
        "UNKNOWN"
    )
    assert north.tickets["PKG-N-001"]["version"] == 2


def test_lookup_miss_stays_unknown(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    write_id, _ = dispatch_to_unknown(
        client,
        login,
        submit_read,
        wait_state,
        "u4",
    )
    north = guided.tenants["north"]
    intent = north.intents[write_id]
    # Simulate the business double losing the receipt record.
    north.ledger._records.pop(  # pylint: disable=protected-access
        (BUSINESS_DOMAIN, intent["operation_id"]),
    )
    response = reconcile(client, write_id)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "operation_unknown"
    run = next(r for r in north.runs.list_runs() if r["task_id"] == write_id)
    assert run["state"] == "NEEDS_RECONCILIATION"
    assert north.actions.get_action(intent["action_id"])["state"] == (
        "UNKNOWN"
    )
    assert north.tickets["PKG-N-001"]["version"] == 2


def test_auditor_reconciles_foreign_task(
    client,
    login,
    submit_read,
    wait_state,
):
    write_id, _ = dispatch_to_unknown(
        client,
        login,
        submit_read,
        wait_state,
        "u5",
    )
    login("north-employee2")
    assert reconcile(client, write_id).status_code == 404
    login("south-employee")
    assert reconcile(client, write_id).status_code == 404
    login("north-auditor")
    response = reconcile(client, write_id)
    assert response.status_code == 201, response.text


def test_reconcile_requires_unknown_state(
    client,
    login,
    submit_read,
    wait_state,
):
    login(EMPLOYEE)
    read = submit_read("PKG-N-001", "read-ok")
    wait_state(read["task_id"], {"advice_dispatch"})
    response = reconcile(client, read["task_id"])
    assert response.status_code == 409
    assert response.json()["code"] == "conflict"


def test_fault_toggle_is_gated_idempotent_audited(client, guided, login):
    login(EMPLOYEE)
    denied = set_fault(client, True)
    assert denied.status_code == 403
    assert denied.json()["code"] == "capability_required"
    login(ADMIN)
    first = set_fault(client, True)
    assert first.status_code == 201, first.text
    assert first.json() == {
        "lose_response": True,
        "demo_fault_injection": True,
    }
    assert set_fault(client, True).status_code == 200
    conflict = set_fault(client, False)
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "idempotency_payload_conflict"
    north = guided.tenants["north"]
    assert north.fault == {"lose_response": True}
    assert guided.tenants["south"].fault == {}
    events = [
        e
        for e in north.audit.list_audits()
        if e["event_type"] == ("fault_injected")
    ]
    assert len(events) == 1
    assert events[0]["detail_ref"] == "admin://fault/lose_response/True"
    off = set_fault(client, False, key="fault-off")
    assert off.status_code == 201
    assert north.fault == {"lose_response": False}
