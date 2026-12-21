# -*- coding: utf-8 -*-
"""Real PostgreSQL access helpers (asyncpg) for provisioned infrastructure.

This package is the infra-dependent counterpart to the in-memory doubles. It
is imported ONLY by the real adapters and integration tests; the infrastructure
-independent contracts and doubles never import a database driver. Importing
this module requires ``asyncpg`` (B06 frozen platform dependency).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

import asyncpg


async def create_pool(dsn: str, **kwargs: object) -> asyncpg.Pool:
    """Create an asyncpg pool. Defaults keep the footprint small for tests."""
    kwargs.setdefault("min_size", 1)
    kwargs.setdefault("max_size", 8)
    return await asyncpg.create_pool(dsn, **kwargs)


async def set_scope(conn: asyncpg.Connection, scope: dict) -> None:
    """Bind the authenticated principal to this transaction (SET LOCAL).

    ``set_config(..., true)`` is transaction-local, so the setting never leaks
    to the next borrower of a pooled connection. RLS predicates read these
    settings; a missing one yields NULL and fails closed (zero rows).
    """
    await conn.execute(
        "SELECT set_config('app.deployment_id', $1, true)",
        scope["deployment_id"],
    )
    await conn.execute(
        "SELECT set_config('app.tenant_id', $1, true)",
        scope["tenant_id"],
    )
    workspace_id = scope.get("workspace_id")
    if workspace_id is not None:
        await conn.execute(
            "SELECT set_config('app.workspace_id', $1, true)",
            workspace_id,
        )


@asynccontextmanager
async def scoped_transaction(
    pool: asyncpg.Pool,
    scope: dict,
) -> AsyncIterator[asyncpg.Connection]:
    """Acquire a connection, open a transaction and bind the acting scope."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await set_scope(conn, scope)
            yield conn
