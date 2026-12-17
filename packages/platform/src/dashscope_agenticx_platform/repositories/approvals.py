# -*- coding: utf-8 -*-
"""J04 Approval lifecycle + F3 suspension wakeup merge (M4-A, infra-free).

Approval: REQUESTED -> APPROVED/DENIED (approver_decision), APPROVED ->
REVOKED (revocation), REQUESTED -> EXPIRED (stale_window_elapsed). Denial and
revocation are terminal — a new approval_ref is required, never a silent
reversal. An approval binds the action arguments digest + policy revision; a
parameter, resource or policy change makes the old approval invalid for the
new facts, so resume must re-request rather than inherit a stale allow.

F3 (SuspensionRecord): approve-before-suspend lands directly in WAKE_PENDING
(facts_already_complete_at_registration) so no wakeup is lost; a completion
side wakeup merges WAITING -> WAKE_PENDING. Wakeup delivery and resume dequeue
are idempotent: a duplicate Outbox wakeup or a second dequeue after restart is
a no-op, never a duplicate resume. The durable record survives either-side
restart.
"""

from __future__ import annotations

from ..contracts.uow import InMemoryUnitOfWork
from .base import ScopedRepository, new_record


class ApprovalRepository(ScopedRepository):
    entity = "Approval"

    def request(
        self,
        uow: InMemoryUnitOfWork,
        *,
        approval_id: str,
        action_ref: str,
        bound_digest: str,
        policy_revision: int,
        requested_by: str,
    ) -> dict:
        record = new_record(
            "Approval",
            self._scope,
            "REQUESTED",
            approval_id=approval_id,
            action_ref=action_ref,
            bound_digest=bound_digest,
            policy_revision=policy_revision,
            requested_by=requested_by,
            decided_by=None,
        )
        return self._insert(uow, approval_id, record)

    def get_approval(self, approval_id: str) -> dict | None:
        return self._get(approval_id)

    def decide(
        self,
        uow: InMemoryUnitOfWork,
        approval_id: str,
        *,
        approve: bool,
        decided_by: str,
    ) -> dict:
        to = "APPROVED" if approve else "DENIED"

        def mutate(new: dict) -> None:
            new["decided_by"] = decided_by

        return self._transition(
            uow,
            approval_id,
            "approver_decision",
            to,
            mutate=mutate,
        )

    def revoke(self, uow: InMemoryUnitOfWork, approval_id: str) -> dict:
        return self._transition(uow, approval_id, "revocation", "REVOKED")

    def expire(self, uow: InMemoryUnitOfWork, approval_id: str) -> dict:
        return self._transition(
            uow,
            approval_id,
            "stale_window_elapsed",
            "EXPIRED",
        )

    def is_valid_for(
        self,
        approval_id: str,
        *,
        digest: str,
        policy_revision: int,
    ) -> bool:
        record = self._get(approval_id)
        return (
            record is not None
            and record["state"] == "APPROVED"
            and record["bound_digest"] == digest
            and record["policy_revision"] == policy_revision
        )

    def list_approvals(self) -> list[dict]:
        return self._list()


class SuspensionRepository(ScopedRepository):
    entity = "SuspensionRecord"

    def register(
        self,
        uow: InMemoryUnitOfWork,
        *,
        suspension_id: str,
        run_id: str,
        reason: str,
        facts_complete: bool = False,
        approval_refs: tuple[str, ...] = (),
        fencing_token: int = 0,
    ) -> dict:
        # Approve-before-suspend: facts already complete at registration merge
        # straight to WAKE_PENDING so the wakeup is never lost (F3).
        if facts_complete:
            self._sm.check(
                self.entity,
                "REGISTERING",
                "facts_already_complete_at_registration",
                "WAKE_PENDING",
            )
            state = "WAKE_PENDING"
        else:
            self._sm.check(
                self.entity,
                "REGISTERING",
                "wait_registered",
                "WAITING",
            )
            state = "WAITING"
        record = new_record(
            "SuspensionRecord",
            self._scope,
            state,
            suspension_id=suspension_id,
            run_id=run_id,
            reason=reason,
            approval_refs=list(approval_refs),
            revision=0,
            fencing_token=fencing_token,
        )
        return self._insert(uow, suspension_id, record)

    def get_suspension(self, suspension_id: str) -> dict | None:
        return self._get(suspension_id)

    def wakeup(self, uow: InMemoryUnitOfWork, suspension_id: str) -> dict:
        record = self._get(suspension_id)
        if record is None:
            raise KeyError(f"SuspensionRecord {suspension_id} not found")
        # Idempotent: duplicate Outbox wakeup after merge/resume is a no-op.
        if record["state"] != "WAITING":
            return dict(record)
        return self._transition(
            uow,
            suspension_id,
            "completion_side_wakeup",
            "WAKE_PENDING",
        )

    def dequeue(self, uow: InMemoryUnitOfWork, suspension_id: str) -> dict:
        record = self._get(suspension_id)
        if record is None:
            raise KeyError(f"SuspensionRecord {suspension_id} not found")
        # No duplicate resume: once RESUMING/RESOLVED a second dequeue is noop.
        if record["state"] not in ("WAITING", "WAKE_PENDING"):
            return dict(record)
        return self._transition(
            uow,
            suspension_id,
            "resume_dequeued",
            "RESUMING",
        )

    def complete(self, uow: InMemoryUnitOfWork, suspension_id: str) -> dict:
        return self._transition(
            uow,
            suspension_id,
            "resume_completed",
            "RESOLVED",
        )

    def cancel(self, uow: InMemoryUnitOfWork, suspension_id: str) -> dict:
        return self._transition(
            uow,
            suspension_id,
            "root_cancel|revocation",
            "CANCELLED",
        )

    def list_suspensions(self) -> list[dict]:
        return self._list()
