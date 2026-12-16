# -*- coding: utf-8 -*-
"""J06/J11 child Run fan-out, cancel + deadline/budget propagation (M4-B).

Restricted fan-out enforces depth, concurrent and cumulative caps; the total
budget is inherited and a parent waiting on children releases its worker. A
child never re-spawns the same slot (dedup), never exceeds its inherited
authority, and after root cancellation no new write is admitted. F3
child-complete-before-registration merges to WAKE_PENDING via the suspension
authority. Parent/child crash recovery reconciles UNKNOWN children, never
blind re-spawn.
"""

from __future__ import annotations

from ..contracts.errors import ControlUnsupported
from ..repositories.batches import ChildRepository
from .recovery import RecoveryAuthority


class ChildFanout:
    """Restricted child fan-out with inherited budget/deadline + cancel."""

    def __init__(
        self,
        children: ChildRepository,
        recovery: RecoveryAuthority,
        *,
        max_depth: int = 3,
        max_fanout: int = 4,
        max_cumulative: int = 16,
    ) -> None:
        self._children = children
        self._recovery = recovery
        self._max_depth = max_depth
        self._max_fanout = max_fanout
        self._max_cumulative = max_cumulative
        self._inherited: dict[str, dict] = {}
        self._cancelled: set[str] = set()

    @property
    def scope(self) -> dict:
        return self._children.scope

    def _siblings(self, parent_run_id: str) -> list[dict]:
        return [
            c
            for c in self._children.list_children()
            if c["parent_run_id"] == parent_run_id
        ]

    def register(
        self,
        uow,
        *,
        child_ref_id: str,
        parent_run_id: str,
        delegation_action_id: str,
        child_slot: int,
        child_task_id: str,
        child_run_id: str,
        root_task_id: str,
        depth: int = 1,
        budget_ref: str | None = None,
        deadline: str | None = None,
    ) -> dict:
        self._recovery.guard_admission(self.scope)
        self.guard_new_write(root_task_id)
        if depth > self._max_depth:
            raise ControlUnsupported(
                f"child depth {depth} exceeds cap {self._max_depth}",
            )
        siblings = self._siblings(parent_run_id)
        if len(siblings) >= self._max_cumulative:
            raise ControlUnsupported("cumulative child cap reached")
        running = sum(1 for c in siblings if c["state"] == "RUNNING")
        if running >= self._max_fanout:
            raise ControlUnsupported("concurrent fan-out cap reached")
        child = self._children.register(
            uow,
            child_ref_id=child_ref_id,
            parent_run_id=parent_run_id,
            delegation_action_id=delegation_action_id,
            child_slot=child_slot,
            child_task_id=child_task_id,
            child_run_id=child_run_id,
            root_task_id=root_task_id,
            depth=depth,
        )
        self._inherited[child["child_ref_id"]] = {
            "budget_ref": budget_ref,
            "deadline": deadline,
            "depth": depth,
        }
        return child

    def inherited(self, child_ref_id: str) -> dict | None:
        return self._inherited.get(child_ref_id)

    def start(self, uow, child_ref_id: str) -> dict:
        child = self._children.get_child(child_ref_id)
        if child is None:
            raise KeyError(f"unknown child {child_ref_id}")
        self.guard_new_write(child["root_task_id"])
        return self._children.start(uow, child_ref_id)

    def suspend(self, uow, child_ref_id: str) -> dict:
        return self._children.suspend(uow, child_ref_id)

    def resume(self, uow, child_ref_id: str) -> dict:
        child = self._children.get_child(child_ref_id)
        if child is None:
            raise KeyError(f"unknown child {child_ref_id}")
        self.guard_new_write(child["root_task_id"])
        return self._children.resume(uow, child_ref_id)

    def terminal_success(self, uow, child_ref_id: str) -> dict:
        return self._children.terminal_success(uow, child_ref_id)

    def terminal_failure(self, uow, child_ref_id: str) -> dict:
        return self._children.terminal_failure(uow, child_ref_id)

    def lost(self, uow, child_ref_id: str) -> dict:
        return self._children.lost(uow, child_ref_id)

    def reconcile(self, uow, child_ref_id: str, *, success: bool) -> dict:
        return self._children.reconcile(uow, child_ref_id, success=success)

    def cancel_root(self, root_task_id: str) -> None:
        self._cancelled.add(root_task_id)

    def is_cancelled(self, root_task_id: str) -> bool:
        return root_task_id in self._cancelled

    def guard_new_write(self, root_task_id: str) -> None:
        if self.is_cancelled(root_task_id):
            raise ControlUnsupported("root cancelled; no new child actions")
