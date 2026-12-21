# -*- coding: utf-8 -*-
"""J01 Task submit/query + J02 Run queue/lease/fencing (M4-A, infra-free).

J01: idempotent submit key (a duplicate request never creates a second task),
expert version fixed through the M2/E00a resolver (client cannot forge the
expert pins), and the acting principal comes from the authenticated identity —
a client-forged principal in the request is rejected, never stored.

J02: tenant-fair claim bumps a monotonic fencing token; revision CAS rejects
duplicate delivery / a second worker; an expired lease is taken over with a new
fencing token so a revived old worker can no longer write. Run lifecycle never
goes backward to QUEUED (frozen forbidden edge); retry is a new Run.

Task creation + the QUEUED run record stage into ONE caller UoW (atomic). Real
PostgreSQL atomicity and a real 2-worker cluster are deferred to infra.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Protocol

from ..contracts.errors import CapabilityDenied, ContractError, FencingConflict
from ..contracts.uow import InMemoryUnitOfWork
from ..experts.seed import ResolutionResult
from .base import MemoryStore, ScopedRepository, _now, new_record


class SubmitRejected(ContractError):
    code = "submit_rejected"


class SubmitResolver(Protocol):
    """Submit-time pinning seam: seed-only or published-asset resolution."""

    def resolve(self, ref: dict) -> ResolutionResult:
        ...


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class TaskRepository(ScopedRepository):
    entity = "Task"

    def __init__(
        self,
        store: MemoryStore,
        scope: dict,
        resolver: SubmitResolver,
        sm=None,
    ) -> None:
        super().__init__(store, scope, sm)
        self._resolver = resolver
        self._by_idempotency: dict[str, str] = {}

    def submit(
        self,
        uow: InMemoryUnitOfWork,
        *,
        task_id: str,
        run_id: str,
        idempotency_key: str,
        expert_ref: dict,
        authenticated_principal: dict,
        request: dict | None = None,
    ) -> dict:
        request = request or {}
        # A duplicate submit key returns the original task; no second task.
        existing_id = self._by_idempotency.get(idempotency_key)
        if existing_id is not None:
            return self._get_required(existing_id)

        # Principal is the authenticated identity, never the client payload.
        for field in ("actor_id", "actor_type"):
            if (
                field in request
                and request[field] != authenticated_principal[field]
            ):
                raise CapabilityDenied(
                    f"client-forged principal field {field!r} rejected",
                )

        resolution = self._resolver.resolve(expert_ref)
        if not resolution.resolved:
            raise SubmitRejected(
                f"expert ref not resolved: {resolution.reason}",
            )
        ref = resolution.ref  # canonical pins from the controlled catalog

        task = new_record(
            "Task",
            self._scope,
            "CREATED",
            task_id=task_id,
            idempotency_key=idempotency_key,
            expert_id=ref["expert_id"],
            expert_version=ref["expert_version"],
            expert_digest=ref["expert_digest"],
            kind=request.get("kind", "business"),
            actor_id=authenticated_principal["actor_id"],
            actor_type=authenticated_principal["actor_type"],
            revision=0,
        )
        run = new_record(
            "Run",
            self._scope,
            "QUEUED",
            run_id=run_id,
            task_id=task_id,
            expert_id=ref["expert_id"],
            expert_version=ref["expert_version"],
            expert_digest=ref["expert_digest"],
            revision=0,
            fencing_token=0,
            lease_owner=None,
            lease_expires_at=None,
        )
        self._insert(uow, task_id, task)
        # The run record participates in the SAME transaction as the task.
        uow.stage(
            lambda: self._store.put(self._scope, "Run", run_id, run),
        )
        uow.stage(
            lambda: self._by_idempotency.__setitem__(idempotency_key, task_id),
        )
        return dict(task)

    def get_task(self, task_id: str) -> dict | None:
        return self._get(task_id)

    def admit(
        self,
        uow: InMemoryUnitOfWork,
        task_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        return self._transition(
            uow,
            task_id,
            "admit",
            "ACTIVE",
            expected_revision=expected_revision,
        )

    def record_verification(
        self,
        uow: InMemoryUnitOfWork,
        task_id: str,
        *,
        accepted: bool,
        expected_revision: int,
    ) -> dict:
        """Trusted-verifier outcome over the frozen verification edges."""
        trigger, to = (
            ("verification_accepted", "VERIFIED")
            if accepted
            else ("verification_rejected", "VERIFICATION_FAILED")
        )
        return self._transition(
            uow,
            task_id,
            trigger,
            to,
            expected_revision=expected_revision,
        )

    def cancel(
        self,
        uow: InMemoryUnitOfWork,
        task_id: str,
        *,
        expected_revision: int,
    ) -> dict:
        return self._transition(
            uow,
            task_id,
            "root_cancel",
            "CANCELLED",
            expected_revision=expected_revision,
        )

    def list_tasks(self) -> list[dict]:
        return self._list()


class RunRepository(ScopedRepository):
    entity = "Run"

    def get_run(self, run_id: str) -> dict | None:
        return self._get(run_id)

    def assert_current_lease(self, run_id: str, *, fencing_token: int) -> dict:
        """Reject a caller whose lease is not the Run's current one.

        A Run with no record in this scope has no lease at all, so it is
        denied the same way a stale token is: only the holder of the current
        lease may act on the Run.
        """
        record = self._get(run_id)
        if record is None:
            raise FencingConflict(f"Run {run_id}: no current lease in scope")
        if record["fencing_token"] != fencing_token:
            raise FencingConflict(
                f"Run {run_id}: revived old worker fencing {fencing_token} "
                f"!= {record['fencing_token']}",
            )
        return record

    def assert_current_lease_staged(
        self,
        uow: InMemoryUnitOfWork,
        run_id: str,
        *,
        fencing_token: int,
    ) -> None:
        """Re-check the lease at commit time, ahead of the staged writes.

        The immediate check only sees the state when the transaction
        started; a takeover can commit while the claim is still staged.
        Staging the same check before the writes makes the commit itself
        fail instead of leaving a CLAIMED record under an old lease.
        """
        uow.stage(
            lambda: self.assert_current_lease(
                run_id,
                fencing_token=fencing_token,
            ),
        )

    def claim(
        self,
        uow: InMemoryUnitOfWork,
        run_id: str,
        *,
        worker_id: str,
        now: str,
        lease_seconds: int,
        expected_revision: int,
    ) -> dict:
        record = self._get(run_id)
        if record is None:
            raise KeyError(f"Run {run_id} not found in scope")
        if expected_revision != record["revision"]:
            raise FencingConflict(
                f"Run {run_id}: duplicate delivery / stale claim revision",
            )
        expires = _fmt(_parse(now) + timedelta(seconds=lease_seconds))

        def mutate(new: dict) -> None:
            new["fencing_token"] = record["fencing_token"] + 1
            new["lease_owner"] = worker_id
            new["lease_expires_at"] = expires

        return self._transition(
            uow,
            run_id,
            "worker_claim",
            "RUNNING",
            expected_revision=expected_revision,
            mutate=mutate,
        )

    def takeover(
        self,
        uow: InMemoryUnitOfWork,
        run_id: str,
        *,
        worker_id: str,
        now: str,
        lease_seconds: int,
        expected_revision: int,
    ) -> dict:
        """Expired-lease takeover: bump fencing, keep state (no backward)."""
        record = self._get(run_id)
        if record is None:
            raise KeyError(f"Run {run_id} not found in scope")
        if record["lease_expires_at"] is None or _parse(now) < _parse(
            record["lease_expires_at"],
        ):
            raise ContractError("lease has not expired; cannot take over")
        if expected_revision != record["revision"]:
            raise FencingConflict(f"Run {run_id}: stale takeover revision")
        expires = _fmt(_parse(now) + timedelta(seconds=lease_seconds))
        new = dict(record)
        new["fencing_token"] = record["fencing_token"] + 1
        new["lease_owner"] = worker_id
        new["lease_expires_at"] = expires
        new["revision"] = record["revision"] + 1
        new["updated_at"] = _now()
        uow.stage(
            lambda: self._store.put(self._scope, "Run", run_id, new),
        )
        return new

    def advance(
        self,
        uow: InMemoryUnitOfWork,
        run_id: str,
        trigger: str,
        to: str,
        *,
        expected_revision: int,
        fencing_token: int,
        mutate=None,
    ) -> dict:
        return self._transition(
            uow,
            run_id,
            trigger,
            to,
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def list_runs(self) -> list[dict]:
        return self._list()
