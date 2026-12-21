# -*- coding: utf-8 -*-
"""I02 admin authorization authority (platform vs tenant admin, real PG).

Decides admin actions from a VERIFIED OIDC principal plus the actor's real
membership role (PgMembershipStore, RLS-confined). The privilege model:

- Platform admin (verified ``platform_admin`` claim) alone may create/manage
  tenants -- a tenant admin can never cross that boundary.
- Tenant admin (OWNER/ADMIN membership) may manage members/identities within
  its OWN tenant; a MEMBER cannot grant/revoke or escalate roles, and only an
  OWNER may grant OWNER/ADMIN (no self-escalation by an ADMIN).
- An auditor (VIEWER) is read-only: every write action is denied.
- Cross-tenant admin is denied: RLS hides another tenant's membership, so the
  actor has no role in the target scope and fails closed.

Fail-closed: no active membership / unknown action / insufficient role raises
:class:`AdminDenied`. Infra-dependent (async PG membership reads).
"""

from __future__ import annotations

from ..contracts.errors import ContractError

_READ_ACTIONS = frozenset(
    {"identity:read", "membership:read", "workspace:read", "tenant:read"},
)
_WRITE_ACTIONS = frozenset(
    {"membership:grant", "membership:revoke", "identity:manage"},
)
_PLATFORM_ACTIONS = frozenset({"tenant:create", "tenant:manage"})
_ADMIN_ROLES = frozenset({"OWNER", "ADMIN"})


class AdminDenied(ContractError):
    """An admin action was denied by the privilege model (fail-closed)."""

    code = "admin_denied"


class AdminAuthorizer:
    """Authorize admin actions via real membership roles + platform claim."""

    def __init__(self, membership_store) -> None:
        self._memberships = membership_store

    async def _role(self, principal: dict, workspace_id: str) -> str | None:
        scope = {
            "deployment_id": principal["deployment_id"],
            "tenant_id": principal["tenant_id"],
            "workspace_id": workspace_id,
        }
        mem = await self._memberships.get_membership(
            scope,
            principal["actor_id"],
            workspace_id,
        )
        if mem is None or mem["status"] != "ACTIVE":
            return None
        return mem["role"]

    async def authorize(
        self,
        principal: dict,
        action: str,
        *,
        target_tenant: str | None = None,
        target_workspace: str | None = None,
        grant_role: str | None = None,
    ) -> bool:
        if action in _PLATFORM_ACTIONS:
            if not principal.get("platform_admin"):
                raise AdminDenied("platform admin required for tenant ops")
            return True
        if (
            target_tenant is not None
            and target_tenant != principal["tenant_id"]
        ):
            raise AdminDenied("cross-tenant admin denied")
        if target_workspace is None:
            raise AdminDenied("target workspace required")
        role = await self._role(principal, target_workspace)
        if role is None:
            raise AdminDenied("no active membership in target scope")
        if action in _READ_ACTIONS:
            return True
        if action not in _WRITE_ACTIONS:
            raise AdminDenied(f"unknown admin action {action}")
        if role == "VIEWER":
            raise AdminDenied("auditor (VIEWER) is read-only")
        if role not in _ADMIN_ROLES:
            raise AdminDenied("member cannot manage memberships/identities")
        if (
            action == "membership:grant"
            and grant_role in _ADMIN_ROLES
            and role != "OWNER"
        ):
            raise AdminDenied(
                "only OWNER may grant OWNER/ADMIN (no escalation)",
            )
        return True
