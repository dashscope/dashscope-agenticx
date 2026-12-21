# -*- coding: utf-8 -*-
"""M4-A authoritative repositories (infrastructure-independent part).

Task/Run (J01/J02), ToolAction/DispatchClaim (J05), Approval/Suspension
(J04/F3), ToolBatchRecord/ChildExecutionRef (J10/J11), RunCheckpointManifest
and CheckpointUploadLease (J03/J08) records + frozen state transitions,
revision CAS and fencing ownership, over a scope-partitioned in-memory store
participating in the caller UnitOfWork. Real PostgreSQL persistence/atomicity,
a real 2-worker cluster and per-boundary process-kill recovery are deferred to
infra (M4-B).
"""

from __future__ import annotations

from .actions import DispatchClaimRepository, ToolActionRepository
from .approvals import ApprovalRepository, SuspensionRepository
from .base import MemoryStore, ScopedRepository, new_record
from .batches import BatchRepository, ChildRepository
from .checkpoints import CheckpointRepository, UploadLeaseRepository
from .tasks import RunRepository, SubmitRejected, TaskRepository

__all__ = [
    "MemoryStore",
    "ScopedRepository",
    "new_record",
    "TaskRepository",
    "RunRepository",
    "SubmitRejected",
    "ToolActionRepository",
    "DispatchClaimRepository",
    "ApprovalRepository",
    "SuspensionRepository",
    "BatchRepository",
    "ChildRepository",
    "CheckpointRepository",
    "UploadLeaseRepository",
]
