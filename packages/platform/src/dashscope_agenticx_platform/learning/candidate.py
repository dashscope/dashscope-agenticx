# -*- coding: utf-8 -*-
"""L01/L02/L03/S06/S07/S08 — candidate generation + lifecycle (M7, infra-free).

A Candidate is a PROPOSAL, never a production artifact. This module delivers:

* L01 generation — a model-CLAIMED success is never verified; only
  oracle-verified evidence counts, error/correction/failure-recovery facts
  produce a proposal, and insufficient evidence is an explicit SKIP (no
  fabricated example);
* L02 parameterization — requested vs effective capability diff; a candidate
  requesting capabilities beyond the current grant is REJECTED, never silently
  published widened; source narrative is secret-scanned (credentials reject);
* L03/S07 — independent holdout (anti-contamination) and the frozen publish
  gate (no self-approval, evidenced PASS, new version, gray binding, rollback);
* S08 — revision/merge/invalidate: a fix creates a NEW candidate_id/version,
  never reuses a terminal one; revocation propagates to derived artifacts.

The Candidate state machine is the frozen M0-E authority (reused, not
re-listed). Every mutation STAGES into the caller's UoW. No model/gateway/DB.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..assets._schema import schema_errors
from ..assets.contribution import redact, scan_sensitive
from ..assets.lifecycle import (
    AssetLifecycle,
    PublishFacts,
    guard_publish,
    guard_revoke,
)
from ..contracts.uow import InMemoryUnitOfWork
from ..identity.stores import ScopeViolation
from ..repositories.base import MemoryStore, _now
from ..skills.capabilities import (
    AuthorizationGrant,
    effective_capabilities,
    requested_capabilities,
)
from .admission import LearningRejected

_CANDIDATE = "Candidate"
_DERIVED = "DerivedArtifact"
_CREDENTIAL_CODES = frozenset(
    {"api_key", "aliyun_ak", "aws_ak", "private_key", "password"},
)


def _rid(candidate_id: str, version: int) -> str:
    return f"{candidate_id}@{version}"


def _scope_key(scope: dict) -> tuple:
    return (scope["deployment_id"], scope["tenant_id"], scope["workspace_id"])


@dataclass(frozen=True)
class Evidence:
    """Frozen source evidence for one proposal (L01)."""

    oracle_verified: bool = False
    user_correction: bool = False
    failure_recovery: bool = False
    claimed_success: bool = False
    sufficient: bool = True
    narrative: str = ""
    source_records: tuple[str, ...] = ()


@dataclass(frozen=True)
class GenerationResult:
    skipped: bool
    reason: str | None
    provenance: str | None
    evidence_verified: bool
    narrative: str
    source_records: tuple[str, ...] = field(default_factory=tuple)


def generate_candidate(evidence: Evidence) -> GenerationResult:
    """L01: turn evidence into a proposal, never a verified artifact.

    Credentials in the source narrative reject. Insufficient evidence is an
    explicit SKIP. A model-claimed success never sets ``evidence_verified``.
    """
    findings = scan_sensitive(evidence.narrative)
    if _CREDENTIAL_CODES.intersection(findings):
        raise LearningRejected("credentials_in_source")
    if not evidence.sufficient:
        return GenerationResult(
            skipped=True,
            reason="INSUFFICIENT_EVIDENCE",
            provenance=None,
            evidence_verified=False,
            narrative="",
        )
    # Only an oracle-verified fact is verified; claimed success is not proof.
    verified = evidence.oracle_verified
    return GenerationResult(
        skipped=False,
        reason=None,
        provenance="generated",
        evidence_verified=verified,
        narrative=redact(evidence.narrative),
        source_records=tuple(evidence.source_records),
    )


@dataclass(frozen=True)
class PermissionDiff:
    requested: frozenset[str]
    effective: frozenset[str]
    beyond: frozenset[str]
    within_grant: bool


def permission_diff(
    needs,
    grant: AuthorizationGrant,
    *,
    resource: str | None = None,
) -> PermissionDiff:
    """L02: requested UNION vs effective INTERSECTION against the grant."""
    requested = requested_capabilities(needs)
    base = grant.subject_grants & grant.policy_allowed & grant.connection_acl
    effective = effective_capabilities(requested, requested, grant, resource)
    beyond = requested - base
    return PermissionDiff(requested, effective, beyond, not beyond)


def guard_contamination(reads_holdout_answers: bool) -> None:
    """S07: generated content must NOT read holdout answers (contamination)."""
    if reads_holdout_answers:
        raise LearningRejected("holdout_contaminated")


def build_candidate(
    *,
    scope: dict,
    candidate_id: str,
    candidate_type: str,
    content_digest: str,
    base_skill_digest: str | None,
    source_records: list[str],
    permission_diff_ref: dict,
    test_set_ref: dict,
    version: int = 1,
    provenance: str = "generated",
    evaluation_ref: dict | None = None,
    diff: PermissionDiff | None = None,
    created_at: str | None = None,
) -> dict:
    """Build a schema-valid DRAFT Candidate; never auto-verified/published."""
    if base_skill_digest is not None and content_digest == base_skill_digest:
        raise LearningRejected("content_equals_baseline")
    if diff is not None and not diff.within_grant:
        raise LearningRejected("permission_beyond_grant")
    now = created_at or _now()
    candidate = {
        "schema_version": 1,
        "contract_id": "Candidate",
        "scope": dict(scope),
        "candidate_id": candidate_id,
        "candidate_type": candidate_type,
        "source_records": list(source_records),
        "content_digest": content_digest,
        "permission_diff_ref": dict(permission_diff_ref),
        "test_set_ref": dict(test_set_ref),
        "evaluation_ref": evaluation_ref,
        "review": {"reviewer": None, "decision": "PENDING", "reason": None},
        "version": version,
        "base_skill_digest": base_skill_digest,
        "state": "DRAFT",
        "rejection_reason": None,
        "provenance": provenance,
        "created_at": now,
        "updated_at": now,
    }
    errors = schema_errors("Candidate", candidate)
    if errors:
        raise LearningRejected("candidate_schema_invalid")
    return candidate


def content_changed(base_digest: str | None, new_digest: str) -> bool:
    """S08: version/data-change detection — no infinite growth on no change."""
    return base_digest != new_digest


class CandidateRegistry:
    """Scope-bound candidate catalog + frozen lifecycle. No execution/model."""

    def __init__(
        self,
        store: MemoryStore,
        scope: dict,
        lifecycle: AssetLifecycle | None = None,
    ) -> None:
        self._store = store
        self._scope = dict(scope)
        self._lifecycle = lifecycle or AssetLifecycle()

    @property
    def scope(self) -> dict:
        return dict(self._scope)

    def _guard_scope(self, record: dict) -> None:
        if _scope_key(record.get("scope", {})) != _scope_key(self._scope):
            raise ScopeViolation("candidate scope does not match registry")

    def register(self, uow: InMemoryUnitOfWork, candidate: dict) -> dict:
        errors = schema_errors("Candidate", candidate)
        if errors:
            raise LearningRejected("candidate_schema_invalid")
        self._guard_scope(candidate)
        rid = _rid(candidate["candidate_id"], candidate["version"])
        existing = self._store.get(self._scope, _CANDIDATE, rid)
        if existing is not None:
            if existing["content_digest"] != candidate["content_digest"]:
                raise LearningRejected("immutable_content_conflict")
            return existing
        stored = dict(candidate)
        uow.stage(
            lambda: self._store.put(self._scope, _CANDIDATE, rid, stored),
        )
        return dict(stored)

    def get(self, candidate_id: str, version: int) -> dict | None:
        return self._store.get(
            self._scope,
            _CANDIDATE,
            _rid(candidate_id, version),
        )

    def _required(self, candidate_id: str, version: int) -> dict:
        record = self.get(candidate_id, version)
        if record is None:
            raise LearningRejected("unknown_candidate")
        return record

    def _stage(self, uow: InMemoryUnitOfWork, record: dict) -> dict:
        new = dict(record)
        new["updated_at"] = _now()
        rid = _rid(new["candidate_id"], new["version"])
        uow.stage(lambda: self._store.put(self._scope, _CANDIDATE, rid, new))
        return new

    def _advance(
        self,
        uow: InMemoryUnitOfWork,
        candidate_id: str,
        version: int,
        trigger: str,
        to: str,
    ) -> dict:
        record = self._required(candidate_id, version)
        self._lifecycle.transition(record["state"], trigger, to)
        record["state"] = to
        return self._stage(uow, record)

    def submit_validation(
        self,
        uow: InMemoryUnitOfWork,
        candidate_id: str,
        version: int,
    ) -> dict:
        return self._advance(
            uow,
            candidate_id,
            version,
            "submit_validation",
            "VALIDATING",
        )

    def validation_passed(
        self,
        uow: InMemoryUnitOfWork,
        candidate_id: str,
        version: int,
        *,
        holdout_independent: bool = True,
        reads_holdout_answers: bool = False,
    ) -> dict:
        guard_contamination(reads_holdout_answers)
        if not holdout_independent:
            raise LearningRejected("holdout_contaminated")
        return self._advance(
            uow,
            candidate_id,
            version,
            "validation_passed",
            "REVIEW",
        )

    def validation_failed(
        self,
        uow: InMemoryUnitOfWork,
        candidate_id: str,
        version: int,
        *,
        reviewer: dict,
        reason: str,
    ) -> dict:
        record = self._required(candidate_id, version)
        self._lifecycle.transition(
            record["state"],
            "validation_failed",
            "REJECTED",
        )
        record["state"] = "REJECTED"
        record["rejection_reason"] = reason
        record["review"] = {
            "reviewer": dict(reviewer),
            "decision": "REJECTED",
            "reason": reason,
        }
        return self._stage(uow, record)

    def review(
        self,
        uow: InMemoryUnitOfWork,
        candidate_id: str,
        version: int,
        *,
        reviewer: dict,
        decision: str,
        reason: str | None = None,
        evaluation_ref: dict | None = None,
    ) -> dict:
        record = self._required(candidate_id, version)
        if decision == "APPROVED":
            trigger, to = "human_approve", "APPROVED"
        elif decision == "REJECTED":
            trigger, to = "human_reject", "REJECTED"
        else:
            raise LearningRejected("invalid_review_decision")
        self._lifecycle.transition(record["state"], trigger, to)
        record["state"] = to
        record["review"] = {
            "reviewer": dict(reviewer),
            "decision": decision,
            "reason": reason,
        }
        if evaluation_ref is not None:
            record["evaluation_ref"] = dict(evaluation_ref)
        if to == "REJECTED":
            record["rejection_reason"] = reason or "review_rejected"
        return self._stage(uow, record)

    def publish(
        self,
        uow: InMemoryUnitOfWork,
        candidate_id: str,
        version: int,
        facts: PublishFacts,
    ) -> dict:
        record = self._required(candidate_id, version)
        guard_publish(facts)
        self._lifecycle.transition(record["state"], "publish", "PUBLISHED")
        if record["evaluation_ref"] is None:
            raise LearningRejected("evaluation_required")
        record["state"] = "PUBLISHED"
        return self._stage(uow, record)

    def revoke(
        self,
        uow: InMemoryUnitOfWork,
        candidate_id: str,
        version: int,
        reason: str,
        *,
        derived_refs: tuple[str, ...] = (),
    ) -> dict:
        record = self._required(candidate_id, version)
        guard_revoke(reason)
        trigger = (
            "revoke" if record["state"] == "PUBLISHED" else "source_revoked"
        )
        self._lifecycle.transition(record["state"], trigger, "REVOKED")
        record["state"] = "REVOKED"
        record["review"]["reason"] = reason
        new = self._stage(uow, record)
        # S08: revocation propagates to derived artifacts (invalidation).
        for ref in derived_refs:
            marker = {
                "ref": ref,
                "state": "INVALIDATED",
                "source_candidate": _rid(candidate_id, version),
                "reason": reason,
            }
            uow.stage(
                lambda r=ref, m=marker: self._store.put(
                    self._scope,
                    _DERIVED,
                    r,
                    m,
                ),
            )
        return new

    def revise(
        self,
        uow: InMemoryUnitOfWork,
        *,
        source_candidate_id: str,
        source_version: int,
        new_candidate_id: str,
        new_content_digest: str,
        candidate_type: str,
        base_skill_digest: str | None,
        source_records: list[str],
        permission_diff_ref: dict,
        test_set_ref: dict,
        provenance: str = "generated",
    ) -> dict:
        """S08: a fix creates a NEW candidate_id/version, never reuses one."""
        if new_candidate_id == source_candidate_id:
            raise LearningRejected("terminal_candidate_reused")
        source = self._required(source_candidate_id, source_version)
        if not content_changed(source["content_digest"], new_content_digest):
            raise LearningRejected("no_content_change")
        candidate = build_candidate(
            scope=self._scope,
            candidate_id=new_candidate_id,
            candidate_type=candidate_type,
            content_digest=new_content_digest,
            base_skill_digest=base_skill_digest,
            source_records=source_records,
            permission_diff_ref=permission_diff_ref,
            test_set_ref=test_set_ref,
            version=source_version + 1,
            provenance=provenance,
        )
        return self.register(uow, candidate)

    def derived_state(self, ref: str) -> dict | None:
        return self._store.get(self._scope, _DERIVED, ref)
