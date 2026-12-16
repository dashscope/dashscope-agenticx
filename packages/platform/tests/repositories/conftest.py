# -*- coding: utf-8 -*-
"""Shared fixtures for M4-A repository tests (in-memory, no DB)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.experts import (
    SeedResolver,
    default_reference_catalog,
)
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


DIGEST = (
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
        "expert_digest": DIGEST,
        "artifact_ref": {
            "ref": "obj://artifacts/expert-seed-crm-0.1.0",
            "digest": DIGEST,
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
def tx(scope):
    def _make() -> Tx:
        return Tx(scope)

    return _make
