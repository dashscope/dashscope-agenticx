# -*- coding: utf-8 -*-
"""J12 SandboxSupervisor — reconcile backend actuals vs DB authority (M4-B).

The supervisor (never a worker) is the actor for gc_claim and
backend_lost_unrecoverable. It reattaches a restarted manager to the
authoritative lease at the current generation, marks a vanished backend FAILED
when no verified reattach/snapshot exists (the run goes NEEDS_RECONCILIATION or
definite failure, never "snapshot restores arbitrary code"), and sweeps orphan
RELEASED leases: GC claims only an expired lease with no unresolved
operation/checkpoint refs, and a late restore never revives a GC_CLAIMED lease.

Real independent-process liveness / heartbeat probing is deferred to infra
provisioning; the reconciliation kernel here is the same one T10b reuses.
"""

from __future__ import annotations

from ..gateway import RevocationAuthority
from .errors import ActiveOperations, GcBlocked, GenerationChanged
from .lease import _parse
from .manager import EnvironmentManager


class SandboxSupervisor:
    """Supervision/recovery kernel bound to the lease authority + epoch."""

    def __init__(
        self,
        manager: EnvironmentManager,
        authority: RevocationAuthority,
    ) -> None:
        self._manager = manager
        self._authority = authority

    @property
    def backend(self):
        return self._manager.backend

    def reattach(
        self,
        uow,
        environment_id: str,
        *,
        run_id: str,
        fencing_token: int,
        expected_generation: int,
    ) -> dict:
        return self._manager.reattach(
            uow,
            environment_id,
            run_id=run_id,
            fencing_token=fencing_token,
            expected_generation=expected_generation,
        )

    def mark_lost(
        self,
        uow,
        environment_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        lease = self.backend.inspect(environment_id)
        failed = self.backend.leases.lost(
            uow,
            environment_id,
            expected_revision=expected_revision,
        )
        self._authority.revoke(lease["scope"])
        return failed

    def sweep(self, uow, *, now: str) -> dict:
        claimed: list[str] = []
        blocked: list[str] = []
        for lease in self.backend.leases.list_leases():
            if lease["state"] != "RELEASED":
                continue
            environment_id = lease["environment_id"]
            if lease["active_operation_refs"] or lease["checkpoint_refs"]:
                blocked.append(environment_id)
                continue
            if _parse(now) <= _parse(lease["expires_at"]):
                continue
            try:
                self._manager.gc(
                    uow,
                    environment_id,
                    expected_revision=lease["revision"],
                    now=now,
                )
            except (GcBlocked, ActiveOperations, GenerationChanged):
                blocked.append(environment_id)
            else:
                claimed.append(environment_id)
        return {"claimed": claimed, "blocked": blocked}
