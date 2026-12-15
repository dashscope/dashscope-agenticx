# -*- coding: utf-8 -*-
"""M0-C execution spikes over the real Runtime Loop (B04).

Test-double host adapter proving unwind/reentry, batch barriers, child
recovery and file commit/recovery without modifying Runtime source. The
journal/gateway/workspace doubles stand in for M2 DB transactions, the real
ToolGateway and the environment backend; see docs/implementation-cards/M0-C.md.
"""

from .children import ChildRegistry
from .control import SpikeControlHost, TurnOutcome
from .files import WorkspaceCommitter, cas_publish_checkpoint
from .gateway import ActionContext, Admission, Decision, SpikeGateway
from .host import PlatformExecutor, PlatformToolCoordinator, RunIdentity
from .store import Journal, digest_of, object_ref, validate_record

__all__ = [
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