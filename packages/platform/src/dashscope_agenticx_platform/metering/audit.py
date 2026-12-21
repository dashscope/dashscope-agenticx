# -*- coding: utf-8 -*-
"""U05 authoritative audit + idempotent outbox (infra-independent, M5-A).

The AuditRecord is the authoritative, fail-closed audit fact: when
audit_required is true it must commit in the SAME transaction as the action it
authorizes, so a rolled-back action leaves no audit and a committed action
always has one. Optional Sink delivery is best-effort and never gates the
authoritative write.

The OutboxMessage gives at-least-once, idempotent delivery: a monotonic
delivery_cursor survives restart so a resumed relay never re-delivers below the
cursor, and a failed Sink attempt is retryable without losing the message.

Neither record has a frozen state-machine entity; settlement/delivery state is
managed here and validated against the M5-A schemas. Every mutation stages into
the caller's UnitOfWork; real transactional outbox delivery is deferred to
infra provisioning.
"""

from __future__ import annotations

from typing import Callable

from ..contracts.uow import InMemoryUnitOfWork
from ..repositories.base import MemoryStore, ScopedRepository, _now


class AuditRepository(ScopedRepository):
    """Authoritative, idempotent, fail-closed audit ledger."""

    entity = "AuditRecord"

    def __init__(self, store: MemoryStore, scope: dict) -> None:
        super().__init__(store, scope)
        self._by_idempotency: dict[str, str] = {}

    def record(
        self,
        uow: InMemoryUnitOfWork,
        *,
        audit_id: str,
        idempotency_key: str,
        event_type: str,
        actor_id: str,
        actor_type: str,
        decision: str,
        audit_required: bool,
        policy_ref: str,
        policy_revision: int,
        task_id: str | None = None,
        run_id: str | None = None,
        action_ref: str | None = None,
        detail_ref: str | None = None,
    ) -> dict:
        existing = self._by_idempotency.get(idempotency_key)
        if existing is not None:
            return self._get_required(existing)
        record = {
            "schema_version": 1,
            "contract_id": self.entity,
            "scope": dict(self._scope),
            "audit_id": audit_id,
            "idempotency_key": idempotency_key,
            "event_type": event_type,
            "actor_id": actor_id,
            "actor_type": actor_type,
            "task_id": task_id,
            "run_id": run_id,
            "action_ref": action_ref,
            "policy_ref": policy_ref,
            "policy_revision": policy_revision,
            "decision": decision,
            "audit_required": audit_required,
            "detail_ref": detail_ref,
            "created_at": _now(),
        }
        self._insert(uow, audit_id, record)
        uow.stage(
            lambda: self._by_idempotency.__setitem__(
                idempotency_key,
                audit_id,
            ),
        )
        return dict(record)

    def get_audit(self, audit_id: str) -> dict | None:
        return self._get(audit_id)

    def list_audits(self) -> list[dict]:
        return self._list()


class OutboxRepository(ScopedRepository):
    """Idempotent outbox with a restart-safe delivery cursor."""

    entity = "OutboxMessage"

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

    def enqueue(
        self,
        uow: InMemoryUnitOfWork,
        *,
        outbox_id: str,
        idempotency_key: str,
        aggregate_ref: str,
        event_type: str,
        payload_ref: str,
    ) -> dict:
        existing = self._by_idempotency.get(idempotency_key)
        if existing is not None:
            return self._get_required(existing)
        record = {
            "schema_version": 1,
            "contract_id": self.entity,
            "scope": dict(self._scope),
            "outbox_id": outbox_id,
            "idempotency_key": idempotency_key,
            "aggregate_ref": aggregate_ref,
            "event_type": event_type,
            "payload_ref": payload_ref,
            "state": "PENDING",
            "delivery_cursor": 0,
            "attempt_count": 0,
            "delivered_at": None,
            "created_at": _now(),
            "updated_at": _now(),
        }
        self._insert(uow, outbox_id, record)
        uow.stage(
            lambda: self._by_idempotency.__setitem__(
                idempotency_key,
                outbox_id,
            ),
        )
        return dict(record)

    def deliver(
        self,
        uow: InMemoryUnitOfWork,
        outbox_id: str,
        *,
        cursor: int,
        sink: Callable[[str], bool],
    ) -> dict:
        record = self._get(outbox_id)
        if record is None:
            raise KeyError(f"OutboxMessage {outbox_id} not found in scope")
        if (
            record["state"] == "DELIVERED"
            and cursor <= record["delivery_cursor"]
        ):
            return record
        new = dict(record)
        new["attempt_count"] = record["attempt_count"] + 1
        new["updated_at"] = _now()
        if sink(record["payload_ref"]):
            new["state"] = "DELIVERED"
            new["delivery_cursor"] = cursor
            new["delivered_at"] = _now()
        else:
            new["state"] = "FAILED"
        return self._put(uow, outbox_id, new)

    def pending(self) -> list[dict]:
        return [r for r in self._list() if r["state"] in ("PENDING", "FAILED")]

    def get_message(self, outbox_id: str) -> dict | None:
        return self._get(outbox_id)

    def list_messages(self) -> list[dict]:
        return self._list()
