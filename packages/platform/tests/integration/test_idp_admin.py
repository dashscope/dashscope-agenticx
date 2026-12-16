# -*- coding: utf-8 -*-
"""Real admin-API authorization proof (gate I02 / IDP-ADMIN-01).

Runs against provisioned Keycloak (real human tokens for owner/member/auditor/
platform-admin) AND migrated PostgreSQL (head 0005) as ``agenticx_app``. Proves
the management API enforces: platform vs tenant admin distinction (only a
platform admin creates tenants), member privilege-escalation denial, an ADMIN
cannot escalate to OWNER, an auditor (VIEWER) is read-only, cross-tenant admin
is denied, and unauthenticated/bad tokens get 401. The FastAPI app is exercised
in-process via httpx ASGITransport (real OIDC verification + real PG stores).

Skips when ``AGENTICX_TEST_PG_DSN`` or ``AGENTICX_TEST_OIDC_BASE`` is unset.
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from dashscope_agenticx_platform.api.admin import create_admin_app
from dashscope_agenticx_platform.identity.admin_authz import (
    AdminAuthorizer,
    AdminDenied,
)
from dashscope_agenticx_platform.identity.oidc import OidcVerifier
from dashscope_agenticx_platform.identity.pg_stores import (
    PgIdentityStore,
    PgMembershipStore,
    PgTenancyStore,
    ScopeViolation,
)

from pg_records import (
    identity_record,
    membership_record,
    scope,
    tenant_record,
    workspace_record,
)

DEP = "dep-1"


async def _token(cfg, username, password):
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(
            cfg["token_url"],
            data={
                "grant_type": "password",
                "client_id": cfg["api_client_id"],
                "client_secret": cfg["api_client_secret"],
                "username": username,
                "password": password,
            },
        )
        r.raise_for_status()
        return r.json()["access_token"]


async def _setup(pool):
    tenancy = PgTenancyStore(pool)
    identity = PgIdentityStore(pool)
    membership = PgMembershipStore(pool)
    for tenant, workspace in (("t-a", "ws-a1"), ("t-b", "ws-b1")):
        sc = scope(DEP, tenant, workspace)
        try:
            await tenancy.create_tenant(sc, tenant_record(DEP, tenant))
        except ScopeViolation:
            pass
        try:
            await tenancy.create_workspace(
                sc,
                workspace_record(DEP, tenant, workspace),
            )
        except ScopeViolation:
            pass
    actors = {
        "t-a": ["alice", "carol", "dave", "root"],
        "t-b": ["bob"],
    }
    for tenant, names in actors.items():
        ws = "ws-a1" if tenant == "t-a" else "ws-b1"
        for name in names:
            await identity.put_identity(
                scope(DEP, tenant, ws),
                identity_record(DEP, tenant, name, "human"),
            )
    roles = {
        ("t-a", "ws-a1", "alice"): "OWNER",
        ("t-a", "ws-a1", "carol"): "MEMBER",
        ("t-a", "ws-a1", "dave"): "VIEWER",
        ("t-b", "ws-b1", "bob"): "OWNER",
    }
    for (tenant, ws, actor), role in roles.items():
        rec = membership_record(DEP, tenant, ws, actor)
        rec["role"] = role
        await membership.grant_membership(scope(DEP, tenant, ws), rec)
    return tenancy, identity, membership


def _app(pool, cfg):
    verifier = OidcVerifier(cfg["issuer"], cfg["audience"])
    membership = PgMembershipStore(pool)
    return create_admin_app(
        verifier=verifier,
        authorizer=AdminAuthorizer(membership),
        tenancy=PgTenancyStore(pool),
        identity=PgIdentityStore(pool),
        membership=membership,
    )


def _client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://admin.test",
        timeout=15,
    )


async def test_platform_admin_creates_tenant_tenant_admin_cannot(
    pg_pool,
    oidc_config,
):
    await _setup(pg_pool)
    cfg = oidc_config
    async with _client(_app(pg_pool, cfg)) as c:
        root = await _token(cfg, "root", cfg["root_password"])
        # Fresh id each run: PG persists across runs, so a fixed id would
        # collide with the prior run's tenant and mask the create proof.
        new_tenant = f"t-platform-{uuid.uuid4().hex[:12]}"
        r = await c.post(
            "/admin/tenants",
            headers={"Authorization": f"Bearer {root}"},
            json={"tenant_id": new_tenant, "display_name": "New"},
        )
        assert r.status_code == 200, r.text
        alice = await _token(cfg, "alice", cfg["alice_password"])
        r = await c.post(
            "/admin/tenants",
            headers={"Authorization": f"Bearer {alice}"},
            json={"tenant_id": "t-alice-new"},
        )
        assert r.status_code == 403


async def test_member_cannot_grant_membership(pg_pool, oidc_config):
    await _setup(pg_pool)
    cfg = oidc_config
    async with _client(_app(pg_pool, cfg)) as c:
        carol = await _token(cfg, "carol", cfg["carol_password"])
        r = await c.post(
            "/admin/memberships",
            headers={"Authorization": f"Bearer {carol}"},
            json={
                "actor_id": "carol",
                "workspace_id": "ws-a1",
                "role": "ADMIN",
            },
        )
        assert r.status_code == 403


async def test_tenant_admin_grants_member(pg_pool, oidc_config):
    await _setup(pg_pool)
    cfg = oidc_config
    async with _client(_app(pg_pool, cfg)) as c:
        alice = await _token(cfg, "alice", cfg["alice_password"])
        r = await c.post(
            "/admin/memberships",
            headers={"Authorization": f"Bearer {alice}"},
            json={
                "actor_id": "carol",
                "workspace_id": "ws-a1",
                "role": "MEMBER",
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()["role"] == "MEMBER"


async def test_admin_cannot_escalate_to_owner(pg_pool, oidc_config):
    await _setup(pg_pool)
    cfg = oidc_config
    async with _client(_app(pg_pool, cfg)) as c:
        alice = await _token(cfg, "alice", cfg["alice_password"])
        # Owner promotes carol to ADMIN.
        r = await c.post(
            "/admin/memberships",
            headers={"Authorization": f"Bearer {alice}"},
            json={
                "actor_id": "carol",
                "workspace_id": "ws-a1",
                "role": "ADMIN",
            },
        )
        assert r.status_code == 200, r.text
        carol = await _token(cfg, "carol", cfg["carol_password"])
        # ADMIN carol cannot grant OWNER (escalation denied)...
        r = await c.post(
            "/admin/memberships",
            headers={"Authorization": f"Bearer {carol}"},
            json={
                "actor_id": "dave",
                "workspace_id": "ws-a1",
                "role": "OWNER",
            },
        )
        assert r.status_code == 403
        # ...but may grant a non-privileged MEMBER role.
        r = await c.post(
            "/admin/memberships",
            headers={"Authorization": f"Bearer {carol}"},
            json={
                "actor_id": "dave",
                "workspace_id": "ws-a1",
                "role": "MEMBER",
            },
        )
        assert r.status_code == 200, r.text


async def test_auditor_is_read_only(pg_pool, oidc_config):
    await _setup(pg_pool)
    cfg = oidc_config
    async with _client(_app(pg_pool, cfg)) as c:
        dave = await _token(cfg, "dave", cfg["dave_password"])
        h = {"Authorization": f"Bearer {dave}"}
        r = await c.get(
            "/admin/identities",
            headers=h,
            params={"workspace_id": "ws-a1"},
        )
        assert r.status_code == 200, r.text
        r = await c.post(
            "/admin/memberships",
            headers=h,
            json={
                "actor_id": "dave",
                "workspace_id": "ws-a1",
                "role": "MEMBER",
            },
        )
        assert r.status_code == 403


async def test_cross_tenant_admin_denied(pg_pool, oidc_config):
    await _setup(pg_pool)
    cfg = oidc_config
    async with _client(_app(pg_pool, cfg)) as c:
        bob = await _token(cfg, "bob", cfg["bob_password"])
        h = {"Authorization": f"Bearer {bob}"}
        # bob (t-b OWNER) cannot manage t-a's workspace.
        r = await c.post(
            "/admin/memberships",
            headers=h,
            json={
                "actor_id": "carol",
                "workspace_id": "ws-a1",
                "role": "MEMBER",
            },
        )
        assert r.status_code == 403
        r = await c.get(
            "/admin/identities",
            headers=h,
            params={"workspace_id": "ws-a1"},
        )
        assert r.status_code == 403


async def test_unauthenticated_and_bad_token_401(pg_pool, oidc_config):
    await _setup(pg_pool)
    async with _client(_app(pg_pool, oidc_config)) as c:
        r = await c.get("/admin/identities", params={"workspace_id": "ws-a1"})
        assert r.status_code == 401
        r = await c.get(
            "/admin/identities",
            headers={"Authorization": "Bearer not-a-jwt"},
            params={"workspace_id": "ws-a1"},
        )
        assert r.status_code == 401


async def test_authorizer_platform_vs_tenant_and_escalation(
    pg_pool,
    oidc_config,
):
    await _setup(pg_pool)
    cfg = oidc_config
    verifier = OidcVerifier(cfg["issuer"], cfg["audience"])
    authorizer = AdminAuthorizer(PgMembershipStore(pg_pool))

    async def principal(username, password):
        return verifier.principal(
            await verifier.verify(await _token(cfg, username, password)),
        )

    alice = await principal("alice", cfg["alice_password"])
    carol = await principal("carol", cfg["carol_password"])
    dave = await principal("dave", cfg["dave_password"])
    root = await principal("root", cfg["root_password"])
    assert root["platform_admin"] is True
    assert alice["platform_admin"] is False

    assert await authorizer.authorize(root, "tenant:create") is True
    with pytest.raises(AdminDenied):
        await authorizer.authorize(alice, "tenant:create")
    # OWNER alice may grant ADMIN; MEMBER carol may not grant anything.
    assert (
        await authorizer.authorize(
            alice,
            "membership:grant",
            target_tenant="t-a",
            target_workspace="ws-a1",
            grant_role="ADMIN",
        )
        is True
    )
    with pytest.raises(AdminDenied):
        await authorizer.authorize(
            carol,
            "membership:grant",
            target_tenant="t-a",
            target_workspace="ws-a1",
            grant_role="MEMBER",
        )
    # Auditor VIEWER reads but cannot write.
    assert (
        await authorizer.authorize(
            dave,
            "identity:read",
            target_tenant="t-a",
            target_workspace="ws-a1",
        )
        is True
    )
    with pytest.raises(AdminDenied):
        await authorizer.authorize(
            dave,
            "identity:manage",
            target_tenant="t-a",
            target_workspace="ws-a1",
        )
