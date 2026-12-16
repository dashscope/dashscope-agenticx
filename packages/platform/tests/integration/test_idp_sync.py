# -*- coding: utf-8 -*-
"""Real IdP sync + authorization-freshness proof (gate I09 / IDP-SYNC-01).

Runs against a provisioned Keycloak (real identity source) AND a migrated
PostgreSQL (head 0005) as ``agenticx_app``. Proves the trusted synchronizer
pulls real users into the identity + authorization-evidence authority, that a
measured stale window rejects expired/backdated/missing evidence (fail-closed),
that evidence is RLS-isolated across tenants, that re-sync advances the source
cursor, and that an IdP disable bumps the scope revocation epoch + revokes the
evidence so new authorization fails closed. Evidence carries no secrets.

Skips when ``AGENTICX_TEST_PG_DSN`` or ``AGENTICX_TEST_OIDC_BASE`` is unset.
"""

from __future__ import annotations

from datetime import timedelta

import httpx

from dashscope_agenticx_platform.db.pg import set_scope
from dashscope_agenticx_platform.gateway.pg_epoch import PgRevocationAuthority
from dashscope_agenticx_platform.identity.pg_evidence import (
    PgAuthorizationEvidenceStore,
)
from dashscope_agenticx_platform.identity.pg_stores import (
    PgIdentityStore,
    PgTenancyStore,
    ScopeViolation,
)
from dashscope_agenticx_platform.identity.sync import (
    AuthorizationFreshnessProfile,
    IdpSynchronizer,
)

from pg_records import scope, tenant_record, workspace_record

DEP = "dep-1"
PROFILE = AuthorizationFreshnessProfile(
    authority="keycloak",
    mode="poll",
    max_auth_staleness_seconds=300,
)


def _base(cfg) -> str:
    return cfg["issuer"].rsplit("/realms/", 1)[0]


async def _admin_token(base: str) -> str:
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(
            f"{base}/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": "admin",
                "password": "admin",
            },
        )
        r.raise_for_status()
        return r.json()["access_token"]


async def _provision(pool):
    tenancy = PgTenancyStore(pool)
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


def _synchronizer(pool, cfg) -> IdpSynchronizer:
    base = _base(cfg)
    return IdpSynchronizer(
        PgIdentityStore(pool),
        PgAuthorizationEvidenceStore(pool),
        PgRevocationAuthority(pool),
        admin_base=base,
        realm="agenticx",
        admin_token_provider=lambda: _admin_token(base),
        profile=PROFILE,
    )


async def _set_enabled(base: str, username: str, enabled: bool) -> None:
    token = await _admin_token(base)
    h = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=15) as c:
        items = (
            await c.get(
                f"{base}/admin/realms/agenticx/users",
                headers=h,
                params={"username": username, "exact": "true"},
            )
        ).json()
        uid = items[0]["id"]
        rep = (
            await c.get(
                f"{base}/admin/realms/agenticx/users/{uid}",
                headers=h,
            )
        ).json()
        rep["enabled"] = enabled
        rep["requiredActions"] = []
        rep.setdefault("emailVerified", True)
        (
            await c.put(
                f"{base}/admin/realms/agenticx/users/{uid}",
                headers=h,
                json=rep,
            )
        ).raise_for_status()


async def test_sync_writes_identity_and_fresh_evidence(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    report = await sync.sync()
    assert "alice" in report["synced"]
    assert "bob" in report["synced"]
    sc = scope(DEP, "t-a", "ws-a1")
    ident = await PgIdentityStore(pg_pool).get_identity(sc, "alice")
    assert ident["actor_type"] == "human"
    assert ident["tenant_id"] == "t-a"
    ev = await PgAuthorizationEvidenceStore(pg_pool).get(sc, "alice")
    assert ev["status"] == "ACTIVE"
    assert ev["subject_ref"] == ident["subject_ref"]
    assert await sync.is_authorized(sc, "alice") is True


async def test_stale_window_rejects_expired_evidence(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    ev = await PgAuthorizationEvidenceStore(pg_pool).get(sc, "alice")
    assert await sync.is_authorized(sc, "alice", now=ev["observed_at"]) is True
    expired = ev["valid_until"] + timedelta(seconds=1)
    assert await sync.is_authorized(sc, "alice", now=expired) is False


async def test_backdated_evidence_rejected(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    async with pg_pool.acquire() as conn:
        async with conn.transaction():
            await set_scope(conn, sc)
            await conn.execute(
                "UPDATE authorization_evidence "
                "SET observed_at = now() - interval '2 hours', "
                "valid_until = now() - interval '1 hour' "
                "WHERE actor_id = 'alice'",
            )
    assert await sync.is_authorized(sc, "alice") is False


async def test_missing_evidence_fails_closed(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    assert await sync.is_authorized(sc, "never-synced-actor") is False


async def test_cross_tenant_evidence_isolated(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    cross = scope(DEP, "t-b", "ws-b1")
    assert (
        await PgAuthorizationEvidenceStore(pg_pool).get(cross, "alice") is None
    )
    assert await sync.is_authorized(cross, "alice") is False


async def test_resync_advances_revision_and_observed(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    first = await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    ev1 = await PgAuthorizationEvidenceStore(pg_pool).get(sc, "alice")
    second = await sync.sync()
    ev2 = await PgAuthorizationEvidenceStore(pg_pool).get(sc, "alice")
    assert second["source_revision"] > first["source_revision"]
    assert ev2["source_revision"] > ev1["source_revision"]
    assert ev2["observed_at"] >= ev1["observed_at"]


async def test_evidence_carries_no_secrets(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    ev = await PgAuthorizationEvidenceStore(pg_pool).get(sc, "alice")
    for forbidden in ("secret", "token", "password", "credential_value"):
        assert forbidden not in ev


async def test_idp_disable_bumps_epoch_and_revokes(pg_pool, oidc_config):
    await _provision(pg_pool)
    base = _base(oidc_config)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    epoch = PgRevocationAuthority(pg_pool)
    before = await epoch.current_epoch(sc)
    assert await sync.is_authorized(sc, "alice") is True
    try:
        await _set_enabled(base, "alice", False)
        report = await sync.sync()
        assert "alice" in report["revoked"]
        assert await epoch.current_epoch(sc) > before
        ev = await PgAuthorizationEvidenceStore(pg_pool).get(sc, "alice")
        assert ev["status"] == "REVOKED"
        assert await sync.is_authorized(sc, "alice") is False
    finally:
        await _set_enabled(base, "alice", True)
        await sync.sync()
    assert await sync.is_authorized(sc, "alice") is True
