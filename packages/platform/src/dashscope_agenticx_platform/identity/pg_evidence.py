# -*- coding: utf-8 -*-
"""Real PostgreSQL authorization-evidence Store (asyncpg) for I09.

Persists the trusted synchronizer's verifiable source decision per actor
(subject_ref + source_revision + observed_at/valid_until + status) to the
RLS-scoped ``authorization_evidence`` table (0005). PostgreSQL RLS is the
cross-tenant isolation authority; a missing ``app.*`` setting fails closed.
``record`` upserts fresh evidence, ``revoke`` is a status transition (ACTIVE ->
REVOKED, never a delete) used when the IdP disables/departs an actor. Evidence
rows carry references and timestamps only -- never secrets or token material.

Infra-dependent: importing requires ``asyncpg``.
"""

from __future__ import annotations

import asyncpg

from ..db.pg import scoped_transaction
from .stores import _require_workspace_scope


class PgAuthorizationEvidenceStore:
    """Per-actor authorization evidence guarded by real RLS isolation."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def record(self, scope: dict, record: dict) -> dict:
        _require_workspace_scope(scope, record)
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "INSERT INTO authorization_evidence "
                "(deployment_id, tenant_id, workspace_id, actor_id, "
                "subject_ref, source_revision, observed_at, valid_until, "
                "status) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) "
                "ON CONFLICT "
                "(deployment_id, tenant_id, workspace_id, actor_id) "
                "DO UPDATE SET subject_ref = EXCLUDED.subject_ref, "
                "source_revision = EXCLUDED.source_revision, "
                "observed_at = EXCLUDED.observed_at, "
                "valid_until = EXCLUDED.valid_until, "
                "status = EXCLUDED.status, updated_at = now() "
                "RETURNING *",
                record["deployment_id"],
                record["tenant_id"],
                record["workspace_id"],
                record["actor_id"],
                record["subject_ref"],
                record.get("source_revision", 0),
                record["observed_at"],
                record["valid_until"],
                record.get("status", "ACTIVE"),
            )
        return dict(row)

    async def get(self, scope: dict, actor_id: str) -> dict | None:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM authorization_evidence "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 AND actor_id = $4",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
                actor_id,
            )
        return dict(row) if row is not None else None

    async def revoke(self, scope: dict, actor_id: str) -> dict | None:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "UPDATE authorization_evidence SET status = 'REVOKED', "
                "updated_at = now() "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 AND actor_id = $4 "
                "RETURNING *",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
                actor_id,
            )
        return dict(row) if row is not None else None

    async def list_evidence(self, scope: dict) -> list[dict]:
        async with scoped_transaction(self._pool, scope) as conn:
            rows = await conn.fetch(
                "SELECT * FROM authorization_evidence "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 ORDER BY actor_id",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
            )
        return [dict(r) for r in rows]
