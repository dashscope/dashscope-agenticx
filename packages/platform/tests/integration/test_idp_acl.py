# -*- coding: utf-8 -*-
"""Real online-ACL / delegated-read proof (gate T08 / IDP-ACL-01).

Runs against provisioned Keycloak (real identity source) AND migrated
PostgreSQL (head 0005) as ``agenticx_app``. Composes the REAL online
re-verification (``IdpSynchronizer.is_authorized`` over real PG authorization
evidence + a measured stale window) with the T08 ``ExternalIdentityEnforcer``
policy: the enforcer's ``evidence_fresh`` flag is fed from the live authority
at every dispatch, never a hardcoded bool. Proves a low-privilege employee
cannot widen the read scope even with fresh evidence and an HTTP-200-style
binding, that an IdP disable / stale window / cross-tenant scope makes online
re-verification fail closed at the next dispatch, and that admin fallback /
unknown source ACL / unverified delegation are structurally denied (a shared
service credential never widens a low-privilege read).

Skips when ``AGENTICX_TEST_PG_DSN`` or ``AGENTICX_TEST_OIDC_BASE`` is unset.
"""

from __future__ import annotations

import httpx
import pytest

from dashscope_agenticx_platform.db.pg import set_scope
from dashscope_agenticx_platform.gateway import (
    ExternalIdentityEnforcer,
    IdentityDenied,
)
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
# carol is a real MEMBER (low-privilege employee) synced into t-a/ws-a1.
SUBJECT = "carol"
PROFILE = AuthorizationFreshnessProfile(
    authority="keycloak",
    mode="online",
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


def _profile(**kw) -> dict:
    base = {
        "admin_fallback": False,
        "status": "active",
        "delegation_verified": True,
        "source_acl_enforced": True,
    }
    base.update(kw)
    return base


def _binding(**kw) -> dict:
    base = {
        "status": "active",
        "auth_mode": "delegated_user",
        "allowed_operations": ["read"],
        # Narrow object scope: the low-privilege employee may read obj-1 only.
        "allowed_resource_scope": ["obj-1"],
        "allowed_purposes": ["business"],
    }
    base.update(kw)
    return base


async def _dispatch(
    sync,
    sc,
    actor,
    *,
    profile=None,
    binding=None,
    action="read",
    purpose="business",
    requested_scope=None,
):
    # Online re-verification: freshness comes from the LIVE evidence authority
    # at dispatch time, then feeds the T08 enforcer (never a hardcoded bool).
    fresh = await sync.is_authorized(sc, actor)
    return ExternalIdentityEnforcer().authorize(
        _profile() if profile is None else profile,
        _binding() if binding is None else binding,
        action=action,
        purpose=purpose,
        evidence_fresh=fresh,
        requested_scope=requested_scope,
    )


async def test_fresh_employee_within_scope_allowed(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    assert await sync.is_authorized(sc, SUBJECT) is True
    assert (
        await _dispatch(sync, sc, SUBJECT, requested_scope=["obj-1"]) is True
    )


async def test_low_privilege_cannot_widen_scope_even_when_fresh(
    pg_pool,
    oidc_config,
):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    # Fresh online evidence + an active HTTP-200-style binding still cannot
    # widen the low-privilege employee's object read scope.
    assert await sync.is_authorized(sc, SUBJECT) is True
    with pytest.raises(IdentityDenied):
        await _dispatch(sync, sc, SUBJECT, requested_scope=["obj-1", "obj-2"])


async def test_online_reverify_denies_after_idp_disable(pg_pool, oidc_config):
    await _provision(pg_pool)
    base = _base(oidc_config)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    epoch = PgRevocationAuthority(pg_pool)
    before = await epoch.current_epoch(sc)
    assert (
        await _dispatch(sync, sc, SUBJECT, requested_scope=["obj-1"]) is True
    )
    try:
        await _set_enabled(base, SUBJECT, False)
        report = await sync.sync()
        assert SUBJECT in report["revoked"]
        assert await epoch.current_epoch(sc) > before
        # Next dispatch re-verifies online: evidence REVOKED -> fail closed.
        assert await sync.is_authorized(sc, SUBJECT) is False
        with pytest.raises(IdentityDenied):
            await _dispatch(sync, sc, SUBJECT, requested_scope=["obj-1"])
    finally:
        await _set_enabled(base, SUBJECT, True)
        await sync.sync()
    assert (
        await _dispatch(sync, sc, SUBJECT, requested_scope=["obj-1"]) is True
    )


async def test_stale_window_denies_at_dispatch(pg_pool, oidc_config):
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
                "WHERE actor_id = $1",
                SUBJECT,
            )
    assert await sync.is_authorized(sc, SUBJECT) is False
    with pytest.raises(IdentityDenied):
        await _dispatch(sync, sc, SUBJECT, requested_scope=["obj-1"])


async def test_cross_tenant_evidence_not_fresh(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    # carol is fresh in t-a, but RLS hides her evidence from t-b's scope.
    cross = scope(DEP, "t-b", "ws-b1")
    assert await sync.is_authorized(cross, SUBJECT) is False
    with pytest.raises(IdentityDenied):
        await _dispatch(sync, cross, SUBJECT, requested_scope=["obj-1"])


async def test_admin_fallback_structurally_forbidden(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    assert await sync.is_authorized(sc, SUBJECT) is True
    with pytest.raises(IdentityDenied):
        await _dispatch(
            sync,
            sc,
            SUBJECT,
            profile=_profile(admin_fallback=True),
            requested_scope=["obj-1", "obj-2"],
        )


async def test_service_scoped_unknown_acl_denied(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    assert await sync.is_authorized(sc, SUBJECT) is True
    with pytest.raises(IdentityDenied):
        await _dispatch(
            sync,
            sc,
            SUBJECT,
            profile=_profile(source_acl_enforced=False),
            binding=_binding(auth_mode="service_scoped"),
            requested_scope=["obj-1"],
        )


async def test_unverified_delegation_denied(pg_pool, oidc_config):
    await _provision(pg_pool)
    sync = _synchronizer(pg_pool, oidc_config)
    await sync.sync()
    sc = scope(DEP, "t-a", "ws-a1")
    assert await sync.is_authorized(sc, SUBJECT) is True
    with pytest.raises(IdentityDenied):
        await _dispatch(
            sync,
            sc,
            SUBJECT,
            profile=_profile(delegation_verified=False),
            requested_scope=["obj-1"],
        )
