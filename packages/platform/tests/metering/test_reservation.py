# -*- coding: utf-8 -*-
"""U04 reservation + hard budget tests (M5-A, infra-free)."""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import (
    FencingConflict,
    IllegalTransition,
)
from dashscope_agenticx_platform.metering import (
    BudgetAuthority,
    OverBudget,
    ReservationRepository,
)

BUDGET = {"quota_ref": "q-1", "reservation_ref": None}


def _request(**kw):
    base = {
        "reservation_id": "res-1",
        "budget": BUDGET,
        "purpose": "business",
        "task_id": "t-1",
        "run_id": "r-1",
        "reserved_amount": 200,
        "unit": "tokens",
        "expires_at": "2026-12-15T01:00:00Z",
    }
    base.update(kw)
    return base


async def _hold(rr, auth, tx, rid="res-1", amount=200):
    async with tx() as uow:
        rr.request(uow, **_request(reservation_id=rid, reserved_amount=amount))
    async with tx() as uow:
        rr.grant(
            uow,
            rid,
            action_ref="a-1",
            authority=auth,
            expected_revision=0,
            fencing_token=0,
        )


async def test_grant_holds_within_budget(store, scope, tx):
    rr = ReservationRepository(store, scope)
    auth = BudgetAuthority(store, scope)
    auth.set_cap("q-1", "tokens", 300)
    await _hold(rr, auth, tx)
    assert auth.available("q-1", "tokens") == 100
    assert rr.get_reservation("res-1")["state"] == "HELD"


async def test_over_budget_blocked(store, scope, tx):
    rr = ReservationRepository(store, scope)
    auth = BudgetAuthority(store, scope)
    auth.set_cap("q-1", "tokens", 300)
    await _hold(rr, auth, tx, amount=200)
    async with tx() as uow:
        rr.request(uow, **_request(reservation_id="res-2"))
    with pytest.raises(OverBudget):
        async with tx() as uow:
            rr.grant(
                uow,
                "res-2",
                action_ref="a-2",
                authority=auth,
                expected_revision=0,
                fencing_token=0,
            )
    assert rr.get_reservation("res-2")["state"] == "REQUESTED"


async def test_release_reclaims_headroom(store, scope, tx):
    rr = ReservationRepository(store, scope)
    auth = BudgetAuthority(store, scope)
    auth.set_cap("q-1", "tokens", 300)
    await _hold(rr, auth, tx)
    async with tx() as uow:
        rr.release(
            uow,
            "res-1",
            reason="action_cancelled",
            expected_revision=1,
            fencing_token=0,
        )
    assert auth.available("q-1", "tokens") == 300


async def test_commit_consumes(store, scope, tx):
    rr = ReservationRepository(store, scope)
    auth = BudgetAuthority(store, scope)
    auth.set_cap("q-1", "tokens", 300)
    await _hold(rr, auth, tx)
    async with tx() as uow:
        rr.commit(
            uow,
            "res-1",
            claim_ref="claim-1",
            expected_revision=1,
            fencing_token=0,
            metering_ref="u-1",
        )
    rec = rr.get_reservation("res-1")
    assert rec["state"] == "COMMITTED"
    assert rec["claim_ref"] == "claim-1"
    assert auth.available("q-1", "tokens") == 100


async def test_no_blind_ttl_release(store, scope, tx):
    rr = ReservationRepository(store, scope)
    auth = BudgetAuthority(store, scope)
    auth.set_cap("q-1", "tokens", 300)
    await _hold(rr, auth, tx)
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            rr.expire(
                uow,
                "res-1",
                now="2026-12-15T00:30:00Z",
                expected_revision=1,
                fencing_token=0,
            )
    assert rr.get_reservation("res-1")["state"] == "HELD"


async def test_expiry_after_ttl_frees_hold(store, scope, tx):
    rr = ReservationRepository(store, scope)
    auth = BudgetAuthority(store, scope)
    auth.set_cap("q-1", "tokens", 300)
    await _hold(rr, auth, tx)
    async with tx() as uow:
        rr.expire(
            uow,
            "res-1",
            now="2026-12-15T02:00:00Z",
            expected_revision=1,
            fencing_token=0,
        )
    rec = rr.get_reservation("res-1")
    assert rec["state"] == "EXPIRED"
    assert rec["release_reason"] == "ttl_expired"
    assert auth.available("q-1", "tokens") == 300


async def test_stale_fencing_rejected(store, scope, tx):
    rr = ReservationRepository(store, scope)
    auth = BudgetAuthority(store, scope)
    auth.set_cap("q-1", "tokens", 300)
    await _hold(rr, auth, tx)
    with pytest.raises(FencingConflict):
        async with tx() as uow:
            rr.commit(
                uow,
                "res-1",
                claim_ref="claim-1",
                expected_revision=1,
                fencing_token=99,
            )


async def test_terminal_not_resurrected(store, scope, tx):
    rr = ReservationRepository(store, scope)
    auth = BudgetAuthority(store, scope)
    auth.set_cap("q-1", "tokens", 300)
    await _hold(rr, auth, tx)
    async with tx() as uow:
        rr.release(
            uow,
            "res-1",
            reason="action_cancelled",
            expected_revision=1,
            fencing_token=0,
        )
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            rr.grant(
                uow,
                "res-1",
                action_ref="a-9",
                authority=auth,
                expected_revision=2,
                fencing_token=0,
            )
