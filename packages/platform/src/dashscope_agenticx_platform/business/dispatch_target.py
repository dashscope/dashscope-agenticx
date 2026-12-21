# -*- coding: utf-8 -*-
"""Guided-demo dispatch target: preview / apply / query_receipt.

Single-object semantics on the synthetic ticket domain: apply changes ONE
ticket's owner_team and bumps its version under OperationLedger idempotency
(operation_id + payload digest) plus a version CAS. A lost response is
UNKNOWN and is reconciled only by querying the SAME operation_id — never an
auto-replay; a lookup miss is not proof of non-commit. Batch/partial-success
semantics are explicitly out of scope. In-memory business double; the real
remote business DB stays infra-gated.
"""

from __future__ import annotations

from ..contracts.errors import ApprovalRequired
from .ledger import OperationLedger, OperationUnknown, VersionConflict
from .targets import ReceiptExpired, _parse


class DispatchWriteTarget:
    """Approval-gated ownership dispatch (preview never effects)."""

    def __init__(self, ledger: OperationLedger, tickets: dict) -> None:
        self._ledger = ledger
        self._tickets = tickets

    def preview(
        self,
        ticket_id: str,
        *,
        to_team: str,
        expected_version: int,
    ) -> dict | None:
        ticket = self._tickets.get(ticket_id)
        if ticket is None:
            return None
        return {
            "ticket_id": ticket_id,
            "current_owner": ticket["owner_team"],
            "current_version": ticket["version"],
            "to_team": to_team,
            "expected_version": expected_version,
            "version_matches": ticket["version"] == expected_version,
            "side_effects": ("ticket_ownership_change",),
        }

    def apply(
        self,
        operation_id: str,
        *,
        domain: str,
        ticket_id: str,
        to_team: str,
        payload_digest: str,
        expected_version: int,
        approval_granted: bool,
        lose_response: bool = False,
    ) -> dict:
        if not approval_granted:
            raise ApprovalRequired(
                "dispatch requires approval before effect",
            )

        def effect() -> dict:
            ticket = self._tickets.get(ticket_id)
            if ticket is None:
                raise KeyError(ticket_id)
            if ticket["version"] != expected_version:
                raise VersionConflict(
                    f"ticket {ticket_id}: "
                    f"{ticket['version']} != {expected_version}",
                )
            ticket["owner_team"] = to_team
            ticket["version"] += 1
            return {
                "ticket_id": ticket_id,
                "owner_team": to_team,
                "version": ticket["version"],
                "operation_id": operation_id,
            }

        record = self._ledger.apply(
            domain=domain,
            operation_id=operation_id,
            payload_digest=payload_digest,
            effect=effect,
        )
        if lose_response:
            return {"state": "UNKNOWN", "operation_id": operation_id}
        return record

    def query_receipt(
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
