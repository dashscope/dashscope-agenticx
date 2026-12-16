# -*- coding: utf-8 -*-
"""E01 — strict verification oracle (M6, infra-independent).

Produces a frozen ``VerificationResult`` for a candidate/skill/task subject.
The rules are fail-closed and evidence-backed (plan §14 E01, Skills spec §7):

* Natural-language ``expects`` is descriptive only; it never auto-becomes a
  keyword oracle. With no executable Oracle the outcome is UNVERIFIED, never
  an empty-check full score.
* Model-claimed success is not evidence: PASS requires at least one passed
  check backed by a stored evidence ObjectRef.
* COMMAND_ORACLE only accepts authorized AND isolated trusted execution.
* UNVERIFIED is first-class and always carries a reason; it is never coerced
  to PASS/FAIL and never counted as accepted throughput.

This is pure deterministic logic over the frozen contract. It runs no model,
calls no gateway and imports no database driver. Trusted command execution and
holdout access authorization are injected by the caller (M3-B/M7); the oracle
here only records and gates the facts it is given.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from ._schema import m0e_validator

DeterministicKinds = frozenset(
    {"tool_behavior", "structured_result", "forbidden_content"},
)
OracleTypes = frozenset(
    {
        "DETERMINISTIC_RULE",
        "STRUCTURED_FILE",
        "TOOL_BEHAVIOR",
        "FORBIDDEN_CONTENT",
        "COMMAND_ORACLE",
        "BUSINESS_ORACLE",
        "USER_CONFIRMATION",
    },
)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Check:
    """One deterministic/oracle check. ``evidence_ref`` is a stored ObjectRef;
    a passed check without evidence can never support PASS."""

    check_id: str
    kind: str
    passed: bool
    evidence_ref: dict | None = None
    detail: str | None = None

    def as_dict(self) -> dict:
        return {
            "check_id": self.check_id,
            "kind": self.kind,
            "passed": self.passed,
            "evidence_ref": self.evidence_ref,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class OracleSpec:
    """The executable verification surface supplied by a trusted caller.

    ``expects`` (natural language) is intentionally NOT a field here: it is
    descriptive metadata on the asset, never an oracle. An empty ``checks``
    tuple means nothing could be executed -> UNVERIFIED.
    """

    oracle_type: str
    checks: tuple[Check, ...] = ()
    trusted_execution: dict | None = None
    holdout_set_ref: dict | None = None
    timeout_ms: int = 0


@dataclass(frozen=True)
class VerificationOutcome:
    result: str  # PASS | FAIL | UNVERIFIED
    record: dict
    reason: str | None = None
    errors: tuple[str, ...] = field(default_factory=tuple)

    @property
    def passed(self) -> bool:
        return self.result == "PASS"

    @property
    def unverified(self) -> bool:
        return self.result == "UNVERIFIED"


def _unverified(
    scope: dict,
    verification_id: str,
    subject_ref: str,
    oracle_type: str,
    reason: str,
    *,
    checks: tuple[Check, ...] = (),
    holdout_set_ref: dict | None = None,
    error: dict | None = None,
) -> VerificationOutcome:
    record = {
        "schema_version": 1,
        "contract_id": "VerificationResult",
        "scope": dict(scope),
        "verification_id": verification_id,
        "subject_ref": subject_ref,
        "oracle_type": oracle_type,
        "result": "UNVERIFIED",
        "checks": [c.as_dict() for c in checks],
        "trusted_execution": {
            "isolated": False,
            "authorized": False,
            "executor_identity": None,
        },
        "timeout_ms": 0,
        "error": error,
        "unverified_reason": reason,
        "evidence_refs": [],
        "holdout_set_ref": holdout_set_ref,
        "created_at": _now(),
    }
    return VerificationOutcome("UNVERIFIED", record, reason=reason)


def verify(
    scope: dict,
    verification_id: str,
    subject_ref: str,
    oracle: OracleSpec | None,
) -> VerificationOutcome:
    """Run the strict three-valued verification and emit a frozen result.

    No oracle / no executable checks / unauthorized command oracle / passed
    checks without evidence all resolve to UNVERIFIED with a stated reason.
    A failed check yields FAIL; an evidenced all-pass yields PASS.
    """
    if oracle is None:
        return _unverified(
            scope,
            verification_id,
            subject_ref,
            "DETERMINISTIC_RULE",
            "oracle_unavailable",
        )
    if oracle.oracle_type not in OracleTypes:
        return _unverified(
            scope,
            verification_id,
            subject_ref,
            "DETERMINISTIC_RULE",
            "unknown_oracle_type",
        )
    if not oracle.checks:
        # ``expects`` prose is descriptive; nothing executable was supplied.
        return _unverified(
            scope,
            verification_id,
            subject_ref,
            oracle.oracle_type,
            "no_executable_checks",
            holdout_set_ref=oracle.holdout_set_ref,
        )
    if oracle.oracle_type == "COMMAND_ORACLE":
        trusted = oracle.trusted_execution or {}
        if not (trusted.get("authorized") and trusted.get("isolated")):
            return _unverified(
                scope,
                verification_id,
                subject_ref,
                oracle.oracle_type,
                "command_oracle_not_authorized_isolated",
                checks=oracle.checks,
                holdout_set_ref=oracle.holdout_set_ref,
            )

    failed = [c for c in oracle.checks if not c.passed]
    evidenced_pass = [
        c for c in oracle.checks if c.passed and c.evidence_ref is not None
    ]
    if failed:
        result = "FAIL"
        reason = None
    elif evidenced_pass:
        result = "PASS"
        reason = None
    else:
        # Passed checks but no stored evidence: model-claimed success is not
        # verified. Never coerce to PASS.
        return _unverified(
            scope,
            verification_id,
            subject_ref,
            oracle.oracle_type,
            "passed_without_evidence",
            checks=oracle.checks,
            holdout_set_ref=oracle.holdout_set_ref,
        )

    trusted = oracle.trusted_execution or {
        "isolated": False,
        "authorized": False,
        "executor_identity": None,
    }
    evidence_refs = [
        c.evidence_ref for c in oracle.checks if c.evidence_ref is not None
    ]
    record = {
        "schema_version": 1,
        "contract_id": "VerificationResult",
        "scope": dict(scope),
        "verification_id": verification_id,
        "subject_ref": subject_ref,
        "oracle_type": oracle.oracle_type,
        "result": result,
        "checks": [c.as_dict() for c in oracle.checks],
        "trusted_execution": trusted,
        "timeout_ms": oracle.timeout_ms,
        "error": None,
        "unverified_reason": None,
        "evidence_refs": evidence_refs,
        "holdout_set_ref": oracle.holdout_set_ref,
        "created_at": _now(),
    }
    errors = [
        e.message
        for e in m0e_validator("VerificationResult").iter_errors(record)
    ]
    if errors:
        return VerificationOutcome(
            "UNVERIFIED",
            record,
            reason="result_schema_invalid",
            errors=tuple(errors),
        )
    return VerificationOutcome(result, record, reason=reason)
