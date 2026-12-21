# -*- coding: utf-8 -*-
"""Real-PostgreSQL credential-vault proof (gate I05 / IDP-VAULT-01).

Runs against a provisioned, migrated PostgreSQL (head 0003) as the
``agenticx_app`` business role. Proves on the REAL database that: envelope
round-trip works, store/describe return metadata only (no plaintext or
ciphertext), cross-tenant and cross-workspace resolve are denied, a wrong
purpose fails closed without leaking existence, revocation is a status
transition, a missing ``app.*`` setting sees zero rows, RLS WITH CHECK rejects
a cross-tenant insert, and a tampered ciphertext fails closed with no
plaintext in the error.

Skips when ``AGENTICX_TEST_PG_DSN`` is unset (no infra in CI).
"""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import os

import asyncpg
import pytest

from dashscope_agenticx_platform.contracts.interfaces import CredentialResolver
from dashscope_agenticx_platform.db.pg import set_scope
from dashscope_agenticx_platform.identity.pg_stores import PgTenancyStore
from dashscope_agenticx_platform.identity.pg_vault import (
    CredentialNotFound,
    PgCredentialVault,
)
from dashscope_agenticx_platform.security.envelope import (
    EnvelopeCipher,
    VaultError,
)

from pg_records import scope, tenant_record, workspace_record

SECRET = "sk-live-超机密-0123456789"
REF = "cred://binding-a1"
PURPOSE = "tool://remote-api"


@pytest.fixture
def cipher() -> EnvelopeCipher:
    return EnvelopeCipher(os.urandom(32), "kek-test-1")


@pytest.fixture
def vault(pg_pool, cipher) -> PgCredentialVault:
    return PgCredentialVault(pg_pool, cipher)


async def _provision(pool, dep):
    tenancy = PgTenancyStore(pool)
    for tenant, workspaces in (
        ("t-a", ["ws-a1", "ws-a2"]),
        ("t-b", ["ws-b1"]),
    ):
        await tenancy.create_tenant(
            scope(dep, tenant, workspaces[0]),
            tenant_record(dep, tenant),
        )
        for workspace in workspaces:
            await tenancy.create_workspace(
                scope(dep, tenant, workspace),
                workspace_record(dep, tenant, workspace),
            )


def test_vault_satisfies_credential_resolver(vault):
    assert isinstance(vault, CredentialResolver)


async def test_store_resolve_round_trip(pg_pool, deployment_id, vault):
    dep = deployment_id
    await _provision(pg_pool, dep)
    sc = scope(dep, "t-a", "ws-a1")
    await vault.store(sc, REF, PURPOSE, SECRET)
    resolved = await vault.resolve(sc, REF, PURPOSE)
    assert resolved["secret"] == SECRET
    assert resolved["credential_ref"] == REF
    assert resolved["purpose"] == PURPOSE


async def test_store_and_describe_return_metadata_only(
    pg_pool,
    deployment_id,
    vault,
):
    dep = deployment_id
    await _provision(pg_pool, dep)
    sc = scope(dep, "t-a", "ws-a1")
    stored = await vault.store(sc, REF, PURPOSE, SECRET)
    described = await vault.describe(sc, REF)
    for meta in (stored, described):
        assert "secret" not in meta
        assert "ciphertext" not in meta
        assert "wrapped_dek" not in meta
        assert SECRET not in repr(meta)
        assert meta["credential_ref"] == REF
        assert meta["status"] == "ACTIVE"
        assert meta["kek_id"] == "kek-test-1"


async def test_cross_tenant_resolve_denied(pg_pool, deployment_id, vault):
    dep = deployment_id
    await _provision(pg_pool, dep)
    await vault.store(scope(dep, "t-a", "ws-a1"), REF, PURPOSE, SECRET)
    # Knowing the exact ref + purpose, tenant t-b still cannot resolve it.
    cross = scope(dep, "t-b", "ws-b1")
    with pytest.raises(CredentialNotFound) as exc:
        await vault.resolve(cross, REF, PURPOSE)
    assert SECRET not in str(exc.value)
    assert await vault.describe(cross, REF) is None


async def test_cross_workspace_resolve_denied(pg_pool, deployment_id, vault):
    dep = deployment_id
    await _provision(pg_pool, dep)
    await vault.store(scope(dep, "t-a", "ws-a1"), REF, PURPOSE, SECRET)
    other_ws = scope(dep, "t-a", "ws-a2")
    with pytest.raises(CredentialNotFound):
        await vault.resolve(other_ws, REF, PURPOSE)
    assert await vault.describe(other_ws, REF) is None


async def test_wrong_purpose_fails_closed(pg_pool, deployment_id, vault):
    dep = deployment_id
    await _provision(pg_pool, dep)
    sc = scope(dep, "t-a", "ws-a1")
    await vault.store(sc, REF, PURPOSE, SECRET)
    with pytest.raises(CredentialNotFound):
        await vault.resolve(sc, REF, "tool://something-else")


async def test_revoke_is_status_transition_not_delete(
    pg_pool,
    deployment_id,
    vault,
):
    dep = deployment_id
    await _provision(pg_pool, dep)
    sc = scope(dep, "t-a", "ws-a1")
    await vault.store(sc, REF, PURPOSE, SECRET)
    revoked = await vault.revoke(sc, REF)
    assert revoked["status"] == "REVOKED"
    assert (await vault.describe(sc, REF))["status"] == "REVOKED"
    with pytest.raises(CredentialNotFound):
        await vault.resolve(sc, REF, PURPOSE)


async def test_missing_setting_fails_closed(pg_pool, deployment_id, vault):
    dep = deployment_id
    await _provision(pg_pool, dep)
    await vault.store(scope(dep, "t-a", "ws-a1"), REF, PURPOSE, SECRET)
    # A pooled connection with NO app.* setting must see zero vault rows.
    async with pg_pool.acquire() as conn:
        assert await conn.fetch("SELECT * FROM credentials") == []


async def test_rls_with_check_rejects_cross_tenant_insert(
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
                    "INSERT INTO credentials "
                    "(deployment_id, tenant_id, workspace_id, credential_ref, "
                    "purpose, kek_id, wrapped_dek, dek_nonce, ciphertext, "
                    "nonce, status) "
                    "VALUES ($1, 't-b', 'ws-b1', 'cred://smuggled', "
                    "'tool://x', 'kek-test-1', '\\x00', '\\x00', '\\x00', "
                    "'\\x00', 'ACTIVE')",
                    dep,
                )


async def test_tampered_ciphertext_fails_closed_no_plaintext(
    pg_pool,
    deployment_id,
    vault,
):
    dep = deployment_id
    await _provision(pg_pool, dep)
    sc = scope(dep, "t-a", "ws-a1")
    await vault.store(sc, REF, PURPOSE, SECRET)
    # Corrupt the stored ciphertext directly, bypassing the adapter.
    async with pg_pool.acquire() as conn:
        async with conn.transaction():
            await set_scope(conn, sc)
            row = await conn.fetchrow(
                "SELECT ciphertext FROM credentials WHERE credential_ref=$1",
                REF,
            )
            bad = bytes([row["ciphertext"][0] ^ 0xFF]) + row["ciphertext"][1:]
            await conn.execute(
                "UPDATE credentials SET ciphertext=$1 WHERE credential_ref=$2",
                bad,
                REF,
            )
    with pytest.raises(VaultError) as exc:
        await vault.resolve(sc, REF, PURPOSE)
    assert SECRET not in str(exc.value)
