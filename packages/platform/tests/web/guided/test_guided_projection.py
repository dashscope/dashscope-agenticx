# -*- coding: utf-8 -*-
"""A3: projection truth table — badges derived from records only, queue
reasons from facts, body/reconciliation gating, UNVERIFIED never success."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest
from dashscope_agenticx_platform.repositories.base import new_record
from dashscope_agenticx_platform.web.guided.projection import (
    READ_KIND,
    WRITE_KIND,
    audit_timeline,
    business_state,
    queue_reason,
    task_view,
)

SCOPE = {
    "deployment_id": "preview",
    "tenant_id": "north",
    "workspace_id": "north-ops",
}
DIGEST = "sha256:" + "ab" * 32
ADVICE = {
    "ticket_id": "PKG-N-001",
    "recommendation": "dispatch",
    "to_team": "delivered",
    "reason": "delivery_scan_status_lag",
}
MANUAL = {**ADVICE, "recommendation": "manual", "to_team": None}


def _task(kind=READ_KIND, state="ACTIVE"):
    return new_record(
        "Task",
        SCOPE,
        state,
        task_id="task-1",
        kind=kind,
        actor_id="north-employee",
        actor_type="human",
        expert_id="expert-seed-parcel-status",
        expert_version="0.1.0",
        expert_digest=DIGEST,
        revision=0,
    )


def _run(state="RUNNING", run_id="run-1"):
    return new_record(
        "Run",
        SCOPE,
        state,
        run_id=run_id,
        task_id="task-1",
        fencing_token=1,
        lease_owner="guided-worker",
        revision=1,
    )


@pytest.mark.parametrize(
    "kind,run_state,advice,acceptance,expected,written",
    [
        (READ_KIND, "QUEUED", None, None, "queued", False),
        (READ_KIND, "RUNNING", None, None, "executing", False),
        (READ_KIND, "VERIFYING", None, None, "executing", False),
        (READ_KIND, "SUCCEEDED", ADVICE, None, "advice_dispatch", False),
        (READ_KIND, "SUCCEEDED", MANUAL, None, "advice_manual", False),
        (READ_KIND, "FAILED", None, None, "failed", False),
        (READ_KIND, "CANCELLED", None, None, "cancelled", False),
        (WRITE_KIND, "QUEUED", None, None, "queued", False),
        (WRITE_KIND, "RUNNING", None, None, "dispatching", False),
        (
            WRITE_KIND,
            "WAITING_APPROVAL",
            None,
            None,
            "awaiting_approval",
            False,
        ),
        (
            WRITE_KIND,
            "NEEDS_RECONCILIATION",
            None,
            None,
            "unknown",
            False,
        ),
        (
            WRITE_KIND,
            "SUCCEEDED",
            None,
            {"acceptance_state": "ACCEPTED"},
            "accepted",
            True,
        ),
        (
            WRITE_KIND,
            "SUCCEEDED",
            None,
            {"acceptance_state": "UNVERIFIED"},
            "executed_unverified",
            False,
        ),
        (WRITE_KIND, "CANCELLED", None, None, "cancelled", False),
        (WRITE_KIND, "FAILED", None, None, "failed", False),
    ],
)
def test_business_state_truth_table(
    kind,
    run_state,
    advice,
    acceptance,
    expected,
    written,
):
    task, run = _task(kind), _run(run_state)
    assert business_state(task, run, advice=advice, acceptance=acceptance) == (
        expected
    )
    view = task_view(task, run, advice=advice, acceptance=acceptance)
    assert view["business_state"] == expected
    assert view["written"] is written


def test_cancelled_write_label_and_accepted_label():
    cancelled = task_view(_task(WRITE_KIND), _run("CANCELLED"))
    assert cancelled["label"] == "已拒绝、已取消（未写入）"
    accepted = task_view(
        _task(WRITE_KIND, state="VERIFIED"),
        _run("SUCCEEDED"),
        acceptance={"acceptance_state": "ACCEPTED"},
    )
    assert accepted["label"] == "已验收（已写入）"
    assert accepted["written"] is True


def test_queue_reason_from_records():
    running = _run("RUNNING")
    queued = _run("QUEUED", run_id="run-2")
    runs = [running, queued]
    assert queue_reason(queued, runs, max_concurrent=1) == {
        "code": "concurrency_cap",
        "running": 1,
        "max_concurrent": 1,
        "position": 1,
    }
    assert queue_reason(queued, runs, max_concurrent=2)["code"] == (
        "fair_queue"
    )
    assert queue_reason(running, runs, max_concurrent=1) is None


def test_advice_detail_requires_body_read():
    task, run = _task(), _run("SUCCEEDED")
    view = task_view(task, run, advice=ADVICE)
    assert view["advice"] == {
        "recommendation": "dispatch",
        "to_team": "delivered",
    }
    assert "advice_detail" not in view
    assert view["withheld"] == ["advice_detail"]
    privileged = task_view(
        task,
        run,
        advice=ADVICE,
        capabilities=frozenset({"body_read"}),
    )
    assert privileged["advice_detail"] == ADVICE
    assert not privileged["withheld"]


def test_unverified_is_never_success():
    run = _run("SUCCEEDED")
    unverified = task_view(_task(state="ACTIVE"), run, advice=ADVICE)
    assert unverified["summary"]["success"] is False
    verified = task_view(_task(state="VERIFIED"), run, advice=ADVICE)
    assert verified["summary"]["success"] is True


def test_reconciliation_ref_is_gated():
    task, run = _task(WRITE_KIND), _run("NEEDS_RECONCILIATION")
    action = {
        "action_id": "act-1",
        "state": "UNKNOWN",
        "current_attempt_id": "att-1",
        "dispatch_claim_ref": "claim-1",
        "arguments_digest": DIGEST,
        "receipt_ref": None,
    }
    view = task_view(task, run, action=action)
    assert view["summary"]["details_ref"] is None
    assert "reconciliation" in view["summary"]["withheld"]
    assert "usage_unknown" in view["summary"]["surfaced"]
    capped = task_view(
        task,
        run,
        action=action,
        capabilities=frozenset({"reconciliation_read"}),
    )
    assert capped["summary"]["details_ref"] == "reconcile://act-1"
    assert capped["evidence"]["action_ref"] == "act-1"
    assert capped["evidence"]["claim_ref"] == "claim-1"


def test_audit_timeline_filters_and_redacts():
    audits = [
        {
            "task_id": "task-1",
            "event_type": "task_submitted",
            "api_key": "sk-0123456789abcdef0123",
        },
        {"task_id": "task-2", "event_type": "other"},
    ]
    out = audit_timeline(audits, task_id="task-1")
    assert len(out) == 1
    assert out[0]["event_type"] == "task_submitted"
    assert "api_key" not in out[0]
