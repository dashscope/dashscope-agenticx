# -*- coding: utf-8 -*-
"""M8 BFF AuthorizationMatrix enforcement semantics (infra-independent).

The backend stays the authorization truth source; this module is the pure
evaluation the BFF performs before dispatch, mirroring the frozen M0-D
``AuthorizationMatrix``:

* tenant/workspace isolation is enforced; subject/service identity comes
  from trusted authentication only;
* resource/action are structured and purpose is part of every evaluation;
* approval duty separation: approver != requester, the approval binds the
  payload digest, object/version, side effects, validity and policy — it is
  NOT a universal permission and never expands the ACL;
* export/investigation/disposition/body_read/policy_change/
  reconciliation_read/recovery_signout/credential_rotation are independent
  capabilities: an administrator holds none of them by default;
* denial policy: non-sensitive message, no cross-tenant details, no body
  content, ``details_ref`` authorized separately, and a uniform existence
  oracle (a foreign object and a missing object deny identically).

No IO: no IdP call, no database driver, no HTTP server.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from functools import partial

from ..assets.contribution import scan_sensitive
from ..repositories.base import _now
from .dto import ErrorModel, WebRejected
from .navigation import ACTIVE_ROLES, AUDITOR_ROLES, READ_ACTIONS

INDEPENDENT_CAPABILITIES = frozenset(
    {
        "export",
        "investigation",
        "disposition",
        "body_read",
        "policy_change",
        "reconciliation_read",
        "recovery_signout",
        "credential_rotation",
    },
)
_SCOPE_FIELDS = ("deployment_id", "tenant_id", "workspace_id")
_UNIFORM_REASON = "denied"
_NON_SENSITIVE_REASONS = frozenset(
    {
        _UNIFORM_REASON,
        "scope_not_authorized",
        "no_active_role",
        "subject_type_not_allowed",
        "service_identity_required",
        "action_not_declared",
        "purpose_not_allowed",
        "capability_required",
        "role_read_only",
        "approval_required",
        "approval_revoked",
        "approver_is_requester",
        "approval_payload_mismatch",
        "approval_object_mismatch",
        "approval_side_effects_mismatch",
        "approval_policy_mismatch",
        "approval_expired",
        "no_details_ref",
    },
)
_DENIAL_MESSAGES = {
    _UNIFORM_REASON: "Not available in this scope.",
    "scope_not_authorized": "Not available in this scope.",
    "no_active_role": "No active role in this workspace.",
    "subject_type_not_allowed": "This caller kind cannot use the action.",
    "service_identity_required": "A trusted service identity is required.",
    "action_not_declared": "The action is not declared for this resource.",
    "purpose_not_allowed": "The purpose is not allowed for this action.",
    "capability_required": "An independent capability is required.",
    "role_read_only": "This role is read-only.",
    "approval_required": "A separate approval is required.",
    "approval_revoked": "The approval is no longer valid.",
    "approver_is_requester": "Approver and requester must differ.",
    "approval_payload_mismatch": "The approval binds other parameters.",
    "approval_object_mismatch": "The approval binds another object.",
    "approval_side_effects_mismatch": "The approval binds other effects.",
    "approval_policy_mismatch": "The approval binds another policy.",
    "approval_expired": "The approval has expired.",
    "no_details_ref": "No detail reference was requested.",
}
APPEAL_ENTRY = "ui://appeal"


@dataclass(frozen=True)
class Approval:
    """One approval fact: binds payload/object/effects/validity/policy."""

    approval_id: str
    approver_id: str
    requester_id: str
    payload_digest: str
    object_ref: str
    object_version: int
    side_effects: tuple[str, ...]
    policy_ref: str
    policy_revision: int
    expires_at: str | None = None
    revoked: bool = False


@dataclass(frozen=True)
class ActionContext:
    """The structured action being evaluated (references only, no body)."""

    resource: str
    action: str
    purpose: str
    scope: dict
    payload_digest: str | None = None
    object_ref: str | None = None
    object_version: int | None = None
    side_effects: tuple[str, ...] = ()
    policy_ref: str | None = None
    policy_revision: int | None = None
    approval: Approval | None = None
    approval_required: bool = False
    details_ref: str | None = None
    object_found: bool = True
    requester_id: str | None = None
    now: str | None = None


@dataclass(frozen=True)
class AuthorizationDecision:
    """Allow/deny with a NON-SENSITIVE reason and a separate details ref."""

    allowed: bool
    reason: str
    http_status: int
    details_ref: str | None = None
    obligations: tuple[str, ...] = ()
    appeal_entry: str | None = None

    @property
    def denied(self) -> bool:
        return not self.allowed


def _scope_key(scope: dict) -> tuple:
    return tuple(scope.get(field) for field in _SCOPE_FIELDS)


def _principal_scope(principal: dict) -> dict:
    return {field: principal.get(field) for field in _SCOPE_FIELDS}


def _timestamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc,
    )


def _deny(
    reason: str,
    matrix: dict,
    *,
    http_status: int = 403,
) -> AuthorizationDecision:
    if reason not in _NON_SENSITIVE_REASONS:
        raise WebRejected("sensitive_denial_reason")
    uniform = matrix["denial_policy"]["existence_oracle"] == "uniform_denial"
    return AuthorizationDecision(
        allowed=False,
        reason=reason,
        http_status=http_status,
        obligations=("audit_log",),
        appeal_entry=APPEAL_ENTRY if not uniform else None,
    )


def _uniform_denial(matrix: dict) -> AuthorizationDecision:
    """Same shape for a foreign object and a missing object (no oracle)."""
    reason = (
        _UNIFORM_REASON
        if matrix["denial_policy"]["existence_oracle"] == "uniform_denial"
        else "scope_not_authorized"
    )
    return _deny(reason, matrix)


def _guard_separation(
    approval: Approval,
    context: ActionContext,
    matrix: dict,
) -> AuthorizationDecision | None:
    """Duty separation: approver != requester, bound to THIS requester."""
    if approval.revoked:
        return _deny("approval_revoked", matrix)
    if not matrix["approval_separation"]["approver_cannot_be_requester"]:
        return None
    if approval.approver_id == approval.requester_id:
        return _deny("approver_is_requester", matrix)
    if (
        context.requester_id is not None
        and approval.requester_id != context.requester_id
    ):
        return _deny("approver_is_requester", matrix)
    return None


def _guard_binding(
    approval: Approval,
    context: ActionContext,
    matrix: dict,
) -> AuthorizationDecision | None:
    """The approval binds digest/object/version/effects/policy, not a role."""
    if not matrix["approval_separation"]["approval_binds_payload_digest"]:
        return None
    bindings = (
        (
            approval.payload_digest,
            context.payload_digest,
            "approval_payload_mismatch",
        ),
        (approval.object_ref, context.object_ref, "approval_object_mismatch"),
        (
            approval.object_version,
            context.object_version,
            "approval_object_mismatch",
        ),
        (
            tuple(approval.side_effects),
            tuple(context.side_effects),
            "approval_side_effects_mismatch",
        ),
        (approval.policy_ref, context.policy_ref, "approval_policy_mismatch"),
        (
            approval.policy_revision,
            context.policy_revision,
            "approval_policy_mismatch",
        ),
    )
    for approved, actual, reason in bindings:
        if approved != actual:
            return _deny(reason, matrix)
    return None


def _guard_validity(
    approval: Approval,
    context: ActionContext,
    matrix: dict,
) -> AuthorizationDecision | None:
    """Validity window: an expired approval is never a permission."""
    if approval.expires_at is None:
        return None
    if _timestamp(context.now or _now()) > _timestamp(approval.expires_at):
        return _deny("approval_expired", matrix)
    return None


def _approval_denial(
    approval: Approval,
    context: ActionContext,
    matrix: dict,
) -> AuthorizationDecision | None:
    for guard in (_guard_separation, _guard_binding, _guard_validity):
        denial = guard(approval, context, matrix)
        if denial is not None:
            return denial
    return None


def _guard_scope(
    principal: dict,
    matrix: dict,
    context: ActionContext,
) -> AuthorizationDecision | None:
    """Isolation + trusted subject/service identity (uniform denial)."""
    if not matrix.get("tenant_workspace_enforced"):
        return _uniform_denial(matrix)
    if _scope_key(context.scope) != _scope_key(_principal_scope(principal)):
        return _uniform_denial(matrix)
    if not context.object_found:
        return _uniform_denial(matrix)
    actor_type = principal.get("actor_type")
    if actor_type not in matrix["allowed_subject_types"]:
        return _deny("subject_type_not_allowed", matrix)
    if actor_type == "service" and (
        not matrix.get("service_identity_ref")
        or not principal.get("service_identity_ref")
    ):
        return _deny("service_identity_required", matrix)
    return None


def _guard_action(
    principal: dict,
    matrix: dict,
    context: ActionContext,
) -> AuthorizationDecision | None:
    """Structured resource/action, purpose, role and independent caps."""
    if (
        context.resource != matrix["resource"]
        or context.action != matrix["action"]
    ):
        return _deny("action_not_declared", matrix)
    if context.purpose not in matrix["purposes"]:
        return _deny("purpose_not_allowed", matrix)
    roles = set(principal.get("roles", [])) & ACTIVE_ROLES
    if not roles:
        return _deny("no_active_role", matrix)
    required = set(matrix["independent_capabilities"])
    if not required <= INDEPENDENT_CAPABILITIES:
        raise WebRejected("unknown_independent_capability")
    if not required <= set(principal.get("capabilities", [])):
        return _deny("capability_required", matrix)
    if context.action not in READ_ACTIONS and roles <= AUDITOR_ROLES:
        return _deny("role_read_only", matrix)
    return None


def _guard_approval(
    matrix: dict,
    context: ActionContext,
) -> AuthorizationDecision | None:
    if context.approval_required and context.approval is None:
        return _deny("approval_required", matrix)
    if context.approval is None:
        return None
    if matrix["approval_separation"]["approval_expands_acl"]:
        raise WebRejected("approval_expands_acl_forbidden")
    return _approval_denial(context.approval, context, matrix)


def authorize(
    principal: dict,
    interface: dict,
    context: ActionContext,
) -> AuthorizationDecision:
    """Evaluate the frozen matrix; fail-closed, non-sensitive denial.

    Guards run in order and stop at the first denial: scope/identity first
    (uniform existence oracle), then action/purpose/capabilities, and the
    approval LAST — an approval can never expand the ACL.
    """
    matrix = interface["authorization"]
    guards = (
        partial(_guard_scope, principal, matrix, context),
        partial(_guard_action, principal, matrix, context),
        partial(_guard_approval, matrix, context),
    )
    for guard in guards:
        denial = guard()
        if denial is not None:
            return denial
    return AuthorizationDecision(
        allowed=True,
        reason="ok",
        http_status=200,
        obligations=("audit_log",),
    )


def authorize_details_ref(
    principal: dict,
    details_interface: dict,
    *,
    scope: dict,
    purpose: str = "business",
    details_ref: str,
) -> AuthorizationDecision:
    """SEPARATE evaluation for a details ref (never implied by the denial)."""
    context = ActionContext(
        resource=details_interface["authorization"]["resource"],
        action=details_interface["authorization"]["action"],
        purpose=purpose,
        scope=scope,
        details_ref=details_ref,
    )
    decision = authorize(principal, details_interface, context)
    if decision.allowed:
        return replace(decision, details_ref=details_ref)
    return replace(decision, details_ref=None)


def guard_non_sensitive(message: str) -> None:
    """A denial message must carry no credential/body/internal detail."""
    if scan_sensitive(message):
        raise WebRejected("sensitive_denial_message")


def denial_message(reason: str) -> str:
    """The fixed non-sensitive message for a denial reason code."""
    if reason not in _DENIAL_MESSAGES:
        raise WebRejected("sensitive_denial_reason")
    return _DENIAL_MESSAGES[reason]


def denial_error(
    decision: AuthorizationDecision,
    correlation_id: str,
    *,
    details_authorized: bool = False,
) -> ErrorModel:
    """Build the unified ErrorModel for a denial (no body, no foreign detail).

    ``details_ref`` is attached only when a SEPARATE authorization allowed
    it; the message itself never carries detail content.
    """
    if decision.allowed:
        raise WebRejected("not_a_denial")
    message = denial_message(decision.reason)
    guard_non_sensitive(message)
    return ErrorModel(
        code=decision.reason,
        http_status=decision.http_status,
        message=message,
        retryable=False,
        correlation_id=correlation_id,
        details_ref=decision.details_ref if details_authorized else None,
    )
