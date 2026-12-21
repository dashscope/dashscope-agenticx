# -*- coding: utf-8 -*-
"""J02: claim bumps fencing, revision CAS rejects duplicate delivery, expired
lease takeover fences out a revived old worker, suspend/resume, no backward
lifecycle. In-memory only; a real 2-worker cluster is deferred to infra."""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import (
    ContractError,
    FencingConflict,
    IllegalTransition,
)
from dashscope_agenticx_platform.repositories import (
    RunRepository,
    TaskRepository,
)

T0 = "2026-12-15T00:00:00Z"
T20 = "2026-12-15T00:00:20Z"


async def _seed_run(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
    run_id="run-1",
):
    tasks = TaskRepository(store, scope, resolver)
    async with tx() as uow:
        tasks.submit(
            uow,
            task_id=f"task-{run_id}",
            run_id=run_id,
            idempotency_key=f"k-{run_id}",
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )
    return RunRepository(store, scope)


async def test_claim_bumps_fencing(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    runs = await _seed_run(store, scope, resolver, seed_ref, principal, tx)
    async with tx() as uow:
        run = runs.claim(
            uow,
            "run-1",
            worker_id="w1",
            now=T0,
            lease_seconds=30,
            expected_revision=0,
        )
    assert run["state"] == "RUNNING"
    assert run["fencing_token"] == 1
    assert run["lease_owner"] == "w1"
    assert run["revision"] == 1


async def test_duplicate_delivery_rejected(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    runs = await _seed_run(store, scope, resolver, seed_ref, principal, tx)
    async with tx() as uow:
        runs.claim(
            uow,
            "run-1",
            worker_id="w1",
            now=T0,
            lease_seconds=30,
            expected_revision=0,
        )
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            runs.claim(
                uow,
                "run-1",
                worker_id="w2",
                now=T0,
                lease_seconds=30,
                expected_revision=0,  # stale: revision is now 1
            )


async def test_stale_worker_write_rejected(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    runs = await _seed_run(store, scope, resolver, seed_ref, principal, tx)
    async with tx() as uow:
        runs.claim(
            uow,
            "run-1",
            worker_id="w1",
            now=T0,
            lease_seconds=30,
            expected_revision=0,
        )
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            runs.advance(
                uow,
                "run-1",
                "body_complete_no_verification",
                "SUCCEEDED",
                expected_revision=1,
                fencing_token=0,  # old owner token
            )


async def test_expired_lease_takeover_fences_old_worker(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    runs = await _seed_run(store, scope, resolver, seed_ref, principal, tx)
    async with tx() as uow:
        runs.claim(
            uow,
            "run-1",
            worker_id="w1",
            now=T0,
            lease_seconds=10,
            expected_revision=0,
        )
    async with tx() as uow:
        taken = runs.takeover(
            uow,
            "run-1",
            worker_id="w2",
            now=T20,
            lease_seconds=30,
            expected_revision=1,
        )
    assert taken["fencing_token"] == 2
    assert taken["lease_owner"] == "w2"
    assert taken["state"] == "RUNNING"  # no backward lifecycle
    # The revived old worker (token 1) can no longer write.
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            runs.advance(
                uow,
                "run-1",
                "body_complete_no_verification",
                "SUCCEEDED",
                expected_revision=2,
                fencing_token=1,
            )


async def test_takeover_before_expiry_rejected(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    runs = await _seed_run(store, scope, resolver, seed_ref, principal, tx)
    async with tx() as uow:
        runs.claim(
            uow,
            "run-1",
            worker_id="w1",
            now=T0,
            lease_seconds=60,
            expected_revision=0,
        )
    with pytest.raises(ContractError):
        async with tx() as uow:
            runs.takeover(
                uow,
                "run-1",
                worker_id="w2",
                now=T20,
                lease_seconds=30,
                expected_revision=1,
            )


async def test_suspend_and_resume(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    runs = await _seed_run(store, scope, resolver, seed_ref, principal, tx)
    async with tx() as uow:
        runs.claim(
            uow,
            "run-1",
            worker_id="w1",
            now=T0,
            lease_seconds=30,
            expected_revision=0,
        )
    async with tx() as uow:
        suspended = runs.advance(
            uow,
            "run-1",
            "RunSuspendRequest(WAIT_APPROVAL)",
            "WAITING_APPROVAL",
            expected_revision=1,
            fencing_token=1,
        )
    assert suspended["state"] == "WAITING_APPROVAL"
    async with tx() as uow:
        resumed = runs.advance(
            uow,
            "run-1",
            "resume_ticket_validated",
            "RUNNING",
            expected_revision=2,
            fencing_token=1,
        )
    assert resumed["state"] == "RUNNING"


async def test_no_backward_to_queued(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    runs = await _seed_run(store, scope, resolver, seed_ref, principal, tx)
    async with tx() as uow:
        runs.claim(
            uow,
            "run-1",
            worker_id="w1",
            now=T0,
            lease_seconds=30,
            expected_revision=0,
        )
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            runs.advance(
                uow,
                "run-1",
                "worker_claim",
                "QUEUED",
                expected_revision=1,
                fencing_token=1,
            )


async def test_unknown_side_effects_needs_reconciliation(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    runs = await _seed_run(store, scope, resolver, seed_ref, principal, tx)
    async with tx() as uow:
        runs.claim(
            uow,
            "run-1",
            worker_id="w1",
            now=T0,
            lease_seconds=30,
            expected_revision=0,
        )
    async with tx() as uow:
        run = runs.advance(
            uow,
            "run-1",
            "unknown_side_effects|unrecoverable_environment",
            "NEEDS_RECONCILIATION",
            expected_revision=1,
            fencing_token=1,
        )
    assert run["state"] == "NEEDS_RECONCILIATION"
    # No auto-replay back to RUNNING; only trusted reconciliation resolves.
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            runs.advance(
                uow,
                "run-1",
                "resume_ticket_validated",
                "RUNNING",
                expected_revision=2,
                fencing_token=1,
            )
