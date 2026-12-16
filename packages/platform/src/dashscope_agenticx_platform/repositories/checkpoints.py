# -*- coding: utf-8 -*-
"""J03/J08 Checkpoint manifest + upload lease records (M4-A, infra-free).

A RunCheckpointManifest is STAGING -> COMMITTED only through publish_tx, and
the publish is gated on a READY CheckpointUploadLease: an expired/GC_CLAIMED/
ABORTED lease cannot publish (frozen forbidden STAGING->COMMITTED). Publishing
supersedes the previous COMMITTED revision (no resurrection of SUPERSEDED). A
bad digest or aborted upload invalidates the manifest. The manifest revision +
fencing CAS reject a stale uploader; the lease and manifest commit in ONE
caller UoW.

Real per-boundary kill/restart, orphan-object GC and cross-store recovery are
M4-B; this is the authoritative record + transition layer over in-memory
doubles (the file-level WorkspaceCommitter/cas_publish_checkpoint already exist
in execution/files.py for the spike-level proof).
"""

from __future__ import annotations

from ..contracts.errors import FencingConflict, IllegalTransition
from ..contracts.uow import InMemoryUnitOfWork
from .base import ScopedRepository, new_record


class UploadLeaseRepository(ScopedRepository):
    entity = "CheckpointUploadLease"

    def acquire(
        self,
        uow: InMemoryUnitOfWork,
        *,
        lease_id: str,
        run_id: str,
        object_key: str,
        owner: str,
        expires_at: str,
        content_digest: str,
        deployment_recovery_generation: int = 0,
    ) -> dict:
        record = new_record(
            "CheckpointUploadLease",
            self._scope,
            "UPLOADING",
            lease_id=lease_id,
            run_id=run_id,
            object_key=object_key,
            owner=owner,
            expires_at=expires_at,
            content_digest=content_digest,
            deployment_recovery_generation=deployment_recovery_generation,
            revision=0,
        )
        return self._insert(uow, lease_id, record)

    def get_lease(self, lease_id: str) -> dict | None:
        return self._get(lease_id)

    def verify(self, uow, lease_id) -> dict:
        return self._transition(uow, lease_id, "upload_verified", "READY")

    def publish(self, uow, lease_id) -> dict:
        return self._transition(uow, lease_id, "publish_tx", "PUBLISHED")

    def abort(self, uow, lease_id) -> dict:
        return self._transition(uow, lease_id, "cancel|expiry", "ABORTED")

    def gc_claim(self, uow, lease_id) -> dict:
        record = self._get(lease_id)
        if record is None:
            raise KeyError(f"CheckpointUploadLease {lease_id} not found")
        trigger = (
            "gc_claim" if record["state"] == "ABORTED" else "gc_claim_expired"
        )
        return self._transition(uow, lease_id, trigger, "GC_CLAIMED")


class CheckpointRepository(ScopedRepository):
    entity = "RunCheckpointManifest"

    def stage(
        self,
        uow: InMemoryUnitOfWork,
        *,
        manifest_id: str,
        task_id: str,
        run_id: str,
        revision: int,
        previous_revision: int | None,
        fencing_token: int,
        content_digest: str,
        upload_lease_ref: str,
        deployment_recovery_generation: int = 0,
    ) -> dict:
        record = new_record(
            "RunCheckpointManifest",
            self._scope,
            "STAGING",
            manifest_id=manifest_id,
            task_id=task_id,
            run_id=run_id,
            revision=revision,
            previous_revision=previous_revision,
            fencing_token=fencing_token,
            content_digest=content_digest,
            upload_lease_ref=upload_lease_ref,
            deployment_recovery_generation=deployment_recovery_generation,
        )
        return self._insert(uow, manifest_id, record)

    def get_manifest(self, manifest_id: str) -> dict | None:
        return self._get(manifest_id)

    def publish(
        self,
        uow: InMemoryUnitOfWork,
        manifest_id: str,
        *,
        lease_repo: UploadLeaseRepository,
        expected_revision: int,
        fencing_token: int,
        previous_manifest_id: str | None = None,
    ) -> dict:
        record = self._get(manifest_id)
        if record is None:
            raise KeyError(f"RunCheckpointManifest {manifest_id} not found")
        lease = lease_repo.get_lease(record["upload_lease_ref"])
        if lease is None or lease["state"] != "READY":
            raise IllegalTransition(
                f"manifest {manifest_id}: upload lease not READY "
                f"({lease['state'] if lease else 'missing'}); cannot publish",
            )
        if expected_revision != record["revision"]:
            raise FencingConflict(f"manifest {manifest_id}: stale revision")
        if fencing_token != record["fencing_token"]:
            raise FencingConflict(
                f"manifest {manifest_id}: stale fencing token",
            )
        self._sm.check(self.entity, "STAGING", "publish_tx", "COMMITTED")
        new = dict(record)
        new["state"] = "COMMITTED"
        uow.stage(
            lambda: self._store.put(
                self._scope,
                self.entity,
                manifest_id,
                new,
            ),
        )
        # The upload lease publishes in the SAME transaction.
        lease_repo.publish(uow, record["upload_lease_ref"])
        if previous_manifest_id is not None:
            prev = self._get(previous_manifest_id)
            if prev is not None and prev["state"] == "COMMITTED":
                self._transition(
                    uow,
                    previous_manifest_id,
                    "newer_revision_committed",
                    "SUPERSEDED",
                )
        return new

    def invalidate(
        self,
        uow: InMemoryUnitOfWork,
        manifest_id: str,
        *,
        digest_mismatch: bool = False,
    ) -> dict:
        record = self._get(manifest_id)
        if record is None:
            raise KeyError(f"RunCheckpointManifest {manifest_id} not found")
        if record["state"] == "COMMITTED" and digest_mismatch:
            return self._transition(
                uow,
                manifest_id,
                "digest_mismatch_found",
                "INVALID",
            )
        return self._transition(
            uow,
            manifest_id,
            "upload_aborted|corrupt",
            "INVALID",
        )

    def list_manifests(self) -> list[dict]:
        return self._list()
