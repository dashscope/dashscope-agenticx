# -*- coding: utf-8 -*-
"""J04 approval unwind/re-entry + F3 wakeup confluence (M4-B).

Approval facts live in ONE authority (the Approval record), never a second
copy in the gateway. Waiting releases the worker; a parameter/resource/policy
change invalidates the old approval (bound_digest + policy_revision). F3: the
registration tx re-checks authoritative facts (approve-before-suspend merges
to WAKE_PENDING), the completion side writes a durable idempotent wakeup,
resume is unique per suspension (a second dequeue is a no-op), and revocation
is re-verified BEFORE resume so a revoked allow is never inherited.
"""

from __future__ import annotations

from ..contracts.errors import ApprovalRequired
from ..gateway import RevocationAuthority, ToolGatewayDenied
from ..repositories.actions import ToolActionRepository
from ..repositories.approvals import ApprovalRepository, SuspensionRepository


class ApprovalFlow:
    """Approval lifecycle + suspension wakeup/resume over the records."""

    def __init__(
        self,
        approvals: ApprovalRepository,
        suspensions: SuspensionRepository,
        actions: ToolActionRepository,
        authority: RevocationAuthority,
    ) -> None:
        self._approvals = approvals
        self._suspensions = suspensions
        self._actions = actions
        self._authority = authority

    def request(
        self,
        uow,
        *,
        approval_id: str,
        action_id: str,
        bound_digest: str,
        policy_revision: int,
        requested_by: str,
        fencing_token: int,
    ) -> dict:
        approval = self._approvals.request(
            uow,
            approval_id=approval_id,
            action_ref=action_id,
            bound_digest=bound_digest,
            policy_revision=policy_revision,
            requested_by=requested_by,
        )
        self._actions.require_approval(
            uow,
            action_id,
            fencing_token=fencing_token,
        )
        return approval

    def decide(
        self,
        uow,
        approval_id: str,
        *,
        approve: bool,
        decided_by: str,
        action_id: str,
        fencing_token: int,
        suspension_id: str | None = None,
    ) -> dict:
        approval = self._approvals.decide(
            uow,
            approval_id,
            approve=approve,
            decided_by=decided_by,
        )
        if approve:
            self._actions.approval_granted(
                uow,
                action_id,
                fencing_token=fencing_token,
            )
        else:
            self._actions.approval_rejected(
                uow,
                action_id,
                fencing_token=fencing_token,
            )
        if suspension_id is not None:
            self._suspensions.wakeup(uow, suspension_id)
        return approval

    def revoke(self, uow, approval_id: str, *, scope: dict) -> dict:
        approval = self._approvals.revoke(uow, approval_id)
        self._authority.revoke(scope)
        return approval

    def expire(self, uow, approval_id: str) -> dict:
        return self._approvals.expire(uow, approval_id)

    def suspend(
        self,
        uow,
        *,
        suspension_id: str,
        run_id: str,
        reason: str,
        approval_refs=(),
        fencing_token: int = 0,
        facts_complete: bool | None = None,
    ) -> dict:
        refs = tuple(approval_refs)
        if facts_complete is None:
            facts_complete = bool(refs) and all(
                (self._approvals.get_approval(ref) or {}).get("state")
                == "APPROVED"
                for ref in refs
            )
        return self._suspensions.register(
            uow,
            suspension_id=suspension_id,
            run_id=run_id,
            reason=reason,
            facts_complete=facts_complete,
            approval_refs=refs,
            fencing_token=fencing_token,
        )

    def wakeup(self, uow, suspension_id: str) -> dict:
        return self._suspensions.wakeup(uow, suspension_id)

    def resume(
        self,
        uow,
        suspension_id: str,
        *,
        approval_refs,
        digest: str,
        policy_revision: int,
        scope: dict,
        epoch: int,
    ) -> dict:
        if not self._authority.is_current(scope, epoch):
            raise ToolGatewayDenied(
                "revoked epoch; resume re-verification failed",
            )
        for ref in approval_refs:
            if not self._approvals.is_valid_for(
                ref,
                digest=digest,
                policy_revision=policy_revision,
            ):
                raise ApprovalRequired(f"approval not valid at resume: {ref}")
        before = self._suspensions.get_suspension(suspension_id)
        after = self._suspensions.dequeue(uow, suspension_id)
        resumed = (
            before is not None
            and before["state"] in ("WAITING", "WAKE_PENDING")
            and after["state"] == "RESUMING"
        )
        return {"suspension": after, "resumed": resumed}

    def complete(self, uow, suspension_id: str) -> dict:
        return self._suspensions.complete(uow, suspension_id)
