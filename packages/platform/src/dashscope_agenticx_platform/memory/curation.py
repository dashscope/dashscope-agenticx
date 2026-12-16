# -*- coding: utf-8 -*-
"""P05 — post-task curation guard + invalidation propagation (M7, infra-free).

Curation is NOT an every-round LLM summarize: it runs only at a post-task
boundary, over NEW admitted evidence, under a reserved budget and an
independent purpose (never counted as business task completion). The output
is a Candidate-ONLY proposal (M0-E Candidate, state DRAFT, review PENDING):
curation_strategy=AUTOMATIC_CANDIDATE never auto-publishes memory or skills
into production — publication stays behind the frozen review/publish gate.

Invalidation propagation: when a source record is REVOKED or EXPIRED, every
memory derived from it (source_ref / provenance.source_task_ref lineage,
memory:// derivation or the supersedes chain) is invalidated in the SAME
transaction and can no longer be injected. All changes stage into the
caller's unit of work; a rollback leaves every derived memory untouched.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from ..assets._schema import schema_errors
from ..identity.stores import ScopeViolation
from ..repositories.base import _now, _scope_key
from .record import (
    MemoryRejected,
    TrustedSources,
    source_admitted,
    validate_memory_record,
)
from .registry import MemoryRegistry


@dataclass(frozen=True)
class CurationFacts:
    """Conditions under which post-task curation may run at all."""

    post_task: bool
    new_source_records: int
    budget_reserved: bool
    independent_purpose: bool
    curation_strategy: str = "AUTOMATIC_CANDIDATE"


def guard_curation(facts: CurationFacts) -> None:
    """Raise :class:`MemoryRejected` on the first failing condition."""
    if not facts.post_task:
        raise MemoryRejected("not_post_task")
    if facts.new_source_records <= 0:
        raise MemoryRejected("no_new_evidence")
    if not facts.budget_reserved:
        raise MemoryRejected("curation_budget_required")
    if not facts.independent_purpose:
        raise MemoryRejected("independent_purpose_required")
    if facts.curation_strategy == "MANUAL":
        raise MemoryRejected("manual_strategy_no_auto_curation")


@dataclass(frozen=True)
class CurationProposal:
    """A Candidate-only proposal; ``auto_published`` is always False."""

    candidate: dict
    records: tuple[dict, ...]
    auto_published: bool = False


def propose_curation(
    scope: dict,
    records: list[dict],
    *,
    candidate_id: str,
    source_records: list[str],
    facts: CurationFacts,
    trusted_sources: TrustedSources = None,
) -> CurationProposal:
    """Guard conditions, then build a DRAFT Candidate for human review.

    Never stages or writes anything: the proposal only becomes production
    memory through the frozen Candidate review/publish lifecycle.
    """
    guard_curation(facts)
    if not source_records:
        raise MemoryRejected("source_records_required")
    for ref in source_records:
        if not source_admitted(ref, trusted_sources):
            raise MemoryRejected("unknown_source")
    for record in records:
        if _scope_key(record.get("scope", {})) != _scope_key(scope):
            raise ScopeViolation(
                "curated memory scope does not match the acting scope",
            )
        validation = validate_memory_record(
            record,
            trusted_sources=trusted_sources,
        )
        if not validation.valid:
            raise MemoryRejected(validation.reason or "invalid")
    timestamp = _now()
    digest = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(
                records,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8"),
        ).hexdigest()
    )
    candidate = {
        "schema_version": 1,
        "contract_id": "Candidate",
        "scope": dict(scope),
        "candidate_id": candidate_id,
        "candidate_type": "MEMORY",
        "source_records": sorted(set(source_records)),
        "content_digest": digest,
        "permission_diff_ref": {
            "ref": f"obj://curation/{candidate_id}/permission-diff",
        },
        "test_set_ref": {
            "ref": f"obj://curation/{candidate_id}/test-set",
        },
        "evaluation_ref": None,
        "review": {"reviewer": None, "decision": "PENDING", "reason": None},
        "version": 1,
        "base_skill_digest": None,
        "state": "DRAFT",
        "rejection_reason": None,
        "provenance": "generated",
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    errors = schema_errors("Candidate", candidate)
    if errors:
        raise MemoryRejected("candidate_schema_invalid")
    return CurationProposal(candidate=candidate, records=tuple(records))


def propagate_invalidation(
    registry: MemoryRegistry,
    uow,
    source_ref: str,
) -> list[str]:
    """Stage REVOKED for every memory derived from ``source_ref``.

    Lineage closure: direct source_ref / provenance.source_task_ref match,
    ``memory://<id>`` derivation from an invalidated memory, and the
    supersedes chain (already SUPERSEDED intermediates taint their
    replacements too). Only VALID records transition — non-VALID records
    are already non-injectable and are never resurrected. All changes stage
    into the caller's unit of work — one atomic invalidation transaction.
    """
    revoked_refs = {source_ref}
    tainted: set[str] = set()
    changed: list[str] = []
    while True:
        hit = []
        for rec in registry.list_all():
            memory_id = rec["memory_id"]
            if memory_id in tainted:
                continue
            provenance = rec["provenance"]
            derived = (
                rec["source_ref"] in revoked_refs
                or provenance.get("source_task_ref") in revoked_refs
                or rec["supersedes"] in tainted
            )
            if derived:
                hit.append(rec)
        if not hit:
            break
        for rec in hit:
            memory_id = rec["memory_id"]
            if rec["validity"] == "VALID":
                registry.invalidate(uow, memory_id, "source_invalidated")
                changed.append(memory_id)
            tainted.add(memory_id)
            revoked_refs.add(f"memory://{memory_id}")
    return sorted(changed)
