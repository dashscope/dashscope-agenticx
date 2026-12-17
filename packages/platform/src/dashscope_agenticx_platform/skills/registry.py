# -*- coding: utf-8 -*-
"""S02/S03/S04 — Skills Registry, Binding and lifecycle (M6, infra-free).

An in-memory, scope-partitioned registry over the shared :class:`MemoryStore`
(the same isolation PostgreSQL RLS enforces). It delivers the standalone skill
asset lifecycle without a second scheduling/permission system:

* immutable pinned versions — re-registering a version with a new digest
  is rejected; cross-scope reads never leak and cross-scope writes raise;
* Binding pins the digest and never auto-swaps mid-run; activation/loading and
  execution/acceptance are recorded SEPARATELY (loading is not success,
  EXECUTED is not ACCEPTED);
* publication runs the frozen Candidate lifecycle + the E05 publish guard;
  revocation stops new affected actions (bindings suspended), never silently
  swaps a running version.

Every mutation STAGES into the caller's :class:`InMemoryUnitOfWork`; real
PostgreSQL persistence is deferred to infra (M6 PARTIAL). No DB driver used.
"""

from __future__ import annotations

from ..assets._schema import schema_errors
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
from .definition import validate_skill_definition

_DEFINITION = "SkillDefinition"
_BINDING = "SkillBinding"


class SkillRejected(ContractError):
    code = "skill_rejected"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _rid(skill_id: str, skill_version: str) -> str:
    return f"{skill_id}@{skill_version}"


def _scope_key(scope: dict) -> tuple:
    return (scope["deployment_id"], scope["tenant_id"], scope["workspace_id"])


class SkillRegistry:
    """Scope-bound skill asset catalog + bindings. No execution, no model."""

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
            raise ScopeViolation("skill scope does not match acting registry")

    def register(self, uow: InMemoryUnitOfWork, definition: dict) -> dict:
        validation = validate_skill_definition(definition)
        if not validation.valid:
            raise SkillRejected(validation.reason or "invalid")
        self._guard_scope(definition)
        rid = _rid(definition["skill_id"], definition["skill_version"])
        existing = self._store.get(self._scope, _DEFINITION, rid)
        if existing is not None:
            if existing["skill_digest"] != definition["skill_digest"]:
                raise SkillRejected("immutable_version_conflict")
            return existing
        stored = dict(definition)
        uow.stage(
            lambda: self._store.put(self._scope, _DEFINITION, rid, stored),
        )
        return dict(stored)

    def get(self, skill_id: str, skill_version: str) -> dict | None:
        return self._store.get(
            self._scope,
            _DEFINITION,
            _rid(skill_id, skill_version),
        )

    def _get_required(self, skill_id: str, skill_version: str) -> dict:
        record = self.get(skill_id, skill_version)
        if record is None:
            raise SkillRejected("unknown_skill")
        return record

    def bind(
        self,
        uow: InMemoryUnitOfWork,
        *,
        binding_id: str,
        skill_id: str,
        skill_version: str,
        environment_ref: str,
        requested_capabilities: list[str],
        effective_capabilities: list[str],
        params_ref: dict,
        policy: dict,
        resource_refs: list[dict] | None = None,
        connection_binding_ref: str | None = None,
    ) -> dict:
        definition = self._get_required(skill_id, skill_version)
        requested = sorted(set(requested_capabilities))
        effective = sorted(set(effective_capabilities))
        if not set(effective) <= set(requested):
            raise SkillRejected("effective_not_subset_of_requested")
        binding = {
            "schema_version": 1,
            "contract_id": "SkillBinding",
            "scope": dict(self._scope),
            "binding_id": binding_id,
            "skill_id": skill_id,
            "skill_version": skill_version,
            "skill_digest": definition["skill_digest"],
            "environment_ref": environment_ref,
            "params_ref": dict(params_ref),
            "resource_refs": list(resource_refs or []),
            "policy": dict(policy),
            "connection_binding_ref": connection_binding_ref,
            "requested_capabilities": requested,
            "effective_capabilities": effective,
            "activation_state": "INACTIVE",
            "execution_state": "NOT_EXECUTED",
            "activated_at": None,
            "revision": 0,
            "created_at": _now(),
            "updated_at": _now(),
        }
        errors = schema_errors("SkillBinding", binding)
        if errors:
            raise SkillRejected("binding_schema_invalid")
        stored = dict(binding)
        uow.stage(
            lambda: self._store.put(self._scope, _BINDING, binding_id, stored),
        )
        return dict(stored)

    def _binding(self, binding_id: str) -> dict:
        record = self._store.get(self._scope, _BINDING, binding_id)
        if record is None:
            raise SkillRejected("unknown_binding")
        return record

    def _stage_binding(self, uow: InMemoryUnitOfWork, binding: dict) -> dict:
        new = dict(binding)
        new["revision"] = binding["revision"] + 1
        new["updated_at"] = _now()
        rid = new["binding_id"]
        uow.stage(lambda: self._store.put(self._scope, _BINDING, rid, new))
        return new

    def activate(self, uow: InMemoryUnitOfWork, binding_id: str) -> dict:
        binding = self._binding(binding_id)
        if binding["activation_state"] != "INACTIVE":
            raise SkillRejected("not_inactive")
        binding["activation_state"] = "ACTIVATED"
        binding["activated_at"] = _now()
        return self._stage_binding(uow, binding)

    def load(self, uow: InMemoryUnitOfWork, binding_id: str) -> dict:
        binding = self._binding(binding_id)
        if binding["activation_state"] != "ACTIVATED":
            raise SkillRejected("not_activated")
        binding["activation_state"] = "LOADED"
        return self._stage_binding(uow, binding)

    def record_execution(
        self,
        uow: InMemoryUnitOfWork,
        binding_id: str,
        execution_state: str,
    ) -> dict:
        binding = self._binding(binding_id)
        # Any execution beyond NOT_EXECUTED requires LOADED activation; loading
        # alone is never recorded as execution, and EXECUTED is not ACCEPTED.
        if binding["activation_state"] != "LOADED":
            raise SkillRejected("execution_requires_loaded")
        if execution_state not in {
            "EXECUTING",
            "EXECUTED",
            "ACCEPTED",
            "FAILED",
        }:
            raise SkillRejected("invalid_execution_state")
        binding["execution_state"] = execution_state
        return self._stage_binding(uow, binding)

    def advance(
        self,
        uow: InMemoryUnitOfWork,
        skill_id: str,
        skill_version: str,
        trigger: str,
        to: str,
    ) -> dict:
        definition = self._get_required(skill_id, skill_version)
        guard_advance(trigger, to)
        self._lifecycle.transition(definition["status"], trigger, to)
        new = dict(definition)
        new["status"] = to
        rid = _rid(skill_id, skill_version)
        uow.stage(lambda: self._store.put(self._scope, _DEFINITION, rid, new))
        return new

    def publish(
        self,
        uow: InMemoryUnitOfWork,
        skill_id: str,
        skill_version: str,
        facts: PublishFacts,
    ) -> dict:
        definition = self._get_required(skill_id, skill_version)
        guard_publish(facts)
        self._lifecycle.transition(
            definition["status"],
            "publish",
            "PUBLISHED",
        )
        new = dict(definition)
        new["status"] = "PUBLISHED"
        rid = _rid(skill_id, skill_version)
        uow.stage(lambda: self._store.put(self._scope, _DEFINITION, rid, new))
        return new

    def revoke(
        self,
        uow: InMemoryUnitOfWork,
        skill_id: str,
        skill_version: str,
        reason: str,
    ) -> dict:
        definition = self._get_required(skill_id, skill_version)
        guard_revoke(reason)
        trigger = (
            "revoke"
            if definition["status"] == "PUBLISHED"
            else "source_revoked"
        )
        self._lifecycle.transition(definition["status"], trigger, "REVOKED")
        new = dict(definition)
        new["status"] = "REVOKED"
        rid = _rid(skill_id, skill_version)
        uow.stage(lambda: self._store.put(self._scope, _DEFINITION, rid, new))
        # Revocation stops NEW affected actions: suspend each binding pinned
        # to this version. In-flight execution_state is preserved, not swapped.
        for binding in self._store.list(self._scope, _BINDING):
            if (
                binding["skill_id"] == skill_id
                and binding["skill_version"] == skill_version
                and binding["activation_state"] not in {"REVOKED", "SUSPENDED"}
            ):
                suspended = dict(binding)
                suspended["activation_state"] = "SUSPENDED"
                self._stage_binding(uow, suspended)
        return new
