# -*- coding: utf-8 -*-
"""Shared base for M4-A authoritative repositories (infra-independent).

Repositories are in-memory test doubles that enforce the SAME isolation the
PostgreSQL RLS policies enforce: a shared :class:`MemoryStore` partitions every
record by deployment/tenant/workspace, cross-scope reads never leak and
cross-scope writes raise :class:`ScopeViolation`. State changes are guarded by
the frozen :class:`StateMachine` plus revision CAS and fencing-token ownership.

Every mutation STAGES into the caller's :class:`InMemoryUnitOfWork`; repos
never implicitly commit (the trusted application service owns the transaction).
A rolled-back UoW discards staged mutations, so a failed commit leaves no
partial record. Real PostgreSQL multi-repository atomicity is deferred to infra
provisioning; no database driver is imported and no dependency is added.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, ClassVar

from ..contracts.errors import FencingConflict
from ..contracts.statemachine import StateMachine, default_state_machine
from ..contracts.uow import InMemoryUnitOfWork
from ..identity.stores import ScopeViolation


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scope_key(scope: dict) -> tuple[str, str, str]:
    return (
        scope["deployment_id"],
        scope["tenant_id"],
        scope["workspace_id"],
    )


class MemoryStore:
    """Scope-partitioned in-memory backbone shared by repositories."""

    def __init__(self) -> None:
        self._data: dict[tuple, dict] = {}

    def _key(self, scope: dict, entity: str, rid: str) -> tuple:
        return (*_scope_key(scope), entity, rid)

    def get(self, scope: dict, entity: str, rid: str) -> dict | None:
        record = self._data.get(self._key(scope, entity, rid))
        return dict(record) if record is not None else None

    def put(self, scope: dict, entity: str, rid: str, record: dict) -> None:
        self._data[self._key(scope, entity, rid)] = dict(record)

    def list(self, scope: dict, entity: str) -> list[dict]:
        prefix = (*_scope_key(scope), entity)
        return [dict(r) for key, r in self._data.items() if key[:4] == prefix]


class ScopedRepository:
    """One entity, one scope; CAS/fencing + frozen-transition guarded."""

    entity: ClassVar[str] = ""

    def __init__(
        self,
        store: MemoryStore,
        scope: dict,
        sm: StateMachine | None = None,
    ) -> None:
        self._store = store
        self._scope = dict(scope)
        self._sm = sm or default_state_machine()

    @property
    def scope(self) -> dict:
        return dict(self._scope)

    def _guard_scope(self, record: dict) -> None:
        if _scope_key(record.get("scope", {})) != _scope_key(self._scope):
            raise ScopeViolation(
                "record scope does not match the acting repository scope",
            )

    def _get(self, rid: str) -> dict | None:
        return self._store.get(self._scope, self.entity, rid)

    def _get_required(self, rid: str) -> dict:
        record = self._get(rid)
        if record is None:
            raise KeyError(f"{self.entity} {rid} not found in scope")
        return record

    def _list(self) -> list[dict]:
        return self._store.list(self._scope, self.entity)

    def _insert(self, uow: InMemoryUnitOfWork, rid: str, record: dict) -> dict:
        self._guard_scope(record)
        stored = dict(record)
        uow.stage(
            lambda: self._store.put(self._scope, self.entity, rid, stored),
        )
        return dict(stored)

    def _transition(
        self,
        uow: InMemoryUnitOfWork,
        rid: str,
        trigger: str,
        to: str,
        *,
        expected_revision: int | None = None,
        fencing_token: int | None = None,
        mutate: Callable[[dict], None] | None = None,
    ) -> dict:
        """Validate ownership + CAS + frozen transition, then stage it."""
        record = self._get_required(rid)
        if (
            fencing_token is not None
            and "fencing_token" in record
            and fencing_token != record["fencing_token"]
        ):
            raise FencingConflict(
                f"{self.entity} {rid}: stale or unknown fencing token "
                f"{fencing_token} != {record['fencing_token']}",
            )
        if (
            expected_revision is not None
            and "revision" in record
            and expected_revision != record["revision"]
        ):
            raise FencingConflict(
                f"{self.entity} {rid}: revision CAS mismatch "
                f"{expected_revision} != {record['revision']}",
            )
        self._sm.check(self.entity, record["state"], trigger, to)
        new = dict(record)
        new["state"] = to
        new["updated_at"] = _now()
        if "revision" in new:
            new["revision"] = record["revision"] + 1
        if mutate is not None:
            mutate(new)
        uow.stage(
            lambda: self._store.put(self._scope, self.entity, rid, new),
        )
        return new


def new_record(
    entity: str,
    scope: dict,
    state: str,
    **fields: Any,
) -> dict:
    """Build a baseline authoritative record (state + scope + timestamps)."""
    record = {
        "schema_version": 1,
        "contract_id": entity,
        "scope": dict(scope),
        "state": state,
        "created_at": _now(),
        "updated_at": _now(),
    }
    record.update(fields)
    return record
