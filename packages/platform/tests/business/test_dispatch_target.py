# -*- coding: utf-8 -*-
"""DispatchWriteTarget: preview/apply/query_receipt semantics (seam 2)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.business import (
    DispatchWriteTarget,
    IdempotencyConflict,
    OperationUnknown,
    ReceiptExpired,
    VersionConflict,
)
from dashscope_agenticx_platform.contracts.errors import ApprovalRequired

DOMAIN = "tickets"
NOW = "2026-12-17T08:00:00Z"
VALID_UNTIL = "2026-12-17T09:00:00Z"


@pytest.fixture
def tickets() -> dict:
    return {
        "TK-N-001": {
            "ticket_id": "TK-N-001",
            "owner_team": "team-a",
            "version": 1,
        },
    }


def _apply(target, operation_id="op-1", **kw):
    args = {
        "domain": DOMAIN,
        "ticket_id": "TK-N-001",
        "to_team": "team-b",
        "payload_digest": "d-1",
        "expected_version": 1,
        "approval_granted": True,
    }
    args.update(kw)
    return target.apply(operation_id, **args)


def test_preview_is_read_only(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    view = target.preview("TK-N-001", to_team="team-b", expected_version=1)
    assert view["current_owner"] == "team-a"
    assert view["current_version"] == 1
    assert view["version_matches"] is True
    assert view["side_effects"] == ("ticket_ownership_change",)
    assert tickets["TK-N-001"]["owner_team"] == "team-a"
    assert tickets["TK-N-001"]["version"] == 1
    assert ledger.get(DOMAIN, "op-1") is None


def test_preview_miss_and_version_drift(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    assert (
        target.preview("missing", to_team="team-b", expected_version=1) is None
    )
    view = target.preview("TK-N-001", to_team="team-b", expected_version=9)
    assert view["version_matches"] is False


def test_apply_requires_approval(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    with pytest.raises(ApprovalRequired):
        _apply(target, approval_granted=False)
    assert ledger.get(DOMAIN, "op-1") is None
    assert tickets["TK-N-001"]["owner_team"] == "team-a"


def test_apply_changes_owner_and_bumps_version(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    record = _apply(target)
    assert record["state"] == "COMMITTED"
    assert record["receipt"] == {
        "ticket_id": "TK-N-001",
        "owner_team": "team-b",
        "version": 2,
        "operation_id": "op-1",
    }
    assert tickets["TK-N-001"]["owner_team"] == "team-b"
    assert tickets["TK-N-001"]["version"] == 2


def test_apply_version_cas_conflict(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    with pytest.raises(VersionConflict):
        _apply(target, expected_version=0)
    assert ledger.get(DOMAIN, "op-1") is None
    assert tickets["TK-N-001"]["version"] == 1


def test_apply_missing_ticket(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    with pytest.raises(KeyError):
        _apply(target, ticket_id="missing")
    assert ledger.get(DOMAIN, "op-1") is None


def test_idempotent_replay_single_effect(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    first = _apply(target)
    again = _apply(target)
    assert again == first
    assert tickets["TK-N-001"]["version"] == 2


def test_same_operation_different_payload_conflict(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    _apply(target)
    with pytest.raises(IdempotencyConflict):
        _apply(target, payload_digest="d-2")
    assert tickets["TK-N-001"]["version"] == 2


def test_lost_response_commits_then_receipt_query_recovers(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    lost = _apply(target, lose_response=True)
    assert lost == {"state": "UNKNOWN", "operation_id": "op-1"}
    assert tickets["TK-N-001"]["owner_team"] == "team-b"
    receipt = target.query_receipt(
        "op-1",
        domain=DOMAIN,
        now=NOW,
        valid_until=VALID_UNTIL,
    )
    assert receipt["operation_id"] == "op-1"
    assert receipt["version"] == 2
    replay = _apply(target, lose_response=True)
    assert replay == {"state": "UNKNOWN", "operation_id": "op-1"}
    assert tickets["TK-N-001"]["version"] == 2


def test_query_receipt_window_and_miss(ledger, tickets):
    target = DispatchWriteTarget(ledger, tickets)
    with pytest.raises(OperationUnknown):
        target.query_receipt(
            "op-1",
            domain=DOMAIN,
            now=NOW,
            valid_until=VALID_UNTIL,
        )
    _apply(target)
    with pytest.raises(ReceiptExpired):
        target.query_receipt(
            "op-1",
            domain=DOMAIN,
            now="2026-12-17T10:00:00Z",
            valid_until=VALID_UNTIL,
        )
    assert tickets["TK-N-001"]["version"] == 2
