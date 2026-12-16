# -*- coding: utf-8 -*-
"""M5-A/M5-B metering repositories (infra-independent in-memory doubles).

M5-A: U01 normalization, U02/U08 usage ledger + settlement, U04 reservation +
hard budget, U05 authoritative audit + idempotent outbox, and the Web Lite
minimal usage query. M5-B: the version-managed ProducerManifest + mandatory
model dispatch factory, three-quota real enforcement, reconciliation/cost
reports and the U06/U09 trace content policy. All over the shared
scope-partitioned MemoryStore and frozen state machine; real PostgreSQL/IdP/
provider integration is deferred to infra provisioning.
"""

from .audit import AuditRepository, OutboxRepository
from .normalizer import (
    NormalizedUsage,
    ProviderUsageNormalizer,
    UsageSnapshot,
)
from .producers import (
    ModelDispatchFactory,
    ModelDispatchRejected,
    ProducerManifest,
    ProducerManifestRejected,
    ProducerUnverified,
)
from .query import UsageQuery
from .quota import QuotaAuthority, QuotaExceeded
from .reports import ReconciliationError, UsageReconciliation
from .reservation import BudgetAuthority, OverBudget, ReservationRepository
from .trace_policy import TraceBuffer, TracePolicy, TracePolicyViolation
from .usage import UnknownUsage, UsageLedger

__all__ = [
    "AuditRepository",
    "OutboxRepository",
    "NormalizedUsage",
    "ProviderUsageNormalizer",
    "UsageSnapshot",
    "UsageQuery",
    "BudgetAuthority",
    "OverBudget",
    "ReservationRepository",
    "UnknownUsage",
    "UsageLedger",
    "ModelDispatchFactory",
    "ModelDispatchRejected",
    "ProducerManifest",
    "ProducerManifestRejected",
    "ProducerUnverified",
    "QuotaAuthority",
    "QuotaExceeded",
    "ReconciliationError",
    "UsageReconciliation",
    "TraceBuffer",
    "TracePolicy",
    "TracePolicyViolation",
]
