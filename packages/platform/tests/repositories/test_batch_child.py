# -*- coding: utf-8 -*-
"""J10 ordered pairing/barrier (no false pairing with a sibling in-flight,
drain + resume) and J11 unique-slot no re-spawn + child-complete-before-reg F3.
"""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import (
    FencingConflict,
    IllegalTransition,
)
from dashscope_agenticx_platform.repositories import (
    BatchRepository,
    ChildRepository,
    SuspensionRepository,
)


async def test_no_false_pairing_with_sibling_in_flight(store, scope, tx):
    batches = BatchRepository(store, scope)
    async with tx() as uow:
        batches.open(
            uow,
            batch_id="b1",
            run_id="run-1",
            ordered_action_ids=("a1", "a2"),
        )
    async with tx() as uow:
        batches.record_result(uow, "b1", action_id="a1", result_ref="obj://r1")
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            batches.try_complete(uow, "b1")  # a2 still in-flight
    async with tx() as uow:
        batches.record_result(uow, "b1", action_id="a2", result_ref="obj://r2")
    async with tx() as uow:
        done = batches.try_complete(uow, "b1")
    assert done["state"] == "COMPLETED"
    assert done["terminal_results"] == {"a1": "obj://r1", "a2": "obj://r2"}


async def test_result_for_unknown_action_rejected(store, scope, tx):
    batches = BatchRepository(store, scope)
    async with tx() as uow:
        batches.open(
            uow,
            batch_id="b1",
            run_id="run-1",
            ordered_action_ids=("a1", "a2"),
        )
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            batches.record_result(
                uow,
                "b1",
                action_id="aX",
                result_ref="obj://rX",
            )


async def test_stale_fencing_cannot_rewrite_pairing(store, scope, tx):
    batches = BatchRepository(store, scope)
    async with tx() as uow:
        batches.open(
            uow,
            batch_id="b1",
            run_id="run-1",
            ordered_action_ids=("a1",),
        )
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            batches.record_result(
                uow,
                "b1",
                action_id="a1",
                result_ref="obj://r1",
                fencing_token=99,
            )


async def test_drain_and_resume_original_batch(store, scope, tx):
    batches = BatchRepository(store, scope)
    async with tx() as uow:
        batches.open(
            uow,
            batch_id="b1",
            run_id="run-1",
            ordered_action_ids=("a1",),
        )
    async with tx() as uow:
        batches.drain(uow, "b1")
    async with tx() as uow:
        batches.drain_complete(uow, "b1")
    assert batches.get_batch("b1")["state"] == "WAITING_APPROVAL"
    async with tx() as uow:
        reopened = batches.resume(uow, "b1")
    assert reopened["state"] == "OPEN"
    assert reopened["batch_id"] == "b1"  # same batch, not a new one


async def test_interrupt_partial_and_resume(store, scope, tx):
    batches = BatchRepository(store, scope)
    async with tx() as uow:
        batches.open(
            uow,
            batch_id="b1",
            run_id="run-1",
            ordered_action_ids=("a1", "a2"),
        )
    async with tx() as uow:
        batches.record_result(uow, "b1", action_id="a1", result_ref="obj://r1")
    async with tx() as uow:
        batches.interrupt_partial(uow, "b1")
    assert batches.get_batch("b1")["state"] == "PARTIAL"
    async with tx() as uow:
        batches.resume(uow, "b1")
    # The partial result survives the resume; a2 still pending.
    assert batches.get_batch("b1")["terminal_results"] == {"a1": "obj://r1"}
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            batches.try_complete(uow, "b1")


async def test_child_unique_slot_no_respawn(store, scope, tx):
    children = ChildRepository(store, scope)
    async with tx() as uow:
        first = children.register(
            uow,
            child_ref_id="c1",
            parent_run_id="run-1",
            delegation_action_id="act-1",
            child_slot=0,
            child_task_id="ct1",
            child_run_id="cr1",
            root_task_id="task-1",
        )
    async with tx() as uow:
        again = children.register(
            uow,
            child_ref_id="c2",
            parent_run_id="run-1",
            delegation_action_id="act-1",
            child_slot=0,
            child_task_id="ct2",
            child_run_id="cr2",
            root_task_id="task-1",
        )
    assert again["child_ref_id"] == first["child_ref_id"] == "c1"
    assert len(children.list_children()) == 1


async def test_child_cannot_skip_execution(store, scope, tx):
    children = ChildRepository(store, scope)
    async with tx() as uow:
        children.register(
            uow,
            child_ref_id="c1",
            parent_run_id="run-1",
            delegation_action_id="act-1",
            child_slot=0,
            child_task_id="ct1",
            child_run_id="cr1",
            root_task_id="task-1",
        )
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            children.terminal_success(
                uow,
                "c1",
            )  # ADMITTED -> SUCCEEDED forbidden


async def test_child_lifecycle_and_reconcile(store, scope, tx):
    children = ChildRepository(store, scope)
    async with tx() as uow:
        children.register(
            uow,
            child_ref_id="c1",
            parent_run_id="run-1",
            delegation_action_id="act-1",
            child_slot=0,
            child_task_id="ct1",
            child_run_id="cr1",
            root_task_id="task-1",
        )
    async with tx() as uow:
        children.start(uow, "c1")
    async with tx() as uow:
        children.suspend(uow, "c1")
    assert children.get_child("c1")["state"] == "WAITING_EXTERNAL"
    async with tx() as uow:
        children.resume(uow, "c1")
    async with tx() as uow:
        children.lost(uow, "c1")
    assert children.get_child("c1")["state"] == "UNKNOWN"
    async with tx() as uow:
        reconciled = children.reconcile(uow, "c1", success=True)
    assert reconciled["state"] == "SUCCEEDED"


async def test_f3_child_complete_before_register(store, scope, tx):
    children = ChildRepository(store, scope)
    suspensions = SuspensionRepository(store, scope)
    async with tx() as uow:
        children.register(
            uow,
            child_ref_id="c1",
            parent_run_id="run-1",
            delegation_action_id="act-1",
            child_slot=0,
            child_task_id="ct1",
            child_run_id="cr1",
            root_task_id="task-1",
        )
    async with tx() as uow:
        children.start(uow, "c1")
    async with tx() as uow:
        children.terminal_success(uow, "c1")
    # Child already terminal when the parent registers its wait: facts complete
    # at registration merge straight to WAKE_PENDING (no lost wakeup, F3).
    async with tx() as uow:
        sus = suspensions.register(
            uow,
            suspension_id="sus-1",
            run_id="run-1",
            reason="WAIT_CHILDREN",
            facts_complete=True,
        )
    assert sus["state"] == "WAKE_PENDING"
    async with tx() as uow:
        resumed = suspensions.dequeue(uow, "sus-1")
    assert resumed["state"] == "RESUMING"
