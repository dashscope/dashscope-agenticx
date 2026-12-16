# -*- coding: utf-8 -*-
"""Execution layer: M0-C Runtime-spikes + M4-B authoritative orchestration.

The M0-C spikes (Journal/gateway/workspace doubles) prove unwind/reentry,
batch barriers, child recovery and file commit over the REAL Runtime Loop
without modifying Runtime source. The M4-B orchestration (scheduler/sender/
approval/batch/child/checkpoint/acceptance/business + recovery authority)
wires the M4-A record authority, M3-A gateway and J12 environment into the
J02-J11 execution flows with F3 wakeup confluence, F4 receipt window and
the recovery send-lock.

The kernel imports the spike host only under TYPE_CHECKING, so importing
this package never pulls the repository layer into a circular import.
Real DB/HTTP/process integration is deferred to infra provisioning.
"""

from .acceptance import AcceptanceProjection
from .approval_flow import ApprovalFlow
from .batch_flow import BatchBarrier
from .business_flow import BusinessReconciliation
from .checkpoint_flow import CheckpointRecovery
from .child_flow import ChildFanout
from .children import ChildRegistry
from .control import SpikeControlHost, TurnOutcome
from .files import WorkspaceCommitter, cas_publish_checkpoint
from .gateway import ActionContext, Admission, Decision, SpikeGateway
from .host import PlatformExecutor, PlatformToolCoordinator, RunIdentity
from .no_send_proof import (
    NoSendProofAuthority,
    NoSendProofRejected,
    PreSendGuard,
)
from .recovery import RecoveryAuthority
from .scheduler import RunScheduler
from .sender import UniqueSender
from .store import Journal, digest_of, object_ref, validate_record

__all__ = [
    "AcceptanceProjection",
    "ApprovalFlow",
    "BatchBarrier",
    "BusinessReconciliation",
    "CheckpointRecovery",
    "ChildFanout",
    "NoSendProofAuthority",
    "NoSendProofRejected",
    "PreSendGuard",
    "RecoveryAuthority",
    "RunScheduler",
    "UniqueSender",
    "ActionContext",
    "Admission",
    "ChildRegistry",
    "Decision",
    "Journal",
    "PlatformExecutor",
    "PlatformToolCoordinator",
    "RunIdentity",
    "SpikeControlHost",
    "SpikeGateway",
    "TurnOutcome",
    "WorkspaceCommitter",
    "cas_publish_checkpoint",
    "digest_of",
    "object_ref",
    "validate_record",
]
