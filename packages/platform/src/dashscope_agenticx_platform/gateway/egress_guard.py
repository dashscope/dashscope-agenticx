# -*- coding: utf-8 -*-
"""SEC04 EgressGuard — output release control point (M3-A).

Every output destination (page/SSE/report/download/OSS link/notification/email/
URL query/third-party search/telemetry/audit/public contribution) is checked
before release, not just the HTTP domain; tool request parameters carrying
data are checked too. Workers/untrusted code never send directly
(direct_send_allowed is false). Content is released only after verification
(verify_then_release) or through already-verified segmented boundaries —
sensitive fragments are never streamed first and DLP-checked last. Binding
and envelope must belong to the same scope and both are re-verified against
the current revocation epoch; a failed security audit blocks release
(fail-closed).

output_blocked never rewrites a committed business success: the receipt and
original action facts are preserved (security spec §7). In-memory deterministic
logic; real network egress/DLP is deferred to infra provisioning.
"""

from __future__ import annotations

from typing import Callable

from ..repositories.base import _scope_key
from .epoch import RevocationAuthority
from .errors import EgressBlocked


class EgressGuard:
    """The only output send path; verify-then-release, fail-closed."""

    def __init__(self, authority: RevocationAuthority) -> None:
        self._authority = authority

    def release(
        self,
        binding: dict,
        envelope: dict,
        *,
        destination_ref: str,
        verified: bool,
        direct_send: bool = False,
        audit_sink: Callable[[dict], bool] | None = None,
    ) -> bool:
        if direct_send or binding.get("direct_send_allowed", False):
            raise EgressBlocked("direct send bypasses the gateway")
        scope = binding["scope"]
        if not self._authority.is_current(scope, binding["revocation_epoch"]):
            raise EgressBlocked("stale egress revocation epoch")
        # A current binding says nothing about the DATA: an envelope from
        # another deployment/tenant/workspace, or one issued before the last
        # revocation, must not leave through it.
        envelope_scope = envelope.get("scope")
        if envelope_scope is None or _scope_key(envelope_scope) != _scope_key(
            scope,
        ):
            raise EgressBlocked("envelope scope does not match the binding")
        envelope_epoch = envelope.get("revocation_epoch")
        if envelope_epoch is None or not self._authority.is_current(
            envelope_scope,
            envelope_epoch,
        ):
            raise EgressBlocked("stale envelope revocation epoch")
        if destination_ref not in binding["allowed_destination_refs"]:
            raise EgressBlocked("destination not in allowlist")
        if (
            envelope["classification"]
            not in binding["allowed_classifications"]
        ):
            raise EgressBlocked("classification not releasable here")
        if binding["binding_id"] not in envelope.get(
            "allowed_egress_binding_refs",
            [],
        ):
            raise EgressBlocked("envelope does not permit this egress binding")
        if not verified:
            raise EgressBlocked("content not verified before release")
        if audit_sink is not None and not audit_sink(binding):
            raise EgressBlocked("security audit failed; fail closed")
        return True
