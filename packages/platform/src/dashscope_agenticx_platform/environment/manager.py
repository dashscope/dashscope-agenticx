# -*- coding: utf-8 -*-
"""J12 EnvironmentManager — authoritative lease lifecycle (M4-B).

The manager (never a worker) owns allocate/renew/reattach/snapshot-rebuild/
suspend/resume/release/GC. A lease generation change revokes gateway grants and
stops new actions; root cancellation bumps cancellation_epoch and revokes the
scope epoch. Snapshot-rebuild re-issues grants at the CURRENT
deployment_recovery_generation — expired tokens are never restored. The same
kernel is reused by T10b against a production SandboxBackend (infra).
"""

from __future__ import annotations

from ..gateway import RevocationAuthority
from .backend import ReferenceEnvironmentBackend
from .errors import ActiveOperations


class EnvironmentManager:
    """DB-authoritative environment lifecycle bound to the revocation epoch."""

    def __init__(
        self,
        backend: ReferenceEnvironmentBackend,
        authority: RevocationAuthority,
    ) -> None:
        self._backend = backend
        self._authority = authority

    @property
    def backend(self) -> ReferenceEnvironmentBackend:
        return self._backend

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
        return self._backend.allocate(
            uow,
            environment_id=environment_id,
            root_task_id=root_task_id,
            run_id=run_id,
            expires_at=expires_at,
            scope=scope,
        )

    def reattach(
        self,
        uow,
        environment_id: str,
        *,
        run_id: str,
        fencing_token: int,
        expected_generation: int,
    ) -> dict:
        return self._backend.attach(
            uow,
            environment_id,
            run_id=run_id,
            fencing_token=fencing_token,
            expected_generation=expected_generation,
        )

    def suspend(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
        checkpoint_ref: str | None = None,
    ) -> dict:
        lease = self._backend.stop(
            uow,
            environment_id,
            preserve_snapshots=True,
            expected_revision=expected_revision,
            expected_generation=self._backend.inspect(environment_id)[
                "generation"
            ],
            checkpoint_ref=checkpoint_ref,
        )
        return lease

    def snapshot_rebuild(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        lease = self._backend.inspect(environment_id)
        if lease["state"] != "SUSPENDED":
            raise ActiveOperations(
                "snapshot_rebuild requires a suspended lease",
            )
        generation = lease["generation"]
        snapshot = self._backend.snapshot(environment_id)
        rebuilt = self._backend.restore(
            uow,
            environment_id,
            workspace_manifest_ref=snapshot,
            expected_generation=generation,
            expected_revision=expected_revision,
        )
        self._authority.revoke(lease["scope"])
        return {"lease": rebuilt, "snapshot": snapshot}

    def resume(
        self,
        uow,
        environment_id: str,
        *,
        workspace_manifest_ref: dict,
        expected_revision: int,
    ) -> dict:
        lease = self._backend.inspect(environment_id)
        rebuilt = self._backend.restore(
            uow,
            environment_id,
            workspace_manifest_ref=workspace_manifest_ref,
            expected_generation=lease["generation"],
            expected_revision=expected_revision,
        )
        self._authority.revoke(lease["scope"])
        return rebuilt

    def release(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        lease = self._backend.inspect(environment_id)
        return self._backend.stop(
            uow,
            environment_id,
            preserve_snapshots=False,
            expected_revision=expected_revision,
            expected_generation=lease["generation"],
        )

    def gc(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
        now: str,
    ) -> dict:
        lease = self._backend.inspect(environment_id)
        return self._backend.gc(
            uow,
            environment_id,
            expected_generation=lease["generation"],
            expected_revision=expected_revision,
            now=now,
        )

    def cancel_root(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        lease = self._backend.inspect(environment_id)
        cancelled = self._backend.leases.cancel_root(
            uow,
            environment_id,
            expected_revision=expected_revision,
        )
        self._authority.revoke(lease["scope"])
        return cancelled
