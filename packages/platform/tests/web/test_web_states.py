# -*- coding: utf-8 -*-
"""UI-C04: error/pagination/empty descriptors, UNVERIFIED is never success,
unknown usage / 暂记 / reconciliation responsibility are surfaced, and every
denial stays non-sensitive with separately authorized details."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.web import (
    ActionContext,
    CursorPage,
    PublicState,
    WebRejected,
    authorize,
    denied_state,
    empty_state,
    error_state,
    loading_state,
    page_state,
    record_state,
    responsibility_flags,
)

_SECRET = "sk-0123456789abcdef0123"


@pytest.fixture
def public_state():
    def _make(**overrides) -> PublicState:
        base = {
            "record_id": "r-1",
            "execution_state": "EXECUTED",
            "verification": "PASS",
            "usage_state": "known",
        }
        base.update(overrides)
        return PublicState(**base)

    return _make


def test_loading_and_empty_are_first_class_states():
    loading = loading_state()
    assert loading.kind == "loading"
    assert not loading.success
    empty = empty_state()
    assert empty.kind == "empty"
    assert not empty.success
    assert empty.message


def test_unknown_empty_reason_is_rejected():
    with pytest.raises(WebRejected) as exc:
        empty_state("tenant_t2_has_records")
    assert exc.value.reason == "unknown_empty_reason"


def test_error_state_details_are_separately_authorized(make_error):
    error = make_error(details_ref="obj://details/1")
    hidden = error_state(error)
    assert hidden.kind == "error"
    assert hidden.details_ref is None
    shown = error_state(error, details_authorized=True)
    assert shown.details_ref == "obj://details/1"
    assert "error_details_authorized" in shown.surfaced


@pytest.mark.parametrize(
    ("status", "retryable", "condition", "expected"),
    [
        (503, True, None, False),
        (503, True, "no admission commit confirmed", True),
        (500, True, "", False),
        (429, True, None, True),
        (403, False, None, False),
    ],
)
def test_no_blanket_5xx_retry_affordance(
    make_error,
    status,
    retryable,
    condition,
    expected,
):
    state = error_state(
        make_error(http_status=status, retryable=retryable),
        retry_condition=condition,
    )
    assert state.retryable is expected
    assert not state.success


def test_error_state_message_is_non_sensitive(make_error):
    state = error_state(make_error(message=f"upstream {_SECRET} failed"))
    assert _SECRET not in state.message
    assert _SECRET not in str(state.to_dict())


def test_denied_state_is_non_sensitive_with_appeal_entry(
    principal,
    command_interface,
    other_scope,
):
    context = ActionContext(
        resource="task",
        action="create",
        purpose="business",
        scope=dict(other_scope),
    )
    decision = authorize(principal, command_interface, context)
    state = denied_state(decision)
    assert state.kind == "denied"
    assert not state.success
    assert not state.retryable
    assert state.appeal_entry == "ui://appeal"
    assert other_scope["tenant_id"] not in state.message
    assert state.details_ref is None
    assert "denial_non_sensitive" in state.surfaced
    assert state.message == "Not available in this scope."


def test_denied_state_rejects_an_allow_decision(
    principal,
    command_interface,
    scope,
):
    context = ActionContext(
        resource="task",
        action="create",
        purpose="business",
        scope=dict(scope),
    )
    decision = authorize(principal, command_interface, context)
    with pytest.raises(WebRejected) as exc:
        denied_state(decision)
    assert exc.value.reason == "not_a_denial"


@pytest.mark.parametrize(
    ("items", "has_more", "kind"),
    [
        ([], False, "empty"),
        ([{"record_id": "r-1"}], True, "partial"),
        ([{"record_id": "r-1"}], False, "complete"),
    ],
)
def test_page_state_descriptors(items, has_more, kind):
    page = CursorPage(
        items=tuple(items),
        next_cursor="cur-2" if has_more else None,
        has_more=has_more,
        page_size=10,
    )
    state = page_state(page)
    assert state.kind == kind
    assert state.has_more is has_more
    assert state.next_cursor == page.next_cursor
    assert not state.success


@pytest.mark.parametrize("execution_state", ["EXECUTED", "ACCEPTED"])
def test_unverified_never_renders_as_success(public_state, execution_state):
    state = record_state(
        public_state(
            execution_state=execution_state,
            verification="UNVERIFIED",
        ),
    )
    assert state.kind == "unverified"
    assert state.success is False
    assert "verification_unverified" in state.surfaced


def test_verified_execution_renders_success(public_state):
    state = record_state(public_state(execution_state="ACCEPTED"))
    assert state.kind == "success"
    assert state.success is True


@pytest.mark.parametrize(
    ("overrides", "kind"),
    [
        ({"verification": "FAIL"}, "failed"),
        ({"execution_state": "FAILED"}, "failed"),
        ({"execution_state": "BLOCKED_BY_AUTH"}, "blocked_by_auth"),
        ({"execution_state": "EXECUTING"}, "in_progress"),
        ({"execution_state": "NOT_EXECUTED"}, "in_progress"),
    ],
)
def test_record_state_kinds(public_state, overrides, kind):
    assert record_state(public_state(**overrides)).kind == kind


def test_unknown_and_pending_usage_are_surfaced(public_state):
    unknown = record_state(public_state(usage_state="unknown"))
    assert "usage_unknown" in unknown.surfaced
    pending = record_state(public_state(usage_state="pending"))
    assert "usage_pending" in pending.surfaced
    assert responsibility_flags(public_state(usage_state="pending")) == (
        "usage_pending",
    )


def test_success_does_not_hide_unknown_usage(public_state):
    state = record_state(
        public_state(execution_state="ACCEPTED", usage_state="unknown"),
    )
    assert state.success
    assert "usage_unknown" in state.surfaced


def test_reconciliation_responsibility_is_surfaced_even_when_withheld(
    public_state,
):
    state = record_state(
        public_state(reconciliation_ref="obj://recon/1"),
    )
    assert "reconciliation_required" in state.surfaced
    assert "reconciliation_authorization_required" in state.surfaced
    assert state.details_ref is None
    assert state.withheld == ("reconciliation",)


def test_gated_content_is_withheld_and_flagged(public_state):
    state = record_state(
        public_state(
            diagnostic_ref="obj://diag/1",
            learning_ref="obj://learn/1",
        ),
    )
    assert state.withheld == ("diagnostic", "learning")
    assert "diagnostic_authorization_required" in state.surfaced
    assert "learning_authorization_required" in state.surfaced
    assert "obj://diag/1" not in str(state.to_dict())


def test_authorized_reconciliation_detail_is_referenced(public_state):
    state = record_state(
        public_state(reconciliation_ref="obj://recon/1"),
        frozenset({"reconciliation_read"}),
    )
    assert state.details_ref == "obj://recon/1"
    assert not state.withheld
    assert "reconciliation_required" in state.surfaced
