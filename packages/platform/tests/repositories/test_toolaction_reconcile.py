# -*- coding: utf-8 -*-
"""J05: intent/idempotency, no send right before claim, lost success response
-> UNKNOWN -> trusted reconciliation, duplicate result no-op, rollback noop.
"""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import IllegalTransition
from dashscope_agenticx_platform.repositories import (
    DispatchClaimRepository,
    ToolActionRepository,
)


async def _propose(actions, tx, action_id="act-1", key="k1"):
    async with tx() as uow:
        return actions.propose(
            uow,
            action_id=action_id,
            task_id="task-1",
            run_id="run-1",
            tool_ref="tool://crm.write",
            effect="write",
            arguments_digest="sha256:aa",
            idempotency_key=key,
        )


async def _dispatch(actions, claims, tx, action_id="act-1", claim_id="cl-1"):
    await _propose(actions, tx, action_id)
    async with tx() as uow:
        actions.admit(uow, action_id, fencing_token=0)
    async with tx() as uow:
        actions.sender_claim(
            uow,
            action_id,
            fencing_token=0,
            claim_repo=claims,
            claim_id=claim_id,
            attempt_id="att-1",
        )


async def test_propose_idempotent(store, scope, tx):
    actions = ToolActionRepository(store, scope)
    first = await _propose(actions, tx, key="k1")
    async with tx() as uow:
        again = actions.propose(
            uow,
            action_id="act-2",
            task_id="task-1",
            run_id="run-1",
            tool_ref="tool://crm.write",
            effect="write",
            arguments_digest="sha256:aa",
            idempotency_key="k1",
        )
    assert again["action_id"] == first["action_id"] == "act-1"
    assert len(actions.list_actions()) == 1


async def test_prepared_has_no_send_right(store, scope, tx):
    actions = ToolActionRepository(store, scope)
    await _propose(actions, tx)
    async with tx() as uow:
        actions.admit(uow, "act-1", fencing_token=0)
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            actions.record_result(
                uow,
                "act-1",
                fencing_token=0,
                result_ref="obj://r1",
                receipt_ref="obj://rc1",
            )


async def test_claim_creates_dispatch_claim(store, scope, tx):
    actions = ToolActionRepository(store, scope)
    claims = DispatchClaimRepository(store, scope)
    await _dispatch(actions, claims, tx)
    action = actions.get_action("act-1")
    assert action["state"] == "DISPATCHED"
    assert action["dispatch_claim_ref"] == "cl-1"
    assert action["current_attempt_id"] == "att-1"
    assert claims.get_claim("cl-1")["state"] == "CLAIMED"


async def test_result_commits_success(store, scope, tx):
    actions = ToolActionRepository(store, scope)
    claims = DispatchClaimRepository(store, scope)
    await _dispatch(actions, claims, tx)
    async with tx() as uow:
        done = actions.record_result(
            uow,
            "act-1",
            fencing_token=0,
            result_ref="obj://r1",
            receipt_ref="obj://rc1",
        )
    assert done["state"] == "SUCCEEDED"
    assert done["output_state"] == "delivered"


async def test_duplicate_result_is_noop(store, scope, tx):
    actions = ToolActionRepository(store, scope)
    claims = DispatchClaimRepository(store, scope)
    await _dispatch(actions, claims, tx)
    async with tx() as uow:
        actions.record_result(
            uow,
            "act-1",
            fencing_token=0,
            result_ref="obj://r1",
            receipt_ref="obj://rc1",
        )
    async with tx() as uow:
        again = actions.record_result(
            uow,
            "act-1",
            fencing_token=0,
            result_ref="obj://r1",
            receipt_ref="obj://rc1",
        )
    assert again["state"] == "SUCCEEDED"
    assert len(actions.list_actions()) == 1


async def test_lost_response_unknown_then_reconcile_committed(
    store,
    scope,
    tx,
):
    actions = ToolActionRepository(store, scope)
    claims = DispatchClaimRepository(store, scope)
    await _dispatch(actions, claims, tx)
    async with tx() as uow:
        unknown = actions.post_send_uncertainty(uow, "act-1", fencing_token=0)
    assert unknown["state"] == "UNKNOWN"
    # UNKNOWN never auto-replays to DISPATCHED.
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            actions.sender_claim(
                uow,
                "act-1",
                fencing_token=0,
                claim_repo=claims,
                claim_id="cl-2",
                attempt_id="att-2",
            )
    async with tx() as uow:
        resolved = actions.reconcile(
            uow,
            "act-1",
            fencing_token=0,
            committed=True,
            result_ref="obj://r1",
            receipt_ref="obj://rc1",
        )
    assert resolved["state"] == "SUCCEEDED"


async def test_unknown_reconcile_not_committed(store, scope, tx):
    actions = ToolActionRepository(store, scope)
    claims = DispatchClaimRepository(store, scope)
    await _dispatch(actions, claims, tx)
    async with tx() as uow:
        actions.post_send_uncertainty(uow, "act-1", fencing_token=0)
    async with tx() as uow:
        resolved = actions.reconcile(
            uow,
            "act-1",
            fencing_token=0,
            committed=False,
        )
    assert resolved["state"] == "FAILED"


async def test_db_commit_failure_leaves_no_partial(store, scope, tx):
    actions = ToolActionRepository(store, scope)
    claims = DispatchClaimRepository(store, scope)
    await _dispatch(actions, claims, tx)
    uow = tx().uow
    await uow.begin(scope)
    actions.record_result(
        uow,
        "act-1",
        fencing_token=0,
        result_ref="obj://r1",
        receipt_ref="obj://rc1",
    )
    await uow.rollback()
    await uow.close()
    assert actions.get_action("act-1")["state"] == "DISPATCHED"
    assert actions.get_action("act-1")["result_ref"] is None


async def test_dispatch_claim_lost_then_reconcile_sent(store, scope, tx):
    actions = ToolActionRepository(store, scope)
    claims = DispatchClaimRepository(store, scope)
    await _dispatch(actions, claims, tx)
    async with tx() as uow:
        lost = claims.lost_after_claim(uow, "cl-1", fencing_token=0)
    assert lost["state"] == "UNKNOWN"
    async with tx() as uow:
        confirmed = claims.reconcile_sent(uow, "cl-1", fencing_token=0)
    assert confirmed["state"] == "SEND_CONFIRMED"


async def test_dispatch_claim_prove_no_send(store, scope, tx):
    actions = ToolActionRepository(store, scope)
    claims = DispatchClaimRepository(store, scope)
    await _dispatch(actions, claims, tx)
    async with tx() as uow:
        proved = claims.prove_no_send(uow, "cl-1", fencing_token=0)
    assert proved["state"] == "NO_SEND_PROVEN"
