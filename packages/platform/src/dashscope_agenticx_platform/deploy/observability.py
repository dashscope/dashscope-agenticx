# -*- coding: utf-8 -*-
"""A05 — OTel/ARMS/SLS observability adapter contract + redaction (M9).

Telemetry policy over plain span/record dicts (plan §17 A05):

* every span/log carries Task/Run correlation ids;
* NO high-cardinality sensitive bodies (prompts/completions/request bodies)
  and no inline credentials in spans/logs — references only, redaction before
  export;
* Sink failure mirrors outbox semantics: FAILED is retryable, never silently
  dropped and never blocks the foreground path;
* independent purpose metering: security_analysis/learning usage is metered
  separately and never counts toward business task completion.

Pure contract logic; no real OTel exporter, ARMS or SLS call (infra-deferred).
"""

from __future__ import annotations

import json

from ..assets.contribution import redact, scan_sensitive
from .manifest import DeployRejected

_BODY_KEYS = (
    "body",
    "payload",
    "prompt",
    "completion",
    "request_body",
    "response_body",
)
_SECRET_CODES = ("api_key", "aliyun_ak", "aws_ak", "private_key", "password")
_PURPOSES = ("business", "security_analysis", "learning")
_REDACTED = "[REDACTED]"


def guard_telemetry(record: dict) -> None:
    """Raise :class:`DeployRejected` when a span/log violates the contract."""
    if not record.get("task_id") or not record.get("run_id"):
        raise DeployRejected("missing_task_run_correlation")
    attributes = record.get("attributes") or {}
    for key in _BODY_KEYS:
        if record.get(key) is not None or attributes.get(key) is not None:
            raise DeployRejected("sensitive_body_in_telemetry")
    findings = scan_sensitive(json.dumps(record, sort_keys=True, default=str))
    if any(code in findings for code in _SECRET_CODES):
        raise DeployRejected("sensitive_body_in_telemetry")


def redact_span(span: dict) -> dict:
    """An export-safe copy: secrets/internal addresses are redacted and any
    inline body is replaced by a placeholder. The input is never mutated."""
    cleaned = json.loads(redact(json.dumps(span, sort_keys=True, default=str)))
    attributes = cleaned.get("attributes")
    for key in _BODY_KEYS:
        if key in cleaned:
            cleaned[key] = _REDACTED
        if isinstance(attributes, dict) and key in attributes:
            attributes[key] = _REDACTED
    return cleaned


def guard_sink_delivery(result: dict) -> dict:
    """Outbox-style sink delivery decision: a FAILED export stays retryable,
    is never silently dropped and never blocks the foreground path."""
    if result.get("dropped"):
        raise DeployRejected("sink_silent_drop")
    if result.get("blocks_foreground"):
        raise DeployRejected("sink_blocks_foreground")
    status = result.get("status")
    if status == "DELIVERED":
        return {
            "state": "DELIVERED",
            "retry": False,
            "blocks_foreground": False,
        }
    if status == "FAILED":
        if not result.get("retryable"):
            raise DeployRejected("sink_failure_not_retryable")
        return {
            "state": "FAILED_RETRYABLE",
            "retry": True,
            "dropped": False,
            "blocks_foreground": False,
            "next_attempt": int(result.get("attempts", 0)) + 1,
        }
    raise DeployRejected("unknown_sink_status")


def purpose_metering(purpose: str) -> dict:
    """Independent purpose metering: security_analysis/learning usage never
    counts toward business task completion and uses its own reservation
    stream."""
    if purpose not in _PURPOSES:
        raise DeployRejected("unknown_metering_purpose")
    independent = purpose != "business"
    return {
        "purpose": purpose,
        "counts_toward_business_completion": not independent,
        "reservation_stream": "independent" if independent else "business",
    }
