# -*- coding: utf-8 -*-
"""SEC07 SecurityEventCase disposition tests (M5-B, frozen M0-D machine)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import (
    FencingConflict,
    IllegalTransition,
)
from dashscope_agenticx_platform.security import SecurityCaseRejected

EVIDENCE = [{"ref": "obj://ev"}]


async def _raise(cases, tx, **kw):
    base = {
        "case_id": "case-1",
        "source_event_ids": ["ev-1"],
        "source_cursor": "1",
        "detector": "deterministic_rule",
        "rule_or_model_ref": "rule://exfil",
        "rule_or_model_version": "1",
        "severity": "high",
        "classification": "fact",
        "evidence_refs": EVIDENCE,
        "investigation_capability": "cap://investigate",
        "disposition_capability": "cap://dispose",
        "approval_capability": "cap://approve",
    }
    base.update(kw)
    async with tx() as uow:
        return cases.raise_case(uow, **base)


async def _triage(cases, tx, case_id="case-1", revision=0):
    async with tx() as uow:
        return cases.triage(
            uow,
            case_id,
            assigned_to="sec-1",
            classification="fact",
            severity="high",
            expected_revision=revision,
            fencing_token=0,
        )


async def _contain(cases, tx, case_id="case-1", revision=1, **kw):
    base = {
        "containment_ref": "contain://1",
        "trigger": "approved_deterministic_rule",
        "disposition_actor_ref": "disp-1",
        "investigator_ref": "inv-1",
        "expected_revision": revision,
        "fencing_token": 0,
    }
    base.update(kw)
    async with tx() as uow:
        return cases.contain(uow, case_id, **base)


async def test_raise_open_fixed_false_defaults(cases, tx):
    record = await _raise(cases, tx)
    assert record["state"] == "OPEN"
    assert record["admin_default_full_access"] is False
    assert record["inspector_is_authorization"] is False
    assert record["auto_release_allowed"] is False
    assert record["containment"]["executed"] is False
    assert record["cross_tenant_evidence_authorized"] is False
    assert record["body_investigation_authorized"] is False


async def test_inspector_agent_cannot_assert_fact(cases, tx):
    with pytest.raises(SecurityCaseRejected):
        await _raise(
            cases,
            tx,
            detector="inspector_agent",
            classification="fact",
        )


async def test_inspector_agent_inference_ok(cases, tx):
    record = await _raise(
        cases,
        tx,
        detector="inspector_agent",
        classification="inference",
    )
    assert record["classification"] == "inference"


async def test_evidence_must_be_object_ref(cases, tx):
    with pytest.raises(SecurityCaseRejected):
        await _raise(cases, tx, evidence_refs=[{"body": "inline"}])
    with pytest.raises(SecurityCaseRejected):
        await _raise(cases, tx, evidence_refs=[])


async def test_triage(cases, tx):
    await _raise(cases, tx)
    record = await _triage(cases, tx)
    assert record["state"] == "TRIAGED"
    assert record["assigned_to"] == "sec-1"


async def test_contain_requires_authorized_trigger(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    with pytest.raises(SecurityCaseRejected):
        await _contain(cases, tx, trigger="none")


async def test_contain_requires_containment_ref(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    with pytest.raises(SecurityCaseRejected):
        await _contain(cases, tx, containment_ref="")


async def test_contain_actor_separation(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    with pytest.raises(SecurityCaseRejected):
        await _contain(cases, tx, disposition_actor_ref="inv-1")


async def test_contain_success_executed_true(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    record = await _contain(cases, tx)
    assert record["state"] == "CONTAINED"
    assert record["containment"]["executed"] is True
    assert record["containment"]["containment_ref"] == "contain://1"
    assert record["disposition_actor_ref"] == "disp-1"


async def test_contain_audit_failure_rolls_back(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)

    def _bad_audit(_uow):
        raise RuntimeError("audit sink failed")

    with pytest.raises(RuntimeError):
        await _contain(cases, tx, record_audit=_bad_audit)
    # Failed audit in the same UoW rolls back the containment: never CONTAINED.
    assert cases.get_case("case-1")["state"] == "TRIAGED"


async def test_containment_failed(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    async with tx() as uow:
        record = cases.containment_failed(
            uow,
            "case-1",
            reason="controller unreachable",
            responsible_actor="sec-ops-1",
            expected_revision=1,
            fencing_token=0,
        )
    assert record["state"] == "ACTION_FAILED"
    assert record["containment"]["executed"] is False
    assert record["failed_responsible_actor"] == "sec-ops-1"


async def test_containment_failed_requires_reason_actor(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    with pytest.raises(SecurityCaseRejected):
        async with tx() as uow:
            cases.containment_failed(
                uow,
                "case-1",
                reason="",
                responsible_actor="",
                expected_revision=1,
                fencing_token=0,
            )


async def test_resolve_from_contained(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    await _contain(cases, tx)
    async with tx() as uow:
        record = cases.resolve(
            uow,
            "case-1",
            resolution_reason="threat neutralized",
            expected_revision=2,
            fencing_token=0,
        )
    assert record["state"] == "RESOLVED"
    assert record["resolution_reason"] == "threat neutralized"


async def test_resolve_requires_reason(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    await _contain(cases, tx)
    with pytest.raises(SecurityCaseRejected):
        async with tx() as uow:
            cases.resolve(
                uow,
                "case-1",
                resolution_reason="",
                expected_revision=2,
                fencing_token=0,
            )


async def test_dismiss_requires_authorization(cases, tx):
    await _raise(cases, tx)
    with pytest.raises(SecurityCaseRejected):
        async with tx() as uow:
            cases.dismiss(
                uow,
                "case-1",
                resolution_reason="false positive",
                dismissal_authorized_by="",
                expected_revision=0,
                fencing_token=0,
            )
    async with tx() as uow:
        record = cases.dismiss(
            uow,
            "case-1",
            resolution_reason="false positive",
            dismissal_authorized_by="sec-lead-1",
            expected_revision=0,
            fencing_token=0,
        )
    assert record["state"] == "DISMISSED"
    assert record["dismissal_authorized_by"] == "sec-lead-1"


async def test_resolved_cannot_reopen(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    await _contain(cases, tx)
    async with tx() as uow:
        cases.resolve(
            uow,
            "case-1",
            resolution_reason="done",
            expected_revision=2,
            fencing_token=0,
        )
    with pytest.raises(IllegalTransition):
        async with tx() as uow:
            cases.triage(
                uow,
                "case-1",
                assigned_to="sec-1",
                classification="fact",
                severity="low",
                expected_revision=3,
                fencing_token=0,
            )


async def test_action_failed_cannot_assume_contained(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    async with tx() as uow:
        cases.containment_failed(
            uow,
            "case-1",
            reason="failed",
            responsible_actor="sec-1",
            expected_revision=1,
            fencing_token=0,
        )
    with pytest.raises(IllegalTransition):
        await _contain(cases, tx, revision=2)


async def test_authorize_release_manual_only(cases, tx):
    await _raise(cases, tx)
    await _triage(cases, tx)
    await _contain(cases, tx)
    with pytest.raises(SecurityCaseRejected):
        async with tx() as uow:
            cases.authorize_release(
                uow,
                "case-1",
                authorized_by="",
                expected_revision=2,
                fencing_token=0,
            )
    async with tx() as uow:
        record = cases.authorize_release(
            uow,
            "case-1",
            authorized_by="sec-lead-1",
            expected_revision=2,
            fencing_token=0,
        )
    assert record["containment"]["release_authorized"] is True
    assert record["auto_release_allowed"] is False


async def test_correlate_late_event(cases, tx):
    await _raise(cases, tx)
    async with tx() as uow:
        record = cases.correlate_late_event(
            uow,
            "case-1",
            event_id="ev-late",
            source_cursor="5",
            expected_revision=0,
            fencing_token=0,
        )
    assert "ev-late" in record["source_event_ids"]
    # Idempotent: correlating the same late event again does not duplicate it.
    async with tx() as uow:
        again = cases.correlate_late_event(
            uow,
            "case-1",
            event_id="ev-late",
            source_cursor="6",
            expected_revision=1,
            fencing_token=0,
        )
    assert again["source_event_ids"].count("ev-late") == 1


async def test_revision_cas_conflict(cases, tx):
    await _raise(cases, tx)
    with pytest.raises(FencingConflict):
        await _triage(cases, tx, revision=99)
