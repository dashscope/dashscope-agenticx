# -*- coding: utf-8 -*-
"""Control exceptions for the platform execution contracts (M0-B).

RunSuspendRequest is an internal control exception: it carries references
only, never body content or secrets, and must propagate through Executor /
Agent / ToolCoordinator / run_events without being swallowed by generic
Exception handlers (plan §4.3.6).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ContractError(Exception):
    """Base class for contract-level rejections."""

    code = "contract_error"
    retryable = False


class CapabilityDenied(ContractError):
    code = "capability_denied"


class FencingConflict(ContractError):
    code = "fencing_conflict"


class IllegalTransition(ContractError):
    code = "illegal_transition"


class RecoveryLocked(ContractError):
    code = "recovery_locked"


class ControlUnsupported(ContractError):
    """Inner dynamic approval/delegation is not supported; raised BEFORE
    dispatch."""

    code = "control_unsupported"


class ApprovalRequired(ContractError):
    code = "approval_required"


class ImplicitCommitForbidden(ContractError):
    code = "implicit_commit_forbidden"


class SuspendReason(str, Enum):
    WAIT_APPROVAL = "WAIT_APPROVAL"
    WAIT_CHILDREN = "WAIT_CHILDREN"
    WAIT_EXTERNAL = "WAIT_EXTERNAL"


@dataclass
class RunSuspendRequest(Exception):
    # Not frozen: contextlib.ExitStack.__exit__ assigns exc.__traceback__ while
    # the control exception unwinds the real Loop; a frozen dataclass raises
    # FrozenInstanceError there and masks the suspend (M0-C spike finding).
    reason: SuspendReason
    run_id: str
    batch_id: str | None = None
    action_ref: str | None = None
    approval_ref: str | None = None
    resume_cursor_ref: str | None = None

    def __str__(self) -> str:
        return f"RunSuspendRequest({self.reason.value}, run={self.run_id})"
