# -*- coding: utf-8 -*-
"""J12 minimal ReferenceEnvironmentBackend (M4-B, infra-independent double).

Implements the frozen M0-D ReferenceEnvironmentBackend contract operations
(allocate/inspect/attach/snapshot/restore/stop/gc) over the EnvironmentLease
record authority. It runs a FIXED registered program against a persistent
in-memory workspace and content-addressed snapshot objects — it is NOT a mock
returning preset success, never accepts arbitrary model-generated code, and is
NOT a production isolation backend (T10b). denied capabilities
(arbitrary_continuation / dynamic_inner_approval) raise ControlUnsupported
BEFORE dispatch; there is no host-process fallback.

Real independent-process supervision + real ObjectStore snapshots are deferred
to infra provisioning; the management kernel here is the same one T10b reuses.
"""

from __future__ import annotations

import hashlib
import json
from typing import Callable

from ..contracts.errors import CapabilityDenied, ControlUnsupported
from ..repositories.base import _scope_key
from .errors import (
    ActiveOperations,
    BackendUnavailable,
    DigestMismatch,
    EnvironmentNotFound,
    GcClaimed,
    LeaseExpired,
)
from .lease import EnvironmentLeaseRepository

_DENIED_CAPABILITIES = {
    "arbitrary_continuation": "fixed-program state is not arbitrary code",
    "dynamic_inner_approval": "CONTROL_UNSUPPORTED before dispatch",
    "production_network_isolation": "J12 acceptance is not T10b isolation",
}


def _digest(content: object) -> str:
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _object_ref(content: object) -> dict:
    digest = _digest(content)
    return {"ref": digest, "digest": digest, "schema_version": 1}


class ReferenceEnvironmentBackend:
    """Fixed-program reference backend over the lease record authority."""

    backend_profile = "reference_minimal"
    isolation_evidence = "j12_fixed_program"
    state_restore_scope = "fixed_program_persistent_state"

    def __init__(
        self,
        lease_repo: EnvironmentLeaseRepository,
        *,
        backend_id: str,
        image_digest: str,
        deployment_recovery_generation: int = 0,
    ) -> None:
        self._leases = lease_repo
        self.backend_id = backend_id
        self.image_digest = image_digest
        self.deployment_recovery_generation = deployment_recovery_generation
        self._workspaces: dict[str, dict] = {}
        self._objects: dict[str, object] = {}
        self._programs: dict[str, Callable[[dict, dict], dict]] = {}
        self._available = True

    def declare_program(
        self,
        program_ref: str,
        program: Callable[[dict, dict], dict],
    ) -> None:
        self._programs[program_ref] = program

    @property
    def leases(self) -> EnvironmentLeaseRepository:
        return self._leases

    @property
    def declared_programs(self) -> tuple[str, ...]:
        """Read-only refs of registered programs (pre-dispatch validation)."""
        return tuple(sorted(self._programs))

    def check_capability(self, capability: str) -> None:
        if capability in _DENIED_CAPABILITIES:
            raise ControlUnsupported(_DENIED_CAPABILITIES[capability])

    def set_available(self, available: bool) -> None:
        self._available = available

    def allocate(
        self,
        uow,
        *,
        environment_id: str,
        root_task_id: str,
        run_id: str,
        expires_at: str,
        scope: dict,
    ) -> dict:
        if not self._available:
            raise BackendUnavailable("reference backend unavailable")
        if _scope_key(scope) != _scope_key(self._leases.scope):
            raise CapabilityDenied("cross-scope environment allocation")
        lease = self._leases.allocate(
            uow,
            environment_id=environment_id,
            root_task_id=root_task_id,
            run_id=run_id,
            backend_ref=self.backend_id,
            image_digest=self.image_digest,
            expires_at=expires_at,
            deployment_recovery_generation=self.deployment_recovery_generation,
        )
        if lease["state"] == "ALLOCATING":
            self._workspaces.setdefault(environment_id, {"steps": []})
            lease = self._leases.ready_in_tx(uow, lease)
        return lease

    def inspect(self, environment_id: str) -> dict:
        lease = self._leases.get_lease(environment_id)
        if lease is None:
            raise EnvironmentNotFound(
                f"environment {environment_id} not found",
            )
        return lease

    def attach(
        self,
        uow,
        environment_id: str,
        *,
        run_id: str,
        fencing_token: int,
        expected_generation: int,
    ) -> dict:
        return self._leases.attach(
            uow,
            environment_id,
            run_id=run_id,
            fencing_token=fencing_token,
            expected_generation=expected_generation,
        )

    def run_fixed_program(
        self,
        environment_id: str,
        *,
        program_ref: str,
        inputs: dict,
    ) -> dict:
        self.check_capability("fixed_program_execution")
        lease = self.inspect(environment_id)
        if lease["state"] != "ACTIVE":
            raise ActiveOperations("environment not active")
        if lease["cancellation_epoch"] > 0:
            raise ControlUnsupported("root cancelled; no new actions")
        program = self._programs.get(program_ref)
        if program is None:
            raise CapabilityDenied(f"program {program_ref} not declared")
        workspace = self._workspaces[environment_id]
        output = program(workspace, inputs)
        workspace["steps"].append(
            {"program_ref": program_ref, "output": output},
        )
        return output

    def snapshot(self, environment_id: str) -> dict:
        lease = self.inspect(environment_id)
        if lease["state"] == "GC_CLAIMED":
            raise GcClaimed("cannot snapshot a GC-claimed lease")
        if lease["state"] in ("RELEASED", "FAILED"):
            raise LeaseExpired("lease no longer snapshotable")
        content = self._workspaces.get(environment_id, {"steps": []})
        ref = _object_ref(content)
        self._objects[ref["digest"]] = json.loads(json.dumps(content))
        return ref

    def restore(
        self,
        uow,
        environment_id: str,
        *,
        workspace_manifest_ref: dict,
        expected_generation: int,
        expected_revision: int,
    ) -> dict:
        digest = workspace_manifest_ref["digest"]
        if digest not in self._objects:
            raise DigestMismatch("snapshot object missing; cannot restore")
        content = self._objects[digest]
        if _digest(content) != digest:
            raise DigestMismatch("snapshot content digest mismatch")
        lease = self._leases.restore(
            uow,
            environment_id,
            expected_revision=expected_revision,
            expected_generation=expected_generation,
            workspace_manifest_ref=workspace_manifest_ref,
        )
        self._workspaces[environment_id] = json.loads(json.dumps(content))
        return lease

    def stop(
        self,
        uow,
        environment_id: str,
        *,
        preserve_snapshots: bool,
        expected_revision: int,
        expected_generation: int,
        checkpoint_ref: str | None = None,
    ) -> dict:
        lease = self.inspect(environment_id)
        if lease["active_operation_refs"]:
            raise ActiveOperations("cannot stop with active operations")
        if preserve_snapshots:
            return self._leases.suspend(
                uow,
                environment_id,
                expected_revision=expected_revision,
                checkpoint_ref=checkpoint_ref,
            )
        releasing = self._leases.release(
            uow,
            environment_id,
            expected_revision=expected_revision,
            expected_generation=expected_generation,
        )
        return self._leases.released_in_tx(uow, releasing)

    def gc(
        self,
        uow,
        environment_id: str,
        *,
        expected_generation: int,
        expected_revision: int,
        now: str,
    ) -> dict:
        lease = self._leases.gc_claim(
            uow,
            environment_id,
            expected_revision=expected_revision,
            expected_generation=expected_generation,
            now=now,
        )
        self._workspaces.pop(environment_id, None)
        return lease
