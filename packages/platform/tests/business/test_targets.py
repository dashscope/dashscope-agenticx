# -*- coding: utf-8 -*-
"""T09 three reference business targets + F4 receipt/callback tests (M3-A)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.business import (
    IdempotencyConflict,
    IdempotentWriteTarget,
    LateCallbackRejected,
    OperationUnknown,
    ReadOnlyQueryTarget,
    ReceiptExpired,
    UncertainWriteTarget,
    VersionConflict,
)
from dashscope_agenticx_platform.contracts.errors import ApprovalRequired

DOMAIN = "tickets"
NOW = "2026-12-15T08:00:00Z"
VALID_UNTIL = "2026-12-15T09:00:00Z"


def _create(target, operation_id="op-1", **kw):
    args = {
        "domain": DOMAIN,
        "ticket_id": "t-1",
        "payload": {"title": "hello"},
        "payload_digest": "d-1",
        "expected_version": 0,
        "approval_granted": True,
    }
    args.update(kw)
    return target.create_ticket(operation_id, **args)


def test_read_only_query_hit_and_miss():
    target = ReadOnlyQueryTarget({"t-1": {"title": "hello"}})
    assert target.query("t-1") == {"title": "hello"}
    assert target.query("missing") is None


def test_write_requires_approval(ledger):
    target = IdempotentWriteTarget(ledger, {})
    with pytest.raises(ApprovalRequired):
        _create(target, approval_granted=False)


def test_write_commits_and_bumps_version(ledger):
    tickets = {}
    target = IdempotentWriteTarget(ledger, tickets)
    record = _create(target)
    assert record["receipt"]["version"] == 1
    assert tickets["t-1"] == {"title": "hello"}


def test_idempotent_replay_no_duplicate_effect(ledger):
    tickets = {}
    target = IdempotentWriteTarget(ledger, tickets)
    first = _create(target)
    replay = _create(target)
    assert first == replay
    assert ledger.get(DOMAIN, "op-1")["receipt"]["version"] == 1


def test_different_payload_rejected(ledger):
    target = IdempotentWriteTarget(ledger, {})
    _create(target)
    with pytest.raises(IdempotencyConflict):
        _create(target, payload_digest="d-2")


def test_version_conflict_on_new_operation(ledger):
    target = IdempotentWriteTarget(ledger, {})
    _create(target, operation_id="op-1")
    with pytest.raises(VersionConflict):
        _create(target, operation_id="op-2", expected_version=0)


def test_uncertain_write_commits(ledger):
    state = {}
    target = UncertainWriteTarget(ledger, state)
    record = target.write(
        "op-1",
        domain=DOMAIN,
        key="k-1",
        value={"v": 1},
        payload_digest="d-1",
    )
    assert record["state"] == "COMMITTED"
    assert state["k-1"] == {"v": 1}


def test_lost_response_is_unknown_but_committed(ledger):
    state = {}
    target = UncertainWriteTarget(ledger, state)
    result = target.write(
        "op-1",
        domain=DOMAIN,
        key="k-1",
        value={"v": 1},
        payload_digest="d-1",
        lose_response=True,
    )
    assert result["state"] == "UNKNOWN"
    assert state["k-1"] == {"v": 1}
    assert target.reconcile("op-1", domain=DOMAIN)["committed"] is True


def test_receipt_query_within_window(ledger):
    target = UncertainWriteTarget(ledger, {})
    target.write(
        "op-1",
        domain=DOMAIN,
        key="k-1",
        value={"v": 1},
        payload_digest="d-1",
    )
    receipt = target.receipt_query(
        "op-1",
        domain=DOMAIN,
        now=NOW,
        valid_until=VALID_UNTIL,
    )
    assert receipt["committed"] is True


def test_receipt_query_past_window_rejected(ledger):
    target = UncertainWriteTarget(ledger, {})
    target.write(
        "op-1",
        domain=DOMAIN,
        key="k-1",
        value={"v": 1},
        payload_digest="d-1",
    )
    with pytest.raises(ReceiptExpired):
        target.receipt_query(
            "op-1",
            domain=DOMAIN,
            now="2026-12-15T10:00:00Z",
            valid_until=VALID_UNTIL,
        )


def test_receipt_query_miss_is_not_proof_of_non_commit(ledger):
    target = UncertainWriteTarget(ledger, {})
    with pytest.raises(OperationUnknown):
        target.receipt_query(
            "missing",
            domain=DOMAIN,
            now=NOW,
            valid_until=VALID_UNTIL,
        )


def test_reconcile_miss_stays_unknown(ledger):
    target = UncertainWriteTarget(ledger, {})
    with pytest.raises(OperationUnknown):
        target.reconcile("missing", domain=DOMAIN)


def test_callback_within_delay_accepted():
    assert UncertainWriteTarget.accept_callback(
        issued_at=NOW,
        now="2026-12-15T08:00:30Z",
        max_delay_seconds=60,
    )


def test_late_callback_rejected():
    with pytest.raises(LateCallbackRejected):
        UncertainWriteTarget.accept_callback(
            issued_at=NOW,
            now="2026-12-15T08:05:00Z",
            max_delay_seconds=60,
        )
