# -*- coding: utf-8 -*-
"""J01: idempotent submit, fixed expert pins, forged-principal rejection,
atomic task+run creation, cross-scope isolation. No DB, no agent execution.
"""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import CapabilityDenied
from dashscope_agenticx_platform.repositories import (
    RunRepository,
    SubmitRejected,
    TaskRepository,
)


async def test_duplicate_submit_is_idempotent(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo = TaskRepository(store, scope, resolver)
    async with tx() as uow:
        first = repo.submit(
            uow,
            task_id="task-1",
            run_id="run-1",
            idempotency_key="k1",
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )
    async with tx() as uow:
        again = repo.submit(
            uow,
            task_id="task-2",
            run_id="run-2",
            idempotency_key="k1",
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )
    assert again["task_id"] == first["task_id"] == "task-1"
    assert len(repo.list_tasks()) == 1


async def test_expert_pins_fixed_from_catalog(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo = TaskRepository(store, scope, resolver)
    forged = dict(seed_ref, build_ref="build://forged")
    async with tx() as uow:
        task = repo.submit(
            uow,
            task_id="task-1",
            run_id="run-1",
            idempotency_key="k1",
            expert_ref=forged,
            authenticated_principal=principal,
        )
    # The canonical catalog pins win; the client cannot forge the version.
    assert task["expert_version"] == "0.1.0"
    assert task["expert_id"] == "expert-seed-crm"


async def test_forged_expert_version_rejected(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo = TaskRepository(store, scope, resolver)
    forged = dict(seed_ref, expert_version="9.9.9")
    with pytest.raises(SubmitRejected):
        async with tx() as uow:
            repo.submit(
                uow,
                task_id="task-1",
                run_id="run-1",
                idempotency_key="k1",
                expert_ref=forged,
                authenticated_principal=principal,
            )
    assert repo.list_tasks() == []


async def test_forged_principal_rejected(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo = TaskRepository(store, scope, resolver)
    with pytest.raises(CapabilityDenied):
        async with tx() as uow:
            repo.submit(
                uow,
                task_id="task-1",
                run_id="run-1",
                idempotency_key="k1",
                expert_ref=seed_ref,
                authenticated_principal=principal,
                request={"actor_id": "admin-victim", "actor_type": "human"},
            )
    assert repo.list_tasks() == []


async def test_principal_stored_from_authenticated_identity(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo = TaskRepository(store, scope, resolver)
    async with tx() as uow:
        task = repo.submit(
            uow,
            task_id="task-1",
            run_id="run-1",
            idempotency_key="k1",
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )
    assert task["actor_id"] == "user-1"
    assert task["actor_type"] == "human"


async def test_unresolved_expert_rejected(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo = TaskRepository(store, scope, resolver)
    bad = dict(seed_ref, expert_id="expert-unknown")
    with pytest.raises(SubmitRejected):
        async with tx() as uow:
            repo.submit(
                uow,
                task_id="task-1",
                run_id="run-1",
                idempotency_key="k1",
                expert_ref=bad,
                authenticated_principal=principal,
            )
    assert repo.list_tasks() == []


async def test_task_and_run_atomic_rollback(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo = TaskRepository(store, scope, resolver)
    runs = RunRepository(store, scope)
    uow = tx().uow
    await uow.begin(scope)
    repo.submit(
        uow,
        task_id="task-1",
        run_id="run-1",
        idempotency_key="k1",
        expert_ref=seed_ref,
        authenticated_principal=principal,
    )
    await uow.rollback()
    await uow.close()
    # A failed commit leaves neither the task nor the queued run.
    assert repo.get_task("task-1") is None
    assert runs.get_run("run-1") is None
    assert repo.list_tasks() == []


async def test_task_and_run_commit_together(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo = TaskRepository(store, scope, resolver)
    runs = RunRepository(store, scope)
    async with tx() as uow:
        repo.submit(
            uow,
            task_id="task-1",
            run_id="run-1",
            idempotency_key="k1",
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )
    assert repo.get_task("task-1")["state"] == "CREATED"
    assert runs.get_run("run-1")["state"] == "QUEUED"


async def test_cross_tenant_reads_never_leak(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo_a = TaskRepository(store, scope, resolver)
    scope_b = dict(scope, tenant_id="t-2")
    ref_b = dict(
        seed_ref,
        scope={
            "deployment_id": "dep-1",
            "tenant_id": "t-2",
            "workspace_id": "ws-1",
        },
    )
    repo_b = TaskRepository(store, scope_b, resolver)
    async with tx() as uow:
        repo_a.submit(
            uow,
            task_id="task-a",
            run_id="run-a",
            idempotency_key="ka",
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )
    async with tx() as uow:
        repo_b.submit(
            uow,
            task_id="task-b",
            run_id="run-b",
            idempotency_key="kb",
            expert_ref=ref_b,
            authenticated_principal=principal,
        )
    assert repo_a.get_task("task-b") is None
    assert repo_b.get_task("task-a") is None
    assert [t["task_id"] for t in repo_a.list_tasks()] == ["task-a"]
    assert [t["task_id"] for t in repo_b.list_tasks()] == ["task-b"]


async def test_admit_transition(
    store,
    scope,
    resolver,
    seed_ref,
    principal,
    tx,
):
    repo = TaskRepository(store, scope, resolver)
    async with tx() as uow:
        repo.submit(
            uow,
            task_id="task-1",
            run_id="run-1",
            idempotency_key="k1",
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )
    async with tx() as uow:
        task = repo.admit(uow, "task-1", expected_revision=0)
    assert task["state"] == "ACTIVE"
    assert task["revision"] == 1
