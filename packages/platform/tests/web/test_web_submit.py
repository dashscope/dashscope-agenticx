# -*- coding: utf-8 -*-
"""UI-C05: caller-generated domain-scoped idempotency (TTL, 409 on payload
change, single-winner replay) and retry admission (RESUME_CONFIRMED /
READ_ONLY_REPLAN, no blanket-5xx / partial-write / identity-disaster retry)."""

# pylint: disable=redefined-outer-name,protected-access
from __future__ import annotations

import copy

import pytest

from dashscope_agenticx_platform.contracts.uow import InMemoryUnitOfWork
from dashscope_agenticx_platform.web import (
    IdempotencyLedger,
    WebRejected,
    catalog_retry_condition,
    content_digest,
    guard_retry,
    ledger_for_interface,
    validate_idempotency_rules,
    validate_retry_rules,
)

_NOW = "2026-01-01T00:00:00Z"
_LATER = "2026-01-03T00:00:00Z"
_DIGEST = content_digest({"task": "demo"})
_OTHER = content_digest({"task": "changed"})
_RESPONSE = {"task_id": "task-1", "state": "ADMITTED"}


async def _tx(scope, fn):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    result = fn(uow)
    await uow.commit()
    return result


@pytest.fixture
def ledger(store, scope, command_interface) -> IdempotencyLedger:
    return ledger_for_interface(store, scope, command_interface)


def test_ledger_rules_come_from_the_frozen_command(ledger, command_interface):
    assert ledger.rules == command_interface["idempotency"]
    assert ledger.domain == "task-create"
    assert validate_idempotency_rules(ledger.rules).valid


def test_non_command_interface_has_no_ledger(store, scope, list_interface):
    with pytest.raises(WebRejected) as exc:
        ledger_for_interface(store, scope, list_interface)
    assert exc.value.reason == "interface_not_a_command"


def test_command_without_idempotency_is_rejected(
    store,
    scope,
    command_interface,
):
    interface = copy.deepcopy(command_interface)
    interface["idempotency"] = None
    with pytest.raises(WebRejected) as exc:
        ledger_for_interface(store, scope, interface)
    assert exc.value.reason == "command_without_idempotency"


@pytest.mark.parametrize(
    "overrides",
    [
        {"generated_by": "server"},
        {"ttl_seconds": 0},
        {"same_key_different_payload": "dedup"},
        {"concurrent_same_key": "last_write_wins"},
        {"expired_key_behavior": "silent"},
        {"domain": ""},
    ],
)
def test_weakened_idempotency_rules_are_rejected(
    store,
    scope,
    command_interface,
    overrides,
):
    rules = {**command_interface["idempotency"], **overrides}
    assert not validate_idempotency_rules(rules).valid
    with pytest.raises(WebRejected) as exc:
        IdempotencyLedger(store, scope, rules)
    assert exc.value.reason == "idempotency_rules_invalid"


async def test_winner_commits_and_duplicate_replays(ledger, scope):
    outcome = await _tx(
        scope,
        lambda u: ledger.submit(
            u,
            "key-1",
            _DIGEST,
            response=_RESPONSE,
            now=_NOW,
        ),
    )
    assert outcome.status == "COMMITTED"
    assert outcome.http_status == 201
    assert outcome.winner
    replay = ledger.replay("key-1", _DIGEST, now=_NOW)
    assert replay.status == "REPLAYED"
    assert replay.http_status == 200
    assert not replay.winner
    assert replay.response == _RESPONSE


async def test_same_key_different_payload_conflicts_never_dedups(
    ledger,
    scope,
):
    await _tx(
        scope,
        lambda u: ledger.submit(u, "key-1", _DIGEST, now=_NOW),
    )
    conflict = ledger.submit(
        InMemoryUnitOfWork(),
        "key-1",
        _OTHER,
        now=_NOW,
    )
    assert conflict.status == "CONFLICT"
    assert conflict.http_status == 409
    assert conflict.reason == "idempotency_payload_conflict"
    assert not conflict.winner


async def test_concurrent_duplicates_have_a_single_winner(ledger, scope):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    first = ledger.submit(uow, "key-1", _DIGEST, response=_RESPONSE, now=_NOW)
    second = ledger.submit(uow, "key-1", _DIGEST, response=_RESPONSE, now=_NOW)
    assert first.winner
    assert not second.winner
    assert second.status == "IN_FLIGHT"
    assert second.reason == "concurrent_submit_in_flight"
    await uow.commit()
    replay = ledger.replay("key-1", _DIGEST, now=_NOW)
    assert replay.status == "REPLAYED"
    assert replay.response == _RESPONSE
    records = ledger._store.list(scope, "IdempotencyRecord")
    assert len(records) == 1


async def test_concurrent_different_payload_conflicts(ledger, scope):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    ledger.submit(uow, "key-1", _DIGEST, now=_NOW)
    other = ledger.submit(uow, "key-1", _OTHER, now=_NOW)
    assert other.status == "CONFLICT"
    assert other.http_status == 409
    await uow.commit()


async def test_expired_key_reject_behavior(ledger, scope):
    await _tx(
        scope,
        lambda u: ledger.submit(u, "key-1", _DIGEST, now=_NOW),
    )
    expired = ledger.submit(
        InMemoryUnitOfWork(),
        "key-1",
        _DIGEST,
        now=_LATER,
    )
    assert expired.status == "EXPIRED"
    assert expired.http_status == 409
    assert expired.reason == "idempotency_key_expired"


async def test_expired_key_treat_as_new_behavior(
    store,
    scope,
    command_interface,
):
    rules = {
        **command_interface["idempotency"],
        "expired_key_behavior": "treat_as_new",
    }
    ledger = IdempotencyLedger(store, scope, rules)
    await _tx(
        scope,
        lambda u: ledger.submit(u, "key-1", _DIGEST, now=_NOW),
    )
    again = await _tx(
        scope,
        lambda u: ledger.submit(u, "key-1", _DIGEST, now=_LATER),
    )
    assert again.status == "COMMITTED"
    assert again.winner


async def test_keys_are_domain_scoped(store, scope, command_interface):
    other_rules = {
        **command_interface["idempotency"],
        "domain": "expert-publish",
    }
    first = IdempotencyLedger(store, scope, command_interface["idempotency"])
    second = IdempotencyLedger(store, scope, other_rules)
    one = await _tx(
        scope,
        lambda u: first.submit(u, "key-1", _DIGEST, now=_NOW),
    )
    two = await _tx(
        scope,
        lambda u: second.submit(u, "key-1", _DIGEST, now=_NOW),
    )
    assert one.winner
    assert two.winner
    assert one.domain != two.domain


async def test_submit_key_validates_domain_and_shape(ledger, scope, make_key):
    with pytest.raises(WebRejected) as exc:
        await _tx(
            scope,
            lambda u: ledger.submit_key(u, make_key(domain="other-domain")),
        )
    assert exc.value.reason == "idempotency_domain_mismatch"
    outcome = await _tx(
        scope,
        lambda u: ledger.submit_key(u, make_key(), response=_RESPONSE),
    )
    assert outcome.status == "COMMITTED"
    assert outcome.domain == "task-create"


@pytest.mark.parametrize(
    ("key", "digest", "reason"),
    [
        ("", _DIGEST, "invalid_idempotency_key"),
        ("key-1", "md5:abc", "invalid_payload_digest"),
    ],
)
async def test_invalid_key_or_digest_is_rejected(
    ledger,
    scope,
    key,
    digest,
    reason,
):
    with pytest.raises(WebRejected) as exc:
        await _tx(scope, lambda u: ledger.submit(u, key, digest, now=_NOW))
    assert exc.value.reason == reason


async def test_rollback_leaves_no_record_and_release_frees_the_key(
    ledger,
    scope,
):
    uow = InMemoryUnitOfWork()
    await uow.begin(scope)
    ledger.submit(uow, "key-1", _DIGEST, now=_NOW)
    await uow.rollback()
    assert ledger._store.list(scope, "IdempotencyRecord") == []
    ledger.release("key-1")
    outcome = await _tx(
        scope,
        lambda u: ledger.submit(u, "key-1", _DIGEST, now=_NOW),
    )
    assert outcome.winner


def test_resume_confirmed_keeps_logical_action_and_audit(frozen_interface):
    rules = frozen_interface("API-B", "retry_task_resume_confirmed")["retry"]
    assert validate_retry_rules(rules).valid
    decision = guard_retry(
        rules,
        "RESUME_CONFIRMED",
        original_batch_ref="batch-1",
        action_lineage_ref="lineage-1",
    )
    assert decision.allowed
    assert decision.keeps_logical_action
    assert decision.keeps_original_audit
    assert not decision.replan_read_only


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({}, "original_batch_ref_required"),
        ({"original_batch_ref": "batch-1"}, "action_lineage_ref_required"),
    ],
)
def test_retry_requires_original_batch_and_lineage(
    frozen_interface,
    kwargs,
    reason,
):
    rules = frozen_interface("API-B", "retry_task_resume_confirmed")["retry"]
    decision = guard_retry(rules, "RESUME_CONFIRMED", **kwargs)
    assert not decision.allowed
    assert decision.reason == reason


def test_read_only_replan_requires_no_writes_verified(frozen_interface):
    rules = frozen_interface("API-B", "replan_task_read_only")["retry"]
    assert rules["no_writes_verified"] is True
    denied = guard_retry(
        rules,
        "READ_ONLY_REPLAN",
        False,
        original_batch_ref="batch-1",
        action_lineage_ref="lineage-1",
    )
    assert not denied.allowed
    assert denied.reason == "writes_not_verified"
    allowed = guard_retry(
        rules,
        "READ_ONLY_REPLAN",
        True,
        original_batch_ref="batch-1",
        action_lineage_ref="lineage-1",
    )
    assert allowed.allowed
    assert allowed.replan_read_only
    assert not allowed.keeps_logical_action
    assert allowed.keeps_original_audit


def test_read_only_replan_rules_with_writes_are_schema_invalid(
    frozen_interface,
):
    rules = {
        **frozen_interface("API-B", "replan_task_read_only")["retry"],
        "no_writes_verified": False,
    }
    assert not validate_retry_rules(rules).valid
    with pytest.raises(WebRejected) as exc:
        guard_retry(rules, "READ_ONLY_REPLAN", True)
    assert exc.value.reason == "retry_rules_invalid"


def test_undeclared_retry_mode_is_denied(frozen_interface):
    rules = frozen_interface("API-B", "retry_task_resume_confirmed")["retry"]
    decision = guard_retry(rules, "READ_ONLY_REPLAN", True)
    assert not decision.allowed
    assert decision.reason == "retry_mode_not_declared"


def test_blanket_5xx_retry_is_forbidden(frozen_interface):
    rules = frozen_interface("API-B", "retry_task_resume_confirmed")["retry"]
    refs = {
        "original_batch_ref": "batch-1",
        "action_lineage_ref": "lineage-1",
    }
    blanket = guard_retry(
        rules,
        "RESUME_CONFIRMED",
        error={
            "code": "backend_unavailable",
            "http_status": 503,
            "retryable": True,
            "retry_condition": None,
        },
        **refs,
    )
    assert not blanket.allowed
    assert blanket.reason == "blanket_5xx_retry_forbidden"
    conditioned = guard_retry(
        rules,
        "RESUME_CONFIRMED",
        error={
            "code": "backend_unavailable",
            "http_status": 503,
            "retryable": True,
            "retry_condition": "no admission commit confirmed",
        },
        **refs,
    )
    assert conditioned.allowed
    not_retryable = guard_retry(
        rules,
        "RESUME_CONFIRMED",
        error={
            "code": "quota_exceeded",
            "http_status": 429,
            "retryable": False,
            "retry_condition": None,
        },
        **refs,
    )
    assert not_retryable.reason == "error_not_retryable"


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"partial_write": True}, "partial_write_auto_retry_forbidden"),
        (
            {"identity_disaster": True},
            "identity_disaster_auto_retry_forbidden",
        ),
    ],
)
def test_partial_write_and_identity_disaster_auto_retry_forbidden(
    frozen_interface,
    kwargs,
    reason,
):
    rules = frozen_interface("API-B", "retry_task_resume_confirmed")["retry"]
    decision = guard_retry(
        rules,
        "RESUME_CONFIRMED",
        original_batch_ref="batch-1",
        action_lineage_ref="lineage-1",
        **kwargs,
    )
    assert not decision.allowed
    assert decision.reason == reason


def test_catalog_declares_the_safe_retry_condition(command_interface):
    condition = catalog_retry_condition(
        command_interface,
        "backend_unavailable",
    )
    assert condition
    assert catalog_retry_condition(command_interface, "quota_exceeded") is None
    assert catalog_retry_condition(command_interface, "unknown_code") is None
