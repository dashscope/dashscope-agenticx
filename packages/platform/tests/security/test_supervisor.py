# -*- coding: utf-8 -*-
"""SEC06 SecuritySupervisor independent Audit/Outbox consumer tests (M5-B)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.security import SecuritySupervisor


def _event(event_id, cursor, event_type="security", **kw):
    base = {
        "event_id": event_id,
        "cursor": cursor,
        "event_type": event_type,
        "payload_ref": f"obj://{event_id}",
    }
    base.update(kw)
    return base


async def _enqueue(outbox, tx, event_id):
    async with tx() as uow:
        outbox.enqueue(
            uow,
            outbox_id=event_id,
            idempotency_key=event_id,
            aggregate_ref="agg-1",
            event_type="security",
            payload_ref=f"obj://{event_id}",
        )


async def test_consume_advances_monotonic_cursor(supervisor, tx):
    events = [_event("ev-1", 1), _event("ev-2", 2), _event("ev-3", 3)]
    async with tx() as uow:
        result = supervisor.consume(uow, events=events)
    assert result["processed"] == 3
    assert result["cursor"] == 3


async def test_dedup_by_event_id(supervisor, tx):
    events = [_event("ev-1", 1), _event("ev-1", 1)]
    async with tx() as uow:
        result = supervisor.consume(uow, events=events)
    assert result["processed"] == 1


async def test_late_event_correlated_not_dropped(supervisor, tx):
    async with tx() as uow:
        supervisor.consume(uow, events=[_event("ev-5", 5)])
    async with tx() as uow:
        result = supervisor.consume(uow, events=[_event("ev-3", 3)])
    assert result["late"] == 1
    assert result["cursor"] == 5  # never regresses
    assert len(supervisor.late_events()) == 1


async def test_restart_resume_from_persistent_outbox(outbox, audit, tx):
    for i in (1, 2, 3):
        await _enqueue(outbox, tx, f"ev-{i}")
    sup = SecuritySupervisor(outbox, audit, backlog_threshold=10)
    events = [_event(f"ev-{i}", i) for i in (1, 2, 3)]
    async with tx() as uow:
        sup.consume(uow, events=events)
    assert sup.cursor == 3
    # A new supervisor instance over the same persistent store resumes.
    sup2 = SecuritySupervisor(outbox, audit, backlog_threshold=10)
    assert sup2.resume() == 3
    async with tx() as uow:
        result = sup2.consume(uow, events=events)
    assert result["processed"] == 0  # never re-delivers below the cursor


async def test_backlog_alert(outbox, audit, tx):
    for i in range(3):
        await _enqueue(outbox, tx, f"ev-{i}")
    sup = SecuritySupervisor(outbox, audit, backlog_threshold=2)
    async with tx() as uow:
        result = sup.consume(uow, events=[])
    assert result["backlog"] == 3
    assert result["backlog_alert"] is True


async def test_never_skip_unprocessed_event(outbox, audit, cases, tx):
    def _failing_rule(ev):
        if ev["event_id"] == "ev-1":
            raise RuntimeError("processing failed")

    sup = SecuritySupervisor(outbox, audit, cases=cases, rule=_failing_rule)
    events = [_event("ev-1", 1), _event("ev-2", 2)]
    with pytest.raises(RuntimeError):
        async with tx() as uow:
            sup.consume(uow, events=events)
    # Cursor never advanced past the unprocessed event.
    assert sup.cursor == 0
    sup_ok = SecuritySupervisor(
        outbox,
        audit,
        cases=cases,
        rule=lambda _e: None,
    )
    async with tx() as uow:
        result = sup_ok.consume(uow, events=events)
    assert result["cursor"] == 2


async def test_rule_raises_security_case(outbox, audit, cases, tx):
    def _rule(ev):
        if ev["event_type"] != "exfil_detected":
            return None
        return {
            "case_id": f"case-{ev['event_id']}",
            "source_event_ids": [ev["event_id"]],
            "source_cursor": str(ev["cursor"]),
            "detector": "deterministic_rule",
            "rule_or_model_ref": "rule://exfil",
            "rule_or_model_version": "1",
            "severity": "critical",
            "classification": "fact",
            "evidence_refs": [{"ref": "obj://ev"}],
            "investigation_capability": "cap://i",
            "disposition_capability": "cap://d",
            "approval_capability": "cap://a",
        }

    sup = SecuritySupervisor(outbox, audit, cases=cases, rule=_rule)
    async with tx() as uow:
        sup.consume(uow, events=[_event("ev-1", 1, "exfil_detected")])
    case = cases.get_case("case-ev-1")
    assert case["state"] == "OPEN"
    assert case["detector"] == "deterministic_rule"
    assert case["classification"] == "fact"


async def test_late_event_correlates_to_case(outbox, audit, cases, tx):
    def _rule(ev):
        if ev["event_type"] != "exfil_detected":
            return None
        return {
            "case_id": "case-1",
            "source_event_ids": [ev["event_id"]],
            "source_cursor": str(ev["cursor"]),
            "detector": "deterministic_rule",
            "rule_or_model_ref": "rule://exfil",
            "rule_or_model_version": "1",
            "severity": "high",
            "classification": "fact",
            "evidence_refs": [{"ref": "obj://ev"}],
            "investigation_capability": "cap://i",
            "disposition_capability": "cap://d",
            "approval_capability": "cap://a",
        }

    sup = SecuritySupervisor(outbox, audit, cases=cases, rule=_rule)
    async with tx() as uow:
        sup.consume(uow, events=[_event("ev-1", 5, "exfil_detected")])
    async with tx() as uow:
        result = sup.consume(
            uow,
            events=[_event("ev-late", 3, case_ref="case-1")],
        )
    assert result["late"] == 1
    assert "ev-late" in cases.get_case("case-1")["source_event_ids"]
