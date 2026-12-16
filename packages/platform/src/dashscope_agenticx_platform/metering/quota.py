# -*- coding: utf-8 -*-
"""M5-B U04 three-quota real enforcement (infra-independent).

Three distinct quota kinds are enforced for real, not just recorded:
concurrency (max in-flight calls per quota), model Token (hard budget headroom
via the M5-A BudgetAuthority/Reservation) and tool QPS (sliding-window rate
limit). An over-cap admission is rejected BEFORE any send right is created;
concurrent contenders are served fairly in arrival order and a released slot is
reclaimed. Token admission reuses the frozen Reservation hard ceiling so the
three kinds share one authority rather than three divergent caps.

In-memory deterministic admission; real distributed counters / Redis QPS and
PostgreSQL admission atomicity are deferred to infra provisioning.
"""

from __future__ import annotations

from ..contracts.errors import ContractError
from .reservation import BudgetAuthority, OverBudget


class QuotaExceeded(ContractError):
    code = "quota_exceeded"


class QuotaAuthority:
    """Concurrency + model-Token + tool-QPS admission over one budget."""

    def __init__(self, budget: BudgetAuthority) -> None:
        self._budget = budget
        self._concurrency_caps: dict[str, int] = {}
        self._in_flight: dict[str, list[str]] = {}
        self._qps_limits: dict[str, tuple[int, float]] = {}
        self._qps_hits: dict[str, list[float]] = {}

    def set_concurrency_cap(self, quota_ref: str, cap: int) -> None:
        self._concurrency_caps[quota_ref] = cap
        self._in_flight.setdefault(quota_ref, [])

    def set_qps_limit(
        self,
        quota_ref: str,
        limit: int,
        window_seconds: float,
    ) -> None:
        self._qps_limits[quota_ref] = (limit, window_seconds)
        self._qps_hits.setdefault(quota_ref, [])

    def acquire_concurrency(self, quota_ref: str, call_id: str) -> bool:
        cap = self._concurrency_caps.get(quota_ref)
        if cap is None:
            raise QuotaExceeded(f"no concurrency cap set for {quota_ref}")
        active = self._in_flight.setdefault(quota_ref, [])
        if call_id in active:
            return True
        if len(active) >= cap:
            raise QuotaExceeded(
                f"concurrency quota {quota_ref} full ({cap} in-flight)",
            )
        active.append(call_id)
        return True

    def release_concurrency(self, quota_ref: str, call_id: str) -> None:
        active = self._in_flight.get(quota_ref, [])
        if call_id in active:
            active.remove(call_id)

    def in_flight(self, quota_ref: str) -> int:
        return len(self._in_flight.get(quota_ref, []))

    def admit_tokens(self, quota_ref: str, unit: str, amount: float) -> bool:
        # Model Token quota: hard headroom ceiling, OverBudget before any send.
        if self._budget.available(quota_ref, unit) < amount:
            raise OverBudget(
                f"token quota {quota_ref} cannot cover {amount} {unit}",
            )
        return True

    def admit_qps(self, quota_ref: str, now: float) -> bool:
        limit = self._qps_limits.get(quota_ref)
        if limit is None:
            raise QuotaExceeded(f"no QPS limit set for {quota_ref}")
        max_hits, window = limit
        hits = self._qps_hits.setdefault(quota_ref, [])
        # Sliding window: drop expired hits, admit fairly in arrival order.
        fresh = [t for t in hits if now - t < window]
        if len(fresh) >= max_hits:
            self._qps_hits[quota_ref] = fresh
            raise QuotaExceeded(
                f"tool QPS quota {quota_ref} exceeded ({max_hits}/{window}s)",
            )
        fresh.append(now)
        self._qps_hits[quota_ref] = fresh
        return True
