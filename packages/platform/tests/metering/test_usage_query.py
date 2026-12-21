# -*- coding: utf-8 -*-
"""Web Lite minimal usage query tests (M5-A, infra-free, plan 16.3)."""

from __future__ import annotations

from dashscope_agenticx_platform.metering import UsageLedger, UsageQuery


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


async def _seed(ledger, tx):
    async with tx() as uow:
        ledger.record_usage(uow, **_record())
    async with tx() as uow:
        ledger.record_usage(
            uow,
            **_record(
                usage_id="u-2",
                idempotency_key="k-2",
                actor_id="svc-1",
                actor_type="service",
                purpose="security_analysis",
                quantity=40,
            ),
        )


async def test_personal_usage(store, scope, tx):
    ledger = UsageLedger(store, scope)
    await _seed(ledger, tx)
    query = UsageQuery(ledger)
    assert query.for_actor("user-1") == 100
    assert query.for_actor("svc-1") == 40


async def test_tenant_total(store, scope, tx):
    ledger = UsageLedger(store, scope)
    await _seed(ledger, tx)
    query = UsageQuery(ledger)
    assert query.for_tenant() == 140


async def test_by_purpose(store, scope, tx):
    ledger = UsageLedger(store, scope)
    await _seed(ledger, tx)
    query = UsageQuery(ledger)
    assert query.by_purpose() == {"business": 100, "security_analysis": 40}


async def test_by_actor_type(store, scope, tx):
    ledger = UsageLedger(store, scope)
    await _seed(ledger, tx)
    query = UsageQuery(ledger)
    assert query.by_actor_type() == {"human": 100, "service": 40}


async def test_late_actual_not_double_counted(store, scope, tx):
    ledger = UsageLedger(store, scope)
    await _seed(ledger, tx)
    async with tx() as uow:
        ledger.settle_actual(uow, "u-1", quantity=250, idempotency_key="k-a")
    query = UsageQuery(ledger)
    assert query.for_actor("user-1") == 250
    assert query.for_tenant() == 290
