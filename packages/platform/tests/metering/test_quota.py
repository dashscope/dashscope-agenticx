# -*- coding: utf-8 -*-
"""M5-B U04 three-quota real enforcement tests (concurrency/Token/QPS)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.metering import (
    OverBudget,
    QuotaAuthority,
    QuotaExceeded,
)


@pytest.fixture
def quota(budget) -> QuotaAuthority:
    return QuotaAuthority(budget)


def test_concurrency_blocks_when_full(quota):
    quota.set_concurrency_cap("q-1", 2)
    quota.acquire_concurrency("q-1", "call-1")
    quota.acquire_concurrency("q-1", "call-2")
    with pytest.raises(QuotaExceeded):
        quota.acquire_concurrency("q-1", "call-3")
    assert quota.in_flight("q-1") == 2


def test_concurrency_release_reclaims_slot(quota):
    quota.set_concurrency_cap("q-1", 1)
    quota.acquire_concurrency("q-1", "call-1")
    quota.release_concurrency("q-1", "call-1")
    assert quota.acquire_concurrency("q-1", "call-2") is True
    assert quota.in_flight("q-1") == 1


def test_concurrency_idempotent_same_call(quota):
    quota.set_concurrency_cap("q-1", 1)
    quota.acquire_concurrency("q-1", "call-1")
    assert quota.acquire_concurrency("q-1", "call-1") is True
    assert quota.in_flight("q-1") == 1


def test_concurrency_no_cap_rejected(quota):
    with pytest.raises(QuotaExceeded):
        quota.acquire_concurrency("q-1", "call-1")


def test_concurrency_fair_arrival_order(quota):
    quota.set_concurrency_cap("q-1", 2)
    admitted = []
    for i in range(5):
        try:
            quota.acquire_concurrency("q-1", f"call-{i}")
            admitted.append(i)
        except QuotaExceeded:
            pass
    # The first two contenders win fairly; the rest are rejected, not queued
    # ahead of earlier arrivals.
    assert admitted == [0, 1]


def test_tokens_admit_within_headroom(quota, budget):
    budget.set_cap("q-1", "tokens", 1000)
    assert quota.admit_tokens("q-1", "tokens", 400) is True


def test_tokens_over_budget_blocked(quota, budget):
    budget.set_cap("q-1", "tokens", 100)
    with pytest.raises(OverBudget):
        quota.admit_tokens("q-1", "tokens", 200)


def test_qps_admits_within_limit(quota):
    quota.set_qps_limit("q-1", 3, 1.0)
    for i in range(3):
        assert quota.admit_qps("q-1", now=float(i) * 0.1) is True


def test_qps_over_limit_rejected(quota):
    quota.set_qps_limit("q-1", 2, 1.0)
    quota.admit_qps("q-1", now=0.0)
    quota.admit_qps("q-1", now=0.5)
    with pytest.raises(QuotaExceeded):
        quota.admit_qps("q-1", now=0.9)


def test_qps_sliding_window_expires_old_hits(quota):
    quota.set_qps_limit("q-1", 2, 1.0)
    quota.admit_qps("q-1", now=0.0)
    quota.admit_qps("q-1", now=0.5)
    # Both old hits expire once the window slides past them.
    assert quota.admit_qps("q-1", now=2.0) is True


def test_qps_no_limit_rejected(quota):
    with pytest.raises(QuotaExceeded):
        quota.admit_qps("q-1", now=0.0)
