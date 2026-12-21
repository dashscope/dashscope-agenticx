# -*- coding: utf-8 -*-
"""M2 identity & tenancy storage contract: automated isolation matrix.

Two tenants x two workspaces x human/service actors. Each principal is visible
only inside its own deployment/tenant (and workspace for memberships); cross-
tenant and cross-workspace reads never leak, cross-scope writes are rejected,
and revocation is a status transition rather than a delete. These in-memory
doubles mirror the PostgreSQL RLS contract until real infra is provisioned.
"""

# pylint: disable=redefined-outer-name,confusing-with-statement
from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing

import pytest
from dashscope_agenticx_platform.identity import (
    IdentityStore,
    InMemoryIdentityStore,
    InMemoryMembershipStore,
    InMemoryTenancyStore,
    MembershipStore,
    ScopeViolation,
    TenancyStore,
)
from dashscope_agenticx_platform.identity.sqlite_stores import (
    SQLiteIdentityAdapter,
    SQLiteStorageError,
)

TS = "2026-12-15T00:00:00Z"

DEP = "dep-1"
TENANTS = {"t-a": ["ws-a1", "ws-a2"], "t-b": ["ws-b1", "ws-b2"]}
ACTOR_TYPES = ["human", "service"]


def _scope(tenant: str, workspace: str) -> dict:
    return {
        "deployment_id": DEP,
        "tenant_id": tenant,
        "workspace_id": workspace,
    }


def _tenant_record(tenant: str) -> dict:
    return {
        "schema_version": 1,
        "contract_id": "Tenant",
        "deployment_id": DEP,
        "tenant_id": tenant,
        "display_name": f"Tenant {tenant}",
        "status": "ACTIVE",
        "created_at": TS,
    }


def _workspace_record(tenant: str, workspace: str) -> dict:
    return {
        "schema_version": 1,
        "contract_id": "Workspace",
        "deployment_id": DEP,
        "tenant_id": tenant,
        "workspace_id": workspace,
        "name": f"Workspace {workspace}",
        "status": "ACTIVE",
        "created_at": TS,
    }


def _identity_record(tenant: str, actor: str, actor_type: str) -> dict:
    return {
        "schema_version": 1,
        "contract_id": "Identity",
        "deployment_id": DEP,
        "tenant_id": tenant,
        "actor_id": actor,
        "actor_type": actor_type,
        "issuer_ref": "idp://keycloak/realms/agenticx",
        "subject_ref": f"sub://keycloak/realms/agenticx/{actor}",
        "status": "ACTIVE",
        "credential_refs": [],
        "created_at": TS,
    }


def _membership_record(tenant: str, workspace: str, actor: str) -> dict:
    return {
        "schema_version": 1,
        "contract_id": "Membership",
        "deployment_id": DEP,
        "tenant_id": tenant,
        "workspace_id": workspace,
        "actor_id": actor,
        "role": "MEMBER",
        "status": "ACTIVE",
        "created_at": TS,
    }


@pytest.fixture(params=["memory", "sqlite"])
def populated(request, tmp_path):
    async def build():
        if request.param == "sqlite":
            db = await SQLiteIdentityAdapter.open(
                tmp_path / "identity.sqlite3",
            )
            tenancy = identity = membership = db
        else:
            tenancy = InMemoryTenancyStore()
            identity = InMemoryIdentityStore()
            membership = InMemoryMembershipStore()
        for tenant, workspaces in TENANTS.items():
            await tenancy.create_tenant(
                _scope(tenant, workspaces[0]),
                _tenant_record(tenant),
            )
            for workspace in workspaces:
                scope = _scope(tenant, workspace)
                await tenancy.create_workspace(
                    scope,
                    _workspace_record(tenant, workspace),
                )
                for actor_type in ACTOR_TYPES:
                    actor = f"{actor_type}-{tenant}"
                    await identity.put_identity(
                        scope,
                        _identity_record(tenant, actor, actor_type),
                    )
                    await membership.grant_membership(
                        scope,
                        _membership_record(tenant, workspace, actor),
                    )
        return tenancy, identity, membership

    return asyncio.run(build())


def test_doubles_satisfy_storage_protocols():
    assert isinstance(InMemoryTenancyStore(), TenancyStore)
    assert isinstance(InMemoryIdentityStore(), IdentityStore)
    assert isinstance(InMemoryMembershipStore(), MembershipStore)


@pytest.mark.parametrize("tenant", list(TENANTS))
@pytest.mark.parametrize("actor_type", ACTOR_TYPES)
async def test_matrix_own_scope_visible_cross_scope_isolated(
    populated,
    tenant,
    actor_type,
):
    tenancy, identity, membership = populated
    other = "t-b" if tenant == "t-a" else "t-a"
    actor = f"{actor_type}-{tenant}"
    other_actor = f"{actor_type}-{other}"
    workspaces = TENANTS[tenant]

    assert await tenancy.get_tenant(_scope(tenant, workspaces[0]), tenant)
    assert (
        await tenancy.get_tenant(_scope(tenant, workspaces[0]), other) is None
    )

    for workspace in workspaces:
        scope = _scope(tenant, workspace)
        other_workspace = next(w for w in workspaces if w != workspace)

        ident = await identity.get_identity(scope, actor)
        assert ident is not None
        assert ident["actor_type"] == actor_type
        assert ident["tenant_id"] == tenant

        mem = await membership.get_membership(scope, actor, workspace)
        assert mem is not None
        assert mem["status"] == "ACTIVE"

        # Cross-workspace (same tenant) membership is invisible.
        assert (
            await membership.get_membership(scope, actor, other_workspace)
            is None
        )
        # Cannot read the other tenant's actor even knowing its id.
        assert await identity.get_identity(scope, other_actor) is None
        # Cross-tenant scope sees only its own actor, never this tenant's.
        cross_scope = _scope(other, TENANTS[other][0])
        assert await identity.get_identity(cross_scope, actor) is None
        cross_ident = await identity.get_identity(cross_scope, other_actor)
        assert cross_ident is not None
        assert cross_ident["tenant_id"] == other
        assert (
            await membership.get_membership(
                cross_scope,
                actor,
                TENANTS[other][0],
            )
            is None
        )


async def test_list_workspaces_is_tenant_scoped(populated):
    tenancy, _, _ = populated
    for tenant, workspaces in TENANTS.items():
        listed = await tenancy.list_workspaces(_scope(tenant, workspaces[0]))
        assert {w["workspace_id"] for w in listed} == set(workspaces)
        assert all(w["tenant_id"] == tenant for w in listed)


async def test_list_memberships_is_workspace_scoped(populated):
    _, _, membership = populated
    for tenant, workspaces in TENANTS.items():
        for workspace in workspaces:
            listed = await membership.list_memberships(
                _scope(tenant, workspace),
            )
            assert {m["actor_id"] for m in listed} == {
                f"human-{tenant}",
                f"service-{tenant}",
            }
            assert all(m["workspace_id"] == workspace for m in listed)


async def test_cross_scope_writes_rejected(populated):
    tenancy, identity, membership = populated
    scope_a = _scope("t-a", "ws-a1")
    with pytest.raises(ScopeViolation):
        await tenancy.create_tenant(scope_a, _tenant_record("t-b"))
    with pytest.raises(ScopeViolation):
        await identity.put_identity(
            scope_a,
            _identity_record("t-b", "human-t-b", "human"),
        )
    with pytest.raises(ScopeViolation):
        await membership.grant_membership(
            scope_a,
            _membership_record("t-a", "ws-a2", "human-t-a"),
        )


async def test_revoke_is_status_transition_not_delete(populated):
    _, _, membership = populated
    scope = _scope("t-a", "ws-a1")
    revoked = await membership.revoke_membership(scope, "human-t-a", "ws-a1")
    assert revoked is not None
    assert revoked["status"] == "REVOKED"
    again = await membership.get_membership(scope, "human-t-a", "ws-a1")
    assert again is not None
    assert again["status"] == "REVOKED"


async def test_sqlite_file_reopens_with_scoped_records(tmp_path):
    path = tmp_path / "identity.sqlite3"
    db = await SQLiteIdentityAdapter.open(path)
    assert isinstance(db, TenancyStore)
    assert isinstance(db, IdentityStore)
    assert isinstance(db, MembershipStore)
    scope = _scope("t-a", "ws-a1")
    await db.create_tenant(scope, _tenant_record("t-a"))
    await db.create_workspace(scope, _workspace_record("t-a", "ws-a1"))
    identity = _identity_record("t-a", "same-id", "human")
    identity["credential_refs"] = ["vault://example/reference"]
    await db.put_identity(scope, identity)
    await db.grant_membership(
        scope,
        _membership_record("t-a", "ws-a1", "same-id"),
    )
    assert await db.revoke_membership(scope, "same-id", "ws-a2") is None
    assert await db.revoke_membership(scope, "same-id", "ws-a1")

    reopened = await SQLiteIdentityAdapter.open(path)
    assert (await reopened.get_identity(scope, "same-id"))[
        "credential_refs"
    ] == [
        "vault://example/reference",
    ]
    assert (await reopened.get_membership(scope, "same-id", "ws-a1"))[
        "status"
    ] == "REVOKED"
    assert (
        await reopened.list_memberships({**scope, "deployment_id": "other"})
        == []
    )
    assert await reopened.list_identities(_scope("t-b", "ws-a1")) == []


async def test_sqlite_rejects_duplicates_and_missing_references(tmp_path):
    db = await SQLiteIdentityAdapter.open(tmp_path / "identity.sqlite3")
    scope = _scope("t-a", "ws-a1")
    tenant = _tenant_record("t-a")
    outcomes = await asyncio.gather(
        db.create_tenant(scope, tenant),
        db.create_tenant(scope, tenant),
        return_exceptions=True,
    )
    assert sum(isinstance(item, dict) for item in outcomes) == 1
    assert sum(isinstance(item, ScopeViolation) for item in outcomes) == 1
    await db.create_workspace(scope, _workspace_record("t-a", "ws-a1"))
    with pytest.raises(ScopeViolation):
        await db.grant_membership(
            scope,
            _membership_record("t-a", "ws-a1", "missing"),
        )
    assert await db.list_memberships(scope) == []


async def test_sqlite_refuses_unrelated_or_newer_database(tmp_path):
    other = tmp_path / "other.sqlite3"
    with closing(sqlite3.connect(other)) as conn, conn:
        conn.execute("CREATE TABLE another_application (id INTEGER)")
    with pytest.raises(SQLiteStorageError, match="dedicated"):
        await SQLiteIdentityAdapter.open(other)
    with closing(sqlite3.connect(other)) as conn:
        assert conn.execute("SELECT name FROM sqlite_master").fetchall() == [
            ("another_application",),
        ]

    newer = tmp_path / "newer.sqlite3"
    await SQLiteIdentityAdapter.open(newer)
    with closing(sqlite3.connect(newer)) as conn, conn:
        conn.execute("PRAGMA user_version = 2")
    with pytest.raises(SQLiteStorageError, match="schema v1"):
        await SQLiteIdentityAdapter.open(newer)
