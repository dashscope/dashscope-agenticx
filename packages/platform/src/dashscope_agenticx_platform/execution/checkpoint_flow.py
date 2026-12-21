# -*- coding: utf-8 -*-
"""J03/J08 checkpoint persistence + cross-store commit recovery (M4-B).

A manifest stages with its upload lease in one tx; publish is gated on the
lease being READY and publishes the lease + supersedes the previous manifest
in the SAME tx. A bad digest invalidates; an orphan/aborted lease is
GC-claimed. Only a COMMITTED manifest is restorable — STAGING/INVALID never
restore, half-executed parameters never run, and confirmed actions are never
replayed. Manifests/leases are bound to the deployment_recovery_generation so
an old generation cannot revive after a DB rollback (§4.3.8).
"""

from __future__ import annotations

from ..repositories.checkpoints import (
    CheckpointRepository,
    UploadLeaseRepository,
)
from .recovery import RecoveryAuthority


class CheckpointRecovery:
    """Checkpoint/upload-lease commit barrier + committed-only restore."""

    def __init__(
        self,
        checkpoints: CheckpointRepository,
        leases: UploadLeaseRepository,
        recovery: RecoveryAuthority,
    ) -> None:
        self._checkpoints = checkpoints
        self._leases = leases
        self._recovery = recovery

    @property
    def scope(self) -> dict:
        return self._checkpoints.scope

    def stage(
        self,
        uow,
        *,
        manifest_id: str,
        task_id: str,
        run_id: str,
        revision: int,
        previous_revision: int | None,
        fencing_token: int,
        content_digest: str,
        lease_id: str,
        object_key: str,
        owner: str,
        expires_at: str,
        generation: int,
    ) -> dict:
        self._recovery.guard_dispatch(self.scope, generation=generation)
        self._leases.acquire(
            uow,
            lease_id=lease_id,
            run_id=run_id,
            object_key=object_key,
            owner=owner,
            expires_at=expires_at,
            content_digest=content_digest,
            deployment_recovery_generation=generation,
        )
        return self._checkpoints.stage(
            uow,
            manifest_id=manifest_id,
            task_id=task_id,
            run_id=run_id,
            revision=revision,
            previous_revision=previous_revision,
            fencing_token=fencing_token,
            content_digest=content_digest,
            upload_lease_ref=lease_id,
            deployment_recovery_generation=generation,
        )

    def verify_upload(self, uow, lease_id: str) -> dict:
        return self._leases.verify(uow, lease_id)

    def publish(
        self,
        uow,
        manifest_id: str,
        *,
        expected_revision: int,
        fencing_token: int,
        previous_manifest_id: str | None = None,
    ) -> dict:
        return self._checkpoints.publish(
            uow,
            manifest_id,
            lease_repo=self._leases,
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            previous_manifest_id=previous_manifest_id,
        )

    def invalidate(
        self,
        uow,
        manifest_id: str,
        *,
        digest_mismatch: bool = False,
    ) -> dict:
        return self._checkpoints.invalidate(
            uow,
            manifest_id,
            digest_mismatch=digest_mismatch,
        )

    def abort_upload(self, uow, lease_id: str) -> dict:
        return self._leases.abort(uow, lease_id)

    def gc_orphan(self, uow, lease_id: str) -> dict:
        return self._leases.gc_claim(uow, lease_id)

    def recover_cursor(self, run_id: str) -> dict | None:
        committed = [
            m
            for m in self._checkpoints.list_manifests()
            if m["run_id"] == run_id and m["state"] == "COMMITTED"
        ]
        if not committed:
            return None
        return max(committed, key=lambda m: m["revision"])
