# -*- coding: utf-8 -*-
"""B2: candidate lifecycle over the REAL Core loop — build (permission diff)
-> holdout evaluation (baseline v0.1.0 vs candidate v0.2.0, strict oracle)
-> OWNER review (no self-approval) -> publish (PublishFacts) -> gray binding
pins new submits; in-flight runs never drift; rollback only re-pins new
bindings. UNVERIFIED/FAIL never publishes."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio
import threading

import pytest
from dashscope_agenticx_platform.learning.admission import LearningRejected
from dashscope_agenticx_platform.learning.candidate import build_candidate
from dashscope_agenticx_platform.web.guided import worker as worker_module
from dashscope_agenticx_platform.web.guided.agents import (
    CANDIDATE_VERSION,
    EXPERT_ID,
    EXPERT_VERSION,
    status_seed,
)

HEADERS = {"X-AgenticX-Preview": "1"}
DEVELOPER = "north-developer"
APPROVER = "north-approver"
EMPLOYEE = "north-employee"
CANDIDATE_ID = "cand-north-status"
BASE = f"/api/guided/candidates/{CANDIDATE_ID}"


def build(client, key="build-1", caps=None):
    payload = {"idempotency_key": key}
    if caps is not None:
        payload["requested_capabilities"] = caps
    return client.post("/api/guided/candidates", headers=HEADERS, json=payload)


def evaluate(client, key="eval-1"):
    return client.post(
        f"{BASE}/evaluate",
        headers=HEADERS,
        json={"idempotency_key": key},
    )


def review(client, approve=True, key="review-1"):
    return client.post(
        f"{BASE}/review",
        headers=HEADERS,
        json={"approve": approve, "idempotency_key": key},
    )


def publish(client, key="pub-1"):
    return client.post(
        f"{BASE}/publish",
        headers=HEADERS,
        json={"idempotency_key": key},
    )


def rollback(client, key="rb-1"):
    return client.post(
        "/api/guided/candidates/rollback",
        headers=HEADERS,
        json={"idempotency_key": key},
    )


def run_lifecycle(client, login, wait_state):
    """developer build+evaluate -> approver review+publish (all gates)."""
    login(DEVELOPER)
    assert build(client).status_code == 201
    response = evaluate(client)
    assert response.status_code == 201, response.text
    task_id = response.json()["task_id"]
    view = wait_state(task_id, {"evaluated"})
    assert view["written"] is False
    evaluation = view["evaluation"]
    assert evaluation["result"] == "PASS"
    assert evaluation["holdout_ticket_id"] == "PKG-N-003"
    assert evaluation["baseline_advice"]["to_team"] == "delivered"
    assert evaluation["candidate_advice"]["to_team"] == "signed"
    login(APPROVER)
    inbox = client.get("/api/guided/candidates", headers=HEADERS).json()
    assert inbox["items"][0]["state"] == "REVIEW"
    assert inbox["items"][0]["evaluation"]["result"] == "PASS"
    assert review(client).status_code == 201
    assert publish(client).status_code == 201
    return task_id


def test_publish_pins_new_version_end_to_end(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    run_lifecycle(client, login, wait_state)
    north = guided.tenants["north"]
    assert north.active_binding == "bind-north-gray"
    definition = north.experts.get(EXPERT_ID, CANDIDATE_VERSION)
    assert definition["status"] == "PUBLISHED"
    assert definition["seed"] is False
    login(EMPLOYEE)
    task = submit_read("PKG-N-001", "read-v2")
    view = wait_state(task["task_id"], {"advice_dispatch"})
    assert view["evidence"]["expert_version"] == CANDIDATE_VERSION
    assert view["advice"] == {
        "recommendation": "dispatch",
        "to_team": "signed",
    }
    applied = client.post(
        f"/api/guided/tasks/{task['task_id']}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": "apply-v2",
            "expected_version": 1,
            "params": {"to_team": "signed"},
        },
    )
    assert applied.status_code == 201, applied.text
    write_task_id = applied.json()["task_id"]
    wait_state(write_task_id, {"awaiting_approval"})
    login(APPROVER)
    approval_id = applied.json()["approval_id"]
    decided = client.post(
        f"/api/guided/approvals/{approval_id}/decide",
        headers=HEADERS,
        json={"approve": True},
    )
    assert decided.status_code == 200, decided.text
    login(EMPLOYEE)
    accepted = wait_state(write_task_id, {"accepted"})
    assert accepted["written"] is True
    assert north.tickets["PKG-N-001"]["owner_team"] == "signed"
    events = {e["event_type"] for e in north.audit.list_audits()}
    assert {
        "candidate_built",
        "candidate_evaluated",
        "candidate_reviewed",
        "candidate_published",
    } <= events


def test_in_flight_run_never_drifts_on_rollback(
    client,
    guided,
    login,
    submit_read,
    wait_state,
    monkeypatch,
):
    run_lifecycle(client, login, wait_state)
    gate = threading.Event()
    original = worker_module.run_status_agent

    async def stalled(*args):
        while not gate.is_set():
            await asyncio.sleep(0.02)
        return await original(*args)

    monkeypatch.setattr(worker_module, "run_status_agent", stalled)
    login(EMPLOYEE)
    in_flight = submit_read("PKG-N-001", "read-inflight")
    view = wait_state(in_flight["task_id"], {"executing"})
    assert view["evidence"]["expert_version"] == CANDIDATE_VERSION
    login(APPROVER)
    response = rollback(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["rollback_to_version"] == EXPERT_VERSION
    assert body["in_flight_unchanged"] is True
    assert CANDIDATE_VERSION in body["in_flight_versions"]
    login(EMPLOYEE)
    after = submit_read("PKG-N-001", "read-after")
    queued = client.get(f"/api/guided/tasks/{after['task_id']}").json()
    assert queued["evidence"]["expert_version"] == EXPERT_VERSION
    gate.set()
    kept = wait_state(in_flight["task_id"], {"advice_dispatch"})
    assert kept["advice"]["to_team"] == "signed"
    assert kept["evidence"]["expert_version"] == CANDIDATE_VERSION
    fresh = wait_state(after["task_id"], {"advice_dispatch"})
    assert fresh["advice"]["to_team"] == "delivered"
    assert fresh["evidence"]["expert_version"] == EXPERT_VERSION
    assert guided.tenants["north"].active_binding is None


def test_rollback_only_changes_new_bindings(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    run_lifecycle(client, login, wait_state)
    login(EMPLOYEE)
    first = submit_read("PKG-N-001", "read-gray")
    gray = wait_state(first["task_id"], {"advice_dispatch"})
    assert gray["advice"]["to_team"] == "signed"
    login(APPROVER)
    assert rollback(client).status_code == 201
    again = rollback(client, key="rb-2")
    assert again.status_code == 409
    assert again.json()["code"] == "conflict"
    north = guided.tenants["north"]
    assert north.active_binding is None
    # The published definition stays; only the gray binding was removed.
    assert north.experts.get(EXPERT_ID, CANDIDATE_VERSION)["status"] == (
        "PUBLISHED"
    )
    login(EMPLOYEE)
    second = submit_read("PKG-N-001", "read-seed")
    seed_view = wait_state(second["task_id"], {"advice_dispatch"})
    assert seed_view["advice"]["to_team"] == "delivered"
    assert seed_view["evidence"]["expert_version"] == EXPERT_VERSION


def test_failed_evaluation_rejects_and_blocks_publish(
    client,
    guided,
    login,
    wait_state,
    monkeypatch,
):
    original = worker_module.run_status_agent

    async def wrong_candidate(run_context, ticket_id, workspace, record):
        report = await original(run_context, ticket_id, workspace, record)
        if run_context.expert_version == CANDIDATE_VERSION:
            report["advice"] = {**report["advice"], "to_team": "delivered"}
        return report

    monkeypatch.setattr(worker_module, "run_status_agent", wrong_candidate)
    login(DEVELOPER)
    assert build(client).status_code == 201
    task_id = evaluate(client).json()["task_id"]
    view = wait_state(task_id, {"failed"})
    assert view["evaluation"]["result"] == "FAIL"
    detail = client.get(BASE, headers=HEADERS).json()
    assert detail["candidate"]["state"] == "REJECTED"
    assert detail["candidate"]["rejection_reason"]
    login(APPROVER)
    assert review(client).status_code == 409
    assert publish(client).status_code == 409
    assert guided.tenants["north"].active_binding is None


def test_permission_beyond_grant_rejected(client, guided, login):
    login(DEVELOPER)
    response = build(client, caps=["parcels.write"])
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "candidate_rejected"
    assert response.json()["message"] == "permission_beyond_grant"
    north = guided.tenants["north"]
    assert north.candidates.get(CANDIDATE_ID, 1) is None


def test_content_equals_baseline_rejected():
    digest = status_seed().expert_digest
    with pytest.raises(LearningRejected) as exc:
        build_candidate(
            scope={
                "deployment_id": "preview",
                "tenant_id": "north",
                "workspace_id": "north-ops",
            },
            candidate_id="cand-x",
            candidate_type="EXPERT_CONFIG",
            content_digest=digest,
            base_skill_digest=digest,
            source_records=[],
            permission_diff_ref={"ref": "obj://permissions/x"},
            test_set_ref={"ref": "obj://holdout/x"},
        )
    assert exc.value.reason == "content_equals_baseline"


def test_self_review_denied(client, guided, login, wait_state):
    login(DEVELOPER)
    assert build(client).status_code == 201
    task_id = evaluate(client).json()["task_id"]
    wait_state(task_id, {"evaluated"})
    login(APPROVER)
    guided.tenants["north"].candidate_generators[CANDIDATE_ID] = APPROVER
    response = review(client)
    assert response.status_code == 403
    assert response.json()["code"] == "no_self_approval"


def test_candidate_routes_are_capability_gated(client, login):
    login(EMPLOYEE)
    assert build(client).status_code == 403
    assert build(client).json()["code"] == "capability_required"
    assert evaluate(client).status_code == 403
    assert review(client).status_code == 403
    assert publish(client).status_code == 403
    assert rollback(client).status_code == 403
    listed = client.get("/api/guided/candidates", headers=HEADERS)
    assert listed.status_code == 403
    login(APPROVER)
    assert build(client).status_code == 403
    login(DEVELOPER)
    listed = client.get("/api/guided/candidates", headers=HEADERS)
    assert listed.status_code == 403
    assert listed.json()["code"] == "capability_required"
    assert review(client).status_code == 403


def test_evaluate_requires_draft_and_build_is_idempotent(client, login):
    login(DEVELOPER)
    first = build(client)
    assert first.status_code == 201
    replay = build(client)
    assert replay.status_code == 200
    assert replay.json() == first.json()
    conflict = build(client, caps=["parcels.read", "parcels.read"])
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "idempotency_payload_conflict"
    assert evaluate(client).status_code == 201
    again = evaluate(client, key="eval-2")
    assert again.status_code == 409
    assert again.json()["code"] == "conflict"


def test_candidate_detail_is_tenant_scoped(client, login):
    login(DEVELOPER)
    assert build(client).status_code == 201
    detail = client.get(BASE, headers=HEADERS).json()
    assert detail["candidate"]["state"] == "DRAFT"
    assert detail["generator_id"] == DEVELOPER
    assert detail["evaluation"] is None
    login("south-developer")
    foreign = client.get(BASE, headers=HEADERS)
    assert foreign.status_code == 404
    assert build(client).status_code == 201
    south = client.get(
        "/api/guided/candidates/cand-south-status",
        headers=HEADERS,
    )
    assert south.status_code == 200
