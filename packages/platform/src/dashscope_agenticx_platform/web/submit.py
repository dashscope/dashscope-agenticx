# -*- coding: utf-8 -*-
"""UI-C05 — idempotent submit + retry admission (M8, infra-independent).

The write-admission rules come FROM the frozen M0-D ``IdempotencyRules`` /
``RetryRules`` descriptors, never from a local re-invention:

* the key is caller-generated and domain-scoped, with a stated TTL and an
  explicit expiry behavior (reject / treat_as_new);
* same key + different payload digest => 409 conflict, NEVER silent dedup;
* concurrent duplicates => one winner commits, the others replay the
  committed response (a loser never writes a second time);
* retry: RESUME_CONFIRMED keeps the logical action and the original audit
  facts; READ_ONLY_REPLAN requires ``no_writes_verified``; blanket-5xx
  retry, partial-write auto retry and identity-disaster auto retry are
  forbidden.

The ledger stages into the caller's :class:`InMemoryUnitOfWork`; the real
admission transaction (Audit/Reservation/Outbox) is infra-dependent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import partial

from ..contracts.uow import InMemoryUnitOfWork
from ..repositories.base import MemoryStore, _now, new_record
from ..skills.definition import DefinitionValidation
from .dto import IdempotencyKey, WebRejected
from .snapshot import contract_def_errors

_ENTITY = "IdempotencyRecord"
RESUME_CONFIRMED = "RESUME_CONFIRMED"
READ_ONLY_REPLAN = "READ_ONLY_REPLAN"
_DIGEST_PREFIX = "sha256:"


@dataclass(frozen=True)
class SubmitOutcome:
    """Result of one submit attempt (references only, never a body)."""

    status: str
    http_status: int
    key: str
    domain: str
    payload_digest: str
    winner: bool
    response: dict | None = None
    reason: str | None = None


@dataclass(frozen=True)
class RetryDecision:
    """Whether a retry/replan may proceed, and what it must preserve."""

    allowed: bool
    mode: str
    reason: str | None = None
    keeps_logical_action: bool = False
    keeps_original_audit: bool = False
    replan_read_only: bool = False


def validate_idempotency_rules(rules: dict) -> DefinitionValidation:
    """Validate the frozen IdempotencyRules descriptor (no local model)."""
    errors = contract_def_errors("IdempotencyRules", rules)
    if errors:
        return DefinitionValidation(
            "REJECTED",
            "idempotency_rules_invalid",
            tuple(errors),
        )
    return DefinitionValidation("VALID")


def validate_retry_rules(rules: dict) -> DefinitionValidation:
    """Validate the frozen RetryRules descriptor (no local model)."""
    errors = contract_def_errors("RetryRules", rules)
    if errors:
        return DefinitionValidation(
            "REJECTED",
            "retry_rules_invalid",
            tuple(errors),
        )
    return DefinitionValidation("VALID")


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc,
    )


def _expires_at(now: str, ttl_seconds: int) -> str:
    return (_parse(now) + timedelta(seconds=ttl_seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ",
    )


def ledger_for_interface(
    store: MemoryStore,
    scope: dict,
    interface: dict,
) -> "IdempotencyLedger":
    """Build a ledger from a frozen command interface's idempotency rules."""
    if interface["interface_kind"] != "command":
        raise WebRejected("interface_not_a_command")
    rules = interface.get("idempotency")
    if rules is None:
        raise WebRejected("command_without_idempotency")
    return IdempotencyLedger(store, scope, rules)


class IdempotencyLedger:
    """In-memory, scope-partitioned idempotency admission ledger."""

    def __init__(self, store: MemoryStore, scope: dict, rules: dict) -> None:
        validation = validate_idempotency_rules(rules)
        if not validation.valid:
            raise WebRejected(validation.reason or "idempotency_rules_invalid")
        self._store = store
        self._scope = dict(scope)
        self._rules = dict(rules)
        self._inflight: dict[str, str] = {}

    @property
    def domain(self) -> str:
        return self._rules["domain"]

    @property
    def rules(self) -> dict:
        return dict(self._rules)

    def _rid(self, key: str) -> str:
        return f"{self.domain}:{key}"

    def _outcome(
        self,
        status: str,
        http_status: int,
        key: str,
        payload_digest: str,
        *,
        winner: bool = False,
        response: dict | None = None,
        reason: str | None = None,
    ) -> SubmitOutcome:
        return SubmitOutcome(
            status=status,
            http_status=http_status,
            key=key,
            domain=self.domain,
            payload_digest=payload_digest,
            winner=winner,
            response=response,
            reason=reason,
        )

    def _committed(
        self,
        key: str,
        payload_digest: str,
        now: str,
    ) -> SubmitOutcome | None:
        """Decide from a committed record: replay, conflict or expiry."""
        record = self._store.get(self._scope, _ENTITY, self._rid(key))
        if record is None:
            return None
        if now > record["expires_at"]:
            if self._rules["expired_key_behavior"] == "reject":
                return self._outcome(
                    "EXPIRED",
                    409,
                    key,
                    payload_digest,
                    reason="idempotency_key_expired",
                )
            return None
        if record["payload_digest"] != payload_digest:
            return self._outcome(
                "CONFLICT",
                409,
                key,
                payload_digest,
                reason="idempotency_payload_conflict",
            )
        return self._outcome(
            "REPLAYED",
            200,
            key,
            payload_digest,
            response=dict(record["response"] or {}),
        )

    def submit(
        self,
        uow: InMemoryUnitOfWork,
        key: str,
        payload_digest: str,
        *,
        response: dict | None = None,
        now: str | None = None,
    ) -> SubmitOutcome:
        """Admit one write: winner commits, duplicates replay or conflict."""
        if not isinstance(key, str) or not key:
            raise WebRejected("invalid_idempotency_key")
        if not payload_digest.startswith(_DIGEST_PREFIX):
            raise WebRejected("invalid_payload_digest")
        moment = now or _now()
        committed = self._committed(key, payload_digest, moment)
        if committed is not None:
            return committed
        reserved = self._inflight.get(key)
        if reserved is not None:
            if reserved != payload_digest:
                return self._outcome(
                    "CONFLICT",
                    409,
                    key,
                    payload_digest,
                    reason="idempotency_payload_conflict",
                )
            return self._outcome(
                "IN_FLIGHT",
                409,
                key,
                payload_digest,
                reason="concurrent_submit_in_flight",
            )
        self._inflight[key] = payload_digest
        record = new_record(
            _ENTITY,
            self._scope,
            "COMMITTED",
            key=key,
            domain=self.domain,
            payload_digest=payload_digest,
            expires_at=_expires_at(moment, self._rules["ttl_seconds"]),
            response=dict(response or {}),
        )
        rid = self._rid(key)
        stored = dict(record)

        def _apply() -> None:
            self._store.put(self._scope, _ENTITY, rid, stored)
            self._inflight.pop(key, None)

        uow.stage(_apply)
        return self._outcome(
            "COMMITTED",
            201,
            key,
            payload_digest,
            winner=True,
            response=dict(response or {}),
        )

    def submit_key(
        self,
        uow: InMemoryUnitOfWork,
        idempotency_key: dict,
        *,
        response: dict | None = None,
        now: str | None = None,
    ) -> SubmitOutcome:
        """Submit using a common-core IdempotencyKey (domain must match)."""
        key = IdempotencyKey.from_dict(idempotency_key)
        if key.domain != self.domain:
            raise WebRejected("idempotency_domain_mismatch")
        return self.submit(
            uow,
            key.key,
            key.payload_digest,
            response=response,
            now=now,
        )

    def replay(
        self,
        key: str,
        payload_digest: str,
        *,
        now: str | None = None,
    ) -> SubmitOutcome:
        """Read-only replay of the committed response (no second write)."""
        committed = self._committed(key, payload_digest, now or _now())
        if committed is not None:
            return committed
        if self._inflight.get(key) == payload_digest:
            return self._outcome(
                "IN_FLIGHT",
                409,
                key,
                payload_digest,
                reason="concurrent_submit_in_flight",
            )
        return self._outcome(
            "UNKNOWN_KEY",
            404,
            key,
            payload_digest,
            reason="no_committed_response",
        )

    def release(self, key: str) -> None:
        """Release an in-flight reservation after a rolled-back transaction."""
        self._inflight.pop(key, None)


def _guard_retry_mode(
    retry_rules: dict,
    mode: str,
    *,
    partial_write: bool,
    identity_disaster: bool,
) -> RetryDecision | None:
    """Only the declared mode; no blanket/partial-write/disaster retry."""
    if mode != retry_rules["retry_mode"]:
        return RetryDecision(False, mode, "retry_mode_not_declared")
    if retry_rules["blanket_5xx_retryable"]:
        return RetryDecision(False, mode, "blanket_5xx_retry_forbidden")
    if partial_write and not retry_rules["partial_write_auto_retry"]:
        return RetryDecision(
            False,
            mode,
            "partial_write_auto_retry_forbidden",
        )
    if identity_disaster and not retry_rules["identity_disaster_auto_retry"]:
        return RetryDecision(
            False,
            mode,
            "identity_disaster_auto_retry_forbidden",
        )
    return None


def _guard_retry_error(mode: str, error: dict | None) -> RetryDecision | None:
    """A 5xx is retryable only with its declared safe retry condition."""
    if error is None:
        return None
    if not error.get("retryable"):
        return RetryDecision(False, mode, "error_not_retryable")
    if error.get("http_status", 0) >= 500 and not error.get("retry_condition"):
        return RetryDecision(False, mode, "blanket_5xx_retry_forbidden")
    return None


def _guard_retry_refs(
    retry_rules: dict,
    mode: str,
    original_batch_ref: str | None,
    action_lineage_ref: str | None,
) -> RetryDecision | None:
    """Original batch/step reference and ActionLineage are mandatory."""
    if retry_rules["original_batch_ref_required"] and not original_batch_ref:
        return RetryDecision(False, mode, "original_batch_ref_required")
    if retry_rules["action_lineage_ref_required"] and not action_lineage_ref:
        return RetryDecision(False, mode, "action_lineage_ref_required")
    return None


def guard_retry(
    retry_rules: dict,
    mode: str,
    no_writes_verified: bool = False,
    *,
    original_batch_ref: str | None = None,
    action_lineage_ref: str | None = None,
    partial_write: bool = False,
    identity_disaster: bool = False,
    error: dict | None = None,
) -> RetryDecision:
    """Admit a retry/replan under the frozen RetryRules (fail-closed)."""
    validation = validate_retry_rules(retry_rules)
    if not validation.valid:
        raise WebRejected(validation.reason or "retry_rules_invalid")
    guards = (
        partial(
            _guard_retry_mode,
            retry_rules,
            mode,
            partial_write=partial_write,
            identity_disaster=identity_disaster,
        ),
        partial(_guard_retry_error, mode, error),
        partial(
            _guard_retry_refs,
            retry_rules,
            mode,
            original_batch_ref,
            action_lineage_ref,
        ),
    )
    for guard in guards:
        denial = guard()
        if denial is not None:
            return denial
    if mode == READ_ONLY_REPLAN:
        if not no_writes_verified or not retry_rules["no_writes_verified"]:
            return RetryDecision(False, mode, "writes_not_verified")
        return RetryDecision(
            True,
            mode,
            keeps_logical_action=False,
            keeps_original_audit=True,
            replan_read_only=True,
        )
    return RetryDecision(
        True,
        mode,
        keeps_logical_action=True,
        keeps_original_audit=True,
    )


def catalog_retry_condition(interface: dict, code: str) -> str | None:
    """The declared safe retry condition for an error code (None if unsafe)."""
    for error in interface["errors"]:
        if error["code"] != code:
            continue
        if not error["retryable"]:
            return None
        return error["retry_condition"]
    return None
