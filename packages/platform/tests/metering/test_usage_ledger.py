# -*- coding: utf-8 -*-
"""U02 ledger + U08 settlement tests (M5-A, infra-free)."""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import IllegalTransition
from dashscope_agenticx_platform.metering import UsageLedger


def _record(**kw):
    base = {
        "usage_id": "u-1",
        "idempotency_key": "k-1",
        "task_id": "t-1",
        "run_id": "r-1",
        "actor_id": "user-1",
        "actor_type": "human",
        "purpose": "business",
        "provider": "dashscope",
        "unit": "tokens",
        "quantity": 100,
    }
    base.update(kw)
    return base


async def test_duplicate_delivery_no_double_bill(store, scope, tx):
    ledger = UsageLedger(store, scope)
    async with tx() as uow:
        ledger.record_usage(uow, **_record())
    async with tx() as uow:
        ledger.record_usage(
            uow,
            **_record(usage_id="u-dup", quantity=100),
        )
    assert ledger.total_quantity(task_id="t-1") == 100


async def test_late_actual_supersedes_by_revision(store, scope, tx):
    ledger = UsageLedger(store, scope)
    async with tx() as uow:
        ledger.record_usage(uow, **_record())
    async with tx() as uow:
        ledger.settle_actual(uow, "u-1", quantity=250, idempotency_key="k-a")
    assert ledger.total_quantity(task_id="t-1") == 250
    head = ledger.head_of("u-1")
    assert head["settlement_state"] == "ACTUAL"
    assert head["revision"] == 1
    assert head["supersedes_ref"] == "u-1"


async def test_settle_actual_idempotent(store, scope, tx):
    ledger = UsageLedger(store, scope)
    async with tx() as uow:
        ledger.record_usage(uow, **_record())
    async with tx() as uow:
        ledger.settle_actual(uow, "u-1", quantity=250, idempotency_key="k-a")
    async with tx() as uow:
        ledger.settle_actual(uow, "u-1", quantity=250, idempotency_key="k-a")
    assert ledger.total_quantity(task_id="t-1") == 250


async def test_unknown_then_late_actual(store, scope, tx):
    ledger = UsageLedger(store, scope)
    async with tx() as uow:
        ledger.record_usage(uow, **_record())
    async with tx() as uow:
        ledger.mark_unknown(uow, "u-1", idempotency_key="k-u")
    assert ledger.head_of("u-1")["settlement_state"] == "UNKNOWN"
    async with tx() as uow:
        ledger.settle_actual(
            uow,
            "u-1-unknown",
            quantity=180,
            idempotency_key="k-a",
        )
    assert ledger.total_quantity(task_id="t-1") == 180


async def test_no_blind_release_of_unknown(store, scope, tx):
    ledger = UsageLedger(store, scope)
    async with tx() as uow:
        ledger.record_usage(uow, **_record())
    async with tx() as uow:
        ledger.mark_unknown(uow, "u-1", idempotency_key="k-u")
    assert ledger.total_quantity(task_id="t-1") == 100


async def test_manual_reconciliation_requires_authorizer(store, scope, tx):
    ledger = UsageLedger(store, scope)
    async with tx() as uow:
        ledger.record_usage(uow, **_record())
    with pytest.raises(Exception):
        async with tx() as uow:
            ledger.reconcile_manual(
                uow,
                "u-1",
                quantity=120,
                settlement_state="ACTUAL",
                idempotency_key="k-m",
                authorized_by="",
            )
    assert ledger.total_quantity(task_id="t-1") == 100


async def test_parent_child_no_double_count(store, scope, tx):
    ledger = UsageLedger(store, scope)
    async with tx() as uow:
        ledger.record_usage(uow, **_record(quantity=100))
    async with tx() as uow:
        ledger.record_usage(
            uow,
            **_record(
                usage_id="u-child",
                idempotency_key="k-child",
                run_id="r-child",
                parent_run_id="r-1",
                quantity=50,
            ),
        )
    assert ledger.total_quantity(task_id="t-1") == 150
    assert ledger.total_quantity(run_id="r-1") == 100


async def test_service_not_billed_as_human(store, scope, tx):
    ledger = UsageLedger(store, scope)
    async with tx() as uow:
        ledger.record_usage(uow, **_record(quantity=100))
    async with tx() as uow:
        ledger.record_usage(
            uow,
            **_record(
                usage_id="u-svc",
                idempotency_key="k-svc",
                actor_id="svc-1",
                actor_type="service",
                purpose="security_analysis",
                quantity=40,
            ),
        )
    by_type = ledger.by_actor_type(task_id="t-1")
    assert by_type["human"] == 100
    assert by_type["service"] == 40
    assert ledger.total_quantity(task_id="t-1", actor_type="human") == 100


async def test_negative_quantity_rejected(store, scope, tx):
    ledger = UsageLedger(store, scope)
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            ledger.record_usage(uow, **_record(quantity=-5))


async def test_rollback_discards_usage(store, scope, tx):
    ledger = UsageLedger(store, scope)
    with pytest.raises(RuntimeError):
        async with tx() as uow:
            ledger.record_usage(uow, **_record())
            raise RuntimeError("boom")
    assert ledger.total_quantity(task_id="t-1") == 0
