# -*- coding: utf-8 -*-
"""M8 BFF AuthorizationMatrix enforcement: scope, structured action/purpose,
approval duty separation + payload binding (never an ACL expansion),
independent capabilities, and a non-sensitive uniform denial policy."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from dashscope_agenticx_platform.web import (
    ActionContext,
    Approval,
    WebRejected,
    authorize,
    authorize_details_ref,
    content_digest,
    denial_error,
    denial_message,
    guard_non_sensitive,
)

_NOW = "2026-01-01T00:00:00Z"
_PAYLOAD = {"task": "demo", "expert_id": "expert-1"}
_DIGEST = content_digest(_PAYLOAD)
_SIDE_EFFECTS = ("task_created",)


@pytest.fixture
def action(scope):
    return ActionContext(
        resource="task",
        action="create",
        purpose="business",
        scope=dict(scope),
        payload_digest=_DIGEST,
        object_ref="obj://tasks/1",
        object_version=1,
        side_effects=_SIDE_EFFECTS,
        policy_ref="policy-1",
        policy_revision=1,
        requester_id="user-1",
        now=_NOW,
    )


@pytest.fixture
def make_approval():
    def _make(**overrides) -> Approval:
        base = {
            "approval_id": "apr-1",
            "approver_id": "approver-1",
            "requester_id": "user-1",
            "payload_digest": _DIGEST,
            "object_ref": "obj://tasks/1",
            "object_version": 1,
            "side_effects": _SIDE_EFFECTS,
            "policy_ref": "policy-1",
            "policy_revision": 1,
            "expires_at": "2026-12-31T00:00:00Z",
            "revoked": False,
        }
        base.update(overrides)
        return Approval(**base)

    return _make


def test_member_own_scope_command_is_allowed(
    principal,
    command_interface,
    action,
):
    decision = authorize(principal, command_interface, action)
    assert decision.allowed
    assert decision.reason == "ok"
    assert decision.http_status == 200
    assert "audit_log" in decision.obligations


def test_cross_tenant_and_missing_object_deny_identically(
    principal,
    command_interface,
    action,
    other_scope,
):
    foreign = authorize(
        principal,
        command_interface,
        replace(action, scope=dict(other_scope)),
    )
    missing = authorize(
        principal,
        command_interface,
        replace(action, object_found=False),
    )
    assert foreign.denied
    assert (foreign.reason, foreign.http_status) == (
        missing.reason,
        missing.http_status,
    )
    assert foreign.reason == "denied"
    assert foreign.details_ref is None
    error = denial_error(foreign, "corr-1")
    assert other_scope["tenant_id"] not in error.message
    assert error.http_status == 403


def test_cross_workspace_is_denied(
    principal,
    command_interface,
    action,
    scope,
):
    decision = authorize(
        principal,
        command_interface,
        replace(action, scope={**scope, "workspace_id": "ws-9"}),
    )
    assert decision.denied
    assert decision.reason == "denied"


def test_non_sensitive_reason_policy_offers_an_appeal_entry(
    principal,
    command_interface,
    action,
    other_scope,
):
    interface = copy.deepcopy(command_interface)
    policy = interface["authorization"]["denial_policy"]
    policy["existence_oracle"] = "non_sensitive_reason"
    decision = authorize(
        principal,
        interface,
        replace(action, scope=dict(other_scope)),
    )
    assert decision.denied
    assert decision.reason == "scope_not_authorized"
    assert decision.appeal_entry == "ui://appeal"
    assert other_scope["tenant_id"] not in denial_message(decision.reason)


def test_unenforced_tenant_isolation_fails_closed(
    principal,
    command_interface,
    action,
):
    interface = copy.deepcopy(command_interface)
    interface["authorization"]["tenant_workspace_enforced"] = False
    assert authorize(principal, interface, action).denied


def test_purpose_is_part_of_every_evaluation(
    principal,
    command_interface,
    action,
):
    decision = authorize(
        principal,
        command_interface,
        replace(action, purpose="diagnostic"),
    )
    assert decision.reason == "purpose_not_allowed"


@pytest.mark.parametrize(
    "overrides",
    [{"action": "delete"}, {"resource": "security_case"}],
)
def test_structured_resource_action_must_match(
    principal,
    command_interface,
    action,
    overrides,
):
    decision = authorize(
        principal,
        command_interface,
        replace(action, **overrides),
    )
    assert decision.reason == "action_not_declared"


def test_admin_without_capability_is_denied_body_read(
    admin_principal,
    frozen_interface,
    action,
):
    interface = frozen_interface("API-D", "download_artifact")
    context = replace(
        action,
        resource="artifact",
        action="download",
    )
    assert authorize(admin_principal, interface, context).reason == (
        "capability_required"
    )
    entitled = {
        **admin_principal,
        "capabilities": ["body_read"],
    }
    assert authorize(entitled, interface, context).allowed


def test_auditor_is_read_only(
    make_principal,
    command_interface,
    list_interface,
    action,
):
    auditor = make_principal(roles=("VIEWER",))
    assert authorize(auditor, command_interface, action).reason == (
        "role_read_only"
    )
    read = replace(action, action="read")
    assert authorize(auditor, list_interface, read).allowed


def test_no_active_role_is_denied(make_principal, command_interface, action):
    principal = make_principal(roles=())
    assert authorize(principal, command_interface, action).reason == (
        "no_active_role"
    )


def test_service_identity_is_required_for_service_calls(
    make_principal,
    command_interface,
    action,
):
    interface = copy.deepcopy(command_interface)
    interface["authorization"]["service_identity_ref"] = None
    service = make_principal(actor_type="service")
    assert authorize(service, interface, action).reason == (
        "service_identity_required"
    )
    unidentified = make_principal(
        actor_type="service",
        service_identity_ref="",
    )
    assert authorize(unidentified, command_interface, action).reason == (
        "service_identity_required"
    )


def test_human_cannot_use_a_service_only_interface(
    principal,
    frozen_interface,
    action,
):
    interface = frozen_interface("API-C", "get_reconciliation_status")
    context = replace(
        action,
        resource="operation",
        action="reconcile_read",
        purpose="maintenance",
    )
    assert authorize(principal, interface, context).reason == (
        "subject_type_not_allowed"
    )


def test_missing_required_approval_is_denied(
    principal,
    command_interface,
    action,
):
    decision = authorize(
        principal,
        command_interface,
        replace(action, approval_required=True),
    )
    assert decision.reason == "approval_required"


def test_approver_cannot_be_requester(
    principal,
    command_interface,
    action,
    make_approval,
):
    approval = make_approval(approver_id="user-1")
    decision = authorize(
        principal,
        command_interface,
        replace(action, approval=approval),
    )
    assert decision.reason == "approver_is_requester"


def test_approval_must_bind_the_actual_requester(
    principal,
    command_interface,
    action,
    make_approval,
):
    approval = make_approval(requester_id="someone-else")
    decision = authorize(
        principal,
        command_interface,
        replace(action, approval=approval),
    )
    assert decision.reason == "approver_is_requester"


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        (
            {"payload_digest": content_digest({"other": 1})},
            "approval_payload_mismatch",
        ),
        ({"object_version": 2}, "approval_object_mismatch"),
        ({"object_ref": "obj://tasks/2"}, "approval_object_mismatch"),
        (
            {"side_effects": ("task_created", "email_sent")},
            "approval_side_effects_mismatch",
        ),
        ({"policy_revision": 2}, "approval_policy_mismatch"),
        ({"policy_ref": "policy-2"}, "approval_policy_mismatch"),
        ({"expires_at": "2025-12-31T00:00:00Z"}, "approval_expired"),
        ({"revoked": True}, "approval_revoked"),
    ],
)
def test_approval_binds_payload_object_effects_policy_validity(
    principal,
    command_interface,
    action,
    make_approval,
    overrides,
    reason,
):
    decision = authorize(
        principal,
        command_interface,
        replace(action, approval=make_approval(**overrides)),
    )
    assert decision.denied
    assert decision.reason == reason


def test_valid_approval_allows_the_bound_action(
    principal,
    command_interface,
    action,
    make_approval,
):
    decision = authorize(
        principal,
        command_interface,
        replace(action, approval=make_approval(), approval_required=True),
    )
    assert decision.allowed


def test_approval_never_expands_acl_scope(
    principal,
    command_interface,
    action,
    make_approval,
    other_scope,
):
    decision = authorize(
        principal,
        command_interface,
        replace(
            action,
            scope=dict(other_scope),
            approval=make_approval(),
            approval_required=True,
        ),
    )
    assert decision.denied
    assert decision.reason == "denied"


def test_approval_never_expands_acl_capability(
    admin_principal,
    frozen_interface,
    action,
    make_approval,
):
    interface = frozen_interface("API-D", "download_artifact")
    context = replace(
        action,
        resource="artifact",
        action="download",
        approval=make_approval(),
        approval_required=True,
    )
    assert authorize(admin_principal, interface, context).reason == (
        "capability_required"
    )


def test_approval_never_expands_acl_purpose(
    principal,
    command_interface,
    action,
    make_approval,
):
    decision = authorize(
        principal,
        command_interface,
        replace(
            action,
            purpose="diagnostic",
            approval=make_approval(),
        ),
    )
    assert decision.reason == "purpose_not_allowed"


def test_matrix_claiming_acl_expansion_is_rejected(
    principal,
    command_interface,
    action,
    make_approval,
):
    interface = copy.deepcopy(command_interface)
    interface["authorization"]["approval_separation"][
        "approval_expands_acl"
    ] = True
    with pytest.raises(WebRejected) as exc:
        authorize(
            principal,
            interface,
            replace(action, approval=make_approval()),
        )
    assert exc.value.reason == "approval_expands_acl_forbidden"


def test_unknown_independent_capability_is_rejected(
    principal,
    command_interface,
    action,
):
    interface = copy.deepcopy(command_interface)
    interface["authorization"]["independent_capabilities"] = ["superuser"]
    with pytest.raises(WebRejected) as exc:
        authorize(principal, interface, action)
    assert exc.value.reason == "unknown_independent_capability"


def test_denial_error_is_non_sensitive_and_details_are_separate(
    principal,
    command_interface,
    action,
    other_scope,
):
    decision = authorize(
        principal,
        command_interface,
        replace(action, scope=dict(other_scope), details_ref="obj://d/1"),
    )
    error = denial_error(decision, "corr-1")
    assert error.details_ref is None
    assert error.retryable is False
    assert error.code == decision.reason
    with_details = replace(decision, details_ref="obj://details/1")
    assert denial_error(with_details, "corr-1").details_ref is None
    authorized = denial_error(
        with_details,
        "corr-1",
        details_authorized=True,
    )
    assert authorized.details_ref == "obj://details/1"
    assert authorized.message == error.message
    guard_non_sensitive(error.message)


def test_details_ref_is_authorized_separately(
    principal,
    list_interface,
    scope,
    other_scope,
):
    denied = authorize_details_ref(
        principal,
        list_interface,
        scope=other_scope,
        details_ref="obj://details/1",
    )
    assert denied.denied
    assert denied.details_ref is None
    allowed = authorize_details_ref(
        principal,
        list_interface,
        scope=scope,
        details_ref="obj://details/1",
    )
    assert allowed.allowed
    assert allowed.details_ref == "obj://details/1"


def test_sensitive_denial_message_is_rejected():
    with pytest.raises(WebRejected) as exc:
        guard_non_sensitive("upstream key sk-0123456789abcdef0123 leaked")
    assert exc.value.reason == "sensitive_denial_message"
    with pytest.raises(WebRejected):
        denial_message("tenant_t2_object_exists")


def test_denial_error_requires_a_denial(principal, command_interface, action):
    decision = authorize(principal, command_interface, action)
    with pytest.raises(WebRejected) as exc:
        denial_error(decision, "corr-1")
    assert exc.value.reason == "not_a_denial"
