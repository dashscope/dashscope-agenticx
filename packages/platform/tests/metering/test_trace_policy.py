# -*- coding: utf-8 -*-
"""M5-B U06 trace content policy + U09 data policy tests (infra-free)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.metering import (
    TraceBuffer,
    TracePolicy,
    TracePolicyViolation,
)


def test_unknown_policy_rejected(scope):
    with pytest.raises(TracePolicyViolation):
        TracePolicy("bogus", scope=scope)


def test_metadata_rejects_sensitive_fields(scope):
    policy = TracePolicy("metadata", scope=scope)
    for field in ("body", "sql", "token", "url", "arguments", "error_text"):
        with pytest.raises(TracePolicyViolation):
            policy.record(
                event_type="tool_call",
                metadata={field: "sensitive"},
                execution_state="RUNNING",
            )


def test_clean_metadata_recorded(scope):
    policy = TracePolicy("metadata", scope=scope)
    result = policy.record(
        event_type="tool_call",
        metadata={"tool_ref": "tool://x", "latency_ms": 5},
        execution_state="RUNNING",
    )
    assert result["recorded"] is True
    assert result["entry"]["metadata"]["tool_ref"] == "tool://x"


def test_execution_state_required_even_when_off(scope):
    policy = TracePolicy("off", scope=scope)
    with pytest.raises(TracePolicyViolation):
        policy.record(
            event_type="tool_call",
            metadata={},
            execution_state=None,
        )
    result = policy.record(
        event_type="tool_call",
        metadata={},
        execution_state="SUCCEEDED",
    )
    # Trace off persists no diagnostic entry, but execution_state is kept.
    assert result["recorded"] is False
    assert result["execution_state"] == "SUCCEEDED"


def test_off_persists_no_recoverable_content(scope):
    policy = TracePolicy("off", scope=scope)
    assert policy.can_recover_content() is False


def test_cross_tenant_record_rejected(scope, other_scope):
    policy = TracePolicy("metadata", scope=scope)
    with pytest.raises(TracePolicyViolation):
        policy.record(
            event_type="tool_call",
            metadata={},
            execution_state="RUNNING",
            scope=other_scope,
        )


def test_cross_tenant_export_rejected(scope, other_scope):
    policy = TracePolicy("metadata", scope=scope)
    policy.record(event_type="e", metadata={}, execution_state="RUNNING")
    with pytest.raises(TracePolicyViolation):
        policy.export(requesting_scope=other_scope)


def test_bounded_buffer_evicts_oldest(scope):
    policy = TracePolicy("metadata", scope=scope, buffer_capacity=2)
    for i in range(3):
        policy.record(
            event_type=f"e-{i}",
            metadata={"i": i},
            execution_state="RUNNING",
        )
    exported = policy.export(requesting_scope=scope)
    assert len(exported) == 2
    assert exported[0]["event_type"] == "e-1"


def test_buffer_capacity_must_be_positive():
    with pytest.raises(TracePolicyViolation):
        TraceBuffer(0)


def test_metadata_policy_stores_no_content_ref(scope):
    policy = TracePolicy("metadata", scope=scope)
    with pytest.raises(TracePolicyViolation):
        policy.record(
            event_type="e",
            metadata={},
            execution_state="RUNNING",
            body_ref="obj://body",
        )


def test_referenced_policy_content_by_ref(scope):
    policy = TracePolicy("referenced", scope=scope)
    result = policy.record(
        event_type="e",
        metadata={},
        execution_state="RUNNING",
        body_ref="obj://body",
    )
    assert result["entry"]["body_ref"] == "obj://body"
    assert policy.can_recover_content() is True


def test_recovery_content_needs_authorizer(scope):
    policy = TracePolicy("referenced", scope=scope)
    with pytest.raises(TracePolicyViolation):
        policy.authorize_recovery_content(
            body_ref="obj://body",
            authorized_by="",
        )


def test_refusing_persistence_not_recoverable(scope):
    policy = TracePolicy("metadata", scope=scope)
    with pytest.raises(TracePolicyViolation):
        policy.authorize_recovery_content(
            body_ref="obj://body",
            authorized_by="user-1",
        )


def test_revoked_content_not_recoverable(scope):
    policy = TracePolicy("referenced", scope=scope)
    policy.record(
        event_type="e",
        metadata={},
        execution_state="RUNNING",
        body_ref="obj://body",
    )
    policy.revoke("obj://body")
    with pytest.raises(TracePolicyViolation):
        policy.authorize_recovery_content(
            body_ref="obj://body",
            authorized_by="user-1",
        )


def test_revoked_body_not_replayed_on_export(scope):
    policy = TracePolicy("referenced", scope=scope)
    policy.record(
        event_type="e",
        metadata={},
        execution_state="RUNNING",
        body_ref="obj://body",
    )
    policy.revoke("obj://body")
    assert policy.export(requesting_scope=scope) == []
