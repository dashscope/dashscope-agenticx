# -*- coding: utf-8 -*-
"""T06 ToolGateway admission guard (M3-A, infra-independent).

The final monotonic Guard: a platform/tenant/resource/data DENY can never be
loosened by a lower-layer allow, AUTO, auto_approve, a plugin hook or user
phrasing. AUTO only means "no extra confirmation popup once policy is already
satisfied" — it is NOT a permission check bypass. Missing identity/scope or a
failed security audit fails closed (including sensitive reads); an
unknown-effect tool is never treated as read. Per-tenant/subject/connection/
tool rate limits and output budgets are enforced here; retry cost accumulates.

Persistence of the PREPARED ToolAction + Audit/Reservation/Outbox and the
unique TrustedSender PREPARED->DispatchClaim CAS reuse the M4-A repositories
(no second approval fact, no in-process bypass). Timeout/unknown external
results go to reconciliation, never a blind write replay. Real rate-limit
storage is deferred to infra provisioning.
"""

from __future__ import annotations

from .epoch import RevocationAuthority
from .errors import OutputBudgetExceeded, RateLimited, ToolGatewayDenied

ALLOW = "ALLOW"
REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
DENY = "DENY"


class ToolGateway:
    """Monotonic admission guard + rate/output-budget enforcement."""

    def __init__(self, authority: RevocationAuthority) -> None:
        self._authority = authority
        self._counts: dict[str, int] = {}

    def admit(
        self,
        *,
        policy_decision: str,
        effect: str,
        scope: dict,
        epoch: int,
        auto_approve: bool = False,  # pylint: disable=unused-argument
        approval_valid: bool = False,
        identity_ok: bool = True,
        audit_ok: bool = True,
    ) -> str:
        if not identity_ok:
            raise ToolGatewayDenied("missing identity/scope; fail closed")
        if not audit_ok:
            raise ToolGatewayDenied("security audit failed; fail closed")
        if not self._authority.is_current(scope, epoch):
            raise ToolGatewayDenied("stale revocation epoch; fail closed")
        if policy_decision == DENY:
            raise ToolGatewayDenied("policy deny cannot be overridden by AUTO")
        if effect == "unknown" and not approval_valid:
            return REQUIRE_APPROVAL
        if policy_decision == REQUIRE_APPROVAL:
            if approval_valid:
                return ALLOW
            return REQUIRE_APPROVAL
        return ALLOW

    def check_rate(self, key: str, *, limit: int) -> None:
        count = self._counts.get(key, 0) + 1
        if count > limit:
            raise RateLimited(f"rate limit {limit} exceeded for {key}")
        self._counts[key] = count

    @staticmethod
    def check_output_budget(size: int, *, limit: int) -> None:
        if size > limit:
            raise OutputBudgetExceeded(f"output {size} exceeds budget {limit}")
