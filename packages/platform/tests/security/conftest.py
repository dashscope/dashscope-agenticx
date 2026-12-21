# -*- coding: utf-8 -*-
"""Shared fixtures for M5-B security tests (in-memory, no infra)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.metering import (
    AuditRepository,
    OutboxRepository,
)
from dashscope_agenticx_platform.repositories import MemoryStore
from dashscope_agenticx_platform.security import (
    SecurityEventCaseRepository,
    SecuritySupervisor,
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
def cases(store, scope) -> SecurityEventCaseRepository:
    return SecurityEventCaseRepository(store, scope)


@pytest.fixture
def outbox(store, scope) -> OutboxRepository:
    return OutboxRepository(store, scope)


@pytest.fixture
def audit(store, scope) -> AuditRepository:
    return AuditRepository(store, scope)


@pytest.fixture
def supervisor(outbox, audit) -> SecuritySupervisor:
    return SecuritySupervisor(outbox, audit, backlog_threshold=2)
