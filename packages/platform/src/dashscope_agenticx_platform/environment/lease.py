# -*- coding: utf-8 -*-
"""J12 EnvironmentLease authoritative repository (M4-B, infra-independent).

The EnvironmentManager owns lease lifecycle (workers never own it); the
frozen M0-B EnvironmentLease state table is the single transition authority.
A lease is bound to a generation: a generation change stops new actions and
revokes gateway grants; GC is blocked while active-operation / checkpoint
refs are unresolved and only claims a RELEASED, expired lease at the expected
generation (a late restore never revives a GC_CLAIMED lease). Root
cancellation bumps cancellation_epoch.

In-memory record authority over the shared MemoryStore/ScopedRepository +
UoW; real backend resources / ObjectStore snapshots are the
ReferenceEnvironmentBackend double now, production SandboxBackend at T10b
(infra).
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..contracts.errors import FencingConflict
from ..repositories.base import ScopedRepository, _now, new_record
from .errors import ActiveOperations, GcBlocked, GenerationChanged


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc,
    )


class EnvironmentLeaseRepository(ScopedRepository):
    """Authoritative EnvironmentLease lifecycle (generation + ref-bound GC)."""

    entity = "EnvironmentLease"

    def __init__(self, store, scope, sm=None) -> None:
        super().__init__(store, scope, sm)
        self._by_alloc: dict[tuple, str] = {}

    def allocate(
        self,
        uow,
        *,
        environment_id: str,
        root_task_id: str,
        run_id: str,
        backend_ref: str,
        image_digest: str,
        expires_at: str,
        deployment_recovery_generation: int = 0,
        generation: int = 0,
        workspace_manifest_ref: dict | None = None,
    ) -> dict:
        key = (root_task_id, run_id, generation)
        existing = self._by_alloc.get(key)
        if existing is not None:
            return self._get_required(existing)
        record = new_record(
            self.entity,
            self.scope,
            "ALLOCATING",
            environment_id=environment_id,
            generation=generation,
            root_task_id=root_task_id,
            run_id=run_id,
            backend_ref=backend_ref,
            image_digest=image_digest,
            deployment_recovery_generation=deployment_recovery_generation,
            workspace_manifest_ref=workspace_manifest_ref,
            lease_owner="environment-manager",
            expires_at=expires_at,
            active_operation_refs=[],
            checkpoint_refs=[],
            cancellation_epoch=0,
            revision=0,
        )
        self._insert(uow, environment_id, record)
        uow.stage(lambda: self._by_alloc.__setitem__(key, environment_id))
        return dict(record)

    def get_lease(self, environment_id: str) -> dict | None:
        return self._get(environment_id)

    def list_leases(self) -> list[dict]:
        return self._list()

    def _check_generation(
        self,
        record: dict,
        expected_generation: int,
    ) -> None:
        if record["generation"] != expected_generation:
            raise GenerationChanged(
                f"lease gen {record['generation']} != {expected_generation}",
            )

    def ready(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        return self._transition(
            uow,
            environment_id,
            "backend_ready",
            "ACTIVE",
            expected_revision=expected_revision,
        )

    def ready_in_tx(self, uow, record: dict) -> dict:
        return self._advance(uow, record, "backend_ready", "ACTIVE")

    def released_in_tx(self, uow, record: dict) -> dict:
        return self._advance(uow, record, "backend_released", "RELEASED")

    def _advance(
        self,
        uow,
        record: dict,
        trigger: str,
        to: str,
        *,
        mutate=None,
    ) -> dict:
        self._sm.check(self.entity, record["state"], trigger, to)
        new = dict(record)
        new["state"] = to
        new["updated_at"] = _now()
        if "revision" in new:
            new["revision"] = record["revision"] + 1
        if mutate is not None:
            mutate(new)
        environment_id = new["environment_id"]
        uow.stage(
            lambda: self._store.put(
                self._scope,
                self.entity,
                environment_id,
                new,
            ),
        )
        return dict(new)

    def fail_allocation(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        return self._transition(
            uow,
            environment_id,
            "allocation_failed",
            "FAILED",
            expected_revision=expected_revision,
        )

    def attach(
        self,
        uow,
        environment_id: str,
        *,
        run_id: str,
        fencing_token: int,
        expected_generation: int,
    ) -> dict:
        record = self._get(environment_id)
        if record is None:
            raise KeyError(
                f"EnvironmentLease {environment_id} not found in scope",
            )
        self._check_generation(record, expected_generation)
        new = dict(record)
        new["run_id"] = run_id
        new["attached_fencing_token"] = fencing_token
        new["revision"] = record["revision"] + 1
        uow.stage(
            lambda: self._store.put(
                self._scope,
                self.entity,
                environment_id,
                new,
            ),
        )
        return dict(new)

    def suspend(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
        checkpoint_ref: str | None = None,
    ) -> dict:
        def mutate(rec: dict) -> None:
            if checkpoint_ref is not None:
                rec["checkpoint_refs"] = [
                    *rec["checkpoint_refs"],
                    checkpoint_ref,
                ]

        return self._transition(
            uow,
            environment_id,
            "idle_suspend",
            "SUSPENDED",
            expected_revision=expected_revision,
            mutate=mutate,
        )

    def restore(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
        expected_generation: int,
        workspace_manifest_ref: dict,
    ) -> dict:
        record = self._get(environment_id)
        if record is None:
            raise KeyError(
                f"EnvironmentLease {environment_id} not found in scope",
            )
        self._check_generation(record, expected_generation)

        def mutate(rec: dict) -> None:
            rec["generation"] = rec["generation"] + 1
            rec["workspace_manifest_ref"] = dict(workspace_manifest_ref)

        return self._transition(
            uow,
            environment_id,
            "restore",
            "ACTIVE",
            expected_revision=expected_revision,
            mutate=mutate,
        )

    def _guard_refs_empty(self, record: dict) -> None:
        if record["active_operation_refs"] or record["checkpoint_refs"]:
            raise ActiveOperations(
                "release/GC blocked while operation/checkpoint refs remain",
            )

    def release(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
        expected_generation: int,
    ) -> dict:
        record = self._get(environment_id)
        if record is None:
            raise KeyError(
                f"EnvironmentLease {environment_id} not found in scope",
            )
        self._check_generation(record, expected_generation)
        self._guard_refs_empty(record)
        return self._transition(
            uow,
            environment_id,
            "release",
            "RELEASING",
            expected_revision=expected_revision,
        )

    def released(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        return self._transition(
            uow,
            environment_id,
            "backend_released",
            "RELEASED",
            expected_revision=expected_revision,
        )

    def gc_claim(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
        expected_generation: int,
        now: str,
    ) -> dict:
        record = self._get(environment_id)
        if record is None:
            raise KeyError(
                f"EnvironmentLease {environment_id} not found in scope",
            )
        self._check_generation(record, expected_generation)
        self._guard_refs_empty(record)
        if _parse(now) <= _parse(record["expires_at"]):
            raise GcBlocked(
                "lease not expired; GC cannot claim recoverable work",
            )
        return self._transition(
            uow,
            environment_id,
            "gc_claim",
            "GC_CLAIMED",
            expected_revision=expected_revision,
        )

    def lost(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        return self._transition(
            uow,
            environment_id,
            "backend_lost_unrecoverable",
            "FAILED",
            expected_revision=expected_revision,
        )

    def cancel_root(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        record = self._get(environment_id)
        if record is None:
            raise KeyError(
                f"EnvironmentLease {environment_id} not found in scope",
            )
        if record["revision"] != expected_revision:
            raise FencingConflict("stale lease revision")
        new = dict(record)
        new["cancellation_epoch"] = record["cancellation_epoch"] + 1
        new["revision"] = record["revision"] + 1
        uow.stage(
            lambda: self._store.put(
                self._scope,
                self.entity,
                environment_id,
                new,
            ),
        )
        return dict(new)

    def add_active_operation(
        self,
        uow,
        environment_id: str,
        op_ref: str,
    ) -> dict:
        return self._mutate_refs(
            uow,
            environment_id,
            "active_operation_refs",
            op_ref,
            True,
        )

    def remove_active_operation(
        self,
        uow,
        environment_id: str,
        op_ref: str,
    ) -> dict:
        return self._mutate_refs(
            uow,
            environment_id,
            "active_operation_refs",
            op_ref,
            False,
        )

    def add_checkpoint_ref(self, uow, environment_id: str, ref: str) -> dict:
        return self._mutate_refs(
            uow,
            environment_id,
            "checkpoint_refs",
            ref,
            True,
        )

    def remove_checkpoint_ref(
        self,
        uow,
        environment_id: str,
        ref: str,
    ) -> dict:
        return self._mutate_refs(
            uow,
            environment_id,
            "checkpoint_refs",
            ref,
            False,
        )

    def _mutate_refs(
        self,
        uow,
        environment_id: str,
        field: str,
        ref: str,
        add: bool,
    ) -> dict:
        record = self._get(environment_id)
        if record is None:
            raise KeyError(
                f"EnvironmentLease {environment_id} not found in scope",
            )
        new = dict(record)
        refs = list(record[field])
        if add and ref not in refs:
            refs.append(ref)
        elif not add and ref in refs:
            refs.remove(ref)
        new[field] = refs
        new["revision"] = record["revision"] + 1
        uow.stage(
            lambda: self._store.put(
                self._scope,
                self.entity,
                environment_id,
                new,
            ),
        )
        return dict(new)
