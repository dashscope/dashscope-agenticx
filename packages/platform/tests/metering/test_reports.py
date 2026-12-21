# -*- coding: utf-8 -*-
"""M5-B U03/U08 reconciliation + cost report tests (infra-free)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.metering import ReconciliationError

BUDGET = {"quota_ref": "q-1", "reservation_ref": None}
EXPIRES = "2026-12-16T01:00:00Z"


async def _usage(
    ledger,
    tx,
    *,
    usage_id,
    call_id,
    quantity,
    state="PROVISIONAL",
    task_id="t-1",
    attempt_id="at-1",
):
    async with tx() as uow:
        return ledger.record_usage(
            uow,
            usage_id=usage_id,
            idempotency_key=usage_id,
            task_id=task_id,
            run_id="r-1",
            actor_id="user-1",
            actor_type="human",
            purpose="business",
            provider="dashscope",
            unit="tokens",
            quantity=quantity,
            settlement_state=state,
            call_id=call_id,
            attempt_id=attempt_id,
        )


async def test_total_counts_lineage_heads_only(ledger, reconciliation, tx):
    await _usage(ledger, tx, usage_id="u-1", call_id="c-1", quantity=100)
    async with tx() as uow:
        ledger.settle_actual(
            uow,
            "u-1",
            quantity=120,
            idempotency_key="u-1-actual",
        )
    result = reconciliation.total_reconciliation(expected_call_ids=["c-1"])
    # Late ACTUAL supersedes the PROVISIONAL estimate; counted once, not sum.
    assert result["recorded_total"] == 120
    assert result["actual_count"] == 1
    assert result["reconciled"] is True


async def test_missing_usage_visible(ledger, reconciliation, tx):
    await _usage(ledger, tx, usage_id="u-1", call_id="c-1", quantity=100)
    result = reconciliation.total_reconciliation(
        expected_call_ids=["c-1", "c-2"],
    )
    assert result["missing_call_ids"] == ["c-2"]
    assert result["missing_visible"] is True
    assert result["reconciled"] is False


async def test_unknown_never_zero(ledger, reconciliation, tx):
    await _usage(ledger, tx, usage_id="u-1", call_id="c-1", quantity=100)
    async with tx() as uow:
        ledger.mark_unknown(uow, "u-1", idempotency_key="u-1-unknown")
    result = reconciliation.total_reconciliation(expected_call_ids=["c-1"])
    assert result["unknown_count"] == 1
    assert result["reconciled"] is False
    # UNKNOWN is still counted as a head, never omitted as zero.
    assert result["recorded_total"] == 100


async def test_cost_breakdown_three_categories(
    ledger,
    reservations,
    budget,
    reconciliation,
    tx,
):
    await _usage(
        ledger,
        tx,
        usage_id="u-1",
        call_id="c-1",
        quantity=100,
        state="ACTUAL",
    )
    await _usage(
        ledger,
        tx,
        usage_id="u-2",
        call_id="c-2",
        quantity=50,
        state="PROVISIONAL",
    )
    budget.set_cap("q-1", "tokens", 1000)
    async with tx() as uow:
        reservations.request(
            uow,
            reservation_id="res-1",
            budget=BUDGET,
            purpose="business",
            task_id="t-1",
            run_id="r-1",
            reserved_amount=300,
            unit="tokens",
            expires_at=EXPIRES,
        )
    async with tx() as uow:
        reservations.grant(
            uow,
            "res-1",
            action_ref="a-1",
            authority=budget,
            expected_revision=0,
            fencing_token=0,
        )
    report = reconciliation.cost_breakdown(price_per_unit=2.0)
    assert report["vendor_actual"] == 200.0  # 100 ACTUAL * 2
    assert report["price_estimate"] == 100.0  # 50 PROVISIONAL * 2
    assert report["resource_allocation"] == 300  # held reservation


async def test_unit_success_cost_includes_failed_retry(
    ledger,
    reconciliation,
    tx,
):
    # One successful run plus a failed attempt and a retry, all under the task.
    await _usage(
        ledger,
        tx,
        usage_id="u-ok",
        call_id="c-ok",
        quantity=100,
        state="ACTUAL",
        attempt_id="at-ok",
    )
    await _usage(
        ledger,
        tx,
        usage_id="u-fail",
        call_id="c-fail",
        quantity=40,
        state="ACTUAL",
        attempt_id="at-fail",
    )
    await _usage(
        ledger,
        tx,
        usage_id="u-retry",
        call_id="c-retry",
        quantity=60,
        state="ACTUAL",
        attempt_id="at-retry",
    )
    cost = reconciliation.unit_success_cost(
        task_id="t-1",
        accepted_root_tasks=1,
        price_per_unit=1.0,
    )
    # Numerator charges failed + retry spend (100+40+60), not only the success.
    assert cost == 200.0


async def test_unit_success_cost_no_success_undefined(
    ledger,
    reconciliation,
    tx,
):
    await _usage(ledger, tx, usage_id="u-1", call_id="c-1", quantity=100)
    with pytest.raises(ReconciliationError):
        reconciliation.unit_success_cost(
            task_id="t-1",
            accepted_root_tasks=0,
            price_per_unit=1.0,
        )
