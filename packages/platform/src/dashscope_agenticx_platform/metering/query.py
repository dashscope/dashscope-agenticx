# -*- coding: utf-8 -*-
"""Web Lite minimal usage query subset (infra-independent, M5-A, plan 16.3).

A thin read-only projection over the authoritative UsageLedger: personal usage
for one actor and tenant-wide totals/breakdowns for the ledger's bound scope.
It counts only lineage heads, so a late ACTUAL that superseded a PROVISIONAL
estimate is never double-counted. Full reporting/export and cross-tenant admin
views are deferred to later milestones.
"""

from __future__ import annotations

from .usage import UsageLedger


class UsageQuery:
    """Personal/tenant usage read model over the ledger's bound scope."""

    def __init__(self, ledger: UsageLedger) -> None:
        self._ledger = ledger

    def for_actor(self, actor_id: str) -> float:
        return self._ledger.total_quantity(actor_id=actor_id)

    def for_tenant(self) -> float:
        return self._ledger.total_quantity()

    def by_purpose(self) -> dict[str, float]:
        return self._ledger.by_purpose()

    def by_actor_type(self) -> dict[str, float]:
        return self._ledger.by_actor_type()
