# -*- coding: utf-8 -*-
"""T10a gateway-side Grant issuance/verification (M3-A, infra-independent).

Reuses the frozen M0-B GatewayInvocationGrant contract: a short-lived grant
held ONLY by the untrusted sandbox, valid at the tool gateway alone. It binds
the verified sender_binding (mTLS/workload identity ref), root/run, sandbox and
environment generation, scope, allowed tool/binding refs and budget. The
gateway re-verifies on every callback: sender binding, current revocation
epoch, recovery generation, environment generation, expiry, cross-scope,
cross-audience, tool/binding allowlist and replay (a jti is consumed once).
Request-body tenant/actor/tool claims are never trusted — only the pinned grant
values are. sender_binding is metadata only; there is deliberately no wire
token or copyable bearer string.

This is the gateway-side grant/sender/revocation contract, NOT a production
sandbox network-isolation proof (M3-B/T10b). Deterministic in-memory
verification; mTLS/workload identity and the distributed recovery-generation
source are deferred to infra provisioning.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..repositories.base import _scope_key
from .epoch import RevocationAuthority
from .errors import GrantRejected

_AUDIENCE = "tool-gateway"


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc,
    )


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class GrantAuthority:
    """Issues short-lived tool-gateway grants and verifies them fail-closed."""

    def __init__(self, authority: RevocationAuthority) -> None:
        self._authority = authority
        self._consumed: set[str] = set()

    def issue(
        self,
        *,
        jti: str,
        scope: dict,
        actor: dict,
        root_task_id: str,
        run_id: str,
        sandbox_id: str,
        sender_binding: str,
        allowed_tool_refs: list[str],
        backend_execution_profile_ref: str,
        budget: dict,
        expires_at: str,
        allowed_binding_refs: list[str] | None = None,
        issuer: str = "svc://gateway-auth",
        environment_generation: int = 0,
        fencing_token: int = 1,
        deployment_recovery_generation: int = 0,
    ) -> dict:
        return {
            "schema_version": 1,
            "contract_id": "GatewayInvocationGrant",
            "scope": dict(scope),
            "jti": jti,
            "issuer": issuer,
            "audience": _AUDIENCE,
            "expires_at": expires_at,
            "deployment_recovery_generation": deployment_recovery_generation,
            "actor": dict(actor),
            "root_task_id": root_task_id,
            "run_id": run_id,
            "sandbox_id": sandbox_id,
            "environment_generation": environment_generation,
            "sender_binding": sender_binding,
            "allowed_tool_refs": list(allowed_tool_refs),
            "allowed_binding_refs": list(allowed_binding_refs or []),
            "backend_execution_profile_ref": backend_execution_profile_ref,
            "budget": dict(budget),
            "fencing_token": fencing_token,
            "revocation_epoch": self._authority.current_epoch(scope),
            "issued_at": _now(),
        }

    def verify(
        self,
        grant: dict,
        *,
        sender_binding: str,
        now: str,
        acting_scope: dict | None = None,
        tool_ref: str | None = None,
        binding_ref: str | None = None,
        audience: str = _AUDIENCE,
        current_generation: int = 0,
        current_environment_generation: int | None = None,
    ) -> bool:
        scope = grant["scope"]
        if acting_scope is not None and _scope_key(acting_scope) != _scope_key(
            scope,
        ):
            raise GrantRejected("cross-scope grant replay")
        if grant["audience"] != audience:
            raise GrantRejected("cross-audience grant replay")
        if _parse(now) >= _parse(grant["expires_at"]):
            raise GrantRejected("grant expired")
        if sender_binding != grant["sender_binding"]:
            raise GrantRejected("sender binding mismatch")
        if not self._authority.is_current(scope, grant["revocation_epoch"]):
            raise GrantRejected("revoked epoch; fail closed")
        if grant["deployment_recovery_generation"] < current_generation:
            raise GrantRejected("old recovery generation")
        if (
            current_environment_generation is not None
            and grant["environment_generation"]
            != current_environment_generation
        ):
            raise GrantRejected(
                "environment generation changed; grant revoked",
            )
        if tool_ref is not None and tool_ref not in grant["allowed_tool_refs"]:
            raise GrantRejected("tool not in grant allowlist")
        if (
            binding_ref is not None
            and binding_ref not in grant["allowed_binding_refs"]
        ):
            raise GrantRejected("binding not in grant allowlist")
        if grant["jti"] in self._consumed:
            raise GrantRejected("grant replay (jti consumed)")
        self._consumed.add(grant["jti"])
        return True
