# -*- coding: utf-8 -*-
"""U01 single-provider usage normalization (infra-independent, M5-A).

An adapter emits raw provider usage snapshots per call attempt: streaming
deltas, a final cumulative total, duplicate replays, a failed attempt that
reports nothing, or a mid-call model route switch. The normalizer collapses
those into one canonical usage fact per attempt with a stable call/attempt
identity, a settled quantity and a settlement state the ledger can trust.

This is pure computation over in-memory snapshots: no provider SDK, no network
and no database driver is imported. Multi-provider routing and real adapter
telemetry are deferred to infra provisioning.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class UsageSnapshot:
    """One raw provider usage report for a call attempt."""

    call_id: str
    attempt_id: str
    provider: str
    unit: str
    quantity: float
    model_ref: str | None = None
    cumulative: bool = True
    sequence: int = 0
    final: bool = False
    success: bool = True


@dataclass(frozen=True)
class NormalizedUsage:
    """Canonical usage fact for one attempt, ready for the ledger."""

    call_id: str
    attempt_id: str
    provider: str
    unit: str
    quantity: float
    model_ref: str | None
    settlement_state: str
    success: bool


class ProviderUsageNormalizer:
    """Collapse raw snapshots of one call into per-attempt usage facts."""

    def normalize(
        self,
        snapshots: list[UsageSnapshot],
    ) -> list[NormalizedUsage]:
        groups: dict[tuple[str, str], list[UsageSnapshot]] = {}
        for snap in snapshots:
            groups.setdefault((snap.call_id, snap.attempt_id), []).append(snap)
        result: list[NormalizedUsage] = []
        for (call_id, attempt_id), group in groups.items():
            result.append(self._normalize_attempt(call_id, attempt_id, group))
        return result

    def _normalize_attempt(
        self,
        call_id: str,
        attempt_id: str,
        group: list[UsageSnapshot],
    ) -> NormalizedUsage:
        seen: set[int] = set()
        ordered: list[UsageSnapshot] = []
        for snap in sorted(group, key=lambda s: s.sequence):
            if snap.sequence in seen:
                continue
            seen.add(snap.sequence)
            ordered.append(snap)
        provider = ordered[0].provider
        unit = ordered[0].unit
        quantity = self._settled_quantity(ordered)
        model_ref = self._route_model(ordered)
        final = ordered[-1]
        if not final.success:
            state = "UNKNOWN"
        elif final.final:
            state = "ACTUAL"
        else:
            state = "PROVISIONAL"
        return NormalizedUsage(
            call_id=call_id,
            attempt_id=attempt_id,
            provider=provider,
            unit=unit,
            quantity=quantity,
            model_ref=model_ref,
            settlement_state=state,
            success=final.success,
        )

    @staticmethod
    def _settled_quantity(ordered: list[UsageSnapshot]) -> float:
        cumulative = [s.quantity for s in ordered if s.cumulative]
        if cumulative:
            return cumulative[-1]
        return sum(s.quantity for s in ordered if not s.cumulative)

    @staticmethod
    def _route_model(ordered: list[UsageSnapshot]) -> str | None:
        models = [s.model_ref for s in ordered if s.model_ref is not None]
        return models[-1] if models else None
