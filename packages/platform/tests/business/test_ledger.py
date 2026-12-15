# -*- coding: utf-8 -*-
"""T09 OperationLedger idempotency + conditional compensation tests (M3-A)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.business import (
    CompensationConflict,
    IdempotencyConflict,
    IrreversibleSideEffect,
    OperationUnknown,
)

DOMAIN = "tickets"


def _apply(ledger, operation_id="op-1", digest="d-1", effect=None):
    return ledger.apply(
        domain=DOMAIN,
        operation_id=operation_id,
        payload_digest=digest,
        effect=effect or (lambda: {"committed": True}),
    )


def test_apply_commits_receipt(ledger):
    record = _apply(ledger)
    assert record["state"] == "COMMITTED"
    assert record["receipt"] == {"committed": True}
    assert ledger.get(DOMAIN, "op-1") is not None


def test_same_key_same_payload_is_idempotent(ledger):
    calls = []

    def effect():
        calls.append(1)
        return {"committed": True}

    first = _apply(ledger, effect=effect)
    second = _apply(ledger, effect=effect)
    assert first == second
    assert len(calls) == 1


def test_same_key_different_payload_rejected(ledger):
    _apply(ledger, digest="d-1")
    with pytest.raises(IdempotencyConflict):
        _apply(ledger, digest="d-2")


def test_compensate_links_new_operation(ledger):
    _apply(ledger, operation_id="op-1")
    record = ledger.compensate(
        domain=DOMAIN,
        new_operation_id="op-2",
        original_operation_id="op-1",
        payload_digest="d-comp",
        after_versions={"t": 1},
        current_versions={"t": 1},
        effect=lambda: {"reverted": True},
    )
    assert record["original_operation_id"] == "op-1"
    assert record["receipt"] == {"reverted": True}


def test_compensate_irreversible_rejected(ledger):
    _apply(ledger, operation_id="op-1")
    with pytest.raises(IrreversibleSideEffect):
        ledger.compensate(
            domain=DOMAIN,
            new_operation_id="op-2",
            original_operation_id="op-1",
            payload_digest="d-comp",
            after_versions={"t": 1},
            current_versions={"t": 1},
            effect=lambda: {"reverted": True},
            reversible=False,
        )


def test_compensate_unknown_original_rejected(ledger):
    with pytest.raises(OperationUnknown):
        ledger.compensate(
            domain=DOMAIN,
            new_operation_id="op-2",
            original_operation_id="missing",
            payload_digest="d-comp",
            after_versions={},
            current_versions={},
            effect=lambda: {"reverted": True},
        )


def test_compensate_state_changed_rejected(ledger):
    _apply(ledger, operation_id="op-1")
    with pytest.raises(CompensationConflict):
        ledger.compensate(
            domain=DOMAIN,
            new_operation_id="op-2",
            original_operation_id="op-1",
            payload_digest="d-comp",
            after_versions={"t": 1},
            current_versions={"t": 2},
            effect=lambda: {"reverted": True},
        )
