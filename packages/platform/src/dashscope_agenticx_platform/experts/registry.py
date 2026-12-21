# -*- coding: utf-8 -*-
"""E03/E05 — Expert registry, tenant binding and lifecycle (M6, infra-free).

Extends the M2/E00a resolver/builder into full asset management without a
second resolver. In-memory and scope-partitioned over the shared
:class:`MemoryStore`:

* immutable pinned versions (re-register with a different digest is rejected);
* a tenant Binding pins the expert digest + environment and NEVER modifies a
  shared workspace Profile and NEVER carries tenant secrets;
* publication/revocation run the frozen Candidate lifecycle + E05 publish
  guard; an upgrade pins a new version and never swaps an in-flight Run's
  version.

Mutations STAGE into the caller UoW; real PostgreSQL persistence is deferred
(M6 PARTIAL). No DB driver, model or gateway is touched.
"""

from __future__ import annotations

from ..assets.contribution import scan_sensitive
from ..assets.lifecycle import (
    AssetLifecycle,
    PublishFacts,
    guard_advance,
    guard_publish,
    guard_revoke,
)
from ..contracts.errors import ContractError
from ..contracts.uow import InMemoryUnitOfWork
from ..identity.stores import ScopeViolation
from ..repositories.base import MemoryStore, _now
from .definition import validate_expert_definition

_DEFINITION = "ExpertDefinition"
_BINDING = "ExpertBinding"


class ExpertRejected(ContractError):
    code = "expert_rejected"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _rid(expert_id: str, expert_version: str) -> str:
    return f"{expert_id}@{expert_version}"


def _scope_key(scope: dict) -> tuple:
    return (scope["deployment_id"], scope["tenant_id"], scope["workspace_id"])


class ExpertRegistry:
    """Scope-bound expert asset catalog + tenant bindings. No execution."""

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

    def register(self, uow: InMemoryUnitOfWork, definition: dict) -> dict:
        validation = validate_expert_definition(definition)
        if not validation.valid:
            raise ExpertRejected(validation.reason or "invalid")
        if _scope_key(definition["scope"]) != _scope_key(self._scope):
            raise ScopeViolation("expert scope does not match acting registry")
        rid = _rid(definition["expert_id"], definition["expert_version"])
        existing = self._store.get(self._scope, _DEFINITION, rid)
        if existing is not None:
            if existing["expert_digest"] != definition["expert_digest"]:
                raise ExpertRejected("immutable_version_conflict")
            return existing
        stored = dict(definition)
        uow.stage(
            lambda: self._store.put(self._scope, _DEFINITION, rid, stored),
        )
        return dict(stored)

    def get(self, expert_id: str, expert_version: str) -> dict | None:
        return self._store.get(
            self._scope,
            _DEFINITION,
            _rid(expert_id, expert_version),
        )

    def _get_required(self, expert_id: str, expert_version: str) -> dict:
        record = self.get(expert_id, expert_version)
        if record is None:
            raise ExpertRejected("unknown_expert")
        return record

    def bind(
        self,
        uow: InMemoryUnitOfWork,
        *,
        binding_id: str,
        expert_id: str,
        expert_version: str,
        environment_ref: str,
    ) -> dict:
        definition = self._get_required(expert_id, expert_version)
        binding = {
            "schema_version": 1,
            "contract_id": "ExpertBinding",
            "scope": dict(self._scope),
            "binding_id": binding_id,
            "expert_id": expert_id,
            "expert_version": expert_version,
            "expert_digest": definition["expert_digest"],
            "environment_ref": environment_ref,
            "revision": 0,
            "created_at": _now(),
            "updated_at": _now(),
        }
        # A tenant binding carries references only — never tenant secrets.
        if scan_sensitive(str(binding)):
            raise ExpertRejected("secrets_in_binding")
        stored = dict(binding)
        uow.stage(
            lambda: self._store.put(self._scope, _BINDING, binding_id, stored),
        )
        return dict(stored)

    def advance(
        self,
        uow: InMemoryUnitOfWork,
        expert_id: str,
        expert_version: str,
        trigger: str,
        to: str,
    ) -> dict:
        definition = self._get_required(expert_id, expert_version)
        guard_advance(trigger, to)
        self._lifecycle.transition(definition["status"], trigger, to)
        new = dict(definition)
        new["status"] = to
        rid = _rid(expert_id, expert_version)
        uow.stage(lambda: self._store.put(self._scope, _DEFINITION, rid, new))
        return new

    def publish(
        self,
        uow: InMemoryUnitOfWork,
        expert_id: str,
        expert_version: str,
        facts: PublishFacts,
    ) -> dict:
        definition = self._get_required(expert_id, expert_version)
        guard_publish(facts)
        self._lifecycle.transition(
            definition["status"],
            "publish",
            "PUBLISHED",
        )
        new = dict(definition)
        new["status"] = "PUBLISHED"
        rid = _rid(expert_id, expert_version)
        uow.stage(lambda: self._store.put(self._scope, _DEFINITION, rid, new))
        return new

    def revoke(
        self,
        uow: InMemoryUnitOfWork,
        expert_id: str,
        expert_version: str,
        reason: str,
    ) -> dict:
        definition = self._get_required(expert_id, expert_version)
        guard_revoke(reason)
        trigger = (
            "revoke"
            if definition["status"] == "PUBLISHED"
            else "source_revoked"
        )
        self._lifecycle.transition(definition["status"], trigger, "REVOKED")
        new = dict(definition)
        new["status"] = "REVOKED"
        rid = _rid(expert_id, expert_version)
        uow.stage(lambda: self._store.put(self._scope, _DEFINITION, rid, new))
        return new
