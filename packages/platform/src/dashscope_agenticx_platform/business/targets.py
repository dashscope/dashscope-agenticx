# -*- coding: utf-8 -*-
"""T09 three reference business targets (M3-A, infra-independent, F4).

The plan requires three test business systems, not a returns-200 demo:
  1. internal read-only query (read snapshot, no side effect);
  2. approval-required idempotent write (same key no duplicate effect,
     different payload rejected, version conflict);
  3. reconcilable write whose response may be lost (business commits, response
     is UNKNOWN, trusted receipt_query reconciles — never an auto-replay).

F4: a receipt past its trusted window or a late callback never re-effects; a
lookup miss is NOT proof of non-commit. Compensation is a new authorized
operation re-validating versions. In-memory doubles; real remote DB deferred
to infra.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..contracts.errors import ApprovalRequired, ContractError
from .ledger import OperationLedger, OperationUnknown, VersionConflict


class ReceiptExpired(ContractError):
    code = "receipt_expired"


class LateCallbackRejected(ContractError):
    code = "late_callback_rejected"


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc,
    )


class ReadOnlyQueryTarget:
    """Internal read-only ticket lookup (read_snapshot, no ledger effect)."""

    def __init__(self, tickets: dict) -> None:
        self._tickets = tickets

    def query(self, ticket_id: str) -> dict | None:
        ticket = self._tickets.get(ticket_id)
        return dict(ticket) if ticket is not None else None


class IdempotentWriteTarget:
    """Approval-required idempotent ticket create."""

    def __init__(self, ledger: OperationLedger, tickets: dict) -> None:
        self._ledger = ledger
        self._tickets = tickets
        self._versions: dict[str, int] = {}

    def create_ticket(
        self,
        operation_id: str,
        *,
        domain: str,
        ticket_id: str,
        payload: dict,
        payload_digest: str,
        expected_version: int,
        approval_granted: bool,
    ) -> dict:
        if not approval_granted:
            raise ApprovalRequired("write requires approval before effect")

        def effect() -> dict:
            current = self._versions.get(ticket_id, 0)
            if current != expected_version:
                raise VersionConflict(
                    f"ticket {ticket_id}: {current} != {expected_version}",
                )
            self._tickets[ticket_id] = dict(payload)
            self._versions[ticket_id] = current + 1
            return {"ticket_id": ticket_id, "version": current + 1}

        return self._ledger.apply(
            domain=domain,
            operation_id=operation_id,
            payload_digest=payload_digest,
            effect=effect,
        )


class UncertainWriteTarget:
    """Write that commits but may lose its response (UNKNOWN -> reconcile)."""

    def __init__(self, ledger: OperationLedger, state: dict) -> None:
        self._ledger = ledger
        self._state = state

    def write(
        self,
        operation_id: str,
        *,
        domain: str,
        key: str,
        value: dict,
        payload_digest: str,
        lose_response: bool = False,
    ) -> dict:
        def effect() -> dict:
            self._state[key] = dict(value)
            return {"key": key, "committed": True}

        record = self._ledger.apply(
            domain=domain,
            operation_id=operation_id,
            payload_digest=payload_digest,
            effect=effect,
        )
        if lose_response:
            return {"state": "UNKNOWN", "operation_id": operation_id}
        return record

    def receipt_query(
        self,
        operation_id: str,
        *,
        domain: str,
        now: str,
        valid_until: str,
    ) -> dict:
        if _parse(now) > _parse(valid_until):
            raise ReceiptExpired("receipt past trusted window; no re-effect")
        record = self._ledger.get(domain, operation_id)
        if record is None:
            raise OperationUnknown("lookup miss is not proof of non-commit")
        return record["receipt"]

    def reconcile(self, operation_id: str, *, domain: str) -> dict:
        record = self._ledger.get(domain, operation_id)
        if record is None:
            raise OperationUnknown("cannot confirm commit; stay UNKNOWN")
        return record["receipt"]

    @staticmethod
    def accept_callback(
        *,
        issued_at: str,
        now: str,
        max_delay_seconds: int,
    ) -> bool:
        delay = (_parse(now) - _parse(issued_at)).total_seconds()
        if delay > max_delay_seconds:
            raise LateCallbackRejected("late callback rejected by receiver")
        return True
