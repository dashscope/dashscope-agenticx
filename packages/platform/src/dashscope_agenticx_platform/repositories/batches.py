# -*- coding: utf-8 -*-
"""J10 parallel batch ledger/barrier + J11 ChildExecutionRef (M4-A).

J10: a ToolBatchRecord pairs each terminal result to its OWN ordered action
slot (identity pairing, not first-come). Completion is a barrier: while any
sibling is still in-flight the batch cannot COMPLETE (frozen forbidden
OPEN->COMPLETED with pending actions / unordered pairing). A policy change
drains the batch to WAITING_APPROVAL and resume_batch reopens the ORIGINAL
batch; an interrupt with partial results lands in PARTIAL and resumes the same
batch.

J11: a ChildExecutionRef is unique per (parent_run_id, delegation_action_id,
child_slot); a duplicate registration returns the existing child and never
re-spawns. ADMITTED cannot skip execution to SUCCEEDED. Child-complete-before-
register wakeup merge (F3) is handled by SuspensionRepository facts_complete
path; this repository records the durable child state.
"""

from __future__ import annotations

from ..contracts.errors import FencingConflict, IllegalTransition
from ..contracts.uow import InMemoryUnitOfWork
from .base import MemoryStore, ScopedRepository, new_record


class BatchRepository(ScopedRepository):
    entity = "ToolBatchRecord"

    def open(
        self,
        uow: InMemoryUnitOfWork,
        *,
        batch_id: str,
        run_id: str,
        ordered_action_ids: tuple[str, ...],
        dispatch_mode: str = "parallel_readonly",
    ) -> dict:
        record = new_record(
            "ToolBatchRecord",
            self._scope,
            "OPEN",
            batch_id=batch_id,
            run_id=run_id,
            ordered_action_ids=list(ordered_action_ids),
            dispatch_mode=dispatch_mode,
            terminal_results={},
            revision=0,
            fencing_token=0,
        )
        return self._insert(uow, batch_id, record)

    def get_batch(self, batch_id: str) -> dict | None:
        return self._get(batch_id)

    def record_result(
        self,
        uow: InMemoryUnitOfWork,
        batch_id: str,
        *,
        action_id: str,
        result_ref: str,
        fencing_token: int = 0,
    ) -> dict:
        record = self._get(batch_id)
        if record is None:
            raise KeyError(f"ToolBatchRecord {batch_id} not found")
        if action_id not in record["ordered_action_ids"]:
            raise IllegalTransition(
                f"batch {batch_id}: result for unknown action {action_id} "
                "cannot pair (no false pairing)",
            )

        def mutate(new: dict) -> None:
            results = dict(new["terminal_results"])
            results[action_id] = result_ref  # identity pairing to its own slot
            new["terminal_results"] = results

        # A result is a ledger write, not a state transition; stage it with
        # revision CAS + fencing so a stale worker cannot rewrite pairing.
        if fencing_token != record["fencing_token"]:
            raise FencingConflict(f"batch {batch_id}: stale fencing token")
        new = dict(record)
        new["revision"] = record["revision"] + 1
        mutate(new)
        uow.stage(
            lambda: self._store.put(self._scope, self.entity, batch_id, new),
        )
        return new

    def try_complete(
        self,
        uow: InMemoryUnitOfWork,
        batch_id: str,
        *,
        fencing_token: int = 0,
    ) -> dict:
        record = self._get(batch_id)
        if record is None:
            raise KeyError(f"ToolBatchRecord {batch_id} not found")
        pending = [
            a
            for a in record["ordered_action_ids"]
            if a not in record["terminal_results"]
        ]
        if pending:
            raise IllegalTransition(
                f"batch {batch_id}: siblings in-flight {pending}; "
                "no false pairing / premature completion",
            )
        return self._transition(
            uow,
            batch_id,
            "all_actions_terminal_ordered_pairing",
            "COMPLETED",
            fencing_token=fencing_token,
        )

    def drain(self, uow, batch_id, *, fencing_token=0) -> dict:
        return self._transition(
            uow,
            batch_id,
            "policy_change_requires_approval",
            "DRAINING",
            fencing_token=fencing_token,
        )

    def drain_complete(self, uow, batch_id, *, fencing_token=0) -> dict:
        return self._transition(
            uow,
            batch_id,
            "drain_complete",
            "WAITING_APPROVAL",
            fencing_token=fencing_token,
        )

    def interrupt_partial(self, uow, batch_id, *, fencing_token=0) -> dict:
        return self._transition(
            uow,
            batch_id,
            "interrupted_with_partial_results",
            "PARTIAL",
            fencing_token=fencing_token,
        )

    def resume(self, uow, batch_id, *, fencing_token=0) -> dict:
        record = self._get(batch_id)
        if record is None:
            raise KeyError(f"ToolBatchRecord {batch_id} not found")
        if record["state"] not in ("WAITING_APPROVAL", "PARTIAL"):
            raise IllegalTransition(
                f"batch {batch_id}: resume requires WAITING_APPROVAL/PARTIAL",
            )
        return self._transition(
            uow,
            batch_id,
            "resume_batch",
            "OPEN",
            fencing_token=fencing_token,
        )


class ChildRepository(ScopedRepository):
    entity = "ChildExecutionRef"

    def __init__(self, store: MemoryStore, scope: dict, sm=None) -> None:
        super().__init__(store, scope, sm)
        self._by_slot: dict[tuple, str] = {}

    def register(
        self,
        uow: InMemoryUnitOfWork,
        *,
        child_ref_id: str,
        parent_run_id: str,
        delegation_action_id: str,
        child_slot: int,
        child_task_id: str,
        child_run_id: str,
        root_task_id: str,
        depth: int = 1,
    ) -> dict:
        slot = (parent_run_id, delegation_action_id, child_slot)
        existing_id = self._by_slot.get(slot)
        if existing_id is not None:
            # never re-spawn the same slot
            return self._get_required(existing_id)
        record = new_record(
            "ChildExecutionRef",
            self._scope,
            "ADMITTED",
            child_ref_id=child_ref_id,
            parent_run_id=parent_run_id,
            delegation_action_id=delegation_action_id,
            child_slot=child_slot,
            child_task_id=child_task_id,
            child_run_id=child_run_id,
            root_task_id=root_task_id,
            depth=depth,
        )
        self._insert(uow, child_ref_id, record)
        uow.stage(lambda: self._by_slot.__setitem__(slot, child_ref_id))
        return dict(record)

    def get_child(self, child_ref_id: str) -> dict | None:
        return self._get(child_ref_id)

    def start(self, uow, child_ref_id) -> dict:
        return self._transition(
            uow,
            child_ref_id,
            "child_run_started",
            "RUNNING",
        )

    def suspend(self, uow, child_ref_id) -> dict:
        return self._transition(
            uow,
            child_ref_id,
            "child_suspended",
            "WAITING_EXTERNAL",
        )

    def resume(self, uow, child_ref_id) -> dict:
        return self._transition(uow, child_ref_id, "child_resumed", "RUNNING")

    def terminal_success(self, uow, child_ref_id) -> dict:
        return self._transition(
            uow,
            child_ref_id,
            "child_terminal_success",
            "SUCCEEDED",
        )

    def terminal_failure(self, uow, child_ref_id) -> dict:
        return self._transition(
            uow,
            child_ref_id,
            "child_terminal_failure",
            "FAILED",
        )

    def lost(self, uow, child_ref_id) -> dict:
        return self._transition(uow, child_ref_id, "child_lost", "UNKNOWN")

    def reconcile(self, uow, child_ref_id, *, success: bool) -> dict:
        trigger = "reconciled_success" if success else "reconciled_failure"
        to = "SUCCEEDED" if success else "FAILED"
        return self._transition(uow, child_ref_id, trigger, to)

    def list_children(self) -> list[dict]:
        return self._list()
