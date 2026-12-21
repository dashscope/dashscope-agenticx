# -*- coding: utf-8 -*-
"""A05 observability guards: Task/Run correlation, no sensitive bodies,
redaction, outbox-style sink failure handling and independent purpose
metering."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.deploy import (
    DeployRejected,
    guard_sink_delivery,
    guard_telemetry,
    purpose_metering,
    redact_span,
)

_FAKE_KEY = "sk-abcdef0123456789abcdef"


def _span(**overrides) -> dict:
    span = {
        "span_id": "span-1",
        "task_id": "task-1",
        "run_id": "run-1",
        "name": "tool.dispatch",
        "attributes": {"action_ref": "act-1", "purpose": "business"},
    }
    span.update(overrides)
    return span


def test_valid_span_passes():
    guard_telemetry(_span())


@pytest.mark.parametrize("missing", ["task_id", "run_id"])
def test_missing_correlation_rejected(missing):
    span = _span()
    del span[missing]
    with pytest.raises(DeployRejected) as exc:
        guard_telemetry(span)
    assert exc.value.reason == "missing_task_run_correlation"


@pytest.mark.parametrize("key", ["body", "payload", "prompt", "completion"])
def test_inline_body_rejected(key):
    with pytest.raises(DeployRejected) as exc:
        guard_telemetry(_span(**{key: "raw enterprise content"}))
    assert exc.value.reason == "sensitive_body_in_telemetry"


def test_inline_body_in_attributes_rejected():
    with pytest.raises(DeployRejected) as exc:
        guard_telemetry(_span(attributes={"response_body": "raw"}))
    assert exc.value.reason == "sensitive_body_in_telemetry"


def test_inline_credential_rejected():
    with pytest.raises(DeployRejected) as exc:
        guard_telemetry(_span(attributes={"api_key": _FAKE_KEY}))
    assert exc.value.reason == "sensitive_body_in_telemetry"


def test_redact_span_cleans_secrets_and_bodies():
    span = _span(attributes={"api_key": _FAKE_KEY}, prompt="raw prompt")
    cleaned = redact_span(span)
    assert _FAKE_KEY not in str(cleaned)
    assert cleaned["prompt"] == "[REDACTED]"
    assert cleaned["attributes"]["api_key"] == "[REDACTED]"
    # Input is never mutated.
    assert span["attributes"]["api_key"] == _FAKE_KEY
    assert span["prompt"] == "raw prompt"


def test_redact_span_keeps_correlation():
    cleaned = redact_span(_span())
    assert cleaned["task_id"] == "task-1"
    assert cleaned["run_id"] == "run-1"


def test_sink_delivered():
    decision = guard_sink_delivery({"status": "DELIVERED"})
    assert decision["state"] == "DELIVERED"
    assert decision["retry"] is False
    assert decision["blocks_foreground"] is False


def test_sink_failed_is_retryable_never_blocks():
    decision = guard_sink_delivery(
        {"status": "FAILED", "retryable": True, "attempts": 2},
    )
    assert decision["state"] == "FAILED_RETRYABLE"
    assert decision["retry"] is True
    assert decision["dropped"] is False
    assert decision["blocks_foreground"] is False
    assert decision["next_attempt"] == 3


def test_sink_failure_not_retryable_rejected():
    with pytest.raises(DeployRejected) as exc:
        guard_sink_delivery({"status": "FAILED", "retryable": False})
    assert exc.value.reason == "sink_failure_not_retryable"


def test_sink_silent_drop_rejected():
    with pytest.raises(DeployRejected) as exc:
        guard_sink_delivery({"status": "FAILED", "dropped": True})
    assert exc.value.reason == "sink_silent_drop"


def test_sink_blocking_foreground_rejected():
    with pytest.raises(DeployRejected) as exc:
        guard_sink_delivery(
            {"status": "DELIVERED", "blocks_foreground": True},
        )
    assert exc.value.reason == "sink_blocks_foreground"


def test_sink_unknown_status_rejected():
    with pytest.raises(DeployRejected) as exc:
        guard_sink_delivery({"status": "PENDING"})
    assert exc.value.reason == "unknown_sink_status"


def test_business_purpose_counts_toward_business():
    metering = purpose_metering("business")
    assert metering["counts_toward_business_completion"] is True
    assert metering["reservation_stream"] == "business"


@pytest.mark.parametrize("purpose", ["security_analysis", "learning"])
def test_independent_purposes_never_count_as_business(purpose):
    metering = purpose_metering(purpose)
    assert metering["counts_toward_business_completion"] is False
    assert metering["reservation_stream"] == "independent"


def test_unknown_purpose_rejected():
    with pytest.raises(DeployRejected) as exc:
        purpose_metering("shadow")
    assert exc.value.reason == "unknown_metering_purpose"
