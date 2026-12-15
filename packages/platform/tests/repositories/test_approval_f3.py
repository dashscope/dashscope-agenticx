# -*- coding: utf-8 -*-
"""J04 approval lifecycle/invalidation + F3 wakeup merge: approve-before-
suspend, duplicate Outbox, either-side restart no lost wakeup / no dup resume.
"""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import IllegalTransition
from dashscope_agenticx_platform.repositories import (
    ApprovalRepository,
    SuspensionRepository,
)


async def test_approve_and_deny(store, scope, tx):
    repo = ApprovalRepository(store, scope)
    async with tx() as uow:
        repo.request(
            uow,
            approval_id="ap-1",
            action_ref="act-1",
            bound_digest="sha256:aa",
            policy_revision=1,
            requested_by="user-1",
        )
    async with tx() as uow:
        approved = repo.decide(uow, "ap-1", approve=True, decided_by="admin-1")
    assert approved["state"] == "APPROVED"
    assert approved["decided_by"] == "admin-1"

    async with tx() as uow:
        repo.request(
            uow,
            approval_id="ap-2",
            action_ref="act-2",
            bound_digest="sha256:bb",
            policy_revision=1,
            requested_by="user-1",
        )
    async with tx() as uow:
        denied = repo.decide(uow, "ap-2", approve=False, decided_by="admin-1")
    assert denied["state"] == "DENIED"


async def test_denial_is_terminal(store, scope, tx):
    repo = ApprovalRepository(store, scope)
    async with tx() as uow:
        repo.request(
            uow,
            approval_id="ap-1",
            action_ref="act-1",
            bound_digest="sha256:aa",
            policy_revision=1,
            requested_by="user-1",
        )
    async with tx() as uow:
        repo.decide(uow, "ap-1", approve=False, decided_by="admin-1")
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            repo.decide(uow, "ap-1", approve=True, decided_by="admin-1")


async def test_revoke_is_terminal(store, scope, tx):
    repo = ApprovalRepository(store, scope)
    async with tx() as uow:
        repo.request(
            uow,
            approval_id="ap-1",
            action_ref="act-1",
            bound_digest="sha256:aa",
            policy_revision=1,
            requested_by="user-1",
        )
    async with tx() as uow:
        repo.decide(uow, "ap-1", approve=True, decided_by="admin-1")
    async with tx() as uow:
        revoked = repo.revoke(uow, "ap-1")
    assert revoked["state"] == "REVOKED"
    assert not repo.is_valid_for("ap-1", digest="sha256:aa", policy_revision=1)
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            repo.decide(uow, "ap-1", approve=True, decided_by="admin-1")


async def test_expire_requested(store, scope, tx):
    repo = ApprovalRepository(store, scope)
    async with tx() as uow:
        repo.request(
            uow,
            approval_id="ap-1",
            action_ref="act-1",
            bound_digest="sha256:aa",
            policy_revision=1,
            requested_by="user-1",
        )
    async with tx() as uow:
        expired = repo.expire(uow, "ap-1")
    assert expired["state"] == "EXPIRED"


async def test_parameter_change_invalidates_old_approval(store, scope, tx):
    repo = ApprovalRepository(store, scope)
    async with tx() as uow:
        repo.request(
            uow,
            approval_id="ap-1",
            action_ref="act-1",
            bound_digest="sha256:aa",
            policy_revision=1,
            requested_by="user-1",
        )
    async with tx() as uow:
        repo.decide(uow, "ap-1", approve=True, decided_by="admin-1")
    assert repo.is_valid_for("ap-1", digest="sha256:aa", policy_revision=1)
    # Arguments changed -> old approval no longer valid for the new facts.
    assert not repo.is_valid_for(
        "ap-1",
        digest="sha256:CHANGED",
        policy_revision=1,
    )
    # Policy revision bumped -> old approval invalid.
    assert not repo.is_valid_for("ap-1", digest="sha256:aa", policy_revision=2)


async def test_f3_approve_before_suspend_no_lost_wakeup(store, scope, tx):
    repo = SuspensionRepository(store, scope)
    # Facts already complete at registration (approval granted before suspend).
    async with tx() as uow:
        sus = repo.register(
            uow,
            suspension_id="sus-1",
            run_id="run-1",
            reason="WAIT_APPROVAL",
            facts_complete=True,
        )
    assert sus["state"] == "WAKE_PENDING"
    async with tx() as uow:
        resumed = repo.dequeue(uow, "sus-1")
    assert resumed["state"] == "RESUMING"


async def test_f3_normal_wait_then_wakeup(store, scope, tx):
    repo = SuspensionRepository(store, scope)
    async with tx() as uow:
        sus = repo.register(
            uow,
            suspension_id="sus-1",
            run_id="run-1",
            reason="WAIT_CHILDREN",
        )
    assert sus["state"] == "WAITING"
    async with tx() as uow:
        woke = repo.wakeup(uow, "sus-1")
    assert woke["state"] == "WAKE_PENDING"
    async with tx() as uow:
        resumed = repo.dequeue(uow, "sus-1")
    assert resumed["state"] == "RESUMING"
    async with tx() as uow:
        done = repo.complete(uow, "sus-1")
    assert done["state"] == "RESOLVED"


async def test_f3_duplicate_wakeup_is_noop(store, scope, tx):
    repo = SuspensionRepository(store, scope)
    async with tx() as uow:
        repo.register(
            uow,
            suspension_id="sus-1",
            run_id="run-1",
            reason="WAIT_CHILDREN",
        )
    async with tx() as uow:
        repo.wakeup(uow, "sus-1")
    rev = repo.get_suspension("sus-1")["revision"]
    async with tx() as uow:
        again = repo.wakeup(uow, "sus-1")  # duplicate Outbox delivery
    assert again["state"] == "WAKE_PENDING"
    assert again["revision"] == rev  # no second merge


async def test_f3_no_duplicate_resume(store, scope, tx):
    repo = SuspensionRepository(store, scope)
    async with tx() as uow:
        repo.register(
            uow,
            suspension_id="sus-1",
            run_id="run-1",
            reason="WAIT_CHILDREN",
            facts_complete=True,
        )
    async with tx() as uow:
        repo.dequeue(uow, "sus-1")
    rev = repo.get_suspension("sus-1")["revision"]
    async with tx() as uow:
        again = repo.dequeue(uow, "sus-1")  # second dequeue after restart
    assert again["state"] == "RESUMING"
    assert again["revision"] == rev


async def test_f3_either_side_restart_no_lost_wakeup(store, scope, tx):
    repo = SuspensionRepository(store, scope)
    async with tx() as uow:
        repo.register(
            uow,
            suspension_id="sus-1",
            run_id="run-1",
            reason="WAIT_CHILDREN",
        )
    # Simulate a restart: a fresh repository over the SAME durable store.
    restarted = SuspensionRepository(store, scope)
    assert restarted.get_suspension("sus-1")["state"] == "WAITING"
    async with tx() as uow:
        restarted.wakeup(uow, "sus-1")
    async with tx() as uow:
        resumed = restarted.dequeue(uow, "sus-1")
    assert resumed["state"] == "RESUMING"


async def test_waiting_cannot_jump_to_resolved(store, scope, tx):
    repo = SuspensionRepository(store, scope)
    async with tx() as uow:
        repo.register(
            uow,
            suspension_id="sus-1",
            run_id="run-1",
            reason="WAIT_CHILDREN",
        )
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            repo.complete(uow, "sus-1")  # must pass RESUMING first
