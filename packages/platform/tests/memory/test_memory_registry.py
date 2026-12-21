# -*- coding: utf-8 -*-
"""P01/P03 MemoryRegistry: immutable memory ids, scope isolation, trusted
origins, atomic supersede, revoke/expire lifecycle (never resurrect), policy
revision CAS, and UoW staging (invisible until commit, rollback discards).

Each lifecycle step is its own committed transaction (the trusted service
boundary); staged writes are visible only after commit."""

# pylint: disable=redefined-outer-name,protected-access
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.identity.stores import ScopeViolation
from dashscope_agenticx_platform.memory import MemoryRegistry, MemoryRejected


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


async def test_write_and_get(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record()))
    assert registry.get("mem-1")["memory_id"] == "mem-1"
    assert [r["memory_id"] for r in registry.list_valid()] == ["mem-1"]


async def test_staged_write_invisible_until_commit(
    registry,
    scope,
    make_record,
):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    registry.write(uow, make_record())
    assert registry.get("mem-1") is None
    await uow.commit()
    assert registry.get("mem-1") is not None


async def test_uow_rollback_discards_write(registry, scope, make_record):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    registry.write(uow, make_record())
    await uow.rollback()
    assert registry.get("mem-1") is None


async def test_immutable_memory_conflict(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record()))
    tampered = make_record(digest="sha256:" + "f" * 64)
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.write(u, tampered))
    assert exc.value.reason == "immutable_memory_conflict"


async def test_idempotent_rewrite_same_digest(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record()))
    again = await _tx(scope, lambda u: registry.write(u, make_record()))
    assert again["memory_id"] == "mem-1"


async def test_revoked_memory_never_resurrected(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record()))
    await _tx(scope, lambda u: registry.invalidate(u, "mem-1", "withdrawn"))
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.write(u, make_record()))
    assert exc.value.reason == "resurrection_forbidden"
    assert registry.get("mem-1")["validity"] == "REVOKED"


async def test_cross_scope_isolation(store, scope, make_record):
    other = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-2",
    }
    reg_a = MemoryRegistry(store, scope)
    reg_b = MemoryRegistry(store, other)
    foreign = make_record()
    foreign["scope"] = other
    with pytest.raises(ScopeViolation):
        await _tx(scope, lambda u: reg_a.write(u, foreign))
    await _tx(scope, lambda u: reg_a.write(u, make_record()))
    assert reg_b.get("mem-1") is None
    assert reg_b.list_valid() == []


async def test_registry_unknown_source_guard(store, scope, make_record):
    registry = MemoryRegistry(
        store,
        scope,
        trusted_sources={"oracle://business-result/"},
    )
    forged = make_record(source_ref="forged://unknown/origin")
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.write(u, forged))
    assert exc.value.reason == "unknown_source"
    await _tx(scope, lambda u: registry.write(u, make_record()))
    assert registry.get("mem-1") is not None


async def test_registry_policy_not_memory_guard(registry, scope, make_record):
    with pytest.raises(MemoryRejected) as exc:
        await _tx(
            scope,
            lambda u: registry.write(u, make_record(kind="grant")),
        )
    assert exc.value.reason == "policy_not_memory"


async def test_supersede_atomic_in_same_uow(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record("mem-1")))
    replacement = make_record(
        "mem-2",
        source_type="user_correction",
        supersedes="mem-1",
    )
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    registry.write(uow, replacement)
    assert registry.get("mem-1")["validity"] == "VALID"
    assert registry.get("mem-2") is None
    await uow.commit()
    assert registry.get("mem-1")["validity"] == "SUPERSEDED"
    assert registry.get("mem-2")["validity"] == "VALID"
    assert [r["memory_id"] for r in registry.list_valid()] == ["mem-2"]


async def test_supersede_rollback_keeps_prior(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record("mem-1")))
    replacement = make_record(
        "mem-2",
        source_type="user_correction",
        supersedes="mem-1",
    )
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    registry.write(uow, replacement)
    await uow.rollback()
    assert registry.get("mem-1")["validity"] == "VALID"
    assert registry.get("mem-2") is None


async def test_supersede_unknown_prior_rejected(registry, scope, make_record):
    replacement = make_record("mem-2", supersedes="mem-ghost")
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.write(u, replacement))
    assert exc.value.reason == "unknown_prior_memory"


async def test_supersede_non_valid_prior_rejected(
    registry,
    scope,
    make_record,
):
    await _tx(scope, lambda u: registry.write(u, make_record("mem-1")))
    await _tx(scope, lambda u: registry.invalidate(u, "mem-1", "withdrawn"))
    replacement = make_record("mem-2", supersedes="mem-1")
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.write(u, replacement))
    assert exc.value.reason == "prior_not_valid"


async def test_invalidate_revokes_and_list_valid_excludes(
    registry,
    scope,
    make_record,
):
    await _tx(scope, lambda u: registry.write(u, make_record("mem-1")))
    await _tx(scope, lambda u: registry.write(u, make_record("mem-2")))
    revoked = await _tx(
        scope,
        lambda u: registry.invalidate(u, "mem-1", "source withdrawn"),
    )
    assert revoked["validity"] == "REVOKED"
    assert [r["memory_id"] for r in registry.list_valid()] == ["mem-2"]
    again = await _tx(
        scope,
        lambda u: registry.invalidate(u, "mem-1", "source withdrawn"),
    )
    assert again["validity"] == "REVOKED"


async def test_invalidate_requires_reason(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record()))
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.invalidate(u, "mem-1", ""))
    assert exc.value.reason == "reason_required"


async def test_invalidate_unknown_memory(registry, scope):
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.invalidate(u, "mem-ghost", "x"))
    assert exc.value.reason == "unknown_memory"


async def test_invalidate_superseded_rejected(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record("mem-1")))
    await _tx(
        scope,
        lambda u: registry.write(
            u,
            make_record("mem-2", supersedes="mem-1"),
        ),
    )
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.invalidate(u, "mem-1", "late"))
    assert exc.value.reason == "invalid_validity_transition"


async def test_expire_requires_ttl(registry, scope, make_record):
    await _tx(scope, lambda u: registry.write(u, make_record()))
    with pytest.raises(MemoryRejected) as exc:
        await _tx(
            scope,
            lambda u: registry.expire(u, "mem-1", "2026-12-16T00:00:00Z"),
        )
    assert exc.value.reason == "expiry_not_set"


async def test_expire_not_yet_elapsed(registry, scope, make_record):
    record = make_record(expires_at="2026-12-16T00:00:00Z")
    await _tx(scope, lambda u: registry.write(u, record))
    with pytest.raises(MemoryRejected) as exc:
        await _tx(
            scope,
            lambda u: registry.expire(u, "mem-1", "2026-12-15T00:00:00Z"),
        )
    assert exc.value.reason == "not_yet_expired"


async def test_expire_after_ttl(registry, scope, make_record):
    record = make_record(expires_at="2026-12-16T00:00:00Z")
    await _tx(scope, lambda u: registry.write(u, record))
    expired = await _tx(
        scope,
        lambda u: registry.expire(u, "mem-1", "2026-12-16T00:00:01Z"),
    )
    assert expired["validity"] == "EXPIRED"
    assert registry.list_valid() == []
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.write(u, make_record()))
    assert exc.value.reason == "resurrection_forbidden"


async def test_policy_write_and_get(registry, scope, make_policy):
    await _tx(scope, lambda u: registry.write_policy(u, make_policy()))
    assert registry.get_policy("mempol-1")["mode"] == "METADATA"


async def test_policy_update_cas_monotonic(registry, scope, make_policy):
    await _tx(scope, lambda u: registry.write_policy(u, make_policy()))
    updated = make_policy(total_budget=2048, per_item_budget=256)
    result = await _tx(
        scope,
        lambda u: registry.update_policy(u, updated, expected_revision=0),
    )
    assert result["revision"] == 1
    assert result["total_budget"] == 2048
    with pytest.raises(MemoryRejected) as exc:
        await _tx(
            scope,
            lambda u: registry.update_policy(
                u,
                updated,
                expected_revision=0,
            ),
        )
    assert exc.value.reason == "policy_revision_conflict"
    assert registry.get_policy("mempol-1")["revision"] == 1


async def test_policy_update_unknown_rejected(registry, scope, make_policy):
    with pytest.raises(MemoryRejected) as exc:
        await _tx(
            scope,
            lambda u: registry.update_policy(
                u,
                make_policy("mempol-ghost"),
                expected_revision=0,
            ),
        )
    assert exc.value.reason == "unknown_policy"


async def test_policy_duplicate_write_rejected(registry, scope, make_policy):
    await _tx(scope, lambda u: registry.write_policy(u, make_policy()))
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.write_policy(u, make_policy()))
    assert exc.value.reason == "policy_exists"


async def test_policy_cross_scope_raises(registry, scope, make_policy):
    foreign = make_policy()
    foreign["scope"] = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-2",
    }
    with pytest.raises(ScopeViolation):
        await _tx(scope, lambda u: registry.write_policy(u, foreign))


async def test_policy_invalid_rejected(registry, scope, make_policy):
    bad = make_policy(total_budget=1, per_item_budget=2)
    with pytest.raises(MemoryRejected) as exc:
        await _tx(scope, lambda u: registry.write_policy(u, bad))
    assert exc.value.reason == "per_item_exceeds_total"


async def test_write_never_mutates_input(registry, scope, make_record):
    record = make_record()
    snapshot = dict(record)
    await _tx(scope, lambda u: registry.write(u, record))
    assert record == snapshot
