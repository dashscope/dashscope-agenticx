# -*- coding: utf-8 -*-
"""J05/T06 unique sender + §4.3.7 cross-Run retry guard (M4-B).

One DispatchClaim per logical send: admission + grant re-verification run
BEFORE the claim commits, so a revoked epoch / stale generation / missing
approval never dispatches. The grant is bound to the dispatched action's
Run, root task and lease generation; a grant issued for another Run is
rejected before its jti is consumed and before any claim is created. The
action record only remembers the lease it was proposed under, so the Run's
CURRENT lease is read before the grant is consumed and re-checked at commit
ahead of the staged action/claim writes: a worker whose lease was taken over
can never create a claim, not even when the takeover commits while its own
transaction is still open. A lost success response or failed DB commit goes
UNKNOWN and is reconciled — never blind-redone. Cross-Run retry is only
RESUME_CONFIRMED or READ_ONLY_REPLAN with an ActionLineageRef to the original
logical action/result/operation; a partial write without a stable step
mapping is rejected for reconciliation/manual handling. New business intent
is a new Task/operation.
"""

from __future__ import annotations

from ..assets._schema import contract_errors
from ..contracts.errors import (
    ApprovalRequired,
    ControlUnsupported,
    FencingConflict,
)
from ..gateway import (
    ALLOW,
    REQUIRE_APPROVAL,
    GrantAuthority,
    GrantRejected,
    ToolGateway,
)
from ..repositories.actions import (
    DispatchClaimRepository,
    ToolActionRepository,
)
from ..repositories.tasks import RunRepository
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
        runs: RunRepository,
    ) -> None:
        self._actions = actions
        self._claims = claims
        self._gateway = gateway
        self._grants = grants
        self._recovery = recovery
        self._runs = runs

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
        binding_ref: str,
        environment_generation: int,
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
        # A grant authorizes ONE Run / root task / lease generation. Check it
        # against the actual action BEFORE the jti is consumed and before any
        # claim exists, so a grant issued for another Run can never dispatch.
        if grant.get("run_id") != action["run_id"]:
            raise GrantRejected("grant run does not match the action run")
        if grant.get("root_task_id") != action["task_id"]:
            raise GrantRejected(
                "grant root task does not match the action task",
            )
        if grant.get("fencing_token") != action["fencing_token"]:
            raise GrantRejected(
                "grant fencing token does not match the action lease",
            )
        if fencing_token != action["fencing_token"]:
            raise FencingConflict(
                f"ToolAction {action_id}: stale or unknown fencing token "
                f"{fencing_token} != {action['fencing_token']}",
            )
        # The action keeps the lease it was proposed under; only the Run
        # knows the current one. Check it here, before the grant jti is
        # consumed, and stage the same check ahead of the action/claim
        # writes so a takeover that commits while this transaction is open
        # makes the commit fail instead of leaving a stale CLAIMED record.
        self._runs.assert_current_lease(
            action["run_id"],
            fencing_token=fencing_token,
        )
        self._grants.verify(
            grant,
            sender_binding=sender_binding,
            now=now,
            acting_scope=self.scope,
            tool_ref=action["tool_ref"],
            binding_ref=binding_ref,
            current_generation=generation,
            current_environment_generation=environment_generation,
        )
        self._runs.assert_current_lease_staged(
            uow,
            action["run_id"],
            fencing_token=fencing_token,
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
        new_attempt_id: str,
        policy_ref: dict,
        lineage_id: str | None = None,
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
        origin_attempt_id = original["current_attempt_id"]
        if not origin_attempt_id:
            raise ControlUnsupported(
                "original action was never dispatched; no attempt to resume",
            )
        if retry_mode == "RESUME_CONFIRMED":
            if original["effect"] == "write" and step_mapping is None:
                raise ControlUnsupported(
                    "partial write without stable step mapping; "
                    "reconciliation/manual, no auto cross-Run replan",
                )
            if idempotency_key != original["idempotency_key"]:
                raise ControlUnsupported(
                    "RESUME_CONFIRMED must reuse the original operation key",
                )
            # Reusing the original key dedups to the original logical action,
            # preserving identity; the new attempt is metered separately.
            operation_id = original["idempotency_key"]
            effect = original["effect"]
            key = original["idempotency_key"]
        else:
            for sibling in self._actions.list_actions():
                if (
                    sibling["task_id"] == original["task_id"]
                    and sibling["effect"] == "write"
                    and sibling["state"]
                    in {"DISPATCHED", "UNKNOWN", "SUCCEEDED"}
                ):
                    raise ControlUnsupported(
                        "READ_ONLY_REPLAN with a known/unknown business write",
                    )
            operation_id = None
            effect = "read"
            key = idempotency_key
        result_ref = original["result_ref"]
        lineage = {
            "schema_version": 1,
            "contract_id": "ActionLineageRef",
            "scope": dict(self.scope),
            "lineage_id": lineage_id
            or f"lin:{original_action_id}:{new_run_id}",
            "logical_action_id": original_action_id,
            "operation_id": operation_id,
            "origin_run_id": original["run_id"],
            "origin_attempt_id": origin_attempt_id,
            "origin_result_ref": {"ref": result_ref} if result_ref else None,
            "origin_receipt_ref": original["receipt_ref"],
            "retry_mode": retry_mode,
            "new_run_id": new_run_id,
            "new_attempt_id": new_attempt_id,
            "policy_ref": dict(policy_ref),
        }
        errors = contract_errors("ActionLineageRef", lineage, batch="M0-B")
        if errors:
            raise ControlUnsupported(f"invalid action lineage: {errors}")
        action = self._actions.propose(
            uow,
            action_id=new_action_id,
            task_id=new_task_id,
            run_id=new_run_id,
            tool_ref=original["tool_ref"],
            effect=effect,
            arguments_digest=arguments_digest,
            idempotency_key=key,
            fencing_token=fencing_token,
        )
        # step_mapping is not an ActionLineageRef property; keep it a sibling.
        return {
            "action": action,
            "lineage": lineage,
            "step_mapping": step_mapping,
        }
