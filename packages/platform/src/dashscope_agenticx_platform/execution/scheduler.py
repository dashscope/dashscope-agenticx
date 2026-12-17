# -*- coding: utf-8 -*-
"""J02 tenant-fair queue / lease / fencing / concurrency admission (M4-B).

The scheduler (never a worker) admits a Task and claims its Run in one tx,
bumping the fencing token so a revived old worker is rejected. Expired-lease
takeover keeps state and bumps fencing (no backward transition). New admission
and DispatchClaim are forbidden while RECOVERY_LOCKED. Duplicate delivery is a
revision-CAS no-op/reject, never a second claim. Real multi-worker cluster
liveness is deferred to infra; the fencing/lease kernel here is authoritative.
"""

from __future__ import annotations

from ..contracts.errors import ContractError, FencingConflict
from ..repositories.tasks import RunRepository, TaskRepository
from .recovery import RecoveryAuthority


class RunScheduler:
    """Authoritative admission + lease/fencing over the Run authority."""

    def __init__(
        self,
        tasks: TaskRepository,
        runs: RunRepository,
        recovery: RecoveryAuthority,
        *,
        max_concurrent: int = 2,
    ) -> None:
        self._tasks = tasks
        self._runs = runs
        self._recovery = recovery
        self._max_concurrent = max_concurrent

    @property
    def scope(self) -> dict:
        return self._runs.scope

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    def set_max_concurrent(self, value: int) -> None:
        """Set the admission cap (1..8); enforced at admit_and_claim."""
        if not isinstance(value, int) or not 1 <= value <= 8:
            raise ContractError("max_concurrent must be an int in [1, 8]")
        self._max_concurrent = value

    def queued_runs(self) -> list[dict]:
        queued = [r for r in self._runs.list_runs() if r["state"] == "QUEUED"]
        return sorted(queued, key=lambda r: r["created_at"])

    def _active_count(self) -> int:
        return sum(
            1 for r in self._runs.list_runs() if r["state"] == "RUNNING"
        )

    def admit_and_claim(
        self,
        uow,
        *,
        task_id: str,
        run_id: str,
        worker_id: str,
        now: str,
        lease_seconds: int,
        expected_task_revision: int,
        expected_run_revision: int,
    ) -> dict:
        self._recovery.guard_admission(self.scope)
        if self._active_count() >= self._max_concurrent:
            raise ContractError(
                "concurrency admission cap reached; fair queue waits",
            )
        task = self._tasks.admit(
            uow,
            task_id,
            expected_revision=expected_task_revision,
        )
        run = self._runs.claim(
            uow,
            run_id,
            worker_id=worker_id,
            now=now,
            lease_seconds=lease_seconds,
            expected_revision=expected_run_revision,
        )
        return {"task": task, "run": run}

    def takeover(
        self,
        uow,
        run_id: str,
        *,
        worker_id: str,
        now: str,
        lease_seconds: int,
        expected_revision: int,
    ) -> dict:
        self._recovery.guard_admission(self.scope)
        return self._runs.takeover(
            uow,
            run_id,
            worker_id=worker_id,
            now=now,
            lease_seconds=lease_seconds,
            expected_revision=expected_revision,
        )

    def assert_fencing(self, run_id: str, fencing_token: int) -> dict:
        run = self._runs.get_run(run_id)
        if run is None:
            raise KeyError(f"Run {run_id} not found in scope")
        if run["fencing_token"] != fencing_token:
            raise FencingConflict(
                f"Run {run_id}: revived old worker fencing {fencing_token} "
                f"!= {run['fencing_token']}",
            )
        return run

    def release_to_waiting(
        self,
        uow,
        run_id: str,
        *,
        to: str,
        trigger: str,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        return self._runs.advance(
            uow,
            run_id,
            trigger,
            to,
            expected_revision=expected_revision,
            fencing_token=fencing_token,
        )
