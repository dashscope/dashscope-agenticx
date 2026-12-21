# -*- coding: utf-8 -*-
"""M4-B scheduler / unique sender / cross-Run retry / recovery禁发 tests."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.assets._schema import contract_errors
from dashscope_agenticx_platform.contracts.errors import (
    ApprovalRequired,
    ContractError,
    ControlUnsupported,
    FencingConflict,
    RecoveryLocked,
)
from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.execution import UniqueSender
from dashscope_agenticx_platform.gateway import DENY, REQUIRE_APPROVAL
from dashscope_agenticx_platform.gateway.errors import (
    GrantRejected,
    ToolGatewayDenied,
)

NOW = "2026-12-16T00:00:00Z"
LATER = "2026-12-16T01:00:00Z"
DIGEST = "sha256:" + "ab" * 32
POLICY_REF = {
    "policy_ref": "policy://retry",
    "policy_revision": 1,
    "revocation_epoch": 0,
}


async def _prepare_action(
    actions,
    tx,
    *,
    action_id="a-1",
    effect="write",
    key="idem-1",
):
    async with tx() as uow:
        actions.propose(
            uow,
            action_id=action_id,
            task_id="task-1",
            run_id="run-1",
            tool_ref="tool-1",
            effect=effect,
            arguments_digest=DIGEST,
            idempotency_key=key,
            fencing_token=1,
        )
    async with tx() as uow:
        actions.admit(uow, action_id, fencing_token=1)
    return actions.get_action(action_id)


# --- J02 scheduler ---------------------------------------------------------


async def test_admit_and_claim_bumps_fencing(
    tasks,
    scheduler,
    tx,
    seed_ref,
    principal,
):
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
        res = scheduler.admit_and_claim(
            uow,
            task_id="task-1",
            run_id="run-1",
            worker_id="w-1",
            now=NOW,
            lease_seconds=60,
            expected_task_revision=0,
            expected_run_revision=0,
        )
    assert res["task"]["state"] == "ACTIVE"
    assert res["run"]["state"] == "RUNNING"
    assert res["run"]["fencing_token"] == 1
    assert res["run"]["lease_owner"] == "w-1"


async def test_duplicate_delivery_rejected(
    tasks,
    scheduler,
    tx,
    seed_ref,
    principal,
):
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
            worker_id="w-1",
            now=NOW,
            lease_seconds=60,
            expected_task_revision=0,
            expected_run_revision=0,
        )
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            scheduler.admit_and_claim(
                uow,
                task_id="task-1",
                run_id="run-1",
                worker_id="w-2",
                now=NOW,
                lease_seconds=60,
                expected_task_revision=0,
                expected_run_revision=0,
            )


async def test_concurrency_cap(
    tasks,
    scheduler,
    tx,
    seed_ref,
    principal,
):
    for i in range(3):
        async with tx() as uow:
            tasks.submit(
                uow,
                task_id=f"t{i}",
                run_id=f"r{i}",
                idempotency_key=f"k{i}",
                expert_ref=seed_ref,
                authenticated_principal=principal,
            )
    for i in range(2):
        async with tx() as uow:
            scheduler.admit_and_claim(
                uow,
                task_id=f"t{i}",
                run_id=f"r{i}",
                worker_id="w-1",
                now=NOW,
                lease_seconds=60,
                expected_task_revision=0,
                expected_run_revision=0,
            )
    with pytest.raises(ContractError):
        async with tx() as uow:
            scheduler.admit_and_claim(
                uow,
                task_id="t2",
                run_id="r2",
                worker_id="w-1",
                now=NOW,
                lease_seconds=60,
                expected_task_revision=0,
                expected_run_revision=0,
            )


async def test_expired_lease_takeover_revives_old_worker_rejected(
    tasks,
    runs,
    scheduler,
    tx,
    seed_ref,
    principal,
):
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
            worker_id="w-1",
            now=NOW,
            lease_seconds=60,
            expected_task_revision=0,
            expected_run_revision=0,
        )
    run = runs.get_run("run-1")
    with pytest.raises(ContractError):
        async with tx() as uow:
            scheduler.takeover(
                uow,
                "run-1",
                worker_id="w-2",
                now=NOW,
                lease_seconds=60,
                expected_revision=run["revision"],
            )
    async with tx() as uow:
        taken = scheduler.takeover(
            uow,
            "run-1",
            worker_id="w-2",
            now=LATER,
            lease_seconds=60,
            expected_revision=run["revision"],
        )
    assert taken["fencing_token"] == 2
    assert taken["state"] == "RUNNING"
    with pytest.raises(FencingConflict):
        scheduler.assert_fencing("run-1", 1)
    scheduler.assert_fencing("run-1", 2)


async def test_recovery_locked_blocks_admission(
    tasks,
    scheduler,
    recovery,
    scope,
    tx,
    seed_ref,
    principal,
):
    async with tx() as uow:
        tasks.submit(
            uow,
            task_id="task-1",
            run_id="run-1",
            idempotency_key="key-1",
            expert_ref=seed_ref,
            authenticated_principal=principal,
        )
    recovery.lock(scope, reason="db rollback")
    with pytest.raises(RecoveryLocked):
        async with tx() as uow:
            scheduler.admit_and_claim(
                uow,
                task_id="task-1",
                run_id="run-1",
                worker_id="w-1",
                now=NOW,
                lease_seconds=60,
                expected_task_revision=0,
                expected_run_revision=0,
            )


# --- J05/T06 unique sender -------------------------------------------------


async def test_dispatch_confirm_idempotent(actions, claims, sender, tx, grant):
    await _prepare_action(actions, tx)
    g = grant()
    async with tx() as uow:
        sender.dispatch(
            uow,
            "a-1",
            fencing_token=1,
            claim_id="c-1",
            attempt_id="at-1",
            grant=g,
            sender_binding="worker-1",
            now=NOW,
            generation=0,
            binding_ref="binding-1",
            environment_generation=0,
            epoch=0,
        )
    assert actions.get_action("a-1")["state"] == "DISPATCHED"
    assert claims.get_claim("c-1")["state"] == "CLAIMED"
    async with tx() as uow:
        sender.confirm(
            uow,
            "a-1",
            "c-1",
            fencing_token=1,
            result_ref="obj://r",
            receipt_ref="obj://rc",
        )
    assert actions.get_action("a-1")["state"] == "SUCCEEDED"
    assert claims.get_claim("c-1")["state"] == "SEND_CONFIRMED"
    async with tx() as uow:
        sender.confirm(
            uow,
            "a-1",
            "c-1",
            fencing_token=1,
            result_ref="obj://r",
            receipt_ref="obj://rc",
        )
    assert actions.get_action("a-1")["state"] == "SUCCEEDED"


async def test_unknown_reconcile_committed(actions, claims, sender, tx, grant):
    await _prepare_action(actions, tx)
    async with tx() as uow:
        sender.dispatch(
            uow,
            "a-1",
            fencing_token=1,
            claim_id="c-1",
            attempt_id="at-1",
            grant=grant(),
            sender_binding="worker-1",
            now=NOW,
            generation=0,
            binding_ref="binding-1",
            environment_generation=0,
        )
    async with tx() as uow:
        sender.uncertain(uow, "a-1", "c-1", fencing_token=1)
    assert actions.get_action("a-1")["state"] == "UNKNOWN"
    assert claims.get_claim("c-1")["state"] == "UNKNOWN"
    async with tx() as uow:
        sender.reconcile(
            uow,
            "a-1",
            "c-1",
            fencing_token=1,
            committed=True,
            result_ref="obj://r",
            receipt_ref="obj://rc",
        )
    assert actions.get_action("a-1")["state"] == "SUCCEEDED"
    assert claims.get_claim("c-1")["state"] == "SEND_CONFIRMED"


async def test_unknown_reconcile_not_committed_no_redo(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    async with tx() as uow:
        sender.dispatch(
            uow,
            "a-1",
            fencing_token=1,
            claim_id="c-1",
            attempt_id="at-1",
            grant=grant(),
            sender_binding="worker-1",
            now=NOW,
            generation=0,
            binding_ref="binding-1",
            environment_generation=0,
        )
    async with tx() as uow:
        sender.uncertain(uow, "a-1", "c-1", fencing_token=1)
    async with tx() as uow:
        sender.reconcile(uow, "a-1", "c-1", fencing_token=1, committed=False)
    assert actions.get_action("a-1")["state"] == "FAILED"
    assert claims.get_claim("c-1")["state"] == "NO_SEND_PROVEN"


async def test_dispatch_unknown_effect_requires_approval(
    actions,
    sender,
    tx,
    grant,
):
    await _prepare_action(actions, tx, effect="unknown")
    with pytest.raises(ApprovalRequired):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
                policy_decision=REQUIRE_APPROVAL,
            )


async def test_dispatch_policy_deny(actions, sender, tx, grant):
    await _prepare_action(actions, tx)
    with pytest.raises(ToolGatewayDenied):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
                policy_decision=DENY,
            )


async def test_dispatch_revoked_epoch_fails_closed(
    actions,
    sender,
    authority,
    scope,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    g = grant()
    authority.revoke(scope)
    with pytest.raises(ToolGatewayDenied):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=g,
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
                epoch=0,
            )


async def test_dispatch_old_generation_rejected(
    actions,
    sender,
    recovery,
    scope,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    recovery.lock(scope, reason="rollback")
    recovery.unlock(scope)
    with pytest.raises(RecoveryLocked):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
            )


async def test_dispatch_tool_not_allowlisted(actions, sender, tx, grant):
    await _prepare_action(actions, tx)
    g = grant(allowed_tool_refs=["other-tool"])
    with pytest.raises(GrantRejected):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=g,
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
            )


async def test_dispatch_cross_scope_grant_rejected(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    other = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-1",
    }
    with pytest.raises(GrantRejected):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(scope=other),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"
    assert claims.get_claim("c-1") is None


async def test_dispatch_stale_environment_generation_rejected(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    with pytest.raises(GrantRejected):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=1,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"
    assert claims.get_claim("c-1") is None


async def test_dispatch_binding_not_allowlisted_rejected(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    with pytest.raises(GrantRejected):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="other-binding",
                environment_generation=0,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"
    assert claims.get_claim("c-1") is None


async def test_dispatch_grant_for_another_run_rejected(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    with pytest.raises(GrantRejected):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(run_id="run-2"),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"
    assert claims.get_claim("c-1") is None


async def test_dispatch_grant_for_another_root_task_rejected(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    with pytest.raises(GrantRejected):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(root_task_id="task-2"),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"
    assert claims.get_claim("c-1") is None


async def test_dispatch_grant_for_another_lease_generation_rejected(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    with pytest.raises(GrantRejected):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(fencing_token=2),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"
    assert claims.get_claim("c-1") is None


async def test_dispatch_stale_claim_fencing_token_never_claims(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _prepare_action(actions, tx)
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=2,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"
    assert claims.get_claim("c-1") is None


async def test_takeover_blocks_old_worker_claim(
    actions,
    claims,
    sender,
    scheduler,
    runs,
    tx,
    grant,
):
    """A taken-over lease must not be able to create a DispatchClaim."""
    await _prepare_action(actions, tx)
    run = runs.get_run("run-1")
    async with tx() as uow:
        taken = scheduler.takeover(
            uow,
            "run-1",
            worker_id="worker-2",
            now=LATER,
            lease_seconds=60,
            expected_revision=run["revision"],
        )
    assert taken["fencing_token"] == 2
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"
    assert claims.get_claim("c-1") is None
    # The current lease holder adopts the action and dispatches.
    async with tx() as uow:
        actions.adopt_lease(uow, "a-1", fencing_token=2)
    async with tx() as uow:
        sender.dispatch(
            uow,
            "a-1",
            fencing_token=2,
            claim_id="c-2",
            attempt_id="at-2",
            grant=grant(
                jti="jti-2",
                sender_binding="worker-2",
                fencing_token=2,
            ),
            sender_binding="worker-2",
            now=NOW,
            generation=0,
            binding_ref="binding-1",
            environment_generation=0,
        )
    assert claims.get_claim("c-2")["state"] == "CLAIMED"


async def test_staged_claim_commit_rejected_after_takeover(
    actions,
    claims,
    sender,
    scheduler,
    runs,
    tx,
    grant,
    scope,
):
    """A takeover that lands while the claim is staged fails its commit."""
    await _prepare_action(actions, tx)
    staged = InMemoryUnitOfWork()
    await staged.begin(scope)
    sender.dispatch(
        staged,
        "a-1",
        fencing_token=1,
        claim_id="c-1",
        attempt_id="at-1",
        grant=grant(),
        sender_binding="worker-1",
        now=NOW,
        generation=0,
        binding_ref="binding-1",
        environment_generation=0,
    )
    # The lease was current when the old worker dispatched, but nothing has
    # committed yet.
    assert claims.get_claim("c-1") is None
    run = runs.get_run("run-1")
    async with tx() as uow:
        taken = scheduler.takeover(
            uow,
            "run-1",
            worker_id="worker-2",
            now=LATER,
            lease_seconds=60,
            expected_revision=run["revision"],
        )
    assert taken["fencing_token"] == 2
    with pytest.raises(FencingConflict):
        await staged.commit()
    await staged.close()
    assert runs.get_run("run-1")["fencing_token"] == 2
    assert claims.get_claim("c-1") is None
    assert actions.get_action("a-1")["state"] == "PREPARED"


async def test_dispatch_without_a_run_lease_never_claims(
    actions,
    claims,
    gateway,
    grants,
    recovery,
    runs,
    tx,
    grant,
):
    """No Run record means no current lease, so no claim may be created."""
    bare = UniqueSender(actions, claims, gateway, grants, recovery, runs)
    await _prepare_action(actions, tx)
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            bare.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"
    assert claims.get_claim("c-1") is None


# --- §4.3.7 cross-Run retry ------------------------------------------------


async def _dispatched_original(
    actions,
    claims,
    sender,
    tx,
    grant,
    *,
    action_id="a-1",
    effect="write",
    key="idem-1",
):
    await _prepare_action(
        actions,
        tx,
        action_id=action_id,
        effect=effect,
        key=key,
    )
    async with tx() as uow:
        sender.dispatch(
            uow,
            action_id,
            fencing_token=1,
            claim_id="c-1",
            attempt_id="at-1",
            grant=grant(),
            sender_binding="worker-1",
            now=NOW,
            generation=0,
            binding_ref="binding-1",
            environment_generation=0,
        )
    async with tx() as uow:
        sender.confirm(
            uow,
            action_id,
            "c-1",
            fencing_token=1,
            result_ref="obj://r",
            receipt_ref="obj://rc",
        )
    assert claims.get_claim("c-1")["state"] == "SEND_CONFIRMED"
    return actions.get_action(action_id)


async def test_cross_run_retry_readonly_replan(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _dispatched_original(
        actions,
        claims,
        sender,
        tx,
        grant,
        effect="read",
    )
    async with tx() as uow:
        res = sender.cross_run_retry(
            uow,
            original_action_id="a-1",
            new_action_id="a-2",
            new_task_id="task-2",
            new_run_id="run-2",
            retry_mode="READ_ONLY_REPLAN",
            arguments_digest=DIGEST,
            idempotency_key="idem-2",
            new_attempt_id="at-2",
            policy_ref=POLICY_REF,
        )
    assert res["action"]["state"] == "PROPOSED"
    assert res["action"]["effect"] == "read"
    assert res["lineage"]["logical_action_id"] == "a-1"
    assert res["lineage"]["retry_mode"] == "READ_ONLY_REPLAN"
    assert res["lineage"]["operation_id"] is None
    assert res["lineage"]["origin_attempt_id"] == "at-1"
    assert res["lineage"]["new_attempt_id"] == "at-2"
    assert (
        contract_errors("ActionLineageRef", res["lineage"], batch="M0-B") == []
    )


async def test_cross_run_retry_invalid_mode(actions, sender, tx):
    await _prepare_action(actions, tx)
    with pytest.raises(ControlUnsupported):
        async with tx() as uow:
            sender.cross_run_retry(
                uow,
                original_action_id="a-1",
                new_action_id="a-2",
                new_task_id="task-2",
                new_run_id="run-2",
                retry_mode="BLIND_REDO",
                arguments_digest=DIGEST,
                idempotency_key="idem-2",
                new_attempt_id="at-2",
                policy_ref=POLICY_REF,
            )


async def test_cross_run_partial_write_no_mapping_rejected(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _dispatched_original(
        actions,
        claims,
        sender,
        tx,
        grant,
        effect="write",
    )
    with pytest.raises(ControlUnsupported):
        async with tx() as uow:
            sender.cross_run_retry(
                uow,
                original_action_id="a-1",
                new_action_id="a-2",
                new_task_id="task-2",
                new_run_id="run-2",
                retry_mode="RESUME_CONFIRMED",
                arguments_digest=DIGEST,
                idempotency_key="idem-1",
                new_attempt_id="at-2",
                policy_ref=POLICY_REF,
            )


async def test_cross_run_write_with_mapping_ok(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _dispatched_original(
        actions,
        claims,
        sender,
        tx,
        grant,
        effect="write",
        key="idem-1",
    )
    async with tx() as uow:
        res = sender.cross_run_retry(
            uow,
            original_action_id="a-1",
            new_action_id="a-2",
            new_task_id="task-2",
            new_run_id="run-2",
            retry_mode="RESUME_CONFIRMED",
            arguments_digest=DIGEST,
            idempotency_key="idem-1",
            new_attempt_id="at-2",
            policy_ref=POLICY_REF,
            step_mapping={"step-1": "a-1"},
        )
    # RESUME_CONFIRMED reuses the original key => logical identity preserved.
    assert res["action"]["action_id"] == "a-1"
    assert res["lineage"]["operation_id"] == "idem-1"
    assert res["lineage"]["logical_action_id"] == "a-1"
    assert res["step_mapping"] == {"step-1": "a-1"}
    assert (
        contract_errors("ActionLineageRef", res["lineage"], batch="M0-B") == []
    )


async def test_cross_run_readonly_replan_with_write_rejected(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _dispatched_original(
        actions,
        claims,
        sender,
        tx,
        grant,
        effect="read",
    )
    async with tx() as uow:
        actions.propose(
            uow,
            action_id="a-w",
            task_id="task-1",
            run_id="run-1",
            tool_ref="tool-1",
            effect="write",
            arguments_digest=DIGEST,
            idempotency_key="idem-w",
            fencing_token=1,
        )
    async with tx() as uow:
        actions.admit(uow, "a-w", fencing_token=1)
    async with tx() as uow:
        actions.sender_claim(
            uow,
            "a-w",
            fencing_token=1,
            claim_repo=claims,
            claim_id="c-w",
            attempt_id="at-w",
        )
    with pytest.raises(ControlUnsupported):
        async with tx() as uow:
            sender.cross_run_retry(
                uow,
                original_action_id="a-1",
                new_action_id="a-2",
                new_task_id="task-2",
                new_run_id="run-2",
                retry_mode="READ_ONLY_REPLAN",
                arguments_digest=DIGEST,
                idempotency_key="idem-2",
                new_attempt_id="at-2",
                policy_ref=POLICY_REF,
            )


async def test_cross_run_resume_requires_original_key(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _dispatched_original(
        actions,
        claims,
        sender,
        tx,
        grant,
        effect="write",
        key="idem-1",
    )
    with pytest.raises(ControlUnsupported):
        async with tx() as uow:
            sender.cross_run_retry(
                uow,
                original_action_id="a-1",
                new_action_id="a-2",
                new_task_id="task-2",
                new_run_id="run-2",
                retry_mode="RESUME_CONFIRMED",
                arguments_digest=DIGEST,
                idempotency_key="idem-2",
                new_attempt_id="at-2",
                policy_ref=POLICY_REF,
                step_mapping={"step-1": "a-1"},
            )


async def test_cross_run_missing_attempt_rejected(actions, sender, tx):
    await _prepare_action(actions, tx, effect="read")
    with pytest.raises(ControlUnsupported):
        async with tx() as uow:
            sender.cross_run_retry(
                uow,
                original_action_id="a-1",
                new_action_id="a-2",
                new_task_id="task-2",
                new_run_id="run-2",
                retry_mode="READ_ONLY_REPLAN",
                arguments_digest=DIGEST,
                idempotency_key="idem-2",
                new_attempt_id="at-2",
                policy_ref=POLICY_REF,
            )


async def test_cross_run_invalid_policy_ref_rejected(
    actions,
    claims,
    sender,
    tx,
    grant,
):
    await _dispatched_original(
        actions,
        claims,
        sender,
        tx,
        grant,
        effect="read",
    )
    with pytest.raises(ControlUnsupported):
        async with tx() as uow:
            sender.cross_run_retry(
                uow,
                original_action_id="a-1",
                new_action_id="a-2",
                new_task_id="task-2",
                new_run_id="run-2",
                retry_mode="READ_ONLY_REPLAN",
                arguments_digest=DIGEST,
                idempotency_key="idem-2",
                new_attempt_id="at-2",
                policy_ref={"policy_ref": "policy://retry"},
            )


# --- §4.3.8 recovery authority --------------------------------------------


def test_recovery_lock_bumps_generation(recovery, scope):
    assert recovery.current_generation(scope) == 0
    manifest = recovery.lock(
        scope,
        reason="db rollback",
        retained_action_refs=["a-1"],
    )
    assert manifest["deployment_recovery_generation"] == 1
    assert recovery.is_locked(scope)
    with pytest.raises(RecoveryLocked):
        recovery.guard_admission(scope)
    with pytest.raises(RecoveryLocked):
        recovery.guard_dispatch(scope, generation=1)
    recovery.unlock(scope)
    recovery.guard_admission(scope)
    with pytest.raises(RecoveryLocked):
        recovery.guard_dispatch(scope, generation=0)
    recovery.guard_dispatch(scope, generation=1)
