# -*- coding: utf-8 -*-
"""A06 capacity policy: deterministic admission, per-tenant fairness with
rotation, concurrency/rate caps, hard budget blocking and UNKNOWN settlement
that never blind-releases by TTL."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.deploy import (
    DeployRejected,
    admit,
    fair_share,
    settle_unknown,
)


def _state(**overrides) -> dict:
    state = {
        "active": 0,
        "max_concurrency": 2,
        "rate_window_used": 0,
        "rate_limit": 10,
        "scheduling_open": True,
    }
    state.update(overrides)
    return state


def _budget(**overrides) -> dict:
    budget = {"used": 0, "reserved": 0, "unknown_pending": 0, "limit": 100}
    budget.update(overrides)
    return budget


def test_admit_allowed():
    decision = admit({"amount": 10}, _state(), _budget())
    assert decision == {"allowed": True, "reason": None}


def test_concurrency_cap_blocks():
    decision = admit({"amount": 1}, _state(active=2), _budget())
    assert decision == {"allowed": False, "reason": "concurrency_cap"}


def test_rate_limit_blocks():
    decision = admit({"amount": 1}, _state(rate_window_used=10), _budget())
    assert decision == {"allowed": False, "reason": "rate_limited"}


def test_hard_budget_over_budget_blocks():
    decision = admit({"amount": 11}, _state(), _budget(used=90))
    assert decision == {"allowed": False, "reason": "budget_exhausted"}


def test_budget_exact_fit_allowed():
    decision = admit({"amount": 10}, _state(), _budget(used=90))
    assert decision["allowed"] is True


def test_unknown_pending_stays_counted():
    decision = admit(
        {"amount": 10},
        _state(),
        _budget(used=80, unknown_pending=15),
    )
    assert decision == {"allowed": False, "reason": "budget_exhausted"}


def test_scheduling_closed_blocks():
    decision = admit({"amount": 1}, _state(scheduling_open=False), _budget())
    assert decision == {"allowed": False, "reason": "scheduling_closed"}


def test_fair_share_cap_blocks():
    decision = admit(
        {"amount": 1},
        _state(active=1, fair_share_cap=1),
        _budget(),
    )
    assert decision == {"allowed": False, "reason": "fair_share_cap"}


def test_fair_share_small_demands_satisfied_first():
    alloc = fair_share({"a": 1, "b": 10, "c": 10}, 12)
    assert alloc["a"] == 1
    assert alloc["b"] + alloc["c"] == 11
    assert abs(alloc["b"] - alloc["c"]) <= 1
    assert sum(alloc.values()) <= 12


def test_fair_share_equal_demands_equal_split():
    alloc = fair_share({"a": 5, "b": 5, "c": 5}, 9)
    assert alloc == {"a": 3, "b": 3, "c": 3}


def test_fair_share_three_tenants_two_workers_rotation():
    tenants = {"a": 5, "b": 5, "c": 5}
    allocs = [fair_share(tenants, 2, rotation=r) for r in range(3)]
    for alloc in allocs:
        assert sum(alloc.values()) == 2
        assert max(alloc.values()) <= 1
    # Across windows every tenant gets a slot: nobody permanently starves.
    served = {t for alloc in allocs for t, n in alloc.items() if n > 0}
    assert served == {"a", "b", "c"}


def test_fair_share_zero_capacity():
    assert fair_share({"a": 5, "b": 5}, 0) == {"a": 0, "b": 0}


def test_fair_share_demand_below_capacity():
    alloc = fair_share({"a": 1, "b": 2}, 10)
    assert alloc == {"a": 1, "b": 2}


def test_fair_share_deterministic():
    tenants = {"a": 3, "b": 7, "c": 2}
    assert fair_share(tenants, 5) == fair_share(tenants, 5)


def test_fair_share_negative_capacity_rejected():
    with pytest.raises(DeployRejected) as exc:
        fair_share({"a": 1}, -1)
    assert exc.value.reason == "negative_capacity"


def test_fair_share_negative_demand_rejected():
    with pytest.raises(DeployRejected) as exc:
        fair_share({"a": -1}, 5)
    assert exc.value.reason == "negative_demand"


def test_settle_unknown_found_commits():
    decision = settle_unknown({"receipt_status": "FOUND"})
    assert decision["decision"] == "COMMIT"
    assert decision["release"] is False


def test_settle_unknown_missing_with_no_send_proof_releases():
    decision = settle_unknown(
        {"receipt_status": "MISSING", "no_send_proof": True},
    )
    assert decision["decision"] == "RELEASE"
    assert decision["reason"] == "no_send_proof"


def test_settle_unknown_missing_without_proof_holds():
    decision = settle_unknown({"receipt_status": "MISSING"})
    assert decision["decision"] == "HOLD"
    assert decision["human_review"] is True
    assert decision["reason"] == "manual_reconciliation"


def test_settle_unknown_ttl_expiry_never_blind_releases():
    decision = settle_unknown(
        {"receipt_status": "UNKNOWN", "ttl_expired": True},
    )
    assert decision["decision"] == "HOLD"
    assert decision["release"] is False
    assert decision["ttl_expired"] is True
    assert decision["human_review"] is True


def test_settle_unknown_default_status_holds():
    decision = settle_unknown({})
    assert decision["decision"] == "HOLD"
