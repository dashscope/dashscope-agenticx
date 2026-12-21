# -*- coding: utf-8 -*-
"""Shared fixtures for M4-B execution orchestration tests (in-memory)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.business import OperationLedger
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.environment import (
    EnvironmentLeaseRepository,
    EnvironmentManager,
    ReferenceEnvironmentBackend,
    SandboxSupervisor,
)
from dashscope_agenticx_platform.execution import (
    AcceptanceProjection,
    ApprovalFlow,
    BatchBarrier,
    BusinessReconciliation,
    CheckpointRecovery,
    ChildFanout,
    RecoveryAuthority,
    RunScheduler,
    UniqueSender,
)
from dashscope_agenticx_platform.experts import (
    SeedResolver,
    default_reference_catalog,
)
from dashscope_agenticx_platform.gateway import (
    GrantAuthority,
    RevocationAuthority,
    ToolGateway,
)
from dashscope_agenticx_platform.repositories import (
    ApprovalRepository,
    BatchRepository,
    CheckpointRepository,
    ChildRepository,
    DispatchClaimRepository,
    MemoryStore,
    RunRepository,
    SuspensionRepository,
    TaskRepository,
    ToolActionRepository,
    UploadLeaseRepository,
)


class Tx:
    """Async context manager: commit on clean exit, rollback on exception."""

    def __init__(self, scope: dict) -> None:
        self.uow = InMemoryUnitOfWork()
        self._scope = scope

    async def __aenter__(self) -> InMemoryUnitOfWork:
        await self.uow.begin(self._scope)
        return self.uow

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            await self.uow.commit()
        else:
            await self.uow.rollback()
        await self.uow.close()
        return False


DIGEST = "sha256:" + "ab" * 32
SEED_DIGEST = (
    "sha256:fedcba9876543210fedcba9876543210"
    "fedcba9876543210fedcba9876543210"
)


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def tx(scope):
    def _make() -> Tx:
        return Tx(scope)

    return _make


@pytest.fixture
def resolver() -> SeedResolver:
    return SeedResolver(
        default_reference_catalog(),
        runtime_version="1.1.0",
        python_version="3.13.3",
    )


@pytest.fixture
def seed_ref() -> dict:
    return {
        "schema_version": 1,
        "contract_id": "ExpertExecutionRef",
        "scope": {
            "deployment_id": "dep-1",
            "tenant_id": "t-1",
            "workspace_id": "ws-1",
        },
        "expert_id": "expert-seed-crm",
        "expert_version": "0.1.0",
        "expert_digest": SEED_DIGEST,
        "artifact_ref": {
            "ref": "obj://artifacts/expert-seed-crm-0.1.0",
            "digest": SEED_DIGEST,
        },
        "compatibility": {
            "runtime_version_range": ">=1.1.0,<2.0.0",
            "python_range": ">=3.10,<3.14",
        },
        "build_ref": "build://plans/bp-0001",
        "seed": True,
        "status": "SEEDED",
    }


@pytest.fixture
def principal() -> dict:
    return {"actor_id": "user-1", "actor_type": "human"}


@pytest.fixture
def authority() -> RevocationAuthority:
    return RevocationAuthority()


@pytest.fixture
def recovery() -> RecoveryAuthority:
    return RecoveryAuthority()


@pytest.fixture
def tasks(store, scope, resolver) -> TaskRepository:
    return TaskRepository(store, scope, resolver)


@pytest.fixture
def runs(store, scope) -> RunRepository:
    return RunRepository(store, scope)


@pytest.fixture
def actions(store, scope) -> ToolActionRepository:
    return ToolActionRepository(store, scope)


@pytest.fixture
def claims(store, scope) -> DispatchClaimRepository:
    return DispatchClaimRepository(store, scope)


@pytest.fixture
def approvals(store, scope) -> ApprovalRepository:
    return ApprovalRepository(store, scope)


@pytest.fixture
def suspensions(store, scope) -> SuspensionRepository:
    return SuspensionRepository(store, scope)


@pytest.fixture
def batches(store, scope) -> BatchRepository:
    return BatchRepository(store, scope)


@pytest.fixture
def children(store, scope) -> ChildRepository:
    return ChildRepository(store, scope)


@pytest.fixture
def checkpoints(store, scope) -> CheckpointRepository:
    return CheckpointRepository(store, scope)


@pytest.fixture
def upload_leases(store, scope) -> UploadLeaseRepository:
    return UploadLeaseRepository(store, scope)


@pytest.fixture
def grants(authority) -> GrantAuthority:
    return GrantAuthority(authority)


@pytest.fixture
def gateway(authority) -> ToolGateway:
    return ToolGateway(authority)


@pytest.fixture
def ledger() -> OperationLedger:
    return OperationLedger()


@pytest.fixture
def scheduler(tasks, runs, recovery) -> RunScheduler:
    return RunScheduler(tasks, runs, recovery, max_concurrent=2)


@pytest.fixture
async def sender(
    actions,
    claims,
    gateway,
    grants,
    recovery,
    runs,
    tasks,
    scheduler,
    tx,
    seed_ref,
    principal,
) -> UniqueSender:
    """UniqueSender over a Run that is actually leased.

    Dispatch is conditional on the Run's current lease, so the fixture
    claims task-1/run-1 for worker-1 (fencing token 1) before handing the
    sender over.
    """
    async with tx() as uow:
        tasks.submit(
            uow,
            task_id="task-1",
            run_id="run-1",
            idempotency_key="key-1",
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )
    async with tx() as uow:
        scheduler.admit_and_claim(
            uow,
            task_id="task-1",
            run_id="run-1",
            worker_id="worker-1",
            now="2026-12-16T00:00:00Z",
            lease_seconds=60,
            expected_task_revision=0,
            expected_run_revision=0,
        )
    return UniqueSender(actions, claims, gateway, grants, recovery, runs)


@pytest.fixture
def approval_flow(approvals, suspensions, actions, authority) -> ApprovalFlow:
    return ApprovalFlow(approvals, suspensions, actions, authority)


@pytest.fixture
def batch_barrier(batches) -> BatchBarrier:
    return BatchBarrier(batches)


@pytest.fixture
def child_fanout(children, recovery) -> ChildFanout:
    return ChildFanout(
        children,
        recovery,
        max_depth=2,
        max_fanout=2,
        max_cumulative=4,
    )


@pytest.fixture
def checkpoint_recovery(
    checkpoints,
    upload_leases,
    recovery,
) -> CheckpointRecovery:
    return CheckpointRecovery(checkpoints, upload_leases, recovery)


@pytest.fixture
def business_flow(ledger, actions) -> BusinessReconciliation:
    return BusinessReconciliation(ledger, actions)


@pytest.fixture
def acceptance() -> AcceptanceProjection:
    return AcceptanceProjection()


@pytest.fixture
def leases(store, scope) -> EnvironmentLeaseRepository:
    return EnvironmentLeaseRepository(store, scope)


@pytest.fixture
def backend(leases) -> ReferenceEnvironmentBackend:
    be = ReferenceEnvironmentBackend(
        leases,
        backend_id="be-1",
        image_digest=DIGEST,
    )
    be.declare_program(
        "prog-1",
        lambda ws, inp: {"echo": inp.get("x"), "n": len(ws["steps"])},
    )
    return be


@pytest.fixture
def env_manager(backend, authority) -> EnvironmentManager:
    return EnvironmentManager(backend, authority)


@pytest.fixture
def supervisor(env_manager, authority) -> SandboxSupervisor:
    return SandboxSupervisor(env_manager, authority)


@pytest.fixture
def grant(grants, scope):
    def _make(**kw) -> dict:
        base = {
            "jti": "jti-1",
            "scope": dict(scope),
            "actor": {"actor_id": "user-1", "actor_type": "human"},
            "root_task_id": "task-1",
            "run_id": "run-1",
            "sandbox_id": "env-1",
            "sender_binding": "worker-1",
            "allowed_tool_refs": ["tool-1"],
            "allowed_binding_refs": ["binding-1"],
            "environment_generation": 0,
            "backend_execution_profile_ref": "profile-1",
            "budget": {"quota_ref": "q-1", "unit": "calls", "amount": 10},
            "expires_at": "2027-01-01T00:00:00Z",
        }
        base.update(kw)
        return grants.issue(**base)

    return _make
