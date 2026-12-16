# -*- coding: utf-8 -*-
"""Real PostgreSQL identity & tenancy stores (asyncpg) for provisioned infra.

These adapters implement the SAME :class:`TenancyStore` /
:class:`IdentityStore` / :class:`MembershipStore` Protocols as the in-memory
doubles, but persist to the
migrated tables (0001) and let PostgreSQL row-level security be the isolation
authority. Each operation runs in its own transaction with the acting principal
bound via ``SET LOCAL app.*`` (see :mod:`..db.pg`); a missing setting fails
closed. A defense-in-depth scope check rejects cross-scope writes with
:class:`ScopeViolation` before they reach the database, mirroring the doubles.

Infra-dependent: importing this module requires ``asyncpg``. The doubles in
:mod:`.stores` remain driver-free for infrastructure-independent tests.
"""

from __future__ import annotations

import asyncpg

from ..db.pg import scoped_transaction
from .stores import (
    ScopeViolation,
    _require_tenant_scope,
    _require_workspace_scope,
)


def _row(record: asyncpg.Record | None) -> dict | None:
    return dict(record) if record is not None else None


class PgTenancyStore:
    """Tenant/workspace persistence guarded by real RLS tenant isolation."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def create_tenant(self, scope: dict, record: dict) -> dict:
        _require_tenant_scope(scope, record)
        try:
            async with scoped_transaction(self._pool, scope) as conn:
                row = await conn.fetchrow(
                    "INSERT INTO tenants "
                    "(deployment_id, tenant_id, display_name, status) "
                    "VALUES ($1, $2, $3, $4) RETURNING *",
                    record["deployment_id"],
                    record["tenant_id"],
                    record["display_name"],
                    record.get("status", "ACTIVE"),
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise ScopeViolation(
                "tenant already exists in this deployment",
            ) from exc
        return dict(row)

    async def get_tenant(self, scope: dict, tenant_id: str) -> dict | None:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM tenants "
                "WHERE deployment_id = $1 AND tenant_id = $2",
                scope["deployment_id"],
                tenant_id,
            )
        return _row(row)

    async def create_workspace(self, scope: dict, record: dict) -> dict:
        _require_tenant_scope(scope, record)
        try:
            async with scoped_transaction(self._pool, scope) as conn:
                row = await conn.fetchrow(
                    "INSERT INTO workspaces "
                    "(deployment_id, tenant_id, workspace_id, name, status) "
                    "VALUES ($1, $2, $3, $4, $5) RETURNING *",
                    record["deployment_id"],
                    record["tenant_id"],
                    record["workspace_id"],
                    record["name"],
                    record.get("status", "ACTIVE"),
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise ScopeViolation(
                "workspace already exists in this tenant",
            ) from exc
        return dict(row)

    async def get_workspace(
        self,
        scope: dict,
        workspace_id: str,
    ) -> dict | None:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM workspaces "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3",
                scope["deployment_id"],
                scope["tenant_id"],
                workspace_id,
            )
        return _row(row)

    async def list_workspaces(self, scope: dict) -> list[dict]:
        async with scoped_transaction(self._pool, scope) as conn:
            rows = await conn.fetch(
                "SELECT * FROM workspaces "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "ORDER BY workspace_id",
                scope["deployment_id"],
                scope["tenant_id"],
            )
        return [dict(r) for r in rows]


class PgIdentityStore:
    """Identity persistence guarded by real RLS tenant isolation."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def put_identity(self, scope: dict, record: dict) -> dict:
        _require_tenant_scope(scope, record)
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "INSERT INTO identities "
                "(deployment_id, tenant_id, actor_id, actor_type, "
                "issuer_ref, subject_ref, status, credential_refs) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8) "
                "ON CONFLICT (deployment_id, tenant_id, actor_id) "
                "DO UPDATE SET actor_type = EXCLUDED.actor_type, "
                "issuer_ref = EXCLUDED.issuer_ref, "
                "subject_ref = EXCLUDED.subject_ref, "
                "status = EXCLUDED.status, "
                "credential_refs = EXCLUDED.credential_refs "
                "RETURNING *",
                record["deployment_id"],
                record["tenant_id"],
                record["actor_id"],
                record["actor_type"],
                record["issuer_ref"],
                record["subject_ref"],
                record.get("status", "ACTIVE"),
                record.get("credential_refs", []),
            )
        return dict(row)

    async def get_identity(self, scope: dict, actor_id: str) -> dict | None:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM identities "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND actor_id = $3",
                scope["deployment_id"],
                scope["tenant_id"],
                actor_id,
            )
        return _row(row)

    async def list_identities(self, scope: dict) -> list[dict]:
        async with scoped_transaction(self._pool, scope) as conn:
            rows = await conn.fetch(
                "SELECT * FROM identities "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "ORDER BY actor_id",
                scope["deployment_id"],
                scope["tenant_id"],
            )
        return [dict(r) for r in rows]


class PgMembershipStore:
    """Membership persistence guarded by real RLS tenant+workspace isolation.

    Revocation is a status transition (ACTIVE -> REVOKED), never a delete.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def grant_membership(self, scope: dict, record: dict) -> dict:
        _require_workspace_scope(scope, record)
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "INSERT INTO memberships "
                "(deployment_id, tenant_id, workspace_id, actor_id, "
                "role, status) "
                "VALUES ($1, $2, $3, $4, $5, $6) "
                "ON CONFLICT "
                "(deployment_id, tenant_id, workspace_id, actor_id) "
                "DO UPDATE SET role = EXCLUDED.role, "
                "status = EXCLUDED.status "
                "RETURNING *",
                record["deployment_id"],
                record["tenant_id"],
                record["workspace_id"],
                record["actor_id"],
                record.get("role", "MEMBER"),
                record.get("status", "ACTIVE"),
            )
        return dict(row)

    async def get_membership(
        self,
        scope: dict,
        actor_id: str,
        workspace_id: str,
    ) -> dict | None:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM memberships "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 AND actor_id = $4",
                scope["deployment_id"],
                scope["tenant_id"],
                workspace_id,
                actor_id,
            )
        return _row(row)

    async def list_memberships(self, scope: dict) -> list[dict]:
        async with scoped_transaction(self._pool, scope) as conn:
            rows = await conn.fetch(
                "SELECT * FROM memberships "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 ORDER BY actor_id",
                scope["deployment_id"],
                scope["tenant_id"],
                scope.get("workspace_id"),
            )
        return [dict(r) for r in rows]

    async def revoke_membership(
        self,
        scope: dict,
        actor_id: str,
        workspace_id: str,
    ) -> dict | None:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "UPDATE memberships SET status = 'REVOKED' "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 AND actor_id = $4 "
                "RETURNING *",
                scope["deployment_id"],
                scope["tenant_id"],
                workspace_id,
                actor_id,
            )
        return _row(row)
