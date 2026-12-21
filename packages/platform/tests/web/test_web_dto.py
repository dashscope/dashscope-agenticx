# -*- coding: utf-8 -*-
"""M8 API-A DTOs: frozen field sets, drift-free round-trip, cursor pagination
and the execution_state vs diagnostic/learning authorization distinction."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.web import (
    ActorRef,
    CursorPage,
    ErrorModel,
    IdempotencyKey,
    PublicState,
    Scope,
    WebRejected,
    content_digest,
    core_def_errors,
    validate_page_request,
)
from dashscope_agenticx_platform.web.dto import (
    core_def_properties,
    core_def_schema,
)


@pytest.mark.parametrize(
    ("dto", "def_name"),
    [
        (ErrorModel, "ErrorModel"),
        (IdempotencyKey, "IdempotencyKey"),
        (ActorRef, "ActorRef"),
        (Scope, "Scope"),
    ],
)
def test_dto_field_set_matches_frozen_core_def(dto, def_name):
    from dataclasses import fields

    assert {f.name for f in fields(dto)} == core_def_properties(def_name)


def test_error_model_roundtrip_has_no_drift(make_error):
    original = make_error(details_ref="obj://details/1", retry_after_seconds=5)
    restored = ErrorModel.from_dict(original).to_dict()
    assert restored == original
    assert not core_def_errors("ErrorModel", restored)


def test_error_model_minimal_input_canonicalizes(make_error):
    minimal = {
        k: v
        for k, v in make_error().items()
        if k
        in {"code", "http_status", "message", "retryable", "correlation_id"}
    }
    restored = ErrorModel.from_dict(minimal).to_dict()
    assert not core_def_errors("ErrorModel", restored)
    assert restored["details_ref"] is None
    assert ErrorModel.from_dict(restored).to_dict() == restored


def test_error_model_rejects_unknown_fields(make_error):
    with pytest.raises(WebRejected) as exc:
        ErrorModel.from_dict(make_error(token="smuggled"))
    assert exc.value.reason == "unknown_error_fields"


@pytest.mark.parametrize("status", [200, 302, 600])
def test_error_model_rejects_non_error_status(make_error, status):
    with pytest.raises(WebRejected) as exc:
        ErrorModel.from_dict(make_error(http_status=status))
    assert exc.value.reason == "error_model_invalid"


def test_error_model_schema_is_the_frozen_ref():
    schema = core_def_schema("ErrorModel")
    assert schema["$ref"] == "#/$defs/ErrorModel"
    assert "retry_condition" not in schema["$defs"]["ErrorModel"]["properties"]


def test_idempotency_key_roundtrip(make_key):
    original = make_key(expires_at="2026-01-02T00:00:00Z")
    restored = IdempotencyKey.from_dict(original).to_dict()
    assert restored == original
    assert not core_def_errors("IdempotencyKey", restored)


def test_idempotency_key_requires_sha256_digest(make_key):
    with pytest.raises(WebRejected) as exc:
        IdempotencyKey.from_dict(
            make_key(payload={"a": 1}) | {"payload_digest": "md5:x"},
        )
    assert exc.value.reason == "idempotency_key_invalid"


def test_idempotency_key_expiry_is_optional_never_null(make_key):
    minimal = make_key()
    key = IdempotencyKey.from_dict(minimal)
    assert key.to_dict() == minimal
    assert "expires_at" not in key.to_dict()
    assert not core_def_errors("IdempotencyKey", key.to_dict())
    with pytest.raises(WebRejected) as exc:
        IdempotencyKey.from_dict({**minimal, "expires_at": None})
    assert exc.value.reason == "idempotency_key_invalid"


def test_actor_ref_keeps_execution_identity_separate(make_actor):
    original = make_actor(
        actor_id="user-1",
        actor_type="human",
        execution_identity="worker-7",
    )
    actor = ActorRef.from_dict(original)
    assert actor.to_dict() == original
    assert actor.actor_id == "user-1"
    assert actor.execution_identity == "worker-7"


def test_actor_ref_rejects_unknown_actor_type(make_actor):
    with pytest.raises(WebRejected):
        ActorRef.from_dict(make_actor(actor_type="browser"))


def test_scope_roundtrip_and_missing_tenant(scope):
    assert Scope.from_dict(scope).to_dict() == scope
    with pytest.raises(WebRejected) as exc:
        Scope.from_dict({**scope, "tenant_id": ""})
    assert exc.value.reason == "scope_invalid"


def test_cursor_page_roundtrip():
    original = {
        "items": [{"record_id": "r-1"}, {"record_id": "r-2"}],
        "next_cursor": "cur-2",
        "has_more": True,
        "page_size": 2,
    }
    page = CursorPage.from_dict(original)
    assert page.to_dict() == original
    assert len(page.items) == 2


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"has_more": True, "next_cursor": None}, "has_more_without_cursor"),
        ({"has_more": False, "next_cursor": "cur"}, "cursor_without_has_more"),
        ({"page_size": 0}, "page_size_invalid"),
    ],
)
def test_cursor_page_rejects_inconsistent_continuation(overrides, reason):
    base = {
        "items": [],
        "next_cursor": None,
        "has_more": False,
        "page_size": 10,
    }
    with pytest.raises(WebRejected) as exc:
        CursorPage.from_dict({**base, **overrides})
    assert exc.value.reason == reason


def test_page_request_accepts_declared_sort_and_filters(list_interface):
    pagination = list_interface["pagination"]
    request = {
        "cursor": "cur-1",
        "page_size": 50,
        "sort": [{"field": "created_at", "direction": "desc"}],
        "filters": [{"field": "state", "operator": "in"}],
    }
    assert validate_page_request(pagination, request).valid


@pytest.mark.parametrize(
    ("page_request", "reason"),
    [
        ({"page_size": 101}, "page_size_out_of_range"),
        ({"page_size": 0}, "page_size_out_of_range"),
        ({"page_size": "10"}, "page_size_invalid"),
        (
            {"sort": [{"field": "created_at", "direction": "asc"}]},
            "sort_not_declared",
        ),
        (
            {"sort": [{"field": "secret", "direction": "desc"}]},
            "sort_not_declared",
        ),
        (
            {"filters": [{"field": "state", "operator": "contains"}]},
            "filter_not_declared",
        ),
        (
            {"filters": [{"field": "body", "operator": "eq"}]},
            "filter_not_declared",
        ),
        ({"unknown": 1}, "unknown_page_field"),
    ],
)
def test_page_request_rejects_undeclared_fields(
    list_interface,
    page_request,
    reason,
):
    validation = validate_page_request(
        list_interface["pagination"],
        page_request,
    )
    assert not validation.valid
    assert validation.reason == reason


def test_cursor_rejected_when_not_declared(list_interface):
    pagination = {**list_interface["pagination"], "cursor_based": False}
    validation = validate_page_request(pagination, {"cursor": "cur-1"})
    assert validation.reason == "cursor_not_declared"


@pytest.mark.parametrize(
    "execution_state",
    ["EXECUTED", "ACCEPTED", "EXECUTING", "FAILED"],
)
def test_unverified_is_never_success(execution_state):
    state = PublicState(
        record_id="r-1",
        execution_state=execution_state,
        verification="UNVERIFIED",
        usage_state="known",
    )
    assert not state.success
    assert state.visible(frozenset())["success"] is False


def test_verified_execution_is_success():
    state = PublicState(
        record_id="r-1",
        execution_state="ACCEPTED",
        verification="PASS",
        usage_state="known",
    )
    assert state.success


def test_public_state_roundtrip():
    original = {
        "record_id": "r-1",
        "execution_state": "EXECUTED",
        "verification": "PASS",
        "usage_state": "unknown",
        "diagnostic_ref": "obj://diag/1",
        "learning_ref": "obj://learn/1",
        "reconciliation_ref": "obj://recon/1",
    }
    assert PublicState.from_dict(original).to_dict() == original


def test_public_state_withholds_gated_content_without_capability():
    state = PublicState(
        record_id="r-1",
        execution_state="EXECUTED",
        verification="PASS",
        usage_state="known",
        diagnostic_ref="obj://diag/1",
        learning_ref="obj://learn/1",
        reconciliation_ref="obj://recon/1",
    )
    visible = state.visible(frozenset())
    assert visible["execution_state"] == "EXECUTED"
    assert "diagnostic_ref" not in visible
    assert "learning_ref" not in visible
    assert "reconciliation_ref" not in visible
    assert visible["withheld"] == [
        "diagnostic",
        "learning",
        "reconciliation",
    ]


def test_public_state_releases_content_per_independent_capability():
    state = PublicState(
        record_id="r-1",
        execution_state="EXECUTED",
        verification="PASS",
        usage_state="known",
        diagnostic_ref="obj://diag/1",
        learning_ref="obj://learn/1",
        reconciliation_ref="obj://recon/1",
    )
    visible = state.visible(frozenset({"investigation"}))
    assert visible["diagnostic_ref"] == "obj://diag/1"
    assert "learning_ref" not in visible
    assert "reconciliation_ref" not in visible
    everything = state.visible(
        frozenset({"investigation", "body_read", "reconciliation_read"}),
    )
    assert not everything["withheld"]
    assert everything["learning_ref"] == "obj://learn/1"


def test_admin_role_alone_does_not_unlock_content():
    state = PublicState(
        record_id="r-1",
        execution_state="EXECUTED",
        verification="PASS",
        usage_state="known",
        learning_ref="obj://learn/1",
    )
    assert "learning_ref" not in state.visible(frozenset({"admin"}))


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"execution_state": "SUCCESS"}, "invalid_execution_state"),
        ({"verification": "MODEL_CLAIMED"}, "invalid_verification_state"),
        ({"usage_state": "hidden"}, "invalid_usage_state"),
    ],
)
def test_public_state_rejects_invented_states(overrides, reason):
    base = {
        "record_id": "r-1",
        "execution_state": "EXECUTED",
        "verification": "PASS",
        "usage_state": "known",
    }
    with pytest.raises(WebRejected) as exc:
        PublicState.from_dict({**base, **overrides})
    assert exc.value.reason == reason


def test_content_digest_is_canonical_and_domain_separating():
    assert content_digest({"a": 1, "b": 2}) == content_digest({"b": 2, "a": 1})
    assert content_digest({"a": 1}) != content_digest({"a": 2})
    assert content_digest({"a": 1}).startswith("sha256:")
