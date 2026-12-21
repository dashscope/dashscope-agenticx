# -*- coding: utf-8 -*-
"""E03/E05 Expert registry: immutable versions, scope isolation, tenant binding
pins digest with no secrets, publish guard, revoke, UoW rollback discards.

Each lifecycle transition is its own committed transaction."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.assets import PublishFacts, PublishRejected
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.experts import ExpertRegistry, ExpertRejected
from dashscope_agenticx_platform.identity.stores import ScopeViolation
from dashscope_agenticx_platform.repositories.base import MemoryStore


def _facts(**overrides) -> PublishFacts:
    base = {
        "seed": False,
        "verification_result": "PASS",
        "verification_evidenced": True,
        "reviewer_id": "reviewer-1",
        "reviewer_type": "human",
        "reviewer_authorized": True,
        "generator_id": "learning-service",
        "executable_tests_passed": True,
        "is_new_version": True,
        "overwrites_production": False,
        "gray_binding": True,
        "rollback_available": True,
        "permission_diff_recorded": True,
        "holdout_independent": True,
    }
    base.update(overrides)
    return PublishFacts(**base)


@pytest.fixture
def registry(scope) -> ExpertRegistry:
    return ExpertRegistry(MemoryStore(), scope)


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


async def _to_approved(registry, scope, expert):
    eid, ver = expert["expert_id"], expert["expert_version"]
    await _tx(scope, lambda u: registry.register(u, expert))
    await _tx(
        scope,
        lambda u: registry.advance(
            u,
            eid,
            ver,
            "submit_validation",
            "VALIDATING",
        ),
    )
    await _tx(
        scope,
        lambda u: registry.advance(u, eid, ver, "validation_passed", "REVIEW"),
    )
    await _tx(
        scope,
        lambda u: registry.advance(u, eid, ver, "human_approve", "APPROVED"),
    )


async def test_register_and_bind_pins_digest(registry, scope, make_expert):
    expert = make_expert()
    await _tx(scope, lambda u: registry.register(u, expert))
    binding = await _tx(
        scope,
        lambda u: registry.bind(
            u,
            binding_id="eb-1",
            expert_id="expert-0001",
            expert_version="1.0.0",
            environment_ref="env-prod",
        ),
    )
    assert binding["expert_digest"] == expert["expert_digest"]
    assert binding["scope"] == scope
    assert "credential" not in str(binding).lower()


async def test_immutable_version_conflict(registry, scope, make_expert):
    await _tx(scope, lambda u: registry.register(u, make_expert()))
    tampered = make_expert()
    tampered["expert_digest"] = "sha256:" + "f" * 64
    tampered["execution_ref"]["expert_digest"] = "sha256:" + "f" * 64
    tampered["execution_ref"]["artifact_ref"]["digest"] = "sha256:" + "f" * 64
    with pytest.raises(ExpertRejected) as exc:
        await _tx(scope, lambda u: registry.register(u, tampered))
    assert exc.value.reason == "immutable_version_conflict"


async def test_cross_scope_isolation(scope, make_expert):
    store = MemoryStore()
    other = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-2",
    }
    reg_a = ExpertRegistry(store, scope)
    reg_b = ExpertRegistry(store, other)
    foreign = make_expert()
    foreign["scope"] = other
    foreign["execution_ref"]["scope"] = other
    with pytest.raises(ScopeViolation):
        await _tx(scope, lambda u: reg_a.register(u, foreign))
    await _tx(scope, lambda u: reg_a.register(u, make_expert()))
    assert reg_b.get("expert-0001", "1.0.0") is None


async def test_publish_guard_and_lifecycle(registry, scope, make_expert):
    await _to_approved(registry, scope, make_expert())
    with pytest.raises(PublishRejected):
        await _tx(
            scope,
            lambda u: registry.publish(
                u,
                "expert-0001",
                "1.0.0",
                _facts(seed=True),
            ),
        )
    published = await _tx(
        scope,
        lambda u: registry.publish(u, "expert-0001", "1.0.0", _facts()),
    )
    assert published["status"] == "PUBLISHED"


async def test_advance_cannot_bypass_publish_or_revoke(
    registry,
    scope,
    make_expert,
):
    # Finding 5: the generic advance() must not reach a gated sign-out state;
    # publish()/revoke() are the only controlled paths.
    await _to_approved(registry, scope, make_expert())
    with pytest.raises(PublishRejected) as pub:
        await _tx(
            scope,
            lambda u: registry.advance(
                u,
                "expert-0001",
                "1.0.0",
                "publish",
                "PUBLISHED",
            ),
        )
    assert pub.value.reason == "use_publish_path"
    assert registry.get("expert-0001", "1.0.0")["status"] == "APPROVED"
    with pytest.raises(PublishRejected) as rev:
        await _tx(
            scope,
            lambda u: registry.advance(
                u,
                "expert-0001",
                "1.0.0",
                "source_revoked",
                "REVOKED",
            ),
        )
    assert rev.value.reason == "use_revoke_path"
    assert registry.get("expert-0001", "1.0.0")["status"] == "APPROVED"


async def test_revoke_published_expert(registry, scope, make_expert):
    await _to_approved(registry, scope, make_expert())
    await _tx(
        scope,
        lambda u: registry.publish(u, "expert-0001", "1.0.0", _facts()),
    )
    await _tx(
        scope,
        lambda u: registry.revoke(u, "expert-0001", "1.0.0", "withdrawn"),
    )
    assert registry.get("expert-0001", "1.0.0")["status"] == "REVOKED"


async def test_uow_rollback_discards_register(registry, scope, make_expert):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    registry.register(uow, make_expert())
    await uow.rollback()
    assert registry.get("expert-0001", "1.0.0") is None


async def test_unknown_expert_bind_rejected(registry, scope):
    with pytest.raises(ExpertRejected) as exc:
        await _tx(
            scope,
            lambda u: registry.bind(
                u,
                binding_id="eb-1",
                expert_id="missing",
                expert_version="1.0.0",
                environment_ref="env-prod",
            ),
        )
    assert exc.value.reason == "unknown_expert"
