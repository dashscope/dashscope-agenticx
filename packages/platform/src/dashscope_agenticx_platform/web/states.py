# -*- coding: utf-8 -*-
"""UI-C04 — error/pagination/empty state descriptors (M8, pure logic).

The UI never invents a state the backend did not authorize:

* an UNVERIFIED record is NEVER rendered as success (verification is not
  implied by execution, and a model-claimed success is not evidence);
* unknown usage, 暂记 (pending) usage and reconciliation responsibility are
  SURFACED to the operator, not hidden behind a green state;
* a denial is non-sensitive: no body content, no cross-tenant detail, and
  ``details_ref`` only when it was separately authorized;
* a 5xx is retryable only with a declared safe retry condition.

Pure descriptors: no rendering framework, no HTTP, no database driver.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..assets.contribution import redact
from .authorization import APPEAL_ENTRY, AuthorizationDecision, denial_message
from .dto import (
    RECONCILIATION_CAPABILITY,
    CursorPage,
    ErrorModel,
    PublicState,
    WebRejected,
)

UNKNOWN_USAGE = "unknown"
PENDING_USAGE = "pending"


@dataclass(frozen=True)
class UiState:
    """One renderable state descriptor (non-sensitive text + references)."""

    kind: str
    message: str
    success: bool = False
    retryable: bool = False
    retry_after_seconds: int | None = None
    details_ref: str | None = None
    surfaced: tuple[str, ...] = ()
    appeal_entry: str | None = None
    next_cursor: str | None = None
    has_more: bool = False
    withheld: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "message": self.message,
            "success": self.success,
            "retryable": self.retryable,
            "retry_after_seconds": self.retry_after_seconds,
            "details_ref": self.details_ref,
            "surfaced": list(self.surfaced),
            "appeal_entry": self.appeal_entry,
            "next_cursor": self.next_cursor,
            "has_more": self.has_more,
            "withheld": list(self.withheld),
        }


def loading_state() -> UiState:
    """In-flight fetch: neither success nor failure."""
    return UiState(kind="loading", message="Loading.")


def empty_state(reason: str = "no_records") -> UiState:
    """An empty result is a first-class state, never an error or success."""
    if reason not in {"no_records", "no_matches", "scope_empty"}:
        raise WebRejected("unknown_empty_reason")
    return UiState(kind="empty", message="No records in this scope.")


def error_state(
    error: ErrorModel | dict,
    *,
    retry_condition: str | None = None,
    details_authorized: bool = False,
) -> UiState:
    """Render the unified ErrorModel; never a blanket-5xx retry affordance."""
    model = (
        error if isinstance(error, ErrorModel) else ErrorModel.from_dict(error)
    )
    retryable = model.retryable
    if model.http_status >= 500 and not retry_condition:
        retryable = False
    return UiState(
        kind="error",
        message=redact(model.message),
        retryable=retryable,
        retry_after_seconds=model.retry_after_seconds,
        details_ref=model.details_ref if details_authorized else None,
        surfaced=("error_details_authorized",) if details_authorized else (),
    )


def denied_state(
    decision: AuthorizationDecision,
    *,
    details_authorized: bool = False,
) -> UiState:
    """Non-sensitive denial with an appeal entry; details stay separate."""
    if decision.allowed:
        raise WebRejected("not_a_denial")
    return UiState(
        kind="denied",
        message=denial_message(decision.reason),
        retryable=False,
        details_ref=decision.details_ref if details_authorized else None,
        appeal_entry=APPEAL_ENTRY,
        surfaced=("denial_non_sensitive",),
    )


def page_state(page: CursorPage) -> UiState:
    """Pagination state: empty / partial (more) / complete, with the cursor."""
    if not page.items:
        return UiState(
            kind="empty",
            message="No records in this scope.",
            next_cursor=page.next_cursor,
            has_more=page.has_more,
        )
    return UiState(
        kind="partial" if page.has_more else "complete",
        message="Records loaded.",
        next_cursor=page.next_cursor,
        has_more=page.has_more,
    )


def responsibility_flags(state: PublicState) -> tuple[str, ...]:
    """Surface unknown/pending usage and reconciliation duty (never hide)."""
    flags: list[str] = []
    if state.usage_state == UNKNOWN_USAGE:
        flags.append("usage_unknown")
    if state.usage_state == PENDING_USAGE:
        flags.append("usage_pending")
    if state.reconciliation_ref is not None:
        flags.append("reconciliation_required")
    if state.verification == "UNVERIFIED":
        flags.append("verification_unverified")
    return tuple(flags)


def record_state(
    state: PublicState,
    capabilities: frozenset[str] = frozenset(),
) -> UiState:
    """Render public record state; UNVERIFIED can never become success."""
    visible = state.visible(capabilities)
    flags = list(responsibility_flags(state))
    withheld = tuple(visible["withheld"])
    flags.extend(f"{kind}_authorization_required" for kind in withheld)
    if state.success:
        kind = "success"
        message = "Execution accepted and verified."
    elif state.verification == "UNVERIFIED":
        kind = "unverified"
        message = "Executed; verification is UNVERIFIED, not a success."
    elif state.verification == "FAIL" or state.execution_state == "FAILED":
        kind = "failed"
        message = "Execution failed."
    elif state.execution_state == "BLOCKED_BY_AUTH":
        kind = "blocked_by_auth"
        message = "Blocked by authorization."
    else:
        kind = "in_progress"
        message = "Execution in progress."
    details_ref = None
    if RECONCILIATION_CAPABILITY in capabilities:
        details_ref = state.reconciliation_ref
    return UiState(
        kind=kind,
        message=message,
        success=state.success,
        details_ref=details_ref,
        surfaced=tuple(flags),
        withheld=withheld,
    )
