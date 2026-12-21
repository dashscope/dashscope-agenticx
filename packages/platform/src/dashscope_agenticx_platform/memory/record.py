# -*- coding: utf-8 -*-
"""P01 — MemoryRecord validation (M7, infra-independent).

Memory is a POINTER, never a payload: ``content_ref`` is an ObjectRef into
the ObjectStore/DB and no body text or credential is inlined (plan §4.7).
This validates a MemoryRecord against the frozen M0-E schema plus the
cross-field service rules the schema cannot express:

* verified=true only from business_result/user_correction/manual provenance;
  a derived (model-inferred) record can NEVER be verified;
* manual curation cites a non-null authorization_ref;
* source_ref must pass a trusted-origin admission (set/registry of trusted
  refs or a callable trust predicate); forged/unknown origins are rejected;
* permissions/grants/mandatory policy are NOT memory kinds — they are
  re-resolved from the authority at execution, never stored/trimmed here;
* the pointer carries a pinned digest; supersedes never points at itself.

Fail-closed: any violation yields REJECTED with a reason code, mirroring the
M6 skill definition validator. No model, gateway or DB driver is touched.
"""

from __future__ import annotations

from typing import Callable, Iterable

from ..assets._schema import schema_errors
from ..assets.contribution import scan_sensitive
from ..contracts.errors import ContractError
from ..skills.definition import DefinitionValidation

VERIFIED_SOURCE_TYPES = frozenset(
    {"business_result", "user_correction", "manual"},
)
POLICY_KINDS = frozenset({"permission", "grant", "mandatory_policy", "policy"})

TrustedSources = Callable[[str], bool] | Iterable[str] | None


class MemoryRejected(ContractError):
    """A memory write/curation/policy operation failed a frozen gate."""

    code = "memory_rejected"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def source_admitted(
    source_ref: str,
    trusted_sources: TrustedSources,
) -> bool:
    """Trusted-origin admission for ``source_ref``.

    ``trusted_sources`` may be None (no admission registry configured), a
    callable trust predicate, or an iterable of trusted refs/namespace
    prefixes (exact match or prefix match).
    """
    if trusted_sources is None:
        return True
    if callable(trusted_sources):
        return bool(trusted_sources(source_ref))
    return any(
        source_ref == trusted or source_ref.startswith(trusted)
        for trusted in trusted_sources
    )


def validate_memory_record(
    record: dict,
    *,
    trusted_sources: TrustedSources = None,
) -> DefinitionValidation:
    """Validate schema + semantic invariants; never mutate the input."""
    errors = schema_errors("MemoryRecord", record)
    if errors:
        return _reject("schema_invalid", errors)

    if record["kind"] in POLICY_KINDS:
        return _reject("policy_not_memory")

    content_ref = record["content_ref"]
    if not content_ref.get("digest"):
        return _reject("content_digest_required")

    provenance = record["provenance"]
    source_type = provenance["source_type"]
    if record["verified"] and source_type not in VERIFIED_SOURCE_TYPES:
        return _reject("derived_cannot_verify")
    if source_type == "manual" and not provenance.get("authorization_ref"):
        return _reject("manual_requires_authorization")

    if not source_admitted(record["source_ref"], trusted_sources):
        return _reject("unknown_source")

    if record["supersedes"] == record["memory_id"]:
        return _reject("self_supersede")

    inline = " ".join(
        [
            record["memory_id"],
            record["kind"],
            record["source_ref"],
            content_ref["ref"],
            record["supersedes"] or "",
            provenance.get("source_task_ref") or "",
            provenance.get("authorization_ref") or "",
        ],
    )
    if scan_sensitive(inline):
        return _reject("credentials_in_memory")

    return DefinitionValidation("VALID")
