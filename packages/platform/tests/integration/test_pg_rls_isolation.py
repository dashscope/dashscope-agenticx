# -*- coding: utf-8 -*-
"""Real-PostgreSQL RLS isolation proof (gate I03 / M2 hard exit).

Runs against a provisioned, migrated PostgreSQL as the ``agenticx_app``
business
role (NON-superuser, NOBYPASSRLS, DML-only). Proves on the REAL database that:
two tenants never leak across reads, a missing ``app.*`` setting fails closed,
cross-scope writes are rejected (both by the adapter guard and by RLS WITH
CHECK), the app role cannot issue DDL, the workspace boundary holds for
memberships, and revocation is a status transition rather than a delete.

Skips when ``AGENTICX_TEST_PG_DSN`` is unset (no infra in CI).
"""

from __future__ import annotations

import asyncpg
import pytest

from dashscope_agenticx_platform.db.pg import set_scope
from dashscope_agenticx_platform.identity import (
    IdentityStore,
    MembershipStore,
    ScopeViolation,
    TenancyStore,
)
from dashscope_agenticx_platform.identity.pg_stores import (
    PgIdentityStore,
    PgMembershipStore,
    PgTenancyStore,
)

from pg_records import (
    identity_record,
    membership_record,
    scope,
    tenant_record,
    workspace_record,
)

TENANTS = {"t-a": ["ws-a1", "ws-a2"], "t-b": ["ws-b1", "ws-b2"]}
ACTOR_TYPES = ["human", "service"]


async def _populate(pool, dep):
    tenancy = PgTenancyStore(pool)
    identity = PgIdentityStore(pool)
    membership = PgMembershipStore(pool)
    for tenant, workspaces in TENANTS.items():
        await tenancy.create_tenant(
            scope(dep, tenant, workspaces[0]),
            tenant_record(dep, tenant),
        )
        for workspace in workspaces:
            sc = scope(dep, tenant, workspace)
            await tenancy.create_workspace(
                sc,
                workspace_record(dep, tenant, workspace),
            )
            for actor_type in ACTOR_TYPES:
                actor = f"{actor_type}-{tenant}"
                await identity.put_identity(
                    sc,
                    identity_record(dep, tenant, actor, actor_type),
                )
                await membership.grant_membership(
                    sc,
                    membership_record(dep, tenant, workspace, actor),
                )
    return tenancy, identity, membership


def test_pg_stores_satisfy_storage_protocols(pg_pool):
    assert isinstance(PgTenancyStore(pg_pool), TenancyStore)
    assert isinstance(PgIdentityStore(pg_pool), IdentityStore)
    assert isinstance(PgMembershipStore(pg_pool), MembershipStore)


@pytest.mark.parametrize("tenant", list(TENANTS))
@pytest.mark.parametrize("actor_type", ACTOR_TYPES)
async def test_matrix_own_scope_visible_cross_scope_isolated(
    pg_pool,
    deployment_id,
    tenant,
    actor_type,
):
    dep = deployment_id
    tenancy, identity, membership = await _populate(pg_pool, dep)
    other = "t-b" if tenant == "t-a" else "t-a"
    actor = f"{actor_type}-{tenant}"
    other_actor = f"{actor_type}-{other}"
    workspaces = TENANTS[tenant]

    assert await tenancy.get_tenant(scope(dep, tenant, workspaces[0]), tenant)
    assert (
        await tenancy.get_tenant(scope(dep, tenant, workspaces[0]), other)
        is None
    )

    for workspace in workspaces:
        sc = scope(dep, tenant, workspace)
        other_workspace = next(w for w in workspaces if w != workspace)

        ident = await identity.get_identity(sc, actor)
        assert ident is not None
        assert ident["actor_type"] == actor_type
        assert ident["tenant_id"] == tenant

        mem = await membership.get_membership(sc, actor, workspace)
        assert mem is not None
        assert mem["status"] == "ACTIVE"

        # Cross-workspace (same tenant) membership is invisible.
        assert (
            await membership.get_membership(sc, actor, other_workspace) is None
        )
        # Cannot read the other tenant's actor even knowing its id.
        assert await identity.get_identity(sc, other_actor) is None
        # Cross-tenant scope sees only its own actor, never this tenant's.
        cross = scope(dep, other, TENANTS[other][0])
        assert await identity.get_identity(cross, actor) is None
        cross_ident = await identity.get_identity(cross, other_actor)
        assert cross_ident is not None
        assert cross_ident["tenant_id"] == other
        assert (
            await membership.get_membership(
                cross,
                actor,
                TENANTS[other][0],
            )
            is None
        )


async def test_list_scoping(pg_pool, deployment_id):
    dep = deployment_id
    tenancy, _, membership = await _populate(pg_pool, dep)
    for tenant, workspaces in TENANTS.items():
        listed = await tenancy.list_workspaces(
            scope(dep, tenant, workspaces[0]),
        )
        assert {w["workspace_id"] for w in listed} == set(workspaces)
        assert all(w["tenant_id"] == tenant for w in listed)
        for workspace in workspaces:
            mems = await membership.list_memberships(
                scope(dep, tenant, workspace),
            )
            assert {m["actor_id"] for m in mems} == {
                f"human-{tenant}",
                f"service-{tenant}",
            }
            assert all(m["workspace_id"] == workspace for m in mems)


async def test_missing_setting_fails_closed(pg_pool, deployment_id):
    dep = deployment_id
    tenancy = PgTenancyStore(pg_pool)
    await tenancy.create_tenant(
        scope(dep, "t-a", "ws-a1"),
        tenant_record(dep, "t-a"),
    )
    # A pooled connection with NO app.* setting must see zero rows even though
    # the row exists: current_setting(..., true) yields NULL -> predicate
    # false.
    async with pg_pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM tenants")
        assert rows == []
        scoped = await conn.fetch(
            "SELECT * FROM tenants WHERE deployment_id = $1",
            dep,
        )
        assert scoped == []


async def test_cross_scope_write_rejected_by_guard(pg_pool, deployment_id):
    dep = deployment_id
    tenancy, identity, membership = await _populate(pg_pool, dep)
    scope_a = scope(dep, "t-a", "ws-a1")
    with pytest.raises(ScopeViolation):
        await tenancy.create_tenant(scope_a, tenant_record(dep, "t-b"))
    with pytest.raises(ScopeViolation):
        await identity.put_identity(
            scope_a,
            identity_record(dep, "t-b", "human-t-b", "human"),
        )
    with pytest.raises(ScopeViolation):
        await membership.grant_membership(
            scope_a,
            membership_record(dep, "t-a", "ws-a2", "human-t-a"),
        )


async def test_rls_with_check_rejects_cross_tenant_insert(
    pg_pool,
    deployment_id,
):
    dep = deployment_id
    # Bypass the adapter guard: bind scope t-a then try to INSERT a t-b row.
    # RLS WITH CHECK must reject it at the database (error 42501).
    async with pg_pool.acquire() as conn:
        async with conn.transaction():
            await set_scope(conn, scope(dep, "t-a", "ws-a1"))
            with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
                await conn.execute(
                    "INSERT INTO tenants "
                    "(deployment_id, tenant_id, display_name, status) "
                    "VALUES ($1, 't-b', 'smuggled', 'ACTIVE')",
                    dep,
                )


async def test_app_role_cannot_issue_ddl(pg_pool):
    async with pg_pool.acquire() as conn:
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            await conn.execute(
                "CREATE TABLE agenticx_should_not_exist (id text)",
            )


async def test_revoke_is_status_transition_not_delete(
    pg_pool,
    deployment_id,
):
    dep = deployment_id
    _, _, membership = await _populate(pg_pool, dep)
    sc = scope(dep, "t-a", "ws-a1")
    revoked = await membership.revoke_membership(sc, "human-t-a", "ws-a1")
    assert revoked is not None
    assert revoked["status"] == "REVOKED"
    again = await membership.get_membership(sc, "human-t-a", "ws-a1")
    assert again is not None
    assert again["status"] == "REVOKED"
