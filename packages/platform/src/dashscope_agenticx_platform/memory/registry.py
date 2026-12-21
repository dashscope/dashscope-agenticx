# -*- coding: utf-8 -*-
"""P01/P03 — Memory registry: scoped repository + lifecycle (M7, infra-free).

An in-memory, scope-partitioned registry over the shared :class:`MemoryStore`
(the same isolation PostgreSQL RLS enforces), mirroring the M6 SkillRegistry:

* immutable per memory_id — a re-write with a different content digest is
  rejected; cross-scope reads never leak and cross-scope writes raise;
* trusted-origin admission + policy-not-memory guard at write time;
* supersedes atomically transitions the prior record to SUPERSEDED in the
  SAME unit of work; a SUPERSEDED/REVOKED/EXPIRED record is never
  resurrected — a correction creates a NEW memory_id;
* invalidate -> REVOKED, expire -> EXPIRED (absolute TTL vs platform clock);
* MemoryPolicy updates are revision-monotonic and CAS-verified so a stale
  worker cannot overwrite a newer policy.

Every mutation STAGES into the caller's :class:`InMemoryUnitOfWork`; real
PostgreSQL persistence is deferred to infra (M7 PARTIAL). No DB driver used.
"""

from __future__ import annotations

from datetime import datetime

from ..contracts.uow import InMemoryUnitOfWork
from ..repositories.base import MemoryStore, ScopedRepository, _now
from .policy import validate_memory_policy
from .record import MemoryRejected, TrustedSources, validate_memory_record

_POLICY = "MemoryPolicy"


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class MemoryRegistry(ScopedRepository):
    """Scope-bound memory catalog + policy CAS. No execution, no model."""

    entity = "MemoryRecord"

    def __init__(
        self,
        store: MemoryStore,
        scope: dict,
        trusted_sources: TrustedSources = None,
    ) -> None:
        super().__init__(store, scope)
        self._trusted_sources = trusted_sources

    def _required(self, memory_id: str) -> dict:
        record = self._get(memory_id)
        if record is None:
            raise MemoryRejected("unknown_memory")
        return record

    def write(self, uow: InMemoryUnitOfWork, record: dict) -> dict:
        """Validate + guard + stage a NEW memory; supersede atomically."""
        validation = validate_memory_record(
            record,
            trusted_sources=self._trusted_sources,
        )
        if not validation.valid:
            raise MemoryRejected(validation.reason or "invalid")
        self._guard_scope(record)
        memory_id = record["memory_id"]
        existing = self._get(memory_id)
        if existing is not None:
            if (
                existing["validity"] != "VALID"
                and record["validity"] == "VALID"
            ):
                raise MemoryRejected("resurrection_forbidden")
            if existing["content_ref"].get("digest") != record[
                "content_ref"
            ].get("digest"):
                raise MemoryRejected("immutable_memory_conflict")
            return existing
        prior_id = record.get("supersedes")
        if prior_id is not None:
            prior = self._get(prior_id)
            if prior is None:
                raise MemoryRejected("unknown_prior_memory")
            if prior["validity"] != "VALID":
                raise MemoryRejected("prior_not_valid")
            superseded = dict(prior)
            superseded["validity"] = "SUPERSEDED"
            superseded["updated_at"] = _now()
            self._insert(uow, prior_id, superseded)
        return self._insert(uow, memory_id, record)

    def get(self, memory_id: str) -> dict | None:
        return self._get(memory_id)

    def list_all(self) -> list[dict]:
        return sorted(self._list(), key=lambda r: r["memory_id"])

    def list_valid(self) -> list[dict]:
        return [r for r in self.list_all() if r["validity"] == "VALID"]

    def invalidate(
        self,
        uow: InMemoryUnitOfWork,
        memory_id: str,
        reason: str,
    ) -> dict:
        """VALID -> REVOKED; a revoked memory is never resurrected."""
        if not reason:
            raise MemoryRejected("reason_required")
        record = self._required(memory_id)
        if record["validity"] == "REVOKED":
            return record
        if record["validity"] != "VALID":
            raise MemoryRejected("invalid_validity_transition")
        new = dict(record)
        new["validity"] = "REVOKED"
        new["updated_at"] = _now()
        return self._insert(uow, memory_id, new)

    def expire(
        self,
        uow: InMemoryUnitOfWork,
        memory_id: str,
        now: str,
    ) -> dict:
        """VALID -> EXPIRED once the absolute TTL boundary has elapsed."""
        record = self._required(memory_id)
        if record["validity"] == "EXPIRED":
            return record
        if record["validity"] != "VALID":
            raise MemoryRejected("invalid_validity_transition")
        if record["expires_at"] is None:
            raise MemoryRejected("expiry_not_set")
        if _parse_ts(now) < _parse_ts(record["expires_at"]):
            raise MemoryRejected("not_yet_expired")
        new = dict(record)
        new["validity"] = "EXPIRED"
        new["updated_at"] = _now()
        return self._insert(uow, memory_id, new)

    def _stage_policy(self, uow: InMemoryUnitOfWork, policy: dict) -> dict:
        stored = dict(policy)
        policy_id = stored["policy_id"]
        uow.stage(
            lambda: self._store.put(self._scope, _POLICY, policy_id, stored),
        )
        return dict(stored)

    def get_policy(self, policy_id: str) -> dict | None:
        return self._store.get(self._scope, _POLICY, policy_id)

    def write_policy(self, uow: InMemoryUnitOfWork, policy: dict) -> dict:
        """First publication of a policy; updates must go through CAS."""
        validation = validate_memory_policy(policy)
        if not validation.valid:
            raise MemoryRejected(validation.reason or "invalid")
        self._guard_scope(policy)
        if self.get_policy(policy["policy_id"]) is not None:
            raise MemoryRejected("policy_exists")
        return self._stage_policy(uow, policy)

    def update_policy(
        self,
        uow: InMemoryUnitOfWork,
        policy: dict,
        *,
        expected_revision: int,
    ) -> dict:
        """Monotonic CAS update: stale expected_revision never overwrites."""
        existing = self.get_policy(policy["policy_id"])
        if existing is None:
            raise MemoryRejected("unknown_policy")
        if expected_revision != existing["revision"]:
            raise MemoryRejected("policy_revision_conflict")
        new = dict(policy)
        new["revision"] = existing["revision"] + 1
        new["updated_at"] = _now()
        validation = validate_memory_policy(new)
        if not validation.valid:
            raise MemoryRejected(validation.reason or "invalid")
        self._guard_scope(new)
        return self._stage_policy(uow, new)
