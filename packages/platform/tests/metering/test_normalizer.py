# -*- coding: utf-8 -*-
"""U01 single-provider normalization tests (M5-A, infra-free)."""

from __future__ import annotations

from dashscope_agenticx_platform.metering import (
    ProviderUsageNormalizer,
    UsageSnapshot,
)


def _snap(**kw) -> UsageSnapshot:
    base = {
        "call_id": "c-1",
        "attempt_id": "at-1",
        "provider": "dashscope",
        "unit": "tokens",
        "quantity": 0,
    }
    base.update(kw)
    return UsageSnapshot(**base)


def test_cumulative_takes_last_total():
    n = ProviderUsageNormalizer()
    out = n.normalize(
        [
            _snap(quantity=10, sequence=0),
            _snap(quantity=40, sequence=1, final=True),
        ],
    )
    assert len(out) == 1
    assert out[0].quantity == 40
    assert out[0].settlement_state == "ACTUAL"


def test_delta_sums_increments():
    n = ProviderUsageNormalizer()
    out = n.normalize(
        [
            _snap(quantity=10, cumulative=False, sequence=0),
            _snap(quantity=15, cumulative=False, sequence=1, final=True),
        ],
    )
    assert out[0].quantity == 25


def test_duplicate_sequence_dedup():
    n = ProviderUsageNormalizer()
    out = n.normalize(
        [
            _snap(quantity=10, cumulative=False, sequence=0),
            _snap(quantity=10, cumulative=False, sequence=0),
            _snap(quantity=15, cumulative=False, sequence=1, final=True),
        ],
    )
    assert out[0].quantity == 25


def test_interim_only_is_provisional():
    n = ProviderUsageNormalizer()
    out = n.normalize([_snap(quantity=10, sequence=0)])
    assert out[0].settlement_state == "PROVISIONAL"


def test_failed_attempt_is_unknown():
    n = ProviderUsageNormalizer()
    out = n.normalize(
        [_snap(quantity=0, sequence=0, final=True, success=False)],
    )
    assert out[0].settlement_state == "UNKNOWN"
    assert out[0].success is False


def test_failure_retry_separate_attempts():
    n = ProviderUsageNormalizer()
    out = n.normalize(
        [
            _snap(attempt_id="at-1", quantity=0, final=True, success=False),
            _snap(attempt_id="at-2", quantity=30, final=True, sequence=0),
        ],
    )
    by_attempt = {u.attempt_id: u for u in out}
    assert by_attempt["at-1"].settlement_state == "UNKNOWN"
    assert by_attempt["at-2"].settlement_state == "ACTUAL"
    assert by_attempt["at-2"].quantity == 30


def test_model_route_switch_keeps_last_model():
    n = ProviderUsageNormalizer()
    out = n.normalize(
        [
            _snap(quantity=10, model_ref="model-a", sequence=0),
            _snap(quantity=20, model_ref="model-b", sequence=1, final=True),
        ],
    )
    assert out[0].model_ref == "model-b"


def test_missing_model_is_none():
    n = ProviderUsageNormalizer()
    out = n.normalize([_snap(quantity=5, final=True)])
    assert out[0].model_ref is None
