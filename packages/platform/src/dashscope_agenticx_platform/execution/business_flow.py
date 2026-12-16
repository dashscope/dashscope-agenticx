# -*- coding: utf-8 -*-
"""J09 business apply / reconcile / compensate + F4 receipt window (M4-B).

A business write is approval-gated and idempotent per (domain, operation_id):
a duplicate key with the same payload returns the original receipt, a different
payload conflicts. A lost commit response goes UNKNOWN; reconciliation queries
the receipt inside the trusted window — a lookup miss is NOT proof of
non-commit, and past the window there is no silent replay. Compensation is a
NEW Task/operation linked to the original, version-checked, and refused for
an irreversible side effect. Late callbacks are rejected by the receiver.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..business import (
    LateCallbackRejected,
    OperationLedger,
    OperationUnknown,
    ReceiptExpired,
)
from ..contracts.errors import ApprovalRequired
from ..repositories.actions import ToolActionRepository


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc,
    )


class BusinessReconciliation:
    """Business apply/reconcile/compensate over the ledger + action records."""

    def __init__(
        self,
        ledger: OperationLedger,
        actions: ToolActionRepository,
    ) -> None:
        self._ledger = ledger
        self._actions = actions

    def apply(
        self,
        uow,
        *,
        action_id: str,
        fencing_token: int,
        domain: str,
        operation_id: str,
        payload_digest: str,
        effect,
        approval_granted: bool,
    ) -> dict:
        if not approval_granted:
            raise ApprovalRequired(
                "business write requires approval before effect",
            )
        record = self._ledger.apply(
            domain=domain,
            operation_id=operation_id,
            payload_digest=payload_digest,
            effect=effect,
        )
        action = self._actions.record_result(
            uow,
            action_id,
            fencing_token=fencing_token,
            result_ref=f"obj://{domain}/{operation_id}/result",
            receipt_ref=f"obj://{domain}/{operation_id}/receipt",
        )
        return {"record": record, "action": action}

    def lose_response(
        self,
        uow,
        action_id: str,
        *,
        fencing_token: int,
    ) -> dict:
        return self._actions.post_send_uncertainty(
            uow,
            action_id,
            fencing_token=fencing_token,
        )

    def reconcile(
        self,
        uow,
        action_id: str,
        *,
        fencing_token: int,
        domain: str,
        operation_id: str,
        now: str,
        valid_until: str,
    ) -> dict:
        if _parse(now) > _parse(valid_until):
            raise ReceiptExpired(
                "receipt past trusted window; no silent replay",
            )
        record = self._ledger.get(domain, operation_id)
        if record is None:
            raise OperationUnknown(
                "lookup miss is not proof of non-commit; stay UNKNOWN",
            )
        return self._actions.reconcile(
            uow,
            action_id,
            fencing_token=fencing_token,
            committed=True,
            result_ref=f"obj://{domain}/{operation_id}/result",
            receipt_ref=f"obj://{domain}/{operation_id}/receipt",
        )

    def compensate(
        self,
        uow,
        *,
        domain: str,
        new_operation_id: str,
        original_operation_id: str,
        payload_digest: str,
        after_versions: dict,
        current_versions: dict,
        effect,
        reversible: bool,
        new_action_id: str,
        new_task_id: str,
        new_run_id: str,
        arguments_digest: str,
        idempotency_key: str,
    ) -> dict:
        record = self._ledger.compensate(
            domain=domain,
            new_operation_id=new_operation_id,
            original_operation_id=original_operation_id,
            payload_digest=payload_digest,
            after_versions=after_versions,
            current_versions=current_versions,
            effect=effect,
            reversible=reversible,
        )
        action = self._actions.propose(
            uow,
            action_id=new_action_id,
            task_id=new_task_id,
            run_id=new_run_id,
            tool_ref=f"compensate:{domain}",
            effect="write",
            arguments_digest=arguments_digest,
            idempotency_key=idempotency_key,
        )
        return {"record": record, "action": action}

    @staticmethod
    def late_callback(
        *,
        issued_at: str,
        now: str,
        max_delay_seconds: int,
    ) -> bool:
        delay = (_parse(now) - _parse(issued_at)).total_seconds()
        if delay > max_delay_seconds:
            raise LateCallbackRejected("late callback rejected by receiver")
        return True
