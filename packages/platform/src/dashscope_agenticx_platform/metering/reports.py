# -*- coding: utf-8 -*-
"""M5-B U03/U08 reconciliation + cost reports (infra-independent).

Total reconciliation counts only lineage heads (a late ACTUAL that superseded a
PROVISIONAL estimate is never double-counted) and makes missing usage VISIBLE:
an expected call with no usage fact is reported missing, never silently zero.
UNKNOWN follows the U08 protocol and is never blind-TTL released.

The cost report distinguishes three categories that must never be conflated:
vendor actual metering (ACTUAL heads), price-table estimate
(PROVISIONAL/UNKNOWN heads) and resource allocation (held/committed reservation
admission holds). Unit success cost charges the numerator with ALL related
failed/retry spend, not only successful Runs, and divides by accepted ROOT
tasks — a task with no accepted root task has an undefined unit cost, never a
flattering zero.

Read-only projection over the M5-A ledger/reservations; real reporting/export
and cross-tenant admin views are deferred to later milestones.
"""

from __future__ import annotations

from ..contracts.errors import ContractError
from .reservation import ReservationRepository
from .usage import UsageLedger


class ReconciliationError(ContractError):
    code = "reconciliation_error"


class UsageReconciliation:
    """Total reconciliation, visible missing and three-category cost report."""

    def __init__(
        self,
        ledger: UsageLedger,
        reservations: ReservationRepository | None = None,
    ) -> None:
        self._ledger = ledger
        self._reservations = reservations

    def missing(self, expected_call_ids: list[str]) -> list[str]:
        recorded = {
            h["call_id"] for h in self._ledger.lineage_heads() if h["call_id"]
        }
        return [c for c in expected_call_ids if c not in recorded]

    def total_reconciliation(self, *, expected_call_ids: list[str]) -> dict:
        heads = self._ledger.lineage_heads()
        missing = self.missing(expected_call_ids)
        unknown = [h for h in heads if h["settlement_state"] == "UNKNOWN"]
        provisional = [
            h for h in heads if h["settlement_state"] == "PROVISIONAL"
        ]
        actual = [h for h in heads if h["settlement_state"] == "ACTUAL"]
        return {
            "recorded_total": sum(h["quantity"] for h in heads),
            "expected_calls": len(expected_call_ids),
            "missing_call_ids": missing,
            "missing_visible": bool(missing),
            "unknown_count": len(unknown),
            "provisional_count": len(provisional),
            "actual_count": len(actual),
            "reconciled": not missing and not unknown,
        }

    def cost_breakdown(self, *, price_per_unit: float) -> dict:
        heads = self._ledger.lineage_heads()
        actual_q = sum(
            h["quantity"] for h in heads if h["settlement_state"] == "ACTUAL"
        )
        estimate_q = sum(
            h["quantity"]
            for h in heads
            if h["settlement_state"] in ("PROVISIONAL", "UNKNOWN")
        )
        allocation = 0.0
        if self._reservations is not None:
            allocation = sum(
                r["reserved_amount"]
                for r in self._reservations.list_reservations()
                if r["state"] in ("HELD", "COMMITTED")
            )
        return {
            "vendor_actual": actual_q * price_per_unit,
            "price_estimate": estimate_q * price_per_unit,
            "resource_allocation": allocation,
        }

    def unit_success_cost(
        self,
        *,
        task_id: str,
        accepted_root_tasks: int,
        price_per_unit: float,
    ) -> float:
        if accepted_root_tasks <= 0:
            raise ReconciliationError(
                "no accepted root task; unit success cost is undefined, "
                "not zero",
            )
        # Numerator includes every related failed/retry attempt under the task;
        # denominator counts accepted ROOT tasks, not raw successful runs.
        total_q = self._ledger.total_quantity(task_id=task_id)
        return (total_q * price_per_unit) / accepted_root_tasks
