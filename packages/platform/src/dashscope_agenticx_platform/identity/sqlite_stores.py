# -*- coding: utf-8 -*-
"""Local SQLite implementation of the tenancy, identity and membership Ports.

Isolation is enforced by this adapter, not by SQLite RLS. The database file
belongs to the trusted local operator; anyone with access to it can read all
records. No production queue, vault or PostgreSQL migration is run here.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

from .stores import (
    ScopeViolation,
    _require_tenant_scope,
    _require_workspace_scope,
    _tenant_key,
)

_APPLICATION_ID = 0x41475831  # AGX1: dedicated local identity database.
_SCHEMA_VERSION = 1
_SCHEMA = (
    """CREATE TABLE tenants (
        deployment_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        display_name TEXT NOT NULL,
        status TEXT NOT NULL
            CHECK (status IN ('ACTIVE','SUSPENDED','ARCHIVED')),
        created_at TEXT NOT NULL
            DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
        updated_at TEXT,
        PRIMARY KEY (deployment_id, tenant_id)
    )""",
    """CREATE TABLE workspaces (
        deployment_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        workspace_id TEXT NOT NULL,
        name TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ACTIVE','ARCHIVED')),
        created_at TEXT NOT NULL
            DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
        PRIMARY KEY (deployment_id, tenant_id, workspace_id),
        FOREIGN KEY (deployment_id, tenant_id) REFERENCES tenants
    )""",
    """CREATE TABLE identities (
        deployment_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        actor_type TEXT NOT NULL CHECK (actor_type IN ('human','service')),
        issuer_ref TEXT NOT NULL,
        subject_ref TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ACTIVE','DISABLED')),
        credential_refs TEXT NOT NULL,
        created_at TEXT NOT NULL
            DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
        PRIMARY KEY (deployment_id, tenant_id, actor_id),
        FOREIGN KEY (deployment_id, tenant_id) REFERENCES tenants
    )""",
    """CREATE TABLE memberships (
        deployment_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        workspace_id TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('OWNER','ADMIN','MEMBER','VIEWER')),
        status TEXT NOT NULL CHECK (status IN ('ACTIVE','REVOKED')),
        created_at TEXT NOT NULL
            DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
        PRIMARY KEY (deployment_id, tenant_id, workspace_id, actor_id),
        FOREIGN KEY (deployment_id, tenant_id, workspace_id)
            REFERENCES workspaces,
        FOREIGN KEY (deployment_id, tenant_id, actor_id) REFERENCES identities
    )""",
)


class SQLiteStorageError(RuntimeError):
    """The local database cannot be initialized safely."""


def _first(rows: list[dict]) -> dict | None:
    return rows[0] if rows else None


class SQLiteIdentityAdapter:
    """Persistent local implementation of the three identity store ports."""

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path).expanduser().resolve()

    @classmethod
    async def open(cls, path: Path | str) -> SQLiteIdentityAdapter:
        """Create a dedicated database or reopen schema version 1."""
        if sqlite3.sqlite_version_info < (3, 35, 0):
            raise SQLiteStorageError("SQLite 3.35 or newer is required")
        db = cls(path)
        await asyncio.to_thread(db._initialize)
        return db

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                yield conn

    def _initialize(self) -> None:
        if not self._path.exists():
            self._path.touch(mode=0o600, exist_ok=True)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            app_id = conn.execute("PRAGMA application_id").fetchone()[0]
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if app_id == _APPLICATION_ID and version == _SCHEMA_VERSION:
                return
            if (
                app_id
                or version
                or conn.execute(
                    "SELECT 1 FROM sqlite_master LIMIT 1",
                ).fetchone()
            ):
                raise SQLiteStorageError(
                    "use a dedicated AgenticX SQLite file with schema v1",
                )
            for ddl in _SCHEMA:
                conn.execute(ddl)
            conn.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
            conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")

    def _execute(self, sql: str, params: tuple) -> list[dict]:
        with self._connect() as conn:
            rows = [dict(row) for row in conn.execute(sql, params).fetchall()]
        for row in rows:
            if "credential_refs" in row:
                row["credential_refs"] = json.loads(row["credential_refs"])
        return rows

    async def _query(self, sql: str, params: tuple) -> list[dict]:
        # Connections are opened, used and closed in one thread per operation.
        # File locking never blocks the ASGI event loop.
        try:
            return await asyncio.to_thread(self._execute, sql, params)
        except sqlite3.IntegrityError as exc:
            raise ScopeViolation("local record violates a constraint") from exc

    async def create_tenant(self, scope: dict, record: dict) -> dict:
        _require_tenant_scope(scope, record)
        rows = await self._query(
            "INSERT INTO tenants"
            " (deployment_id, tenant_id, display_name, status)"
            " VALUES (?, ?, ?, ?) RETURNING *",
            (
                *_tenant_key(scope),
                record["display_name"],
                record.get("status", "ACTIVE"),
            ),
        )
        return rows[0]

    async def get_tenant(self, scope: dict, tenant_id: str) -> dict | None:
        if tenant_id != scope["tenant_id"]:
            return None
        return _first(
            await self._query(
                "SELECT * FROM tenants WHERE deployment_id=? AND tenant_id=?",
                _tenant_key(scope),
            ),
        )

    async def create_workspace(self, scope: dict, record: dict) -> dict:
        _require_tenant_scope(scope, record)
        rows = await self._query(
            "INSERT INTO workspaces"
            " (deployment_id, tenant_id, workspace_id, name, status)"
            " VALUES (?, ?, ?, ?, ?) RETURNING *",
            (
                *_tenant_key(scope),
                record["workspace_id"],
                record["name"],
                record.get("status", "ACTIVE"),
            ),
        )
        return rows[0]

    async def get_workspace(
        self,
        scope: dict,
        workspace_id: str,
    ) -> dict | None:
        return _first(
            await self._query(
                "SELECT * FROM workspaces"
                " WHERE deployment_id=? AND tenant_id=?"
                " AND workspace_id=?",
                (*_tenant_key(scope), workspace_id),
            ),
        )

    async def list_workspaces(self, scope: dict) -> list[dict]:
        return await self._query(
            "SELECT * FROM workspaces"
            " WHERE deployment_id=? AND tenant_id=?"
            " ORDER BY workspace_id",
            _tenant_key(scope),
        )

    async def put_identity(self, scope: dict, record: dict) -> dict:
        _require_tenant_scope(scope, record)
        rows = await self._query(
            "INSERT INTO identities (deployment_id, tenant_id, actor_id,"
            " actor_type, issuer_ref, subject_ref, status, credential_refs)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (deployment_id, tenant_id, actor_id) DO UPDATE SET"
            " actor_type=excluded.actor_type, issuer_ref=excluded.issuer_ref,"
            " subject_ref=excluded.subject_ref, status=excluded.status,"
            " credential_refs=excluded.credential_refs RETURNING *",
            (
                *_tenant_key(scope),
                record["actor_id"],
                record["actor_type"],
                record["issuer_ref"],
                record["subject_ref"],
                record.get("status", "ACTIVE"),
                json.dumps(record.get("credential_refs", [])),
            ),
        )
        return rows[0]

    async def get_identity(self, scope: dict, actor_id: str) -> dict | None:
        return _first(
            await self._query(
                "SELECT * FROM identities"
                " WHERE deployment_id=? AND tenant_id=?"
                " AND actor_id=?",
                (*_tenant_key(scope), actor_id),
            ),
        )

    async def list_identities(self, scope: dict) -> list[dict]:
        return await self._query(
            "SELECT * FROM identities"
            " WHERE deployment_id=? AND tenant_id=?"
            " ORDER BY actor_id",
            _tenant_key(scope),
        )

    async def grant_membership(self, scope: dict, record: dict) -> dict:
        _require_workspace_scope(scope, record)
        rows = await self._query(
            "INSERT INTO memberships (deployment_id, tenant_id, workspace_id,"
            " actor_id, role, status) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (deployment_id, tenant_id, workspace_id, actor_id)"
            " DO UPDATE SET role=excluded.role, status=excluded.status"
            " RETURNING *",
            (
                *_tenant_key(scope),
                scope["workspace_id"],
                record["actor_id"],
                record.get("role", "MEMBER"),
                record.get("status", "ACTIVE"),
            ),
        )
        return rows[0]

    async def get_membership(
        self,
        scope: dict,
        actor_id: str,
        workspace_id: str,
    ) -> dict | None:
        if workspace_id != scope.get("workspace_id"):
            return None
        return _first(
            await self._query(
                "SELECT * FROM memberships"
                " WHERE deployment_id=? AND tenant_id=?"
                " AND workspace_id=? AND actor_id=?",
                (*_tenant_key(scope), workspace_id, actor_id),
            ),
        )

    async def list_memberships(self, scope: dict) -> list[dict]:
        return await self._query(
            "SELECT * FROM memberships"
            " WHERE deployment_id=? AND tenant_id=?"
            " AND workspace_id=? ORDER BY actor_id",
            (*_tenant_key(scope), scope.get("workspace_id")),
        )

    async def revoke_membership(
        self,
        scope: dict,
        actor_id: str,
        workspace_id: str,
    ) -> dict | None:
        if workspace_id != scope.get("workspace_id"):
            return None
        return _first(
            await self._query(
                "UPDATE memberships SET status='REVOKED'"
                " WHERE deployment_id=?"
                " AND tenant_id=? AND workspace_id=? AND actor_id=?"
                " RETURNING *",
                (*_tenant_key(scope), workspace_id, actor_id),
            ),
        )
