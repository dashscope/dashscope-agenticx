# -*- coding: utf-8 -*-
"""U02 usage ledger + U08 settlement (infra-independent, M5-A).

The ledger is the authoritative, idempotent usage record. Duplicate or
out-of-order delivery of the same idempotency key never double-bills. A late
ACTUAL supersedes a PROVISIONAL/UNKNOWN estimate by revision delta within one
lineage, so aggregation counts only the lineage head, never the sum of every
revision. Parent/child runs share the root task_id and each usage fact is
counted once; a service actor is never aggregated as a human.

UsageRecord has no frozen state-machine entity, so settlement_state is managed
here directly and validated against the M5-A schema. Every mutation stages into
the caller's UnitOfWork; real PostgreSQL atomic ledger writes are deferred to
infra provisioning.
"""

from __future__ import annotations

from ..contracts.errors import ContractError, IllegalTransition
from ..contracts.uow import InMemoryUnitOfWork
from ..repositories.base import MemoryStore, ScopedRepository, _now

_FIELDS = (
    "usage_id",
    "idempotency_key",
    "task_id",
    "run_id",
    "parent_run_id",
    "call_id",
    "attempt_id",
    "actor_id",
    "actor_type",
    "purpose",
    "expert_id",
    "model_ref",
    "provider",
    "unit",
    "quantity",
    "settlement_state",
    "revision",
    "supersedes_ref",
)


def _usage_record(scope: dict, fields: dict) -> dict:
    record = {
        "schema_version": 1,
        "contract_id": "UsageRecord",
        "scope": dict(scope),
        "created_at": _now(),
        "updated_at": _now(),
    }
    record.update({k: fields[k] for k in _FIELDS})
    return record


class UnknownUsage(ContractError):
    code = "unknown_usage"


class UsageLedger(ScopedRepository):
    """Idempotent usage ledger with revision-delta settlement."""

    entity = "UsageRecord"

    def __init__(self, store: MemoryStore, scope: dict) -> None:
        super().__init__(store, scope)
        self._by_idempotency: dict[str, str] = {}

    def _put(self, uow: InMemoryUnitOfWork, rid: str, record: dict) -> dict:
        self._guard_scope(record)
        stored = dict(record)
        uow.stage(
            lambda: self._store.put(self._scope, self.entity, rid, stored),
        )
        return dict(stored)

    def record_usage(
        self,
        uow: InMemoryUnitOfWork,
        *,
        usage_id: str,
        idempotency_key: str,
        task_id: str,
        run_id: str,
        actor_id: str,
        actor_type: str,
        purpose: str,
        provider: str,
        unit: str,
        quantity: float,
        settlement_state: str = "PROVISIONAL",
        parent_run_id: str | None = None,
        call_id: str | None = None,
        attempt_id: str | None = None,
        expert_id: str | None = None,
        model_ref: str | None = None,
    ) -> dict:
        existing = self._by_idempotency.get(idempotency_key)
        if existing is not None:
            return self._get_required(existing)
        if quantity < 0:
            raise IllegalTransition("usage quantity must be non-negative")
        record = _usage_record(
            self._scope,
            {
                "usage_id": usage_id,
                "idempotency_key": idempotency_key,
                "task_id": task_id,
                "run_id": run_id,
                "parent_run_id": parent_run_id,
                "call_id": call_id,
                "attempt_id": attempt_id,
                "actor_id": actor_id,
                "actor_type": actor_type,
                "purpose": purpose,
                "expert_id": expert_id,
                "model_ref": model_ref,
                "provider": provider,
                "unit": unit,
                "quantity": quantity,
                "settlement_state": settlement_state,
                "revision": 0,
                "supersedes_ref": None,
            },
        )
        self._insert(uow, usage_id, record)
        uow.stage(
            lambda: self._by_idempotency.__setitem__(
                idempotency_key,
                usage_id,
            ),
        )
        return dict(record)

    def _supersede(
        self,
        uow: InMemoryUnitOfWork,
        prior: dict,
        *,
        usage_id: str,
        idempotency_key: str,
        quantity: float,
        settlement_state: str,
    ) -> dict:
        existing = self._by_idempotency.get(idempotency_key)
        if existing is not None:
            return self._get_required(existing)
        if quantity < 0:
            raise IllegalTransition("usage quantity must be non-negative")
        fields = {k: prior[k] for k in _FIELDS}
        fields.update(
            usage_id=usage_id,
            idempotency_key=idempotency_key,
            quantity=quantity,
            settlement_state=settlement_state,
            revision=prior["revision"] + 1,
            supersedes_ref=prior["usage_id"],
        )
        fresh = _usage_record(self._scope, fields)
        self._insert(uow, usage_id, fresh)
        uow.stage(
            lambda: self._by_idempotency.__setitem__(
                idempotency_key,
                usage_id,
            ),
        )
        return dict(fresh)

    def settle_actual(
        self,
        uow: InMemoryUnitOfWork,
        usage_id: str,
        *,
        quantity: float,
        idempotency_key: str,
    ) -> dict:
        prior = self._require(usage_id)
        if prior["settlement_state"] == "ACTUAL":
            raise IllegalTransition("usage already settled ACTUAL")
        return self._supersede(
            uow,
            prior,
            usage_id=f"{usage_id}-actual",
            idempotency_key=idempotency_key,
            quantity=quantity,
            settlement_state="ACTUAL",
        )

    def mark_unknown(
        self,
        uow: InMemoryUnitOfWork,
        usage_id: str,
        *,
        idempotency_key: str,
    ) -> dict:
        prior = self._require(usage_id)
        if prior["settlement_state"] == "ACTUAL":
            raise IllegalTransition("cannot mark settled ACTUAL as UNKNOWN")
        return self._supersede(
            uow,
            prior,
            usage_id=f"{usage_id}-unknown",
            idempotency_key=idempotency_key,
            quantity=prior["quantity"],
            settlement_state="UNKNOWN",
        )

    def reconcile_manual(
        self,
        uow: InMemoryUnitOfWork,
        usage_id: str,
        *,
        quantity: float,
        settlement_state: str,
        idempotency_key: str,
        authorized_by: str,
    ) -> dict:
        if not authorized_by:
            raise UnknownUsage("manual reconciliation requires an authorizer")
        prior = self._require(usage_id)
        return self._supersede(
            uow,
            prior,
            usage_id=f"{usage_id}-reconciled",
            idempotency_key=idempotency_key,
            quantity=quantity,
            settlement_state=settlement_state,
        )

    def _require(self, usage_id: str) -> dict:
        record = self._get(usage_id)
        if record is None:
            raise KeyError(f"UsageRecord {usage_id} not found in scope")
        return record

    def head_of(self, usage_id: str) -> dict:
        record = self._require(usage_id)
        superseded = {
            r["supersedes_ref"]
            for r in self._list()
            if r.get("supersedes_ref")
        }
        head = record
        while head["usage_id"] in superseded:
            nxt = [
                r
                for r in self._list()
                if r.get("supersedes_ref") == head["usage_id"]
            ]
            head = nxt[0]
        return head

    def _heads(self) -> list[dict]:
        records = self._list()
        superseded = {
            r["supersedes_ref"] for r in records if r.get("supersedes_ref")
        }
        return [r for r in records if r["usage_id"] not in superseded]

    def lineage_heads(self) -> list[dict]:
        """Public head projection for reconciliation/cost reports (M5-B)."""
        return self._heads()

    def total_quantity(
        self,
        *,
        task_id: str | None = None,
        run_id: str | None = None,
        purpose: str | None = None,
        actor_type: str | None = None,
        actor_id: str | None = None,
        unit: str | None = None,
    ) -> float:
        total = 0.0
        for record in self._heads():
            if task_id is not None and record["task_id"] != task_id:
                continue
            if run_id is not None and record["run_id"] != run_id:
                continue
            if purpose is not None and record["purpose"] != purpose:
                continue
            if actor_type is not None and record["actor_type"] != actor_type:
                continue
            if actor_id is not None and record["actor_id"] != actor_id:
                continue
            if unit is not None and record["unit"] != unit:
                continue
            total += record["quantity"]
        return total

    def by_actor_type(self, *, task_id: str | None = None) -> dict[str, float]:
        totals: dict[str, float] = {}
        for record in self._heads():
            if task_id is not None and record["task_id"] != task_id:
                continue
            key = record["actor_type"]
            totals[key] = totals.get(key, 0.0) + record["quantity"]
        return totals

    def by_purpose(self, *, task_id: str | None = None) -> dict[str, float]:
        totals: dict[str, float] = {}
        for record in self._heads():
            if task_id is not None and record["task_id"] != task_id:
                continue
            key = record["purpose"]
            totals[key] = totals.get(key, 0.0) + record["quantity"]
        return totals
