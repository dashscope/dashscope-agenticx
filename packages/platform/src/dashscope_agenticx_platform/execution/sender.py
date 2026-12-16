# -*- coding: utf-8 -*-
"""J05/T06 unique sender + §4.3.7 cross-Run retry guard (M4-B).

One DispatchClaim per logical send: admission + grant re-verification run
BEFORE the claim commits, so a revoked epoch / stale generation / missing
approval never dispatches. A lost success response or failed DB commit goes
UNKNOWN and is reconciled — never blind-redone. Cross-Run retry is only
RESUME_CONFIRMED or READ_ONLY_REPLAN with an ActionLineageRef to the original
logical action/result/operation; a partial write without a stable step
mapping is rejected for reconciliation/manual handling. New business intent
is a new Task/operation.
"""

from __future__ import annotations

from ..contracts.errors import ApprovalRequired, ControlUnsupported
from ..gateway import ALLOW, REQUIRE_APPROVAL, GrantAuthority, ToolGateway
from ..repositories.actions import (
    DispatchClaimRepository,
    ToolActionRepository,
)
from .recovery import RecoveryAuthority

_RETRY_MODES = {"RESUME_CONFIRMED", "READ_ONLY_REPLAN"}


class UniqueSender:
    """Monotonic send authority over ToolAction + DispatchClaim records."""

    def __init__(
        self,
        actions: ToolActionRepository,
        claims: DispatchClaimRepository,
        gateway: ToolGateway,
        grants: GrantAuthority,
        recovery: RecoveryAuthority,
    ) -> None:
        self._actions = actions
        self._claims = claims
        self._gateway = gateway
        self._grants = grants
        self._recovery = recovery

    @property
    def scope(self) -> dict:
        return self._actions.scope

    def dispatch(
        self,
        uow,
        action_id: str,
        *,
        fencing_token: int,
        claim_id: str,
        attempt_id: str,
        grant: dict,
        sender_binding: str,
        now: str,
        generation: int,
        policy_decision: str = ALLOW,
        epoch: int = 0,
        approval_valid: bool = False,
    ) -> dict:
        self._recovery.guard_dispatch(self.scope, generation=generation)
        action = self._actions.get_action(action_id)
        if action is None:
            raise KeyError(f"ToolAction {action_id} not found in scope")
        decision = self._gateway.admit(
            policy_decision=policy_decision,
            effect=action["effect"],
            scope=self.scope,
            epoch=epoch,
            approval_valid=approval_valid,
        )
        if decision == REQUIRE_APPROVAL:
            raise ApprovalRequired("action requires approval before dispatch")
        self._grants.verify(
            grant,
            sender_binding=sender_binding,
            now=now,
            tool_ref=action["tool_ref"],
            current_generation=generation,
        )
        return self._actions.sender_claim(
            uow,
            action_id,
            fencing_token=fencing_token,
            claim_repo=self._claims,
            claim_id=claim_id,
            attempt_id=attempt_id,
        )

    def confirm(
        self,
        uow,
        action_id: str,
        claim_id: str,
        *,
        fencing_token: int,
        result_ref: str,
        receipt_ref: str,
    ) -> dict:
        action = self._actions.record_result(
            uow,
            action_id,
            fencing_token=fencing_token,
            result_ref=result_ref,
            receipt_ref=receipt_ref,
        )
        claim = self._claims.get_claim(claim_id)
        if claim is not None and claim["state"] == "CLAIMED":
            self._claims.confirm_send(
                uow,
                claim_id,
                fencing_token=fencing_token,
            )
        return action

    def uncertain(
        self,
        uow,
        action_id: str,
        claim_id: str,
        *,
        fencing_token: int,
    ) -> dict:
        action = self._actions.post_send_uncertainty(
            uow,
            action_id,
            fencing_token=fencing_token,
        )
        self._claims.lost_after_claim(
            uow,
            claim_id,
            fencing_token=fencing_token,
        )
        return action

    def reconcile(
        self,
        uow,
        action_id: str,
        claim_id: str,
        *,
        fencing_token: int,
        committed: bool,
        result_ref: str | None = None,
        receipt_ref: str | None = None,
    ) -> dict:
        action = self._actions.reconcile(
            uow,
            action_id,
            fencing_token=fencing_token,
            committed=committed,
            result_ref=result_ref,
            receipt_ref=receipt_ref,
        )
        if committed:
            self._claims.reconcile_sent(
                uow,
                claim_id,
                fencing_token=fencing_token,
            )
        else:
            self._claims.reconcile_no_send(
                uow,
                claim_id,
                fencing_token=fencing_token,
            )
        return action

    def cross_run_retry(
        self,
        uow,
        *,
        original_action_id: str,
        new_action_id: str,
        new_task_id: str,
        new_run_id: str,
        retry_mode: str,
        arguments_digest: str,
        idempotency_key: str,
        step_mapping: dict | None = None,
        fencing_token: int = 0,
    ) -> dict:
        if retry_mode not in _RETRY_MODES:
            raise ControlUnsupported(
                "cross-Run retry only RESUME_CONFIRMED or READ_ONLY_REPLAN",
            )
        original = self._actions.get_action(original_action_id)
        if original is None:
            raise KeyError(
                f"ToolAction {original_action_id} not found in scope",
            )
        if original["effect"] == "write" and step_mapping is None:
            raise ControlUnsupported(
                "partial write without stable step mapping; "
                "reconciliation/manual, no auto cross-Run replan",
            )
        lineage = {
            "schema_version": 1,
            "contract_id": "ActionLineageRef",
            "original_action_id": original_action_id,
            "original_result_ref": original["result_ref"],
            "original_operation_id": original["idempotency_key"],
            "retry_mode": retry_mode,
            "step_mapping": step_mapping,
        }
        action = self._actions.propose(
            uow,
            action_id=new_action_id,
            task_id=new_task_id,
            run_id=new_run_id,
            tool_ref=original["tool_ref"],
            effect=original["effect"],
            arguments_digest=arguments_digest,
            idempotency_key=idempotency_key,
            fencing_token=fencing_token,
        )
        return {"action": action, "lineage": lineage}
