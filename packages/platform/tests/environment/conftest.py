# -*- coding: utf-8 -*-
"""Shared fixtures for J12 environment tests (in-memory, no infra)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.environment import (
    EnvironmentLeaseRepository,
    EnvironmentManager,
    ReferenceEnvironmentBackend,
    SandboxSupervisor,
)
from dashscope_agenticx_platform.gateway import RevocationAuthority
from dashscope_agenticx_platform.repositories import MemoryStore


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
EXPIRES = "2026-12-16T01:00:00Z"
PAST_EXPIRY = "2026-12-16T02:00:00Z"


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
def authority() -> RevocationAuthority:
    return RevocationAuthority()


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
def allocated(env_manager, tx, scope):
    async def _make(environment_id="env-1"):
        async with tx() as uow:
            return env_manager.allocate(
                uow,
                environment_id=environment_id,
                root_task_id="task-1",
                run_id="run-1",
                expires_at=EXPIRES,
                scope=scope,
            )

    return _make
