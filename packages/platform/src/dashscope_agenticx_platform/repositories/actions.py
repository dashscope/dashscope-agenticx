# -*- coding: utf-8 -*-
"""J05 ToolAction intent/result/idempotency/reconciliation + DispatchClaim.

A ToolAction is PROPOSED -> (admit | approval) -> PREPARED -> sender_claim ->
DISPATCHED. PREPARED has NO send right (frozen forbidden PREPARED->SUCCEEDED).
A lost success response moves DISPATCHED -> UNKNOWN; UNKNOWN never auto-replays
(forbidden UNKNOWN->DISPATCHED) and only a trusted reconciliation confirms it
committed (SUCCEEDED) or not (FAILED). Result delivery is idempotent: a
duplicate receipt for an already-committed action is a no-op, never a second
write.

Every change stages into the caller UoW, so a failed DB commit (rollback)
leaves no partial action. Real backend execution and cross-Run replay are
M4-B; this is the authoritative record + transition layer over in-memory
doubles.
"""

from __future__ import annotations

from ..contracts.errors import IllegalTransition
from ..contracts.uow import InMemoryUnitOfWork
from .base import MemoryStore, ScopedRepository, _now, new_record

# States in which an action still belongs to no attempt, so it may be moved
# onto the lease its Run currently has.
_PRE_DISPATCH_STATES = frozenset({"PROPOSED", "WAITING_APPROVAL", "PREPARED"})


class ToolActionRepository(ScopedRepository):
    entity = "ToolAction"

    def __init__(self, store: MemoryStore, scope: dict, sm=None) -> None:
        super().__init__(store, scope, sm)
        self._by_idempotency: dict[str, str] = {}

    def propose(
        self,
        uow: InMemoryUnitOfWork,
        *,
        action_id: str,
        task_id: str,
        run_id: str,
        tool_ref: str,
        effect: str,
        arguments_digest: str,
        idempotency_key: str,
        fencing_token: int = 0,
    ) -> dict:
        existing_id = self._by_idempotency.get(idempotency_key)
        if existing_id is not None:
            return self._get_required(existing_id)
        record = new_record(
            "ToolAction",
            self._scope,
            "PROPOSED",
            action_id=action_id,
            task_id=task_id,
            run_id=run_id,
            tool_ref=tool_ref,
            effect=effect,
            arguments_digest=arguments_digest,
            idempotency_key=idempotency_key,
            fencing_token=fencing_token,
            current_attempt_id=None,
            dispatch_claim_ref=None,
            result_ref=None,
            receipt_ref=None,
            output_state="pending",
        )
        self._insert(uow, action_id, record)
        uow.stage(
            lambda: self._by_idempotency.__setitem__(
                idempotency_key,
                action_id,
            ),
        )
        return dict(record)

    def get_action(self, action_id: str) -> dict | None:
        return self._get(action_id)

    def _move(
        self,
        uow: InMemoryUnitOfWork,
        action_id: str,
        trigger: str,
        to: str,
        *,
        fencing_token: int,
        mutate=None,
    ) -> dict:
        return self._transition(
            uow,
            action_id,
            trigger,
            to,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def admit(self, uow, action_id, *, fencing_token) -> dict:
        return self._move(
            uow,
            action_id,
            "admit",
            "PREPARED",
            fencing_token=fencing_token,
        )

    def require_approval(self, uow, action_id, *, fencing_token) -> dict:
        return self._move(
            uow,
            action_id,
            "guard_requires_approval",
            "WAITING_APPROVAL",
            fencing_token=fencing_token,
        )

    def approval_granted(self, uow, action_id, *, fencing_token) -> dict:
        return self._move(
            uow,
            action_id,
            "approval_granted",
            "PREPARED",
            fencing_token=fencing_token,
        )

    def approval_rejected(self, uow, action_id, *, fencing_token) -> dict:
        return self._move(
            uow,
            action_id,
            "approval_rejected|expired",
            "DENIED",
            fencing_token=fencing_token,
        )

    def cancel_before_claim(self, uow, action_id, *, fencing_token) -> dict:
        return self._move(
            uow,
            action_id,
            "cancel_before_claim",
            "CANCELLED",
            fencing_token=fencing_token,
        )

    def adopt_lease(
        self,
        uow: InMemoryUnitOfWork,
        action_id: str,
        *,
        fencing_token: int,
    ) -> dict:
        """Re-stamp a not-yet-dispatched action onto its Run's current lease.

        An action proposed while its Run was still queued keeps the lease
        generation it was proposed under, and dispatch requires the current
        one. Only a pre-dispatch action may be re-stamped: an action that
        already has an attempt is never moved onto another lease.
        """
        record = self._get_required(action_id)
        if record["state"] not in _PRE_DISPATCH_STATES:
            raise IllegalTransition(
                f"ToolAction {action_id}: lease adoption requires a "
                f"not-yet-dispatched action, got {record['state']}",
            )
        new = dict(record)
        new["fencing_token"] = fencing_token
        new["updated_at"] = _now()
        uow.stage(
            lambda: self._store.put(
                self._scope,
                self.entity,
                action_id,
                new,
            ),
        )
        return new

    def sender_claim(
        self,
        uow: InMemoryUnitOfWork,
        action_id: str,
        *,
        fencing_token: int,
        claim_repo: "DispatchClaimRepository",
        claim_id: str,
        attempt_id: str,
    ) -> dict:
        def mutate(new: dict) -> None:
            new["current_attempt_id"] = attempt_id
            new["dispatch_claim_ref"] = claim_id

        action = self._move(
            uow,
            action_id,
            "sender_claim",
            "DISPATCHED",
            fencing_token=fencing_token,
            mutate=mutate,
        )
        claim_repo.create_claim(
            uow,
            claim_id=claim_id,
            action_id=action_id,
            attempt_id=attempt_id,
            run_id=action["run_id"],
            fencing_token=fencing_token,
        )
        return action

    def record_result(
        self,
        uow: InMemoryUnitOfWork,
        action_id: str,
        *,
        fencing_token: int,
        result_ref: str,
        receipt_ref: str,
    ) -> dict:
        record = self._get(action_id)
        if record is None:
            raise KeyError(f"ToolAction {action_id} not found in scope")
        # Idempotent delivery: a duplicate receipt for a committed action is a
        # no-op, never a second result write.
        if (
            record["state"] == "SUCCEEDED"
            and record["result_ref"] == result_ref
        ):
            return dict(record)
        if record["state"] != "DISPATCHED":
            raise IllegalTransition(
                f"ToolAction {action_id}: result requires DISPATCHED, "
                f"got {record['state']}",
            )

        def mutate(new: dict) -> None:
            new["result_ref"] = result_ref
            new["receipt_ref"] = receipt_ref
            new["output_state"] = "delivered"

        return self._move(
            uow,
            action_id,
            "receipt_committed",
            "SUCCEEDED",
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def post_send_uncertainty(self, uow, action_id, *, fencing_token) -> dict:
        return self._move(
            uow,
            action_id,
            "post_send_uncertainty",
            "UNKNOWN",
            fencing_token=fencing_token,
        )

    def reconcile(
        self,
        uow: InMemoryUnitOfWork,
        action_id: str,
        *,
        fencing_token: int,
        committed: bool,
        result_ref: str | None = None,
        receipt_ref: str | None = None,
    ) -> dict:
        if committed:

            def mutate(new: dict) -> None:
                new["result_ref"] = result_ref
                new["receipt_ref"] = receipt_ref
                new["output_state"] = "delivered"

            return self._move(
                uow,
                action_id,
                "reconciliation_confirmed_committed",
                "SUCCEEDED",
                fencing_token=fencing_token,
                mutate=mutate,
            )
        return self._move(
            uow,
            action_id,
            "reconciliation_confirmed_not_committed",
            "FAILED",
            fencing_token=fencing_token,
        )

    def list_actions(self) -> list[dict]:
        return self._list()


class DispatchClaimRepository(ScopedRepository):
    entity = "DispatchClaim"

    def create_claim(
        self,
        uow: InMemoryUnitOfWork,
        *,
        claim_id: str,
        action_id: str,
        attempt_id: str,
        run_id: str,
        fencing_token: int,
        deployment_recovery_generation: int = 0,
    ) -> dict:
        record = new_record(
            "DispatchClaim",
            self._scope,
            "CLAIMED",
            claim_id=claim_id,
            action_id=action_id,
            attempt_id=attempt_id,
            run_id=run_id,
            fencing_token=fencing_token,
            deployment_recovery_generation=deployment_recovery_generation,
            revocation_epoch=0,
        )
        return self._insert(uow, claim_id, record)

    def get_claim(self, claim_id: str) -> dict | None:
        return self._get(claim_id)

    def confirm_send(self, uow, claim_id, *, fencing_token) -> dict:
        return self._transition(
            uow,
            claim_id,
            "sender_confirms_send",
            "SEND_CONFIRMED",
            fencing_token=fencing_token,
        )

    def lost_after_claim(self, uow, claim_id, *, fencing_token) -> dict:
        return self._transition(
            uow,
            claim_id,
            "sender_lost_after_claim",
            "UNKNOWN",
            fencing_token=fencing_token,
        )

    def reconcile_sent(self, uow, claim_id, *, fencing_token) -> dict:
        return self._transition(
            uow,
            claim_id,
            "reconciliation_confirms_sent",
            "SEND_CONFIRMED",
            fencing_token=fencing_token,
        )

    def reconcile_no_send(
        self,
        uow,
        claim_id,
        *,
        fencing_token,
        proof_ref: str | None = None,
    ) -> dict:
        def mutate(new: dict) -> None:
            if proof_ref is not None:
                new["proof_ref"] = proof_ref

        return self._transition(
            uow,
            claim_id,
            "reconciliation_proves_no_send",
            "NO_SEND_PROVEN",
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def prove_no_send(
        self,
        uow,
        claim_id,
        *,
        fencing_token,
        proof_ref: str | None = None,
    ) -> dict:
        def mutate(new: dict) -> None:
            if proof_ref is not None:
                new["proof_ref"] = proof_ref

        return self._transition(
            uow,
            claim_id,
            "sender_proves_no_send",
            "NO_SEND_PROVEN",
            fencing_token=fencing_token,
            mutate=mutate,
        )
