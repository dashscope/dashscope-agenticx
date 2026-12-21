# -*- coding: utf-8 -*-
"""End-to-end I01 -> I03: Keycloak login feeds app.* and RLS isolates tenants.

The M2 IdP exit gate asks for "real login + two-tenant integration". This
proves
the whole chain on real infra: a human/service principal is derived from a
verified Keycloak token, its deployment/tenant/workspace is bound to a real
PostgreSQL transaction via SET LOCAL app.*, and RLS then confines that
connection to exactly the principal's tenant — a different tenant's rows are
invisible even though they exist in the same database.

Skips unless BOTH ``AGENTICX_TEST_PG_DSN`` and ``AGENTICX_TEST_OIDC_BASE``
are set.
"""

from __future__ import annotations

import httpx

from dashscope_agenticx_platform.db.pg import set_scope
from dashscope_agenticx_platform.identity.oidc import OidcVerifier
from dashscope_agenticx_platform.identity.pg_stores import PgTenancyStore
from dashscope_agenticx_platform.identity.stores import ScopeViolation

from pg_records import scope, tenant_record


async def _login(cfg, grant):
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(cfg["token_url"], data=grant)
        r.raise_for_status()
        return r.json()["access_token"]


async def _principal(cfg, grant):
    verifier = OidcVerifier(cfg["issuer"], cfg["audience"])
    return verifier.principal(await verifier.verify(await _login(cfg, grant)))


async def _ensure_tenant(pool, dep, tenant):
    store = PgTenancyStore(pool)
    try:
        await store.create_tenant(
            scope(dep, tenant, "ws-x"),
            tenant_record(dep, tenant),
        )
    except ScopeViolation:
        pass  # already seeded by a previous run; dep-1 is fixed by the IdP


async def test_login_principal_feeds_rls_two_tenant(
    pg_pool,
    oidc_config,
):
    cfg = oidc_config
    alice = await _principal(
        cfg,
        {
            "grant_type": "password",
            "client_id": cfg["api_client_id"],
            "client_secret": cfg["api_client_secret"],
            "username": "alice",
            "password": cfg["alice_password"],
        },
    )
    bob = await _principal(
        cfg,
        {
            "grant_type": "password",
            "client_id": cfg["api_client_id"],
            "client_secret": cfg["api_client_secret"],
            "username": "bob",
            "password": cfg["bob_password"],
        },
    )
    assert alice["tenant_id"] == "t-a"
    assert bob["tenant_id"] == "t-b"
    dep = alice["deployment_id"]
    assert dep == bob["deployment_id"] == "dep-1"

    await _ensure_tenant(pg_pool, dep, "t-a")
    await _ensure_tenant(pg_pool, dep, "t-b")

    # Alice's verified principal bound to a real tx sees ONLY t-a.
    async with pg_pool.acquire() as conn:
        async with conn.transaction():
            await set_scope(conn, alice)
            rows = await conn.fetch(
                "SELECT tenant_id FROM tenants WHERE deployment_id = $1",
                dep,
            )
            assert {r["tenant_id"] for r in rows} == {"t-a"}
            smuggled = await conn.fetch(
                "SELECT * FROM tenants WHERE tenant_id = 't-b'",
            )
            assert smuggled == []

    # Bob's verified principal bound to a real tx sees ONLY t-b.
    async with pg_pool.acquire() as conn:
        async with conn.transaction():
            await set_scope(conn, bob)
            rows = await conn.fetch(
                "SELECT tenant_id FROM tenants WHERE deployment_id = $1",
                dep,
            )
            assert {r["tenant_id"] for r in rows} == {"t-b"}


async def test_service_principal_confined_to_its_tenant(
    pg_pool,
    oidc_config,
):
    cfg = oidc_config
    svc = await _principal(
        cfg,
        {
            "grant_type": "client_credentials",
            "client_id": cfg["svc_client_id"],
            "client_secret": cfg["svc_client_secret"],
        },
    )
    assert svc["actor_type"] == "service"
    dep = svc["deployment_id"]
    await _ensure_tenant(pg_pool, dep, "t-a")
    await _ensure_tenant(pg_pool, dep, "t-b")
    async with pg_pool.acquire() as conn:
        async with conn.transaction():
            await set_scope(conn, svc)
            rows = await conn.fetch(
                "SELECT tenant_id FROM tenants WHERE deployment_id = $1",
                dep,
            )
            assert {r["tenant_id"] for r in rows} == {"t-a"}
