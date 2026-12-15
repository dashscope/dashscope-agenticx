# -*- coding: utf-8 -*-
"""M2 identity & tenancy storage contracts (infrastructure-independent part).

Single-authority record schemas live in ``contracts/schemas/M2`` (Tenant,
Workspace, Identity, Membership). This module provides the Python storage
Protocols plus in-memory test doubles that enforce the same tenant/workspace
isolation the PostgreSQL RLS policies will enforce at M2 install time.

The doubles are for automated tests ONLY. Real PostgreSQL persistence, RLS
enforcement and the real-IdP two-tenant integration are deferred until the
user provisions infrastructure (B06 freeze). No database driver is imported
here and no dependency is added.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..contracts.errors import ContractError


class ScopeViolation(ContractError):
    """A record was written/read across its deployment/tenant/workspace."""

    code = "scope_violation"


def _tenant_key(scope: dict) -> tuple[str, str]:
    return (scope["deployment_id"], scope["tenant_id"])


def _require_tenant_scope(scope: dict, record: dict) -> None:
    if (
        record.get("deployment_id") != scope["deployment_id"]
        or record.get("tenant_id") != scope["tenant_id"]
    ):
        raise ScopeViolation(
            "record deployment/tenant does not match the acting scope",
        )


def _require_workspace_scope(scope: dict, record: dict) -> None:
    _require_tenant_scope(scope, record)
    if record.get("workspace_id") != scope.get("workspace_id"):
        raise ScopeViolation(
            "record workspace does not match the acting scope",
        )


@runtime_checkable
class TenancyStore(Protocol):
    async def create_tenant(self, scope: dict, record: dict) -> dict:
        ...

    async def get_tenant(self, scope: dict, tenant_id: str) -> dict | None:
        ...

    async def create_workspace(self, scope: dict, record: dict) -> dict:
        ...

    async def get_workspace(
        self,
        scope: dict,
        workspace_id: str,
    ) -> dict | None:
        ...

    async def list_workspaces(self, scope: dict) -> list[dict]:
        ...


@runtime_checkable
class IdentityStore(Protocol):
    async def put_identity(self, scope: dict, record: dict) -> dict:
        ...

    async def get_identity(
        self,
        scope: dict,
        actor_id: str,
    ) -> dict | None:
        ...

    async def list_identities(self, scope: dict) -> list[dict]:
        ...


@runtime_checkable
class MembershipStore(Protocol):
    async def grant_membership(self, scope: dict, record: dict) -> dict:
        ...

    async def get_membership(
        self,
        scope: dict,
        actor_id: str,
        workspace_id: str,
    ) -> dict | None:
        ...

    async def list_memberships(self, scope: dict) -> list[dict]:
        ...

    async def revoke_membership(
        self,
        scope: dict,
        actor_id: str,
        workspace_id: str,
    ) -> dict | None:
        ...


class InMemoryTenancyStore:
    """Tenant-scoped tenancy double. Cross-tenant reads never leak."""

    def __init__(self) -> None:
        self._tenants: dict[tuple[str, str], dict] = {}
        self._workspaces: dict[tuple[str, str, str], dict] = {}

    async def create_tenant(self, scope: dict, record: dict) -> dict:
        _require_tenant_scope(scope, record)
        key = (record["deployment_id"], record["tenant_id"])
        if key in self._tenants:
            raise ScopeViolation("tenant already exists in this deployment")
        self._tenants[key] = dict(record)
        return dict(record)

    async def get_tenant(self, scope: dict, tenant_id: str) -> dict | None:
        if tenant_id != scope["tenant_id"]:
            return None
        record = self._tenants.get((scope["deployment_id"], tenant_id))
        return dict(record) if record is not None else None

    async def create_workspace(self, scope: dict, record: dict) -> dict:
        _require_tenant_scope(scope, record)
        key = (
            record["deployment_id"],
            record["tenant_id"],
            record["workspace_id"],
        )
        if key in self._workspaces:
            raise ScopeViolation("workspace already exists in this tenant")
        self._workspaces[key] = dict(record)
        return dict(record)

    async def get_workspace(
        self,
        scope: dict,
        workspace_id: str,
    ) -> dict | None:
        record = self._workspaces.get(
            (scope["deployment_id"], scope["tenant_id"], workspace_id),
        )
        return dict(record) if record is not None else None

    async def list_workspaces(self, scope: dict) -> list[dict]:
        return [
            dict(r)
            for (dep, ten, _ws), r in self._workspaces.items()
            if dep == scope["deployment_id"] and ten == scope["tenant_id"]
        ]


class InMemoryIdentityStore:
    """Tenant-scoped identity double. Cross-tenant reads never leak."""

    def __init__(self) -> None:
        self._identities: dict[tuple[str, str, str], dict] = {}

    async def put_identity(self, scope: dict, record: dict) -> dict:
        _require_tenant_scope(scope, record)
        key = (
            record["deployment_id"],
            record["tenant_id"],
            record["actor_id"],
        )
        self._identities[key] = dict(record)
        return dict(record)

    async def get_identity(self, scope: dict, actor_id: str) -> dict | None:
        record = self._identities.get(
            (scope["deployment_id"], scope["tenant_id"], actor_id),
        )
        return dict(record) if record is not None else None

    async def list_identities(self, scope: dict) -> list[dict]:
        return [
            dict(r)
            for (dep, ten, _actor), r in self._identities.items()
            if dep == scope["deployment_id"] and ten == scope["tenant_id"]
        ]


class InMemoryMembershipStore:
    """Workspace-scoped membership double. Cross-tenant AND cross-workspace
    reads never leak; revocation is a status transition, not a delete."""

    def __init__(self) -> None:
        self._memberships: dict[tuple[str, str, str, str], dict] = {}

    async def grant_membership(self, scope: dict, record: dict) -> dict:
        _require_workspace_scope(scope, record)
        key = (
            record["deployment_id"],
            record["tenant_id"],
            record["workspace_id"],
            record["actor_id"],
        )
        self._memberships[key] = dict(record)
        return dict(record)

    async def get_membership(
        self,
        scope: dict,
        actor_id: str,
        workspace_id: str,
    ) -> dict | None:
        if workspace_id != scope.get("workspace_id"):
            return None
        record = self._memberships.get(
            (
                scope["deployment_id"],
                scope["tenant_id"],
                workspace_id,
                actor_id,
            ),
        )
        return dict(record) if record is not None else None

    async def list_memberships(self, scope: dict) -> list[dict]:
        return [
            dict(r)
            for (dep, ten, ws, _actor), r in self._memberships.items()
            if dep == scope["deployment_id"]
            and ten == scope["tenant_id"]
            and ws == scope.get("workspace_id")
        ]

    async def revoke_membership(
        self,
        scope: dict,
        actor_id: str,
        workspace_id: str,
    ) -> dict | None:
        record = await self.get_membership(scope, actor_id, workspace_id)
        if record is None:
            return None
        record["status"] = "REVOKED"
        key = (
            scope["deployment_id"],
            scope["tenant_id"],
            workspace_id,
            actor_id,
        )
        self._memberships[key] = record
        return dict(record)
