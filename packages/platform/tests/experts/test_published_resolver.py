# -*- coding: utf-8 -*-
"""E03 published-asset resolution: seed delegation, PUBLISHED-only non-seed
resolution, fail-closed rejection, submit-time pinning (no in-flight swap).
"""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.experts import (
    ControlledSeedCatalog,
    ExpertRegistry,
    PublishedAssetResolver,
    SeedResolver,
)
from dashscope_agenticx_platform.repositories import (
    MemoryStore,
    TaskRepository,
)
from dashscope_agenticx_platform.web.guided.ticket_agent import (
    CANDIDATE_VERSION,
    EXPERT_VERSION,
    candidate_definition,
    candidate_execution_ref,
    seed_execution_ref,
    ticket_seed,
)


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def registry(store, scope) -> ExpertRegistry:
    return ExpertRegistry(store, scope)


@pytest.fixture
def resolver(registry) -> PublishedAssetResolver:
    catalog = ControlledSeedCatalog()
    catalog.author(ticket_seed())
    seeds = SeedResolver(
        catalog,
        runtime_version="1.1.0",
        python_version=None,
    )
    return PublishedAssetResolver(registry, seeds, python_version=None)


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


async def _publish_candidate(registry, scope, status="PUBLISHED"):
    definition = candidate_definition(scope, status=status)
    await _tx(scope, lambda u: registry.register(u, definition))
    return definition


def test_seed_ref_delegates_to_seed_resolver(resolver, scope):
    result = resolver.resolve(seed_execution_ref(scope))
    assert result.resolved
    assert result.ref["expert_version"] == EXPERT_VERSION
    assert result.seed is not None


async def test_published_candidate_resolves(resolver, registry, scope):
    await _publish_candidate(registry, scope)
    result = resolver.resolve(candidate_execution_ref(scope))
    assert result.resolved
    assert result.ref["expert_version"] == CANDIDATE_VERSION
    assert result.ref["status"] == "RESOLVED"
    assert result.ref["build_ref"] == (
        "build://plans/guided-ticket-dispatch-candidate"
    )


@pytest.mark.parametrize("status", ["DRAFT", "REVIEW", "REVOKED"])
async def test_unpublished_candidate_rejected(
    resolver,
    registry,
    scope,
    status,
):
    await _publish_candidate(registry, scope, status=status)
    result = resolver.resolve(candidate_execution_ref(scope))
    assert result.status == "REJECTED"
    assert result.reason == "expert_not_published"


async def test_unknown_expert_rejected(resolver, scope):
    result = resolver.resolve(candidate_execution_ref(scope))
    assert result.status == "REJECTED"
    assert result.reason == "unknown_expert"


async def test_digest_mismatch_rejected(resolver, registry, scope):
    await _publish_candidate(registry, scope)
    ref = candidate_execution_ref(scope)
    ref["expert_digest"] = "sha256:" + "ab" * 32
    result = resolver.resolve(ref)
    assert result.reason == "digest_mismatch"


async def test_artifact_mismatch_rejected(resolver, registry, scope):
    await _publish_candidate(registry, scope)
    ref = candidate_execution_ref(scope)
    ref["artifact_ref"] = {
        "ref": "obj://artifacts/other",
        "digest": ref["artifact_ref"]["digest"],
    }
    result = resolver.resolve(ref)
    assert result.reason == "artifact_mismatch"


def test_schema_invalid_rejected(resolver, scope):
    ref = candidate_execution_ref(scope)
    del ref["build_ref"]
    result = resolver.resolve(ref)
    assert result.reason == "schema_invalid"


async def test_incompatible_runtime_rejected(registry, scope):
    await _publish_candidate(registry, scope)
    catalog = ControlledSeedCatalog()
    catalog.author(ticket_seed())
    seeds = SeedResolver(catalog, runtime_version="1.1.0")
    strict = PublishedAssetResolver(
        registry,
        seeds,
        runtime_version="2.5.0",
        python_version=None,
    )
    result = strict.resolve(candidate_execution_ref(scope))
    assert result.reason == "incompatible"


async def test_submit_pins_each_ref_at_submit_time(store, registry, scope):
    catalog = ControlledSeedCatalog()
    catalog.author(ticket_seed())
    seeds = SeedResolver(catalog, runtime_version="1.1.0")
    tasks = TaskRepository(
        store,
        scope,
        PublishedAssetResolver(registry, seeds, python_version=None),
    )
    principal = {"actor_id": "u-1", "actor_type": "human"}
    first = await _tx(
        scope,
        lambda u: tasks.submit(
            u,
            task_id="task-1",
            run_id="run-1",
            idempotency_key="k-1",
            expert_ref=seed_execution_ref(scope),
            authenticated_principal=principal,
        ),
    )
    assert first["expert_version"] == EXPERT_VERSION
    await _publish_candidate(registry, scope)
    second = await _tx(
        scope,
        lambda u: tasks.submit(
            u,
            task_id="task-2",
            run_id="run-2",
            idempotency_key="k-2",
            expert_ref=candidate_execution_ref(scope),
            authenticated_principal=principal,
        ),
    )
    assert second["expert_version"] == CANDIDATE_VERSION
    # The earlier task keeps its submit-time pin (no in-flight drift).
    assert tasks.get_task("task-1")["expert_version"] == EXPERT_VERSION
