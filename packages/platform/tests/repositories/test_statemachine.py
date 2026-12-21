# -*- coding: utf-8 -*-
"""Frozen state-machine guard: membership legality, terminal states."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import IllegalTransition
from dashscope_agenticx_platform.contracts.statemachine import (
    StateMachine,
    default_state_machine,
)


@pytest.fixture(scope="module")
def sm() -> StateMachine:
    return default_state_machine()


def test_loads_both_tables(sm):
    # M0-B and M0-D entities are both present.
    assert "PROPOSED" in sm.states("ToolAction")
    assert "APPROVED" in sm.states("Approval")
    assert "HELD" in sm.states("Reservation")


def test_legal_transition_passes(sm):
    sm.check("Run", "QUEUED", "worker_claim", "RUNNING")
    sm.check("ToolAction", "DISPATCHED", "post_send_uncertainty", "UNKNOWN")
    sm.check("Approval", "REQUESTED", "approver_decision", "APPROVED")


def test_illegal_edge_rejected(sm):
    with pytest.raises(IllegalTransition):
        sm.check("Run", "QUEUED", "worker_claim", "SUCCEEDED")


def test_terminal_has_no_outgoing(sm):
    with pytest.raises(IllegalTransition):
        sm.check("Run", "SUCCEEDED", "root_cancel", "CANCELLED")
    with pytest.raises(IllegalTransition):
        sm.check("Approval", "DENIED", "approver_decision", "APPROVED")


def test_forbidden_no_send_right(sm):
    # PREPARED has no send right; UNKNOWN never auto-replays to DISPATCHED.
    with pytest.raises(IllegalTransition):
        sm.check("ToolAction", "PREPARED", "receipt_committed", "SUCCEEDED")
    with pytest.raises(IllegalTransition):
        sm.check("ToolAction", "UNKNOWN", "sender_claim", "DISPATCHED")


def test_no_backward_to_queued(sm):
    with pytest.raises(IllegalTransition):
        sm.check("Run", "RUNNING", "worker_claim", "QUEUED")


def test_unknown_state_rejected(sm):
    with pytest.raises(IllegalTransition):
        sm.check("Run", "BOGUS", "worker_claim", "RUNNING")


def test_triggers_from(sm):
    triggers = sm.triggers_from("ToolAction", "UNKNOWN")
    assert triggers == {
        "reconciliation_confirmed_committed",
        "reconciliation_confirmed_not_committed",
    }


def test_is_terminal(sm):
    assert sm.is_terminal("Reservation", "COMMITTED")
    assert not sm.is_terminal("Reservation", "HELD")


def test_duplicate_entity_across_tables_rejected(tmp_path):
    # A malformed table dir with a duplicated entity fails closed.
    sm_dir = tmp_path / "state_machines"
    sm_dir.mkdir()
    (sm_dir / "M0-B.json").write_text(
        '{"entities": {"X": {"states": {"A": {}}, "transitions": []}}}',
        encoding="utf-8",
    )
    (sm_dir / "M0-D.json").write_text(
        '{"entities": {"X": {"states": {"A": {}}, "transitions": []}}}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        StateMachine.load(tmp_path)
