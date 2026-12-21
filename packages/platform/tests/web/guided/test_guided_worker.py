# -*- coding: utf-8 -*-
"""A4: worker over repository facts — read verification, approval suspend /
resume, unique dispatch + receipt acceptance, expiry sweep, revocation at
resume, lost-response reconciliation seam. No HTTP here (routes are A5)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio

import pytest
from dashscope_agenticx_platform.web.dto import content_digest
from dashscope_agenticx_platform.web.guided.catalog import CATALOG_ID
from dashscope_agenticx_platform.web.guided.composition import (
    DISPATCH_TOOL_REF,
    GuidedState,
    Tx,
)
from dashscope_agenticx_platform.web.guided.projection import business_state
from dashscope_agenticx_platform.web.guided.agents import (
    seed_execution_ref,
)
from dashscope_agenticx_platform.web.guided.worker import GuidedWorker

EMPLOYEE = "north-employee"
APPROVER = "north-approver"


@pytest.fixture
def state():
    return GuidedState()


@pytest.fixture
def ctx(state):
    return state.tenants["north"]


@pytest.fixture
def worker(state):
    return GuidedWorker(state)


async def submit_read(
    ctx,
    *,
    task_id,
    run_id,
    ticket_id,
    actor_id=EMPLOYEE,
):
    key = f"{actor_id}:{task_id}"
    async with Tx(ctx.scope) as uow:
        ctx.tasks.submit(
            uow,
            task_id=task_id,
            run_id=run_id,
            idempotency_key=key,
            expert_ref=seed_execution_ref(ctx.scope),
            authenticated_principal={
                "actor_id": actor_id,
                "actor_type": "human",
            },
            request={"kind": "business", "ticket_id": ticket_id},
        )
        uow.stage(
            lambda: ctx.inputs.__setitem__(
                task_id,
                {"ticket_id": ticket_id},
            ),
        )


async def submit_write(
    ctx,
    *,
    task_id="task-w1",
    run_id="run-w1",
    ticket_id="PKG-N-001",
    to_team="delivered",
    expected_version=1,
    actor_id=EMPLOYEE,
    key="key-w1",
):
    params = {
        "ticket_id": ticket_id,
        "to_team": to_team,
        "expected_version": expected_version,
    }
    digest = content_digest(params)
    operation_id = f"{actor_id}:{key}"
    intent = {
        "ticket_id": ticket_id,
        "to_team": to_team,
        "expected_version": expected_version,
        "params_digest": digest,
        "operation_id": operation_id,
        "action_id": f"act-{task_id}",
        "approval_id": f"ap-{task_id}",
        "suspension_id": f"sus-{run_id}",
        "claim_id": f"claim-{task_id}",
        "attempt_id": f"att-{task_id}",
    }
    async with Tx(ctx.scope) as uow:
        ctx.tasks.submit(
            uow,
            task_id=task_id,
            run_id=run_id,
            idempotency_key=operation_id,
            expert_ref=seed_execution_ref(ctx.scope),
            authenticated_principal={
                "actor_id": actor_id,
                "actor_type": "human",
            },
            request={"kind": "dispatch_write"},
        )
        ctx.actions.propose(
            uow,
            action_id=intent["action_id"],
            task_id=task_id,
            run_id=run_id,
            tool_ref=DISPATCH_TOOL_REF,
            effect="write",
            arguments_digest=digest,
            idempotency_key=operation_id,
        )
        uow.stage(lambda: ctx.intents.__setitem__(task_id, intent))
    return intent


async def decide(ctx, approval_id, *, approve, decided_by=APPROVER):
    approval = ctx.approvals.get_approval(approval_id)
    action = ctx.actions.get_action(approval["action_ref"])
    suspension = next(
        s
        for s in ctx.suspensions.list_suspensions()
        if s["run_id"] == action["run_id"]
    )
    async with Tx(ctx.scope) as uow:
        ctx.flow.decide(
            uow,
            approval_id,
            approve=approve,
            decided_by=decided_by,
            action_id=action["action_id"],
            fencing_token=action["fencing_token"],
            suspension_id=suspension["suspension_id"],
        )


async def test_pin_catalog(state):
    snapshot = await state.pin_catalog()
    assert snapshot.catalog_id == CATALOG_ID
    assert state.registry.require(CATALOG_ID).digest == snapshot.digest


async def test_read_task_reaches_verified_advice(ctx, worker):
    await submit_read(
        ctx,
        task_id="task-1",
        run_id="run-1",
        ticket_id="PKG-N-001",
    )
    await worker.tick()
    run = ctx.runs.get_run("run-1")
    task = ctx.tasks.get_task("task-1")
    assert run["state"] == "SUCCEEDED"
    assert task["state"] == "VERIFIED"
    assert run["report"]["advice"] == {
        "ticket_id": "PKG-N-001",
        "recommendation": "dispatch",
        "to_team": "delivered",
        "reason": "delivery_scan_status_lag",
    }
    # Read tasks never carry a business receipt: acceptance stays UNVERIFIED.
    assert run["acceptance"]["acceptance_state"] == "UNVERIFIED"
    assert ctx.tickets["PKG-N-001"]["owner_team"] == "in_transit"
    assert ctx.tickets["PKG-N-001"]["version"] == 1
    events = {a["event_type"] for a in ctx.audit.list_audits()}
    assert {"run_claimed", "run_verified"} <= events
    service = [
        a for a in ctx.audit.list_audits() if a["actor_type"] == "service"
    ]
    assert service
    assert all(a["actor_id"] == "guided-worker" for a in service)


async def test_conflict_parcel_advises_manual(ctx, worker):
    await submit_read(
        ctx,
        task_id="task-1",
        run_id="run-1",
        ticket_id="PKG-N-002",
    )
    await worker.tick()
    run = ctx.runs.get_run("run-1")
    assert run["state"] == "SUCCEEDED"
    assert run["report"]["advice"]["recommendation"] == "manual"
    assert run["report"]["advice"]["to_team"] is None


async def test_agent_failure_is_definite_failure(ctx, worker, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(
        "dashscope_agenticx_platform.web.guided.worker.run_status_agent",
        boom,
    )
    await submit_read(
        ctx,
        task_id="task-1",
        run_id="run-1",
        ticket_id="PKG-N-001",
    )
    await worker.tick()
    run = ctx.runs.get_run("run-1")
    assert run["state"] == "FAILED"
    assert run["failure_reason"] == "agent_failed"
    assert ctx.tasks.get_task("task-1")["state"] == "VERIFICATION_FAILED"
    assert run["acceptance"]["acceptance_state"] == "FAILED"


async def test_write_flow_suspend_approve_dispatch_accept(
    state,
    ctx,
    worker,
):
    await submit_read(
        ctx,
        task_id="task-1",
        run_id="run-1",
        ticket_id="PKG-N-001",
    )
    await worker.tick()
    intent = await submit_write(ctx)
    await worker.tick()

    # Suspended for approval: the run slot is released, nothing written.
    run = ctx.runs.get_run("run-w1")
    assert run["state"] == "WAITING_APPROVAL"
    assert ctx.approvals.get_approval(intent["approval_id"])["state"] == (
        "REQUESTED"
    )
    assert ctx.actions.get_action(intent["action_id"])["state"] == (
        "WAITING_APPROVAL"
    )
    assert ctx.ledger.get("tickets", intent["operation_id"]) is None
    assert ctx.tickets["PKG-N-001"]["version"] == 1

    await decide(ctx, intent["approval_id"], approve=True)
    await worker.tick()

    run = ctx.runs.get_run("run-w1")
    assert run["state"] == "SUCCEEDED"
    assert run["acceptance"]["acceptance_state"] == "ACCEPTED"
    assert run["acceptance"]["receipt_ref"] == (
        f"obj://tickets/{intent['operation_id']}/receipt"
    )
    assert ctx.tasks.get_task("task-w1")["state"] == "VERIFIED"
    assert ctx.actions.get_action(intent["action_id"])["state"] == (
        "SUCCEEDED"
    )
    assert ctx.claims.get_claim(intent["claim_id"])["state"] == (
        "SEND_CONFIRMED"
    )
    assert (
        ctx.suspensions.get_suspension(intent["suspension_id"])["state"]
        == "RESOLVED"
    )
    assert ctx.tickets["PKG-N-001"] == {
        "ticket_id": "PKG-N-001",
        "owner_team": "delivered",
        "version": 2,
    }
    record = ctx.ledger.get("tickets", intent["operation_id"])
    assert record["state"] == "COMMITTED"
    assert state.tenants["south"].tickets["PKG-S-001"]["owner_team"] == (
        "in_transit"
    )
    events = {a["event_type"] for a in ctx.audit.list_audits()}
    assert {
        "approval_requested",
        "dispatch_resumed",
        "dispatch_claimed",
        "dispatch_confirmed",
    } <= events

    # Repeated ticks never produce a second business effect.
    await worker.tick()
    assert ctx.tickets["PKG-N-001"]["version"] == 2
    assert ctx.runs.get_run("run-w1")["state"] == "SUCCEEDED"


async def test_waiting_approval_releases_slot(ctx, worker):
    ctx.scheduler.set_max_concurrent(1)
    await submit_write(ctx)
    await worker.tick()
    assert ctx.runs.get_run("run-w1")["state"] == "WAITING_APPROVAL"
    await submit_read(
        ctx,
        task_id="task-2",
        run_id="run-2",
        ticket_id="PKG-N-001",
    )
    await worker.tick()
    assert ctx.runs.get_run("run-2")["state"] == "SUCCEEDED"
    assert ctx.runs.get_run("run-w1")["state"] == "WAITING_APPROVAL"


async def test_cap_keeps_second_run_queued(ctx, worker):
    ctx.scheduler.set_max_concurrent(1)
    await submit_read(
        ctx,
        task_id="task-1",
        run_id="run-1",
        ticket_id="PKG-N-001",
    )
    async with Tx(ctx.scope) as uow:
        ctx.scheduler.admit_and_claim(
            uow,
            task_id="task-1",
            run_id="run-1",
            worker_id="other-worker",
            now="2027-01-01T00:00:00Z",
            lease_seconds=60,
            expected_task_revision=0,
            expected_run_revision=0,
        )
    await submit_read(
        ctx,
        task_id="task-2",
        run_id="run-2",
        ticket_id="PKG-N-001",
    )
    await worker.tick()
    assert ctx.runs.get_run("run-2")["state"] == "QUEUED"
    assert ctx.tasks.get_task("task-2")["state"] == "CREATED"


async def test_expiry_sweep_cancels_with_zero_writes(state, ctx):
    await submit_write(ctx)
    worker = GuidedWorker(state)
    await worker.tick()
    assert ctx.runs.get_run("run-w1")["state"] == "WAITING_APPROVAL"
    await asyncio.sleep(1.05)
    sweeper = GuidedWorker(state, approval_ttl_seconds=0)
    await sweeper.tick()
    assert ctx.approvals.get_approval("ap-task-w1")["state"] == "EXPIRED"
    assert ctx.actions.get_action("act-task-w1")["state"] == "DENIED"
    run = ctx.runs.get_run("run-w1")
    assert run["state"] == "CANCELLED"
    assert run["cancel_reason"] == "approval_expired"
    assert ctx.tasks.get_task("task-w1")["state"] == "CANCELLED"
    assert ctx.suspensions.get_suspension("sus-run-w1")["state"] == (
        "CANCELLED"
    )
    assert ctx.ledger.get("tickets", f"{EMPLOYEE}:key-w1") is None
    assert ctx.tickets["PKG-N-001"]["version"] == 1


async def test_policy_revocation_at_resume_cancels(ctx, worker):
    intent = await submit_write(ctx)
    await worker.tick()
    await decide(ctx, intent["approval_id"], approve=True)
    # Admin policy change while waiting: revision bump + epoch revocation.
    ctx.policy["revision"] += 1
    ctx.authority.revoke(ctx.scope)
    await worker.tick()
    run = ctx.runs.get_run("run-w1")
    assert run["state"] == "CANCELLED"
    assert run["cancel_reason"] == "approval_invalid_at_resume"
    assert ctx.tasks.get_task("task-w1")["state"] == "CANCELLED"
    assert ctx.actions.get_action(intent["action_id"])["state"] == (
        "CANCELLED"
    )
    assert (
        ctx.suspensions.get_suspension(intent["suspension_id"])["state"]
        == "CANCELLED"
    )
    assert ctx.ledger.get("tickets", intent["operation_id"]) is None
    assert ctx.tickets["PKG-N-001"]["version"] == 1


async def test_lost_response_goes_needs_reconciliation(ctx, worker):
    ctx.fault["lose_response"] = True
    intent = await submit_write(ctx)
    await worker.tick()
    await decide(ctx, intent["approval_id"], approve=True)
    await worker.tick()
    run = ctx.runs.get_run("run-w1")
    task = ctx.tasks.get_task("task-w1")
    assert run["state"] == "NEEDS_RECONCILIATION"
    assert ctx.actions.get_action(intent["action_id"])["state"] == "UNKNOWN"
    assert ctx.claims.get_claim(intent["claim_id"])["state"] == "UNKNOWN"
    assert business_state(task, run) == "unknown"
    # The effect committed; only the response was lost. Never auto-replay.
    assert ctx.tickets["PKG-N-001"]["version"] == 2
    assert ctx.ledger.get("tickets", intent["operation_id"]) is not None
