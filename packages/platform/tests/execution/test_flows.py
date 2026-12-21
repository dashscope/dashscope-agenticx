# -*- coding: utf-8 -*-
"""M4-B approval F3 / batch J10 / child J06-J11 / checkpoint J03-J08 /
acceptance J07 / business J09-F4 flow tests."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.business import (
    CompensationConflict,
    IdempotencyConflict,
    IrreversibleSideEffect,
    LateCallbackRejected,
    OperationUnknown,
    ReceiptExpired,
)
from dashscope_agenticx_platform.contracts.errors import (
    ApprovalRequired,
    ControlUnsupported,
    FencingConflict,
    IllegalTransition,
    RecoveryLocked,
)
from dashscope_agenticx_platform.gateway.errors import ToolGatewayDenied

NOW = "2026-12-16T00:00:00Z"
DIGEST = "sha256:" + "ab" * 32
DIGEST2 = "sha256:" + "cd" * 32


async def _proposed_action(actions, tx, *, action_id="a-1", effect="write"):
    async with tx() as uow:
        actions.propose(
            uow,
            action_id=action_id,
            task_id="task-1",
            run_id="run-1",
            tool_ref="tool-1",
            effect=effect,
            arguments_digest=DIGEST,
            idempotency_key=f"idem-{action_id}",
            fencing_token=1,
        )


async def _prepared_action(actions, tx, *, action_id="a-1", effect="write"):
    await _proposed_action(actions, tx, action_id=action_id, effect=effect)
    async with tx() as uow:
        actions.admit(uow, action_id, fencing_token=1)


async def _dispatched_action(actions, claims, tx, *, action_id="a-1"):
    await _prepared_action(actions, tx, action_id=action_id)
    async with tx() as uow:
        actions.sender_claim(
            uow,
            action_id,
            fencing_token=1,
            claim_repo=claims,
            claim_id=f"c-{action_id}",
            attempt_id=f"at-{action_id}",
        )


# --- J04 / F3 approval -----------------------------------------------------


async def test_approve_before_suspend_merges_wake_pending(
    approval_flow,
    actions,
    tx,
):
    await _proposed_action(actions, tx)
    async with tx() as uow:
        approval_flow.request(
            uow,
            approval_id="ap-1",
            action_id="a-1",
            bound_digest=DIGEST,
            policy_revision=1,
            requested_by="user-1",
            fencing_token=1,
        )
    async with tx() as uow:
        approval_flow.decide(
            uow,
            "ap-1",
            approve=True,
            decided_by="approver-1",
            action_id="a-1",
            fencing_token=1,
        )
    async with tx() as uow:
        susp = approval_flow.suspend(
            uow,
            suspension_id="s-1",
            run_id="run-1",
            reason="WAIT_APPROVAL",
            approval_refs=["ap-1"],
            fencing_token=1,
        )
    assert susp["state"] == "WAKE_PENDING"


async def test_suspend_before_approve_wakeup_then_unique_resume(
    approval_flow,
    actions,
    suspensions,
    tx,
    scope,
):
    await _proposed_action(actions, tx)
    async with tx() as uow:
        approval_flow.request(
            uow,
            approval_id="ap-1",
            action_id="a-1",
            bound_digest=DIGEST,
            policy_revision=1,
            requested_by="user-1",
            fencing_token=1,
        )
    async with tx() as uow:
        susp = approval_flow.suspend(
            uow,
            suspension_id="s-1",
            run_id="run-1",
            reason="WAIT_APPROVAL",
            approval_refs=["ap-1"],
            fencing_token=1,
        )
    assert susp["state"] == "WAITING"
    async with tx() as uow:
        approval_flow.decide(
            uow,
            "ap-1",
            approve=True,
            decided_by="approver-1",
            action_id="a-1",
            fencing_token=1,
            suspension_id="s-1",
        )
    assert suspensions.get_suspension("s-1")["state"] == "WAKE_PENDING"
    async with tx() as uow:
        approval_flow.wakeup(uow, "s-1")
    async with tx() as uow:
        res = approval_flow.resume(
            uow,
            "s-1",
            approval_refs=["ap-1"],
            digest=DIGEST,
            policy_revision=1,
            scope=scope,
            epoch=0,
        )
    assert res["resumed"] is True
    assert res["suspension"]["state"] == "RESUMING"
    async with tx() as uow:
        again = approval_flow.resume(
            uow,
            "s-1",
            approval_refs=["ap-1"],
            digest=DIGEST,
            policy_revision=1,
            scope=scope,
            epoch=0,
        )
    assert again["resumed"] is False


async def test_resume_revoked_epoch_rejected(
    approval_flow,
    actions,
    authority,
    scope,
    tx,
):
    await _proposed_action(actions, tx)
    async with tx() as uow:
        approval_flow.request(
            uow,
            approval_id="ap-1",
            action_id="a-1",
            bound_digest=DIGEST,
            policy_revision=1,
            requested_by="user-1",
            fencing_token=1,
        )
    async with tx() as uow:
        approval_flow.decide(
            uow,
            "ap-1",
            approve=True,
            decided_by="approver-1",
            action_id="a-1",
            fencing_token=1,
        )
    async with tx() as uow:
        approval_flow.suspend(
            uow,
            suspension_id="s-1",
            run_id="run-1",
            reason="WAIT_APPROVAL",
            approval_refs=["ap-1"],
            fencing_token=1,
        )
    authority.revoke(scope)
    with pytest.raises(ToolGatewayDenied):
        async with tx() as uow:
            approval_flow.resume(
                uow,
                "s-1",
                approval_refs=["ap-1"],
                digest=DIGEST,
                policy_revision=1,
                scope=scope,
                epoch=0,
            )


async def test_changed_digest_invalidates_old_approval(
    approval_flow,
    actions,
    tx,
    scope,
):
    await _proposed_action(actions, tx)
    async with tx() as uow:
        approval_flow.request(
            uow,
            approval_id="ap-1",
            action_id="a-1",
            bound_digest=DIGEST,
            policy_revision=1,
            requested_by="user-1",
            fencing_token=1,
        )
    async with tx() as uow:
        approval_flow.decide(
            uow,
            "ap-1",
            approve=True,
            decided_by="approver-1",
            action_id="a-1",
            fencing_token=1,
        )
    async with tx() as uow:
        approval_flow.suspend(
            uow,
            suspension_id="s-1",
            run_id="run-1",
            reason="WAIT_APPROVAL",
            approval_refs=["ap-1"],
            fencing_token=1,
        )
    with pytest.raises(ApprovalRequired):
        async with tx() as uow:
            approval_flow.resume(
                uow,
                "s-1",
                approval_refs=["ap-1"],
                digest=DIGEST2,
                policy_revision=1,
                scope=scope,
                epoch=0,
            )


# --- J10 batch barrier -----------------------------------------------------


async def test_batch_no_premature_completion(batch_barrier, tx):
    async with tx() as uow:
        batch_barrier.open(
            uow,
            batch_id="b-1",
            run_id="run-1",
            ordered_action_ids=["a-1", "a-2"],
        )
    async with tx() as uow:
        batch_barrier.record_result(
            uow,
            "b-1",
            action_id="a-1",
            result_ref="obj://r1",
        )
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            batch_barrier.try_complete(uow, "b-1")
    async with tx() as uow:
        batch_barrier.record_result(
            uow,
            "b-1",
            action_id="a-2",
            result_ref="obj://r2",
        )
    async with tx() as uow:
        done = batch_barrier.try_complete(uow, "b-1")
    assert done["state"] == "COMPLETED"


async def test_batch_unknown_action_no_false_pairing(batch_barrier, tx):
    async with tx() as uow:
        batch_barrier.open(
            uow,
            batch_id="b-1",
            run_id="run-1",
            ordered_action_ids=["a-1"],
        )
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            batch_barrier.record_result(
                uow,
                "b-1",
                action_id="a-9",
                result_ref="obj://r",
            )


async def test_batch_drain_and_resume(batch_barrier, tx):
    async with tx() as uow:
        batch_barrier.open(
            uow,
            batch_id="b-1",
            run_id="run-1",
            ordered_action_ids=["a-1"],
        )
    async with tx() as uow:
        batch_barrier.drain(uow, "b-1")
    async with tx() as uow:
        waiting = batch_barrier.drain_complete(uow, "b-1")
    assert waiting["state"] == "WAITING_APPROVAL"
    async with tx() as uow:
        resumed = batch_barrier.resume(uow, "b-1")
    assert resumed["state"] == "OPEN"


async def test_batch_stale_fencing_rejected(batch_barrier, tx):
    async with tx() as uow:
        batch_barrier.open(
            uow,
            batch_id="b-1",
            run_id="run-1",
            ordered_action_ids=["a-1"],
        )
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            batch_barrier.record_result(
                uow,
                "b-1",
                action_id="a-1",
                result_ref="obj://r",
                fencing_token=9,
            )


# --- J06 / J11 child fan-out ----------------------------------------------


async def test_child_depth_cap(child_fanout, tx):
    with pytest.raises(ControlUnsupported):
        async with tx() as uow:
            child_fanout.register(
                uow,
                child_ref_id="c-1",
                parent_run_id="run-1",
                delegation_action_id="d-1",
                child_slot=0,
                child_task_id="ct-1",
                child_run_id="cr-1",
                root_task_id="task-1",
                depth=3,
            )


async def test_child_dedup_no_respawn(child_fanout, tx):
    kwargs = {
        "child_ref_id": "c-1",
        "parent_run_id": "run-1",
        "delegation_action_id": "d-1",
        "child_slot": 0,
        "child_task_id": "ct-1",
        "child_run_id": "cr-1",
        "root_task_id": "task-1",
    }
    async with tx() as uow:
        first = child_fanout.register(uow, **kwargs)
    async with tx() as uow:
        again = child_fanout.register(uow, **{**kwargs, "child_ref_id": "c-2"})
    assert again["child_ref_id"] == first["child_ref_id"]


async def test_child_fanout_cap(child_fanout, tx):
    for i in range(2):
        async with tx() as uow:
            child_fanout.register(
                uow,
                child_ref_id=f"c-{i}",
                parent_run_id="run-1",
                delegation_action_id="d-1",
                child_slot=i,
                child_task_id=f"ct-{i}",
                child_run_id=f"cr-{i}",
                root_task_id="task-1",
            )
        async with tx() as uow:
            child_fanout.start(uow, f"c-{i}")
    with pytest.raises(ControlUnsupported):
        async with tx() as uow:
            child_fanout.register(
                uow,
                child_ref_id="c-2",
                parent_run_id="run-1",
                delegation_action_id="d-1",
                child_slot=2,
                child_task_id="ct-2",
                child_run_id="cr-2",
                root_task_id="task-1",
            )


async def test_child_cancel_blocks_new_writes(child_fanout, tx):
    async with tx() as uow:
        child_fanout.register(
            uow,
            child_ref_id="c-1",
            parent_run_id="run-1",
            delegation_action_id="d-1",
            child_slot=0,
            child_task_id="ct-1",
            child_run_id="cr-1",
            root_task_id="task-1",
            budget_ref="q-1",
            deadline="2026-12-16T02:00:00Z",
        )
    assert child_fanout.inherited("c-1")["budget_ref"] == "q-1"
    child_fanout.cancel_root("task-1")
    with pytest.raises(ControlUnsupported):
        async with tx() as uow:
            child_fanout.start(uow, "c-1")


async def test_child_unknown_reconcile(child_fanout, children, tx):
    async with tx() as uow:
        child_fanout.register(
            uow,
            child_ref_id="c-1",
            parent_run_id="run-1",
            delegation_action_id="d-1",
            child_slot=0,
            child_task_id="ct-1",
            child_run_id="cr-1",
            root_task_id="task-1",
        )
    async with tx() as uow:
        child_fanout.start(uow, "c-1")
    async with tx() as uow:
        child_fanout.lost(uow, "c-1")
    assert children.get_child("c-1")["state"] == "UNKNOWN"
    async with tx() as uow:
        rec = child_fanout.reconcile(uow, "c-1", success=True)
    assert rec["state"] == "SUCCEEDED"


# --- J03 / J08 checkpoint recovery ----------------------------------------


async def test_checkpoint_publish_requires_ready_lease(
    checkpoint_recovery,
    upload_leases,
    tx,
):
    async with tx() as uow:
        checkpoint_recovery.stage(
            uow,
            manifest_id="m-1",
            task_id="task-1",
            run_id="run-1",
            revision=0,
            previous_revision=None,
            fencing_token=1,
            content_digest=DIGEST,
            lease_id="u-1",
            object_key="obj://ck/1",
            owner="w-1",
            expires_at="2026-12-16T01:00:00Z",
            generation=0,
        )
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            checkpoint_recovery.publish(
                uow,
                "m-1",
                expected_revision=0,
                fencing_token=1,
            )
    async with tx() as uow:
        checkpoint_recovery.verify_upload(uow, "u-1")
    async with tx() as uow:
        published = checkpoint_recovery.publish(
            uow,
            "m-1",
            expected_revision=0,
            fencing_token=1,
        )
    assert published["state"] == "COMMITTED"
    assert upload_leases.get_lease("u-1")["state"] == "PUBLISHED"


async def test_checkpoint_recover_cursor_committed_only(
    checkpoint_recovery,
    tx,
):
    assert checkpoint_recovery.recover_cursor("run-1") is None
    async with tx() as uow:
        checkpoint_recovery.stage(
            uow,
            manifest_id="m-1",
            task_id="task-1",
            run_id="run-1",
            revision=0,
            previous_revision=None,
            fencing_token=1,
            content_digest=DIGEST,
            lease_id="u-1",
            object_key="obj://ck/1",
            owner="w-1",
            expires_at="2026-12-16T01:00:00Z",
            generation=0,
        )
    assert checkpoint_recovery.recover_cursor("run-1") is None
    async with tx() as uow:
        checkpoint_recovery.verify_upload(uow, "u-1")
    async with tx() as uow:
        checkpoint_recovery.publish(
            uow,
            "m-1",
            expected_revision=0,
            fencing_token=1,
        )
    cursor = checkpoint_recovery.recover_cursor("run-1")
    assert cursor["manifest_id"] == "m-1"
    assert cursor["state"] == "COMMITTED"


async def test_checkpoint_bad_digest_invalidates(checkpoint_recovery, tx):
    async with tx() as uow:
        checkpoint_recovery.stage(
            uow,
            manifest_id="m-1",
            task_id="task-1",
            run_id="run-1",
            revision=0,
            previous_revision=None,
            fencing_token=1,
            content_digest=DIGEST,
            lease_id="u-1",
            object_key="obj://ck/1",
            owner="w-1",
            expires_at="2026-12-16T01:00:00Z",
            generation=0,
        )
    async with tx() as uow:
        checkpoint_recovery.verify_upload(uow, "u-1")
    async with tx() as uow:
        checkpoint_recovery.publish(
            uow,
            "m-1",
            expected_revision=0,
            fencing_token=1,
        )
    async with tx() as uow:
        invalid = checkpoint_recovery.invalidate(
            uow,
            "m-1",
            digest_mismatch=True,
        )
    assert invalid["state"] == "INVALID"
    assert checkpoint_recovery.recover_cursor("run-1") is None


async def test_checkpoint_orphan_gc(checkpoint_recovery, tx):
    async with tx() as uow:
        checkpoint_recovery.stage(
            uow,
            manifest_id="m-1",
            task_id="task-1",
            run_id="run-1",
            revision=0,
            previous_revision=None,
            fencing_token=1,
            content_digest=DIGEST,
            lease_id="u-1",
            object_key="obj://ck/1",
            owner="w-1",
            expires_at="2026-12-16T01:00:00Z",
            generation=0,
        )
    async with tx() as uow:
        checkpoint_recovery.abort_upload(uow, "u-1")
    async with tx() as uow:
        claimed = checkpoint_recovery.gc_orphan(uow, "u-1")
    assert claimed["state"] == "GC_CLAIMED"


async def test_checkpoint_old_generation_rejected(
    checkpoint_recovery,
    recovery,
    scope,
    tx,
):
    recovery.lock(scope, reason="rollback")
    recovery.unlock(scope)
    with pytest.raises(RecoveryLocked):
        async with tx() as uow:
            checkpoint_recovery.stage(
                uow,
                manifest_id="m-1",
                task_id="task-1",
                run_id="run-1",
                revision=0,
                previous_revision=None,
                fencing_token=1,
                content_digest=DIGEST,
                lease_id="u-1",
                object_key="obj://ck/1",
                owner="w-1",
                expires_at="2026-12-16T01:00:00Z",
                generation=0,
            )


# --- J07 acceptance projection --------------------------------------------


def test_acceptance_success_verified(acceptance):
    run = {"run_id": "run-1", "task_id": "task-1", "state": "SUCCEEDED"}
    proj = acceptance.project(
        run,
        verified=True,
        artifact_ref="obj://final",
        receipt_ref="obj://rc",
        rule_version="acceptance-v1",
    )
    assert proj["acceptance_state"] == "ACCEPTED"
    assert proj["artifact_ref"] == "obj://final"
    assert proj["receipt_ref"] == "obj://rc"


def test_acceptance_success_unverified_separate_from_failed(acceptance):
    succ = {"run_id": "r1", "task_id": "t1", "state": "SUCCEEDED"}
    fail = {"run_id": "r2", "task_id": "t2", "state": "FAILED"}
    running = {"run_id": "r3", "task_id": "t3", "state": "RUNNING"}
    projections = [
        acceptance.project(succ, verified=False, rule_version="acceptance-v1"),
        acceptance.project(fail, verified=False, rule_version="acceptance-v1"),
        acceptance.project(
            running,
            verified=False,
            rule_version="acceptance-v1",
        ),
    ]
    assert projections[0]["acceptance_state"] == "UNVERIFIED"
    assert projections[1]["acceptance_state"] == "FAILED"
    assert projections[2]["acceptance_state"] == "IN_PROGRESS"
    assert acceptance.turn_finished(running) is False
    counts = acceptance.tally(projections)
    assert counts["UNVERIFIED"] == 1
    assert counts["FAILED"] == 1
    assert counts["IN_PROGRESS"] == 1


def test_acceptance_projection_idempotent(acceptance):
    run = {"run_id": "r1", "task_id": "t1", "state": "SUCCEEDED"}
    first = acceptance.project(
        run,
        verified=True,
        artifact_ref="obj://final",
        receipt_ref="obj://rc",
        rule_version="acceptance-v1",
    )
    second = acceptance.project(
        run,
        verified=True,
        artifact_ref="obj://final",
        receipt_ref="obj://rc",
        rule_version="acceptance-v1",
    )
    assert first == second


def test_acceptance_verified_without_receipt_is_unverified(acceptance):
    run = {"run_id": "r1", "task_id": "t1", "state": "SUCCEEDED"}
    proj = acceptance.project(
        run,
        verified=True,
        artifact_ref="obj://final",
        rule_version="acceptance-v1",
    )
    assert proj["acceptance_state"] == "UNVERIFIED"
    assert proj["artifact_ref"] is None
    assert proj["receipt_ref"] is None


def test_acceptance_tally_counts_each_root_once(acceptance):
    run = {
        "run_id": "r1",
        "task_id": "t1",
        "root_task_id": "root-1",
        "state": "SUCCEEDED",
    }
    proj = acceptance.project(
        run,
        verified=True,
        artifact_ref="obj://final",
        receipt_ref="obj://rc",
        rule_version="acceptance-v1",
    )
    # Duplicate delivery and a second accepted run of the SAME root count once.
    assert acceptance.tally([proj, proj]) == {"ACCEPTED": 1}
    sibling = acceptance.project(
        {**run, "run_id": "r2"},
        verified=True,
        artifact_ref="obj://final",
        receipt_ref="obj://rc",
        rule_version="acceptance-v1",
    )
    assert acceptance.tally([proj, sibling]) == {"ACCEPTED": 1}


def test_acceptance_tally_root_state_priority(acceptance):
    def proj(run_id, state, **kw):
        return acceptance.project(
            {
                "run_id": run_id,
                "task_id": "t1",
                "root_task_id": "root-1",
                "state": state,
            },
            rule_version="acceptance-v1",
            **kw,
        )

    accepted = proj(
        "r1",
        "SUCCEEDED",
        verified=True,
        artifact_ref="obj://final",
        receipt_ref="obj://rc",
    )
    failed = proj("r2", "FAILED", verified=False)
    unverified = proj("r3", "SUCCEEDED", verified=False)
    cancelled = proj("r4", "CANCELLED", verified=False)
    reconciling = proj("r5", "NEEDS_RECONCILIATION", verified=False)
    # An ACCEPTED run anywhere makes the root ACCEPTED.
    assert acceptance.tally([failed, accepted]) == {"ACCEPTED": 1}
    # Otherwise the most actionable blocking state wins.
    assert acceptance.tally([failed, unverified]) == {"UNVERIFIED": 1}
    assert acceptance.tally([cancelled, failed]) == {"FAILED": 1}
    assert acceptance.tally([cancelled, reconciling]) == {
        "NEEDS_RECONCILIATION": 1,
    }


# --- J09 / F4 business reconciliation -------------------------------------


async def test_business_apply_requires_approval(
    business_flow,
    actions,
    claims,
    tx,
):
    await _dispatched_action(actions, claims, tx)
    with pytest.raises(ApprovalRequired):
        async with tx() as uow:
            business_flow.apply(
                uow,
                action_id="a-1",
                fencing_token=1,
                domain="crm",
                operation_id="op-1",
                payload_digest=DIGEST,
                effect=lambda: {"committed": True},
                approval_granted=False,
            )


async def test_business_apply_and_duplicate_idempotent(
    business_flow,
    actions,
    claims,
    ledger,
    tx,
):
    await _dispatched_action(actions, claims, tx)
    async with tx() as uow:
        res = business_flow.apply(
            uow,
            action_id="a-1",
            fencing_token=1,
            domain="crm",
            operation_id="op-1",
            payload_digest=DIGEST,
            effect=lambda: {"committed": True},
            approval_granted=True,
        )
    assert res["action"]["state"] == "SUCCEEDED"
    assert res["record"]["state"] == "COMMITTED"
    again = ledger.apply(
        domain="crm",
        operation_id="op-1",
        payload_digest=DIGEST,
        effect=lambda: {"committed": "again"},
    )
    assert again["receipt"] == {"committed": True}
    with pytest.raises(IdempotencyConflict):
        ledger.apply(
            domain="crm",
            operation_id="op-1",
            payload_digest=DIGEST2,
            effect=lambda: {},
        )


async def test_business_unknown_reconcile_within_window(
    business_flow,
    actions,
    claims,
    ledger,
    tx,
):
    await _dispatched_action(actions, claims, tx)
    ledger.apply(
        domain="crm",
        operation_id="op-1",
        payload_digest=DIGEST,
        effect=lambda: {"committed": True},
    )
    async with tx() as uow:
        business_flow.lose_response(uow, "a-1", fencing_token=1)
    assert actions.get_action("a-1")["state"] == "UNKNOWN"
    async with tx() as uow:
        rec = business_flow.reconcile(
            uow,
            "a-1",
            fencing_token=1,
            domain="crm",
            operation_id="op-1",
            now=NOW,
            valid_until="2026-12-16T01:00:00Z",
        )
    assert rec["state"] == "SUCCEEDED"


async def test_business_lookup_miss_stays_unknown(
    business_flow,
    actions,
    claims,
    tx,
):
    await _dispatched_action(actions, claims, tx)
    async with tx() as uow:
        business_flow.lose_response(uow, "a-1", fencing_token=1)
    with pytest.raises(OperationUnknown):
        async with tx() as uow:
            business_flow.reconcile(
                uow,
                "a-1",
                fencing_token=1,
                domain="crm",
                operation_id="op-missing",
                now=NOW,
                valid_until="2026-12-16T01:00:00Z",
            )
    assert actions.get_action("a-1")["state"] == "UNKNOWN"


async def test_business_past_window_no_silent_replay(
    business_flow,
    actions,
    claims,
    ledger,
    tx,
):
    await _dispatched_action(actions, claims, tx)
    ledger.apply(
        domain="crm",
        operation_id="op-1",
        payload_digest=DIGEST,
        effect=lambda: {"committed": True},
    )
    async with tx() as uow:
        business_flow.lose_response(uow, "a-1", fencing_token=1)
    with pytest.raises(ReceiptExpired):
        async with tx() as uow:
            business_flow.reconcile(
                uow,
                "a-1",
                fencing_token=1,
                domain="crm",
                operation_id="op-1",
                now="2026-12-16T02:00:00Z",
                valid_until="2026-12-16T01:00:00Z",
            )


async def test_business_compensate_new_operation(
    business_flow,
    actions,
    claims,
    tx,
):
    await _dispatched_action(actions, claims, tx)
    async with tx() as uow:
        business_flow.apply(
            uow,
            action_id="a-1",
            fencing_token=1,
            domain="crm",
            operation_id="op-1",
            payload_digest=DIGEST,
            effect=lambda: {"version": 1},
            approval_granted=True,
        )
    async with tx() as uow:
        res = business_flow.compensate(
            uow,
            domain="crm",
            new_operation_id="op-2",
            original_operation_id="op-1",
            payload_digest=DIGEST2,
            after_versions={"ticket-1": 1},
            current_versions={"ticket-1": 1},
            effect=lambda: {"compensated": True},
            reversible=True,
            new_action_id="a-2",
            new_task_id="task-2",
            new_run_id="run-2",
            arguments_digest=DIGEST2,
            idempotency_key="idem-comp-1",
        )
    assert res["record"]["original_operation_id"] == "op-1"
    assert res["action"]["state"] == "PROPOSED"


async def test_business_compensate_version_conflict(
    business_flow,
    actions,
    claims,
    tx,
):
    await _dispatched_action(actions, claims, tx)
    async with tx() as uow:
        business_flow.apply(
            uow,
            action_id="a-1",
            fencing_token=1,
            domain="crm",
            operation_id="op-1",
            payload_digest=DIGEST,
            effect=lambda: {"version": 1},
            approval_granted=True,
        )
    with pytest.raises(CompensationConflict):
        async with tx() as uow:
            business_flow.compensate(
                uow,
                domain="crm",
                new_operation_id="op-2",
                original_operation_id="op-1",
                payload_digest=DIGEST2,
                after_versions={"ticket-1": 1},
                current_versions={"ticket-1": 2},
                effect=lambda: {},
                reversible=True,
                new_action_id="a-2",
                new_task_id="task-2",
                new_run_id="run-2",
                arguments_digest=DIGEST2,
                idempotency_key="idem-comp-1",
            )


async def test_business_compensate_irreversible(
    business_flow,
    actions,
    claims,
    tx,
):
    await _dispatched_action(actions, claims, tx)
    async with tx() as uow:
        business_flow.apply(
            uow,
            action_id="a-1",
            fencing_token=1,
            domain="crm",
            operation_id="op-1",
            payload_digest=DIGEST,
            effect=lambda: {"version": 1},
            approval_granted=True,
        )
    with pytest.raises(IrreversibleSideEffect):
        async with tx() as uow:
            business_flow.compensate(
                uow,
                domain="crm",
                new_operation_id="op-2",
                original_operation_id="op-1",
                payload_digest=DIGEST2,
                after_versions={},
                current_versions={},
                effect=lambda: {},
                reversible=False,
                new_action_id="a-2",
                new_task_id="task-2",
                new_run_id="run-2",
                arguments_digest=DIGEST2,
                idempotency_key="idem-comp-1",
            )


def test_business_late_callback_rejected(business_flow):
    assert (
        business_flow.late_callback(
            issued_at=NOW,
            now=NOW,
            max_delay_seconds=60,
        )
        is True
    )
    with pytest.raises(LateCallbackRejected):
        business_flow.late_callback(
            issued_at=NOW,
            now="2026-12-16T01:00:00Z",
            max_delay_seconds=60,
        )
