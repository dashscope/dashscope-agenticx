# -*- coding: utf-8 -*-
"""SEC08 InspectorBinding admission: frozen tool catalog, evidence-access
authorization, independent purpose/budget, mandatory gates never disabled,
frozen exclusions, mode/bounds and monotonic capability-expanding revisions.

Service-level guards over plain dicts — the composed M0-D whole-object refs
are admitted by their own frozen contracts, not re-validated here."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.inspector import (
    INSPECTOR_TOOL_CATALOG,
    InspectorRejected,
    guard_binding,
    guard_revision_bump,
    guard_tool_whitelist,
)


def _rejects(binding, reason, **kwargs):
    with pytest.raises(InspectorRejected) as exc:
        guard_binding(binding, **kwargs)
    assert exc.value.reason == reason


def test_valid_binding_admitted(binding_draft):
    admitted = guard_binding(binding_draft)
    assert admitted["purpose"] == "security_analysis"
    assert admitted is not binding_draft


def test_business_purpose_rejected(binding_draft):
    binding_draft["purpose"] = "business_task"
    _rejects(binding_draft, "purpose_not_security_analysis")


def test_non_service_identity_rejected(binding_draft):
    binding_draft["service_identity"]["actor_type"] = "human"
    _rejects(binding_draft, "service_identity_required")


def test_missing_identity_rejected(binding_draft):
    del binding_draft["service_identity"]
    _rejects(binding_draft, "service_identity_required")


def test_execution_identity_does_not_steal_attribution(binding_draft):
    admitted = guard_binding(binding_draft)
    identity = admitted["service_identity"]
    assert identity["actor_type"] == "service"
    assert identity["execution_identity"] == "worker-7"


def test_unknown_tool_rejected(binding_draft):
    binding_draft["tool_whitelist"].append("shell.exec")
    _rejects(binding_draft, "tool_not_permitted")


@pytest.mark.parametrize(
    ("tool", "category"),
    [
        ("ticket.create", "business_write"),
        ("vault.fetch_credential", "credential"),
        ("policy.update", "policy_modify"),
        ("audit.delete", "log_delete"),
        ("shell.exec", "arbitrary_exec"),
    ],
)
def test_forbidden_tool_category_rejected(binding_draft, tool, category):
    catalog = dict(INSPECTOR_TOOL_CATALOG)
    catalog[tool] = category
    binding_draft["tool_whitelist"] = [tool]
    _rejects(binding_draft, "forbidden_tool_category", tool_catalog=catalog)


def test_custom_catalog_membership_admitted(binding_draft):
    catalog = {"evidence.scan_receipts": "evidence_read"}
    binding_draft["tool_whitelist"] = ["evidence.scan_receipts"]
    assert guard_binding(binding_draft, tool_catalog=catalog)


def test_guard_tool_whitelist_standalone():
    guard_tool_whitelist(["evidence.read_metadata", "case.propose"])
    with pytest.raises(InspectorRejected) as exc:
        guard_tool_whitelist(["not.in.catalog"])
    assert exc.value.reason == "tool_not_permitted"


def test_body_access_requires_authorization(binding_draft):
    binding_draft["evidence_access"] = "AUTHORIZED_EVIDENCE_REFS"
    _rejects(binding_draft, "body_access_unauthorized")


def test_body_access_with_authorization_admitted(binding_draft):
    binding_draft["evidence_access"] = "AUTHORIZED_EVIDENCE_REFS"
    admitted = guard_binding(binding_draft, authorization_ref="auth-body-1")
    assert admitted["evidence_access"] == "AUTHORIZED_EVIDENCE_REFS"


def test_invalid_evidence_access_rejected(binding_draft):
    binding_draft["evidence_access"] = "FULL_TENANT_READ"
    _rejects(binding_draft, "invalid_evidence_access")


def test_business_reservation_rejected(binding_draft):
    binding_draft["reservation"]["purpose"] = "business_task"
    _rejects(binding_draft, "business_budget_forbidden")


def test_reservation_registry_business_rejected(
    binding_draft,
    reservation_purposes,
):
    binding_draft["reservation"]["reservation_id"] = "res-biz-1"
    _rejects(
        binding_draft,
        "business_budget_forbidden",
        reservation_purposes=reservation_purposes,
    )


def test_model_purpose_not_admitted(binding_draft):
    binding_draft["model_binding"]["allowed_purposes"] = ["business_task"]
    _rejects(binding_draft, "purpose_not_admitted")


def test_envelope_processing_not_admitted(binding_draft):
    binding_draft["data_envelope"]["allowed_processing"] = ["model_input"]
    _rejects(binding_draft, "processing_not_admitted")


def test_disabled_inspector_keeps_mandatory_gates(binding_draft):
    binding_draft["enabled"] = False
    admitted = guard_binding(binding_draft, mandatory_gates_on=True)
    assert admitted["enabled"] is False


@pytest.mark.parametrize("enabled", [True, False])
def test_mandatory_gates_cannot_disable(binding_draft, enabled):
    binding_draft["enabled"] = enabled
    _rejects(
        binding_draft,
        "mandatory_gates_cannot_disable",
        mandatory_gates_on=False,
    )


@pytest.mark.parametrize(
    "rule",
    [
        "exclude_non_business_kinds",
        "exclude_all_child_runs",
        "source_snapshot_dedup",
    ],
)
def test_exclusion_rules_frozen(binding_draft, rule):
    binding_draft["exclusion_rules"][rule] = False
    _rejects(binding_draft, "exclusion_rules_frozen")


def test_on_demand_requires_authorization(binding_draft):
    binding_draft["analysis_mode"] = "ON_DEMAND"
    _rejects(binding_draft, "on_demand_unauthorized")
    assert guard_binding(binding_draft, authorization_ref="auth-interactive")


def test_invalid_analysis_mode_rejected(binding_draft):
    binding_draft["analysis_mode"] = "PER_TOKEN"
    _rejects(binding_draft, "invalid_analysis_mode")


def test_timeout_bound_enforced(binding_draft):
    binding_draft["timeout_ms"] = 600001
    _rejects(binding_draft, "timeout_bound_exceeded")
    binding_draft["timeout_ms"] = -1
    _rejects(binding_draft, "timeout_bound_exceeded")


def test_retry_bound_enforced(binding_draft):
    binding_draft["max_retries"] = 99
    _rejects(binding_draft, "retry_bound_exceeded")


def test_revision_must_be_monotonic(binding_draft):
    previous = {**binding_draft, "revision": 3}
    binding_draft["revision"] = 3
    _rejects(binding_draft, "revision_not_monotonic", previous=previous)
    binding_draft["revision"] = 2
    _rejects(binding_draft, "revision_not_monotonic", previous=previous)


def test_capability_expansion_requires_authorization(binding_draft):
    previous = dict(binding_draft)
    expanded = {**binding_draft, "revision": 1}
    expanded["tool_whitelist"] = previous["tool_whitelist"] + [
        "evidence.list_refs",
    ]
    _rejects(
        expanded,
        "capability_expansion_unauthorized",
        previous=previous,
    )
    assert guard_binding(
        expanded,
        previous=previous,
        authorization_ref="auth-cap-1",
    )


def test_evidence_escalation_is_capability_expansion(binding_draft):
    previous = dict(binding_draft)
    escalated = {**binding_draft, "revision": 1}
    escalated["evidence_access"] = "AUTHORIZED_EVIDENCE_REFS"
    with pytest.raises(InspectorRejected) as exc:
        guard_revision_bump(previous, escalated)
    assert exc.value.reason == "capability_expansion_unauthorized"
    guard_revision_bump(previous, escalated, authorization_ref="auth-body-1")


def test_non_expanding_revision_bump_admitted(binding_draft):
    previous = {**binding_draft, "revision": 1}
    shrunk = {**binding_draft, "revision": 2}
    shrunk["tool_whitelist"] = ["evidence.read_metadata"]
    assert guard_binding(shrunk, previous=previous)
