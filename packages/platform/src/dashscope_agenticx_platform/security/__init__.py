# -*- coding: utf-8 -*-
"""M5-B security supervision (infra-independent in-memory doubles).

SEC06 SecuritySupervisor: an independent, restart-safe consumer of the
persistent Audit/Outbox stream (monotonic cursor, event_id dedup, late-event
correlation, backlog alert). SEC07 SecurityEventCaseRepository: the frozen
M0-D case lifecycle with capability-separated disposition, authorized
containment, failed-case accountability and manual-reviewed release. Real
SLS/Sink delivery, SecurityContainment execution and persistence are deferred
to infra provisioning.
"""

from .cases import SecurityCaseRejected, SecurityEventCaseRepository
from .supervisor import SecuritySupervisor
from .workload import WorkloadIdentityAuthority, WorkloadIdentityError

__all__ = [
    "SecurityCaseRejected",
    "SecurityEventCaseRepository",
    "SecuritySupervisor",
    "WorkloadIdentityAuthority",
    "WorkloadIdentityError",
]
