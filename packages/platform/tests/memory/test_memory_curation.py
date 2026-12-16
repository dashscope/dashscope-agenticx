# -*- coding: utf-8 -*-
"""P05 curation: conditional post-task guard, Candidate-only proposals (never
auto-published) and same-transaction invalidation propagation over source /
task / memory:// / supersedes lineage."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.assets._schema import schema_errors
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.identity.stores import ScopeViolation
from dashscope_agenticx_platform.memory import (
    CurationFacts,
    MemoryRejected,
    guard_curation,
    propagate_invalidation,
    propose_curation,
    retrieve,
)

_NOW = "2026-12-16T00:00:00Z"
_SHARED = "oracle://business-result/shared"


def _facts(**overrides) -> CurationFacts:
    base = {
        "post_task": True,
        "new_source_records": 2,
        "budget_reserved": True,
        "independent_purpose": True,
    }
    base.update(overrides)
    return CurationFacts(**base)


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


def test_guard_requires_post_task_boundary():
    with pytest.raises(MemoryRejected) as exc:
        guard_curation(_facts(post_task=False))
    assert exc.value.reason == "not_post_task"


def test_guard_requires_new_evidence():
    with pytest.raises(MemoryRejected) as exc:
        guard_curation(_facts(new_source_records=0))
    assert exc.value.reason == "no_new_evidence"


def test_guard_requires_reserved_budget():
    with pytest.raises(MemoryRejected) as exc:
        guard_curation(_facts(budget_reserved=False))
    assert exc.value.reason == "curation_budget_required"


def test_guard_requires_independent_purpose():
    with pytest.raises(MemoryRejected) as exc:
        guard_curation(_facts(independent_purpose=False))
    assert exc.value.reason == "independent_purpose_required"


def test_guard_manual_strategy_never_auto_curates():
    with pytest.raises(MemoryRejected) as exc:
        guard_curation(_facts(curation_strategy="MANUAL"))
    assert exc.value.reason == "manual_strategy_no_auto_curation"


def test_guard_passes_under_conditions():
    assert guard_curation(_facts()) is None


def test_propose_is_candidate_only(scope, make_record):
    proposal = propose_curation(
        scope,
        [make_record()],
        candidate_id="cand-1",
        source_records=[_SHARED],
        facts=_facts(),
    )
    assert proposal.auto_published is False
    candidate = proposal.candidate
    assert candidate["state"] == "DRAFT"
    assert candidate["review"]["decision"] == "PENDING"
    assert candidate["candidate_type"] == "MEMORY"
    assert candidate["content_digest"].startswith("sha256:")
    assert schema_errors("Candidate", candidate) == []


def test_propose_requires_frozen_sources(scope, make_record):
    with pytest.raises(MemoryRejected) as exc:
        propose_curation(
            scope,
            [make_record()],
            candidate_id="cand-1",
            source_records=[],
            facts=_facts(),
        )
    assert exc.value.reason == "source_records_required"


def test_propose_rejects_unknown_source(scope, make_record):
    with pytest.raises(MemoryRejected) as exc:
        propose_curation(
            scope,
            [make_record()],
            candidate_id="cand-1",
            source_records=["forged://origin"],
            facts=_facts(),
            trusted_sources={"oracle://"},
        )
    assert exc.value.reason == "unknown_source"


def test_propose_rejects_invalid_record(scope, make_record):
    with pytest.raises(MemoryRejected) as exc:
        propose_curation(
            scope,
            [make_record(kind="grant")],
            candidate_id="cand-1",
            source_records=[_SHARED],
            facts=_facts(),
        )
    assert exc.value.reason == "policy_not_memory"


def test_propose_cross_scope_raises(scope, make_record):
    foreign = make_record()
    foreign["scope"] = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-2",
    }
    with pytest.raises(ScopeViolation):
        propose_curation(
            scope,
            [foreign],
            candidate_id="cand-1",
            source_records=[_SHARED],
            facts=_facts(),
        )


def test_propose_never_writes_production(registry, scope, make_record):
    propose_curation(
        scope,
        [make_record()],
        candidate_id="cand-1",
        source_records=[_SHARED],
        facts=_facts(),
    )
    assert registry.list_all() == []
    assert registry.list_valid() == []


async def test_propagate_direct_source_lineage(registry, scope, make_record):
    await _tx(
        scope,
        lambda u: registry.write(
            u,
            make_record("mem-a", source_ref=_SHARED),
        ),
    )
    await _tx(
        scope,
        lambda u: registry.write(
            u,
            make_record("mem-b", source_ref=_SHARED),
        ),
    )
    changed = await _tx(
        scope,
        lambda u: propagate_invalidation(registry, u, _SHARED),
    )
    assert changed == ["mem-a", "mem-b"]
    assert registry.get("mem-a")["validity"] == "REVOKED"
    assert registry.get("mem-b")["validity"] == "REVOKED"


async def test_propagate_task_ref_lineage(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record("mem-a")))
    await _tx(
        scope,
        lambda u: registry.write(
            u,
            make_record("mem-b", source_task_ref="task://other"),
        ),
    )
    changed = await _tx(
        scope,
        lambda u: propagate_invalidation(registry, u, "task://root-1"),
    )
    assert changed == ["mem-a"]
    assert registry.get("mem-b")["validity"] == "VALID"


async def test_propagate_transitive_and_supersedes_chain(
    registry,
    store,
    scope,
    make_record,
):
    # Seed a lineage directly: a <- b (memory:// derivation) <- c
    # (supersedes). b is already SUPERSEDED; the taint must still reach c.
    rec_a = make_record("mem-a", source_ref=_SHARED)
    rec_b = make_record(
        "mem-b",
        source_type="derived",
        source_ref="memory://mem-a",
        validity="SUPERSEDED",
    )
    rec_c = make_record(
        "mem-c",
        source_type="user_correction",
        supersedes="mem-b",
    )
    for rec in (rec_a, rec_b, rec_c):
        store.put(scope, "MemoryRecord", rec["memory_id"], rec)
    changed = await _tx(
        scope,
        lambda u: propagate_invalidation(registry, u, _SHARED),
    )
    assert changed == ["mem-a", "mem-c"]
    assert registry.get("mem-a")["validity"] == "REVOKED"
    assert registry.get("mem-b")["validity"] == "SUPERSEDED"
    assert registry.get("mem-c")["validity"] == "REVOKED"


async def test_propagated_memory_cannot_be_injected(
    registry,
    scope,
    make_record,
    make_policy,
):
    await _tx(
        scope,
        lambda u: registry.write(
            u,
            make_record("mem-a", source_ref=_SHARED),
        ),
    )
    await _tx(scope, lambda u: registry.write(u, make_record("mem-safe")))
    await _tx(
        scope,
        lambda u: propagate_invalidation(registry, u, _SHARED),
    )
    result = retrieve(registry.list_all(), make_policy(), now=_NOW)
    assert [i["memory_id"] for i in result.injected] == ["mem-safe"]


async def test_propagate_rollback_discards(registry, scope, make_record):
    await _tx(
        scope,
        lambda u: registry.write(
            u,
            make_record("mem-a", source_ref=_SHARED),
        ),
    )
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    propagate_invalidation(registry, uow, _SHARED)
    await uow.rollback()
    assert registry.get("mem-a")["validity"] == "VALID"


async def test_propagate_unknown_source_is_noop(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record("mem-a")))
    changed = await _tx(
        scope,
        lambda u: propagate_invalidation(registry, u, "oracle://unknown"),
    )
    assert changed == []
    assert registry.get("mem-a")["validity"] == "VALID"


async def test_propagate_stages_not_commits(registry, scope, make_record):
    await _tx(
        scope,
        lambda u: registry.write(
            u,
            make_record("mem-a", source_ref=_SHARED),
        ),
    )
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    propagate_invalidation(registry, uow, _SHARED)
    assert registry.get("mem-a")["validity"] == "VALID"
    await uow.commit()
    assert registry.get("mem-a")["validity"] == "REVOKED"
