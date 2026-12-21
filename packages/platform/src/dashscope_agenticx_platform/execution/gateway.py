# -*- coding: utf-8 -*-
"""Spike ToolGateway admission (M0-C).

Admission runs BEFORE the Executor AUTO/auto_approve fast path. Decisions:
ALLOW / REQUIRE_APPROVAL / DENY. Approval decisions are authoritative journal
facts; the sender re-verifies freshness at dispatch and the F3 same-tx
re-check reads the same facts.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .store import Journal, digest_of


class Decision(str, Enum):
    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    DENY = "DENY"


@dataclass(frozen=True)
class Admission:
    decision: Decision
    approval_ref: str | None = None
    reason: str = ""


@dataclass
class ActionContext:
    run_id: str
    batch_id: str
    action_id: str
    tool_name: str
    arguments: dict
    effect: str = "unknown"
    concurrency_safe: bool = False
    fencing_token: int = 1
    approval_ref: str | None = None


class SpikeGateway:
    """Rule-based gateway double. ``rules`` maps tool name -> Decision or a
    callable(arguments) -> Decision. Every admission and dispatch is logged
    so tests can assert no duplicate send across suspend/resume/restart."""

    def __init__(self, journal: Journal, rules: dict | None = None):
        self.journal = journal
        self.rules = rules or {}
        self.admissions: list[tuple[str, Decision]] = []
        self.dispatches: list[str] = []
        self.revoked: set[str] = set()

    def _decision_for(self, ctx: ActionContext) -> Decision:
        rule = self.rules.get(ctx.tool_name, Decision.ALLOW)
        if callable(rule):
            return rule(ctx.arguments)
        return rule

    def admit(self, ctx: ActionContext) -> Admission:
        decision = self._decision_for(ctx)
        self.admissions.append((ctx.action_id, decision))
        if decision is Decision.REQUIRE_APPROVAL:
            approval_ref = f"approval:{ctx.action_id}"
            return Admission(
                decision,
                approval_ref=approval_ref,
                reason="policy requires approval",
            )
        if decision is Decision.DENY:
            return Admission(decision, reason="policy deny")
        return Admission(decision)

    def approve(self, approval_ref: str) -> None:
        def mut(state: dict) -> None:
            state["approvals"][approval_ref] = {"decision": "APPROVED"}

        self.journal.commit(mut)

    def deny_approval(self, approval_ref: str) -> None:
        def mut(state: dict) -> None:
            state["approvals"][approval_ref] = {"decision": "DENIED"}

        self.journal.commit(mut)

    def revoke(self, approval_ref: str) -> None:
        self.revoked.add(approval_ref)

    def approval_decision(self, approval_ref: str) -> str | None:
        if approval_ref in self.revoked:
            return "REVOKED"
        entry = self.journal.state()["approvals"].get(approval_ref)
        return entry["decision"] if entry else None

    def reverify_send(self, ctx: ActionContext) -> Admission:
        """Sender-side re-verification at dispatch (auth
        freshness/revocation)."""
        if ctx.approval_ref:
            decision = self.approval_decision(ctx.approval_ref)
            if decision != "APPROVED":
                return Admission(
                    Decision.REQUIRE_APPROVAL,
                    approval_ref=ctx.approval_ref,
                    reason=f"approval not granted: {decision}",
                )
        self.dispatches.append(ctx.action_id)
        return Admission(Decision.ALLOW)

    def arguments_digest(self, arguments: dict) -> str:
        return digest_of(arguments)
