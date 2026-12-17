# -*- coding: utf-8 -*-
"""S02/S03/S04 Skills registry: immutable versions, scope isolation, binding
pins digest, activation/execution separate, publish guard, revoke stops new
actions, rollback preserves in-flight, UoW rollback discards (#2/#3/#5/#6/#18).

Each lifecycle transition is its own committed transaction (the trusted service
boundary); staged writes are visible only after commit."""

# pylint: disable=redefined-outer-name,protected-access
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.assets import PublishFacts, PublishRejected
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.identity.stores import ScopeViolation
from dashscope_agenticx_platform.skills import SkillRegistry, SkillRejected

_PARAMS = {"ref": "obj://params/1"}
_POLICY = {
    "policy_ref": "policy-1",
    "policy_revision": 1,
    "revocation_epoch": 0,
}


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


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


def _bind(uow, registry, binding_id, version="1.0.0"):
    return registry.bind(
        uow,
        binding_id=binding_id,
        skill_id="skill-a",
        skill_version=version,
        environment_ref="env-prod",
        requested_capabilities=["ticket:read", "ticket:create"],
        effective_capabilities=["ticket:read"],
        params_ref=_PARAMS,
        policy=_POLICY,
    )


async def _to_approved(registry, scope, skill):
    sid, ver = skill["skill_id"], skill["skill_version"]
    await _tx(scope, lambda u: registry.register(u, skill))
    await _tx(
        scope,
        lambda u: registry.advance(
            u,
            sid,
            ver,
            "submit_validation",
            "VALIDATING",
        ),
    )
    await _tx(
        scope,
        lambda u: registry.advance(u, sid, ver, "validation_passed", "REVIEW"),
    )
    await _tx(
        scope,
        lambda u: registry.advance(u, sid, ver, "human_approve", "APPROVED"),
    )


async def test_register_and_get(registry, scope, make_skill):
    await _tx(scope, lambda u: registry.register(u, make_skill("skill-a")))
    assert registry.get("skill-a", "1.0.0")["skill_id"] == "skill-a"


async def test_immutable_version_conflict(registry, scope, make_skill):
    await _tx(scope, lambda u: registry.register(u, make_skill("skill-a")))
    tampered = make_skill("skill-a")
    tampered["skill_digest"] = "sha256:" + "f" * 64
    with pytest.raises(SkillRejected) as exc:
        await _tx(scope, lambda u: registry.register(u, tampered))
    assert exc.value.reason == "immutable_version_conflict"


async def test_uow_rollback_discards_register(registry, scope, make_skill):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    registry.register(uow, make_skill("skill-a"))
    await uow.rollback()
    assert registry.get("skill-a", "1.0.0") is None


async def test_cross_scope_isolation(store, scope, make_skill):
    other = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-2",
    }
    reg_a = SkillRegistry(store, scope)
    reg_b = SkillRegistry(store, other)
    foreign = make_skill("skill-a")
    foreign["scope"] = other
    with pytest.raises(ScopeViolation):
        await _tx(scope, lambda u: reg_a.register(u, foreign))
    await _tx(scope, lambda u: reg_a.register(u, make_skill("skill-a")))
    assert reg_b.get("skill-a", "1.0.0") is None


async def test_binding_pins_digest_and_subset(registry, scope, make_skill):
    skill = make_skill("skill-a")
    await _tx(scope, lambda u: registry.register(u, skill))
    binding = await _tx(scope, lambda u: _bind(u, registry, "b-1"))
    assert binding["skill_digest"] == skill["skill_digest"]
    assert binding["activation_state"] == "INACTIVE"
    assert binding["execution_state"] == "NOT_EXECUTED"
    assert binding["activated_at"] is None


async def test_effective_must_subset_requested(registry, scope, make_skill):
    await _tx(scope, lambda u: registry.register(u, make_skill("skill-a")))
    with pytest.raises(SkillRejected) as exc:
        await _tx(
            scope,
            lambda u: registry.bind(
                u,
                binding_id="b-1",
                skill_id="skill-a",
                skill_version="1.0.0",
                environment_ref="env-prod",
                requested_capabilities=["ticket:read"],
                effective_capabilities=["ticket:create"],
                params_ref=_PARAMS,
                policy=_POLICY,
            ),
        )
    assert exc.value.reason == "effective_not_subset_of_requested"


async def test_execution_requires_loaded(registry, scope, make_skill):
    await _tx(scope, lambda u: registry.register(u, make_skill("skill-a")))
    await _tx(scope, lambda u: _bind(u, registry, "b-1"))
    with pytest.raises(SkillRejected) as exc:
        await _tx(
            scope,
            lambda u: registry.record_execution(u, "b-1", "EXECUTED"),
        )
    assert exc.value.reason == "execution_requires_loaded"
    await _tx(scope, lambda u: registry.activate(u, "b-1"))
    await _tx(scope, lambda u: registry.load(u, "b-1"))
    executed = await _tx(
        scope,
        lambda u: registry.record_execution(u, "b-1", "EXECUTED"),
    )
    assert executed["execution_state"] == "EXECUTED"
    assert executed["execution_state"] != "ACCEPTED"


async def test_publish_requires_guard(registry, scope, make_skill):
    await _to_approved(registry, scope, make_skill("skill-a"))
    with pytest.raises(PublishRejected):
        await _tx(
            scope,
            lambda u: registry.publish(
                u,
                "skill-a",
                "1.0.0",
                _facts(seed=True),
            ),
        )
    published = await _tx(
        scope,
        lambda u: registry.publish(u, "skill-a", "1.0.0", _facts()),
    )
    assert published["status"] == "PUBLISHED"


async def test_advance_cannot_bypass_publish_or_revoke(
    registry,
    scope,
    make_skill,
):
    # Finding 5: generic advance() must not reach a gated sign-out state.
    await _to_approved(registry, scope, make_skill("skill-a"))
    with pytest.raises(PublishRejected) as pub:
        await _tx(
            scope,
            lambda u: registry.advance(
                u,
                "skill-a",
                "1.0.0",
                "publish",
                "PUBLISHED",
            ),
        )
    assert pub.value.reason == "use_publish_path"
    assert registry.get("skill-a", "1.0.0")["status"] == "APPROVED"
    with pytest.raises(PublishRejected) as rev:
        await _tx(
            scope,
            lambda u: registry.advance(
                u,
                "skill-a",
                "1.0.0",
                "source_revoked",
                "REVOKED",
            ),
        )
    assert rev.value.reason == "use_revoke_path"
    assert registry.get("skill-a", "1.0.0")["status"] == "APPROVED"


async def test_revoke_suspends_bindings_preserves_execution(
    registry,
    scope,
    make_skill,
):
    skill = make_skill("skill-a")
    await _to_approved(registry, scope, skill)
    await _tx(
        scope,
        lambda u: registry.publish(u, "skill-a", "1.0.0", _facts()),
    )
    await _tx(scope, lambda u: _bind(u, registry, "b-1"))
    await _tx(scope, lambda u: registry.activate(u, "b-1"))
    await _tx(scope, lambda u: registry.load(u, "b-1"))
    await _tx(
        scope,
        lambda u: registry.record_execution(u, "b-1", "EXECUTING"),
    )
    await _tx(
        scope,
        lambda u: registry.revoke(u, "skill-a", "1.0.0", "source withdrawn"),
    )
    assert registry.get("skill-a", "1.0.0")["status"] == "REVOKED"
    binding = registry._store.get(scope, "SkillBinding", "b-1")
    assert binding["activation_state"] == "SUSPENDED"
    assert binding["execution_state"] == "EXECUTING"
    assert binding["skill_digest"] == skill["skill_digest"]


async def test_rollback_binding_does_not_mutate_existing(
    registry,
    scope,
    make_skill,
):
    v1 = make_skill("skill-a", "1.0.0")
    v2 = make_skill("skill-a", "2.0.0")
    await _tx(scope, lambda u: registry.register(u, v1))
    await _tx(scope, lambda u: registry.register(u, v2))
    await _tx(scope, lambda u: _bind(u, registry, "b-inflight", "2.0.0"))
    inflight_digest = registry._store.get(scope, "SkillBinding", "b-inflight")[
        "skill_digest"
    ]
    await _tx(scope, lambda u: _bind(u, registry, "b-new", "1.0.0"))
    assert (
        registry._store.get(scope, "SkillBinding", "b-inflight")[
            "skill_digest"
        ]
        == inflight_digest
    )
    assert (
        registry._store.get(scope, "SkillBinding", "b-new")["skill_version"]
        == "1.0.0"
    )
