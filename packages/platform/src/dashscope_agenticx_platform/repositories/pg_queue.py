# -*- coding: utf-8 -*-
"""Real PostgreSQL authoritative run queue (asyncpg) for provisioned infra.

PostgreSQL is the queue authority via ``claim_next_run()`` (FOR UPDATE SKIP
LOCKED + fencing-token bump, migration 0002). Redis is optional hot-event
dispatch and is NEVER a recovery-correctness prerequisite. Each claim runs in a
scoped transaction so RLS confines a worker to its own deployment/tenant/
workspace; concurrent workers never claim the same run.

Infra-dependent: importing this module requires ``asyncpg``.
"""

from __future__ import annotations

import asyncpg

from ..db.pg import scoped_transaction


class PgRunQueue:
    """Enqueue + authoritative claim over the migrated ``task_runs`` table."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def enqueue(self, scope: dict, record: dict) -> dict:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "INSERT INTO task_runs "
                "(deployment_id, tenant_id, workspace_id, run_id, task_id, "
                "state, revision, fencing_token, payload_ref) "
                "VALUES ($1, $2, $3, $4, $5, 'QUEUED', 0, 0, $6) "
                "RETURNING *",
                record["deployment_id"],
                record["tenant_id"],
                record["workspace_id"],
                record["run_id"],
                record["task_id"],
                record.get("payload_ref"),
            )
        return dict(row)

    async def claim_next(self, scope: dict) -> dict | None:
        """Atomically claim the oldest QUEUED run in scope (SKIP LOCKED).

        ``claim_next_run()`` RETURNS a ``task_runs`` composite; when nothing is
        QUEUED the UPDATE touches zero rows and the function yields a NULL
        composite, which ``SELECT *`` expands into one all-NULL row. ``run_id``
        is NOT NULL on a real claim, so a NULL ``run_id`` means "nothing left".
        """
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow("SELECT * FROM claim_next_run()")
        if row is None or row["run_id"] is None:
            return None
        return dict(row)

    async def get_run(self, scope: dict, run_id: str) -> dict | None:
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM task_runs "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 AND run_id = $4",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
                run_id,
            )
        return dict(row) if row is not None else None

    async def list_runs(self, scope: dict) -> list[dict]:
        async with scoped_transaction(self._pool, scope) as conn:
            rows = await conn.fetch(
                "SELECT * FROM task_runs "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 ORDER BY created_at, run_id",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
            )
        return [dict(r) for r in rows]
