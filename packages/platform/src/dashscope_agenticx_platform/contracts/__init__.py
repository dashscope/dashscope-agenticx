# -*- coding: utf-8 -*-
"""M0-B contract package: single-authority DTO/interface stubs.

Schemas/fixtures/state machines live in packages/platform/contracts/ and are
the single source of truth; this package provides importable Python stubs
whose consistency with the catalog is CI-tested.
"""

from .errors import (
    ApprovalRequired,
    CapabilityDenied,
    ContractError,
    ControlUnsupported,
    FencingConflict,
    IllegalTransition,
    ImplicitCommitForbidden,
    RecoveryLocked,
    RunSuspendRequest,
    SuspendReason,
)
from .uow import InMemoryUnitOfWork, ParticipatingRepository

__all__ = [
    "ApprovalRequired",
    "CapabilityDenied",
    "ContractError",
    "ControlUnsupported",
    "FencingConflict",
    "IllegalTransition",
    "ImplicitCommitForbidden",
    "RecoveryLocked",
    "RunSuspendRequest",
    "SuspendReason",
    "InMemoryUnitOfWork",
    "ParticipatingRepository",
]
