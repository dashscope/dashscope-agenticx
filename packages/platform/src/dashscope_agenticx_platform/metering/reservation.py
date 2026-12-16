# -*- coding: utf-8 -*-
"""U04 reservation + concurrent hard budget (infra-independent, M5-A).

A reservation is ADMISSION CONTROL, never an absolute vendor billing cap. The
BudgetAuthority enforces a hard per-quota ceiling: a grant is blocked when the
remaining headroom cannot cover the requested hold, so concurrent admissions
contend fairly and an over-budget request is rejected before any send right is
created. Release/expiry reclaim the local hold; expiry only fires once the TTL
has actually elapsed (no blind TTL release) and never proves no-send.

State changes are guarded by the frozen M0-D Reservation state machine plus
revision CAS and fencing-token ownership. Every mutation stages into the
caller's UnitOfWork; real PostgreSQL admission/claim atomicity is deferred to
infra provisioning.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..contracts.errors import ContractError, IllegalTransition
from ..contracts.uow import InMemoryUnitOfWork
from ..repositories.base import MemoryStore, ScopedRepository, _now, new_record


def _parse_dt(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc,
    )


class OverBudget(ContractError):
    code = "over_budget"


class BudgetAuthority:
    """Hard per-quota ceiling derived from committed reservation state."""

    def __init__(self, store: MemoryStore, scope: dict) -> None:
        self._store = store
        self._scope = dict(scope)
        self._caps: dict[tuple[str, str], float] = {}

    def set_cap(self, quota_ref: str, unit: str, cap: float) -> None:
        self._caps[(quota_ref, unit)] = cap

    def _consumed(self, quota_ref: str, unit: str) -> float:
        total = 0.0
        for record in self._store.list(self._scope, "Reservation"):
            budget = record.get("budget", {})
            if budget.get("quota_ref") != quota_ref:
                continue
            if record.get("unit") != unit:
                continue
            if record["state"] in ("HELD", "COMMITTED"):
                total += record["reserved_amount"]
        return total

    def available(self, quota_ref: str, unit: str) -> float:
        cap = self._caps.get((quota_ref, unit), 0.0)
        return cap - self._consumed(quota_ref, unit)


class ReservationRepository(ScopedRepository):
    """Frozen Reservation lifecycle with hard-budget admission."""

    entity = "Reservation"

    def request(
        self,
        uow: InMemoryUnitOfWork,
        *,
        reservation_id: str,
        budget: dict,
        purpose: str,
        task_id: str,
        run_id: str,
        reserved_amount: float,
        unit: str,
        expires_at: str,
        fencing_token: int = 0,
        deployment_recovery_generation: int = 0,
    ) -> dict:
        record = new_record(
            self.entity,
            self._scope,
            "REQUESTED",
            reservation_id=reservation_id,
            budget=dict(budget),
            purpose=purpose,
            task_id=task_id,
            run_id=run_id,
            action_ref=None,
            claim_ref=None,
            reserved_amount=reserved_amount,
            unit=unit,
            cap_semantics="admission_control",
            fencing_token=fencing_token,
            deployment_recovery_generation=deployment_recovery_generation,
            revision=0,
            held_at=None,
            expires_at=expires_at,
            committed_at=None,
            released_at=None,
            release_reason=None,
            metering_ref=None,
        )
        return self._insert(uow, reservation_id, record)

    def grant(
        self,
        uow: InMemoryUnitOfWork,
        reservation_id: str,
        *,
        action_ref: str,
        authority: BudgetAuthority,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        record = self._get(reservation_id)
        if record is None:
            raise KeyError(f"Reservation {reservation_id} not found in scope")
        quota_ref = record["budget"]["quota_ref"]
        unit = record["unit"]
        if authority.available(quota_ref, unit) < record["reserved_amount"]:
            raise OverBudget(
                f"quota {quota_ref} headroom cannot cover "
                f"{record['reserved_amount']} {unit}",
            )

        def mutate(new: dict) -> None:
            new["held_at"] = _now()
            new["action_ref"] = action_ref

        return self._transition(
            uow,
            reservation_id,
            "admission_grant",
            "HELD",
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def commit(
        self,
        uow: InMemoryUnitOfWork,
        reservation_id: str,
        *,
        claim_ref: str,
        expected_revision: int,
        fencing_token: int,
        metering_ref: str | None = None,
    ) -> dict:
        def mutate(new: dict) -> None:
            new["committed_at"] = _now()
            new["claim_ref"] = claim_ref
            new["metering_ref"] = metering_ref

        return self._transition(
            uow,
            reservation_id,
            "claim_commit",
            "COMMITTED",
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def release(
        self,
        uow: InMemoryUnitOfWork,
        reservation_id: str,
        *,
        reason: str,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        def mutate(new: dict) -> None:
            new["released_at"] = _now()
            new["release_reason"] = reason

        return self._transition(
            uow,
            reservation_id,
            "release",
            "RELEASED",
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def expire(
        self,
        uow: InMemoryUnitOfWork,
        reservation_id: str,
        *,
        now: str,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        record = self._get(reservation_id)
        if record is None:
            raise KeyError(f"Reservation {reservation_id} not found in scope")
        if _parse_dt(now) < _parse_dt(record["expires_at"]):
            raise IllegalTransition(
                "reservation TTL has not elapsed; no blind release",
            )

        def mutate(new: dict) -> None:
            new["released_at"] = _now()
            new["release_reason"] = "ttl_expired"

        return self._transition(
            uow,
            reservation_id,
            "expiry",
            "EXPIRED",
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def get_reservation(self, reservation_id: str) -> dict | None:
        return self._get(reservation_id)

    def list_reservations(self) -> list[dict]:
        return self._list()
