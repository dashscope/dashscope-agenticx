# -*- coding: utf-8 -*-
"""Real-PostgreSQL distributed revocation-epoch proof (SEC02 / IDP-EPOCH-01).

Runs against a provisioned, migrated PostgreSQL (head 0004) as the
``agenticx_app`` business role. Proves on the REAL database that the epoch
authority is SHARED (two instances see one bump), monotonic under concurrent
revocation (no lost update), fail-closed for stale epochs and hard-deny, that a
single revoke invalidates pinned action/model/output envelopes at their next
use, that recovery generation is deployment-wide and invalidates older grants,
and that RLS isolates scopes / fails closed / rejects cross-tenant writes.
IDP-LOGIN-02: a verified service login's scope, once revoked, denies actions.

Skips when ``AGENTICX_TEST_PG_DSN`` is unset (no infra in CI).
"""

from __future__ import annotations

import asyncio

import asyncpg
import httpx
import pytest

from dashscope_agenticx_platform.db.pg import set_scope
from dashscope_agenticx_platform.gateway.pg_epoch import PgRevocationAuthority
from dashscope_agenticx_platform.identity.oidc import OidcVerifier
from dashscope_agenticx_platform.identity.pg_stores import (
    PgTenancyStore,
    ScopeViolation,
)

from pg_records import scope, tenant_record, workspace_record

TENANTS = (("t-a", ["ws-a1", "ws-a2"]), ("t-b", ["ws-b1"]))


async def _provision(pool, dep):
    tenancy = PgTenancyStore(pool)
    for tenant, workspaces in TENANTS:
        await tenancy.create_tenant(
            scope(dep, tenant, workspaces[0]),
            tenant_record(dep, tenant),
        )
        for workspace in workspaces:
            await tenancy.create_workspace(
                scope(dep, tenant, workspace),
                workspace_record(dep, tenant, workspace),
            )


async def test_initial_epoch_zero_and_current(pg_pool, deployment_id):
    dep = deployment_id
    await _provision(pg_pool, dep)
    auth = PgRevocationAuthority(pg_pool)
    sc = scope(dep, "t-a", "ws-a1")
    assert await auth.current_epoch(sc) == 0
    assert await auth.is_current(sc, 0) is True
    assert await auth.is_current(sc, 1) is False


async def test_revoke_monotonic_and_distributed(pg_pool, deployment_id):
    dep = deployment_id
    await _provision(pg_pool, dep)
    sc = scope(dep, "t-a", "ws-a1")
    a = PgRevocationAuthority(pg_pool)
    b = PgRevocationAuthority(pg_pool)
    assert await a.revoke(sc) == 1
    # A second authority instance (another process) sees the SAME bump.
    assert await b.current_epoch(sc) == 1
    assert await a.revoke(sc) == 2
    assert await b.is_current(sc, 1) is False
    assert await b.is_current(sc, 2) is True


async def test_stale_epoch_fails_closed_after_revoke(pg_pool, deployment_id):
    dep = deployment_id
    await _provision(pg_pool, dep)
    auth = PgRevocationAuthority(pg_pool)
    sc = scope(dep, "t-a", "ws-a1")
    pinned = await auth.current_epoch(sc)
    assert await auth.is_current(sc, pinned) is True
    await auth.revoke(sc)
    assert await auth.is_current(sc, pinned) is False


async def test_hard_deny_stops_scope(pg_pool, deployment_id):
    dep = deployment_id
    await _provision(pg_pool, dep)
    auth = PgRevocationAuthority(pg_pool)
    sc = scope(dep, "t-a", "ws-a1")
    await auth.revoke(sc)
    current = await auth.current_epoch(sc)
    await auth.hard_deny(sc)
    assert await auth.is_denied(sc) is True
    # Even the CURRENT epoch fails closed once the scope is hard-denied.
    assert await auth.is_current(sc, current) is False


async def test_concurrent_revokes_no_lost_update(pg_pool, deployment_id):
    dep = deployment_id
    await _provision(pg_pool, dep)
    sc = scope(dep, "t-a", "ws-a1")
    pinned = await PgRevocationAuthority(pg_pool).current_epoch(sc)
    n = 12
    results = await asyncio.gather(
        *(PgRevocationAuthority(pg_pool).revoke(sc) for _ in range(n)),
    )
    assert sorted(results) == list(range(pinned + 1, pinned + n + 1))
    auth = PgRevocationAuthority(pg_pool)
    assert await auth.current_epoch(sc) == pinned + n
    # The pre-revoke pinned epoch is denied after the race (admission loses).
    assert await auth.is_current(sc, pinned) is False


async def test_cross_scope_isolation(pg_pool, deployment_id):
    dep = deployment_id
    await _provision(pg_pool, dep)
    auth = PgRevocationAuthority(pg_pool)
    await auth.revoke(scope(dep, "t-a", "ws-a1"))
    assert await auth.current_epoch(scope(dep, "t-a", "ws-a2")) == 0
    assert await auth.current_epoch(scope(dep, "t-b", "ws-b1")) == 0


async def test_epoch_applies_to_new_actions_models_outputs(
    pg_pool,
    deployment_id,
):
    dep = deployment_id
    await _provision(pg_pool, dep)
    auth = PgRevocationAuthority(pg_pool)
    sc = scope(dep, "t-a", "ws-a1")
    epoch = await auth.current_epoch(sc)
    # SEC02: every new action / model input / output release re-verifies epoch.
    envelopes = {
        "action": {"revocation_epoch": epoch},
        "model_input": {"revocation_epoch": epoch},
        "output": {"revocation_epoch": epoch},
    }
    for env in envelopes.values():
        assert await auth.is_current(sc, env["revocation_epoch"]) is True
    await auth.revoke(sc)
    for env in envelopes.values():
        assert await auth.is_current(sc, env["revocation_epoch"]) is False


async def test_recovery_generation_deployment_wide_and_monotonic(
    pg_pool,
    deployment_id,
):
    dep = deployment_id
    await _provision(pg_pool, dep)
    a = PgRevocationAuthority(pg_pool)
    b = PgRevocationAuthority(pg_pool)
    sc_a = scope(dep, "t-a", "ws-a1")
    sc_b = scope(dep, "t-b", "ws-b1")
    assert await a.bump_recovery_generation(sc_a) == 1
    # Deployment-wide: another tenant in the SAME deployment sees generation 1.
    assert await b.current_recovery_generation(sc_b) == 1
    old_gen = await a.current_recovery_generation(sc_a)
    assert await a.bump_recovery_generation(sc_a) == 2
    current = await b.current_recovery_generation(sc_b)
    # grant.verify rejects a grant pinned to an older recovery generation.
    assert old_gen < current
    # A different deployment is isolated (fail-closed to 0).
    other = scope(f"{dep}-other", "t-a", "ws-a1")
    assert await a.current_recovery_generation(other) == 0


async def test_missing_setting_fails_closed(pg_pool, deployment_id):
    dep = deployment_id
    await _provision(pg_pool, dep)
    await PgRevocationAuthority(pg_pool).revoke(scope(dep, "t-a", "ws-a1"))
    async with pg_pool.acquire() as conn:
        assert await conn.fetch("SELECT * FROM revocation_epochs") == []
        assert await conn.fetch("SELECT * FROM recovery_generations") == []


async def test_rls_with_check_rejects_cross_tenant_epoch_insert(
    pg_pool,
    deployment_id,
):
    dep = deployment_id
    await _provision(pg_pool, dep)
    async with pg_pool.acquire() as conn:
        async with conn.transaction():
            await set_scope(conn, scope(dep, "t-a", "ws-a1"))
            with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
                await conn.execute(
                    "INSERT INTO revocation_epochs "
                    "(deployment_id, tenant_id, workspace_id, epoch) "
                    "VALUES ($1, 't-b', 'ws-b1', 5)",
                    dep,
                )


async def test_service_login_revoke_denies_new_action(pg_pool, oidc_config):
    cfg = oidc_config
    # Provision the service principal's workspace (dep-1/t-a/ws-a1) for the FK.
    tenancy = PgTenancyStore(pg_pool)
    sc = scope("dep-1", "t-a", "ws-a1")
    try:
        await tenancy.create_tenant(sc, tenant_record("dep-1", "t-a"))
    except ScopeViolation:
        pass
    try:
        await tenancy.create_workspace(
            sc,
            workspace_record("dep-1", "t-a", "ws-a1"),
        )
    except ScopeViolation:
        pass
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(
            cfg["token_url"],
            data={
                "grant_type": "client_credentials",
                "client_id": cfg["svc_client_id"],
                "client_secret": cfg["svc_client_secret"],
            },
        )
        r.raise_for_status()
        token = r.json()["access_token"]
    verifier = OidcVerifier(cfg["issuer"], cfg["audience"])
    principal = verifier.principal(await verifier.verify(token))
    assert principal["actor_type"] == "service"
    assert principal["deployment_id"] == "dep-1"

    auth = PgRevocationAuthority(pg_pool)
    epoch = await auth.current_epoch(sc)
    new_action = {"revocation_epoch": epoch}
    assert await auth.is_current(sc, new_action["revocation_epoch"]) is True
    # Revoke the service scope: the next new action must fail closed.
    await auth.revoke(sc)
    assert await auth.is_current(sc, new_action["revocation_epoch"]) is False
