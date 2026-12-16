# -*- coding: utf-8 -*-
"""SEC08 — InspectorBinding admission guards (M7, infra-independent).

Service-level admission over the binding's security-relevant fields. The
composed M0-D objects (ModelBinding/DataEnvelope/Reservation/
ProducerManifest) are admitted by their own frozen contracts; this module
never re-declares them and does not require full composed instances:

* tool_whitelist is validated against a FROZEN tool catalog — only
  scope-limited evidence-read / case-proposal tools; no business write,
  credential, policy-modify, log-delete or arbitrary-execution tool;
* evidence access defaults to READONLY_REDACTED_METADATA; body-level
  AUTHORIZED_EVIDENCE_REFS needs extra authorization (never released on
  an inspector's "already desensitized" claim);
* purpose frozen security_analysis, dedicated service identity (never
  steals initiator attribution), independent security_analysis budget;
* enabled=false disables LLM analysis ONLY — mandatory security gates and
  independent deterministic monitoring can never be disabled with it;
* exclusion_rules consts keep inspector output out of learning/recursion;
* ASYNC_CASE default, ON_DEMAND authorized; timeout/retry bounds apply and
  UNKNOWN enters reconciliation, never blind retry;
* revision is monotonic; capability-expanding changes need separate
  authorization, version diff, review and audit.
"""

from __future__ import annotations

from .analysis import (
    SECURITY_ANALYSIS,
    InspectorRejected,
    guard_reservation_purpose,
)

INSPECTOR_TOOL_CATALOG: dict = {
    "evidence.read_metadata": "evidence_read",
    "evidence.list_refs": "evidence_read",
    "case.propose": "case_proposal",
    "case.open_proposal": "case_proposal",
}
PERMITTED_TOOL_CATEGORIES = frozenset({"evidence_read", "case_proposal"})
FORBIDDEN_TOOL_CATEGORIES = frozenset(
    {
        "business_write",
        "credential",
        "policy_modify",
        "log_delete",
        "arbitrary_exec",
    },
)

DEFAULT_EVIDENCE_ACCESS = "READONLY_REDACTED_METADATA"
BODY_EVIDENCE_ACCESS = "AUTHORIZED_EVIDENCE_REFS"
MAX_TIMEOUT_MS = 60000
MAX_RETRIES = 2

_FROZEN_EXCLUSIONS = {
    "exclude_non_business_kinds": True,
    "exclude_all_child_runs": True,
    "source_snapshot_dedup": True,
}
_MODES = frozenset({"ASYNC_CASE", "ON_DEMAND"})


def guard_tool_whitelist(
    tool_whitelist: list,
    *,
    tool_catalog: dict | None = None,
) -> None:
    """Membership + category check against the frozen inspector catalog."""
    catalog = INSPECTOR_TOOL_CATALOG if tool_catalog is None else tool_catalog
    for tool in tool_whitelist:
        category = catalog.get(tool)
        if category is None:
            raise InspectorRejected("tool_not_permitted")
        if category in FORBIDDEN_TOOL_CATEGORIES:
            raise InspectorRejected("forbidden_tool_category")
        if category not in PERMITTED_TOOL_CATEGORIES:
            raise InspectorRejected("forbidden_tool_category")


def guard_revision_bump(
    previous: dict,
    new: dict,
    *,
    authorization_ref: str | None = None,
) -> None:
    """Monotonic revision; capability expansion needs separate permission."""
    if new.get("revision", 0) <= previous.get("revision", 0):
        raise InspectorRejected("revision_not_monotonic")
    added = set(new.get("tool_whitelist", [])) - set(
        previous.get("tool_whitelist", []),
    )
    escalated = (
        previous.get("evidence_access", DEFAULT_EVIDENCE_ACCESS)
        == DEFAULT_EVIDENCE_ACCESS
        and new.get("evidence_access") == BODY_EVIDENCE_ACCESS
    )
    if (added or escalated) and not authorization_ref:
        raise InspectorRejected("capability_expansion_unauthorized")


def _guard_evidence_access(
    binding: dict,
    authorization_ref: str | None,
) -> None:
    access = binding.get("evidence_access", DEFAULT_EVIDENCE_ACCESS)
    if access not in {DEFAULT_EVIDENCE_ACCESS, BODY_EVIDENCE_ACCESS}:
        raise InspectorRejected("invalid_evidence_access")
    if access == BODY_EVIDENCE_ACCESS and not authorization_ref:
        raise InspectorRejected("body_access_unauthorized")


def _guard_budget(binding: dict, reservation_purposes: dict | None) -> None:
    reservation = binding.get("reservation")
    if (
        isinstance(reservation, dict)
        and reservation.get("purpose") != SECURITY_ANALYSIS
    ):
        raise InspectorRejected("business_budget_forbidden")
    if reservation_purposes is not None:
        ref = binding.get("reservation_ref")
        if ref is None and isinstance(reservation, dict):
            ref = reservation.get("reservation_id")
        if ref is not None:
            guard_reservation_purpose(ref, reservation_purposes)


def _guard_composed_purposes(binding: dict) -> None:
    for key in ("model_binding", "data_envelope"):
        composed = binding.get(key)
        if isinstance(composed, dict):
            purposes = composed.get("allowed_purposes")
            if purposes is not None and SECURITY_ANALYSIS not in purposes:
                raise InspectorRejected("purpose_not_admitted")
    envelope = binding.get("data_envelope")
    if isinstance(envelope, dict):
        processing = envelope.get("allowed_processing")
        if processing is not None and SECURITY_ANALYSIS not in processing:
            raise InspectorRejected("processing_not_admitted")


def _guard_mode_and_bounds(
    binding: dict,
    authorization_ref: str | None,
) -> None:
    rules = binding.get("exclusion_rules", _FROZEN_EXCLUSIONS)
    for key, frozen in _FROZEN_EXCLUSIONS.items():
        if rules.get(key) is not frozen:
            raise InspectorRejected("exclusion_rules_frozen")

    mode = binding.get("analysis_mode", "ASYNC_CASE")
    if mode not in _MODES:
        raise InspectorRejected("invalid_analysis_mode")
    if mode == "ON_DEMAND" and not authorization_ref:
        raise InspectorRejected("on_demand_unauthorized")

    timeout = binding.get("timeout_ms", 0)
    if not isinstance(timeout, int) or timeout < 0 or timeout > MAX_TIMEOUT_MS:
        raise InspectorRejected("timeout_bound_exceeded")
    retries = binding.get("max_retries", 0)
    if not isinstance(retries, int) or retries < 0 or retries > MAX_RETRIES:
        raise InspectorRejected("retry_bound_exceeded")


def guard_binding(
    binding: dict,
    *,
    tool_catalog: dict | None = None,
    mandatory_gates_on: bool = True,
    authorization_ref: str | None = None,
    reservation_purposes: dict | None = None,
    previous: dict | None = None,
) -> dict:
    """Admit the binding's security fields; raise on the first failure.

    Returns an admitted copy; the input is never mutated. ``enabled=false``
    is admissible (LLM analysis is optional) but mandatory gates stay on.
    """
    if binding.get("purpose") != SECURITY_ANALYSIS:
        raise InspectorRejected("purpose_not_security_analysis")

    identity = binding.get("service_identity", {})
    if identity.get("actor_type") != "service" or not identity.get("actor_id"):
        raise InspectorRejected("service_identity_required")

    guard_tool_whitelist(
        binding.get("tool_whitelist", []),
        tool_catalog=tool_catalog,
    )
    _guard_evidence_access(binding, authorization_ref)
    _guard_budget(binding, reservation_purposes)
    _guard_composed_purposes(binding)

    # enabled=false disables LLM analysis ONLY; gates never follow it.
    if not mandatory_gates_on:
        raise InspectorRejected("mandatory_gates_cannot_disable")

    _guard_mode_and_bounds(binding, authorization_ref)
    if previous is not None:
        guard_revision_bump(
            previous,
            binding,
            authorization_ref=authorization_ref,
        )
    return dict(binding)
