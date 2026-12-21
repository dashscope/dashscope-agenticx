# -*- coding: utf-8 -*-
"""S05/L01 — LearningJob lifecycle over the frozen M0-E state machine (M7).

Learning runs on an INDEPENDENT, LOW-priority queue with a purpose-specific
budget reservation (never the business task quota); it never fills foreground
workers. The frozen ``LearningJob`` transition table is the SINGLE authority
(reused, not re-listed):

PENDING -> RUNNING (admission_grant) -> COMPLETED (candidate_generated) |
REJECTED (insufficient_evidence) | FAILED (generation_failed) |
UNKNOWN (response_lost); UNKNOWN -> COMPLETED (reconciliation_found);
PENDING -> CANCELLED (cancel, releases the reservation).

Forbidden: UNKNOWN -> RUNNING (never auto-replay) and COMPLETED -> RUNNING
(terminal not re-run). UNKNOWN reconciles via a trusted authoritative receipt,
never a blind retry, and is never recorded as zero usage. A time_limit_ms
timeout cancels and meters the job, never retried into the foreground.

Every mutation STAGES into the caller's UoW with revision CAS. No DB driver.
"""

from __future__ import annotations

from ..assets.lifecycle import asset_state_machine
from ..contracts.errors import FencingConflict
from ..contracts.uow import InMemoryUnitOfWork
from ..identity.stores import ScopeViolation
from ..repositories.base import MemoryStore, _now, new_record
from .admission import LearningRejected

_JOB = "LearningJob"


def _scope_key(scope: dict) -> tuple:
    return (scope["deployment_id"], scope["tenant_id"], scope["workspace_id"])


class LearningJobRegistry:
    """Scope-bound learning job queue + frozen lifecycle. LOW, independent."""

    def __init__(self, store: MemoryStore, scope: dict) -> None:
        self._store = store
        self._scope = dict(scope)
        self._sm = asset_state_machine()

    @property
    def scope(self) -> dict:
        return dict(self._scope)

    def _guard_scope(self, record: dict) -> None:
        if _scope_key(record.get("scope", {})) != _scope_key(self._scope):
            raise ScopeViolation("job scope does not match registry")

    def get(self, job_id: str) -> dict | None:
        return self._store.get(self._scope, _JOB, job_id)

    def _required(self, job_id: str) -> dict:
        record = self.get(job_id)
        if record is None:
            raise LearningRejected("unknown_job")
        return record

    def spawn(
        self,
        uow: InMemoryUnitOfWork,
        trigger: dict,
        dedup_keys: dict[str, str],
        *,
        job_id: str,
        budget_reserved: bool,
        cooldown_elapsed: bool = True,
        active_jobs: int = 0,
    ) -> dict:
        """Admit a job: dedup uniqueness + admission + budget + cooldown + cap.

        Re-delivery of a known dedup_key returns the existing job (no second
        job). The queue is independent and LOW priority.
        """
        self._guard_scope(trigger)
        if trigger["admission"] != "AUTO_ALLOWED":
            raise LearningRejected("source_not_admitted")
        key = trigger["dedup_key"]
        if key in dedup_keys:
            return self._required(dedup_keys[key])
        if not budget_reserved:
            raise LearningRejected("budget_not_reserved")
        if not cooldown_elapsed:
            raise LearningRejected("cooldown_not_elapsed")
        if active_jobs >= trigger["max_jobs"]:
            raise LearningRejected("max_jobs_exceeded")
        record = new_record(
            _JOB,
            self._scope,
            "PENDING",
            job_id=job_id,
            trigger_id=trigger["trigger_id"],
            dedup_key=key,
            revision=0,
            priority="LOW",
            queue="learning-low",
            budget_ref=dict(trigger["window_budget_ref"]),
            candidate_ref=None,
            reason=None,
            usage_metered=False,
            reservation_released=False,
        )
        stored = dict(record)
        uow.stage(lambda: self._store.put(self._scope, _JOB, job_id, stored))
        dedup_keys[key] = job_id
        return dict(stored)

    def _transition(
        self,
        uow: InMemoryUnitOfWork,
        job_id: str,
        trigger: str,
        to: str,
        *,
        expected_revision: int | None = None,
        mutate=None,
    ) -> dict:
        record = self._required(job_id)
        if (
            expected_revision is not None
            and expected_revision != record["revision"]
        ):
            raise FencingConflict(
                f"LearningJob {job_id}: revision CAS mismatch "
                f"{expected_revision} != {record['revision']}",
            )
        self._sm.check(_JOB, record["state"], trigger, to)
        new = dict(record)
        new["state"] = to
        new["revision"] = record["revision"] + 1
        new["updated_at"] = _now()
        if mutate is not None:
            mutate(new)
        uow.stage(lambda: self._store.put(self._scope, _JOB, job_id, new))
        return new

    def start(
        self,
        uow: InMemoryUnitOfWork,
        job_id: str,
        *,
        expected_revision: int | None = None,
    ) -> dict:
        return self._transition(
            uow,
            job_id,
            "admission_grant",
            "RUNNING",
            expected_revision=expected_revision,
        )

    def complete(
        self,
        uow: InMemoryUnitOfWork,
        job_id: str,
        *,
        candidate_ref: str,
        evidence_sufficient: bool = True,
        expected_revision: int | None = None,
    ) -> dict:
        if not evidence_sufficient:
            raise LearningRejected("evidence_insufficient")
        if not candidate_ref:
            raise LearningRejected("candidate_ref_required")

        def _mutate(new: dict) -> None:
            new["candidate_ref"] = candidate_ref
            new["usage_metered"] = True

        return self._transition(
            uow,
            job_id,
            "candidate_generated",
            "COMPLETED",
            expected_revision=expected_revision,
            mutate=_mutate,
        )

    def reject(
        self,
        uow: InMemoryUnitOfWork,
        job_id: str,
        reason: str,
        *,
        expected_revision: int | None = None,
    ) -> dict:
        if not reason:
            raise LearningRejected("reason_required")
        return self._transition(
            uow,
            job_id,
            "insufficient_evidence",
            "REJECTED",
            expected_revision=expected_revision,
            mutate=lambda new: new.update(reason=reason),
        )

    def fail(
        self,
        uow: InMemoryUnitOfWork,
        job_id: str,
        *,
        before_send_or_definite_error: bool = True,
        expected_revision: int | None = None,
    ) -> dict:
        if not before_send_or_definite_error:
            raise LearningRejected("not_definite_error")
        return self._transition(
            uow,
            job_id,
            "generation_failed",
            "FAILED",
            expected_revision=expected_revision,
        )

    def mark_unknown(
        self,
        uow: InMemoryUnitOfWork,
        job_id: str,
        *,
        post_send: bool = True,
        expected_revision: int | None = None,
    ) -> dict:
        if not post_send:
            raise LearningRejected("not_post_send")
        return self._transition(
            uow,
            job_id,
            "response_lost",
            "UNKNOWN",
            expected_revision=expected_revision,
        )

    def reconcile(
        self,
        uow: InMemoryUnitOfWork,
        job_id: str,
        *,
        authoritative_receipt: str | None,
        expected_revision: int | None = None,
    ) -> dict:
        if not authoritative_receipt:
            raise LearningRejected("no_authoritative_receipt")

        def _mutate(new: dict) -> None:
            new["candidate_ref"] = authoritative_receipt
            # Never zero usage; the receipt meters real consumption.
            new["usage_metered"] = True

        return self._transition(
            uow,
            job_id,
            "reconciliation_found",
            "COMPLETED",
            expected_revision=expected_revision,
            mutate=_mutate,
        )

    def cancel(
        self,
        uow: InMemoryUnitOfWork,
        job_id: str,
        *,
        before_send: bool = True,
        metered: bool = False,
        expected_revision: int | None = None,
    ) -> dict:
        if not before_send:
            raise LearningRejected("not_before_send")

        def _mutate(new: dict) -> None:
            new["reservation_released"] = True
            new["usage_metered"] = metered

        return self._transition(
            uow,
            job_id,
            "cancel",
            "CANCELLED",
            expected_revision=expected_revision,
            mutate=_mutate,
        )

    def cancel_on_timeout(
        self,
        uow: InMemoryUnitOfWork,
        job_id: str,
        *,
        elapsed_ms: int,
        time_limit_ms: int,
        expected_revision: int | None = None,
    ) -> dict:
        """Timeout cancels + meters the job; never retried into foreground."""
        if elapsed_ms <= time_limit_ms:
            raise LearningRejected("not_timed_out")
        return self.cancel(
            uow,
            job_id,
            before_send=True,
            metered=True,
            expected_revision=expected_revision,
        )
