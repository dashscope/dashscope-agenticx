# -*- coding: utf-8 -*-
"""Real distributed revocation-epoch authority (asyncpg) for provisioned infra.

SEC02 / IDP-C5: PostgreSQL is the SHARED epoch + recovery-generation authority
(migration 0004). Every gateway process reads the CURRENT state from the same
rows, so a revocation in one process fails closed at the next use in every
other process -- the in-memory :class:`..gateway.epoch.RevocationAuthority`
double is per-process only. ``revoke`` bumps the epoch atomically (ON CONFLICT
... epoch = table.epoch + 1 serializes concurrent revocations on the row lock,
no lost update); ``hard_deny`` stops the scope outright; ``is_current`` reads
epoch and deny flag in ONE consistent snapshot. Recovery generation is
deployment-wide: a takeover bumps it for the whole deployment, invalidating
older grants.

RLS confines every read/write to the acting ``app.*`` scope; a missing setting
fails closed (epoch 0 / generation 0 / not denied). This async authority is the
real source; rewiring the sync gateways onto it is deferred (see checklist
IDP-C5). Infra-dependent: importing requires ``asyncpg``.
"""

from __future__ import annotations

import asyncpg

from ..db.pg import scoped_transaction


class PgRevocationAuthority:
    """Per-scope monotonic epoch + hard-deny + deployment recovery gen."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def current_epoch(self, scope: dict) -> int:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT epoch FROM revocation_epochs "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
            )
        return row["epoch"] if row is not None else 0

    async def revoke(self, scope: dict) -> int:
        """Atomically bump the epoch; returns the new current epoch."""
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "INSERT INTO revocation_epochs "
                "(deployment_id, tenant_id, workspace_id, epoch, hard_deny) "
                "VALUES ($1, $2, $3, 1, false) "
                "ON CONFLICT (deployment_id, tenant_id, workspace_id) "
                "DO UPDATE SET epoch = revocation_epochs.epoch + 1, "
                "updated_at = now() "
                "RETURNING epoch",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
            )
        return row["epoch"]

    async def hard_deny(self, scope: dict) -> None:
        async with scoped_transaction(self._pool, scope) as conn:
            await conn.execute(
                "INSERT INTO revocation_epochs "
                "(deployment_id, tenant_id, workspace_id, epoch, hard_deny) "
                "VALUES ($1, $2, $3, 0, true) "
                "ON CONFLICT (deployment_id, tenant_id, workspace_id) "
                "DO UPDATE SET hard_deny = true, updated_at = now()",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
            )

    async def is_denied(self, scope: dict) -> bool:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT hard_deny FROM revocation_epochs "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
            )
        return bool(row["hard_deny"]) if row is not None else False

    async def is_current(self, scope: dict, epoch: int) -> bool:
        """One consistent snapshot: not denied AND epoch equals current."""
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT epoch, hard_deny FROM revocation_epochs "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
            )
        if row is None:
            return epoch == 0
        return not row["hard_deny"] and epoch == row["epoch"]

    async def current_recovery_generation(self, scope: dict) -> int:
        """Deployment-wide generation (shared across tenants in deployment)."""
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT generation FROM recovery_generations "
                "WHERE deployment_id = $1",
                scope["deployment_id"],
            )
        return row["generation"] if row is not None else 0

    async def bump_recovery_generation(self, scope: dict) -> int:
        """Atomically bump the deployment recovery generation (takeover)."""
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "INSERT INTO recovery_generations "
                "(deployment_id, generation) VALUES ($1, 1) "
                "ON CONFLICT (deployment_id) "
                "DO UPDATE SET generation = recovery_generations.generation "
                "+ 1, updated_at = now() "
                "RETURNING generation",
                scope["deployment_id"],
            )
        return row["generation"]
