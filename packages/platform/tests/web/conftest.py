# -*- coding: utf-8 -*-
"""Shared fixtures for M8 Web/BFF contract-client tests (infra-independent).

The catalog factory is composed FROM the frozen M0-D PlatformAPIContract
fixtures (command+idempotency, list+pagination, event_stream+event_cursor),
so the tests never introduce a second hand-written JSON model.
"""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import copy

import pytest

from dashscope_agenticx_platform.repositories.base import MemoryStore
from dashscope_agenticx_platform.web import (
    SnapshotRegistry,
    establish_session,
    fixture_catalog,
    fixture_interface,
)
from dashscope_agenticx_platform.web.dto import content_digest


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def other_scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-2",
    }


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def make_catalog():
    """A small VALID catalog: command + list + event_stream (frozen parts)."""

    def _make(
        *,
        catalog_id: str = "web-catalog",
        revision: int = 1,
        interfaces: list | None = None,
        delivery_wave: str = "API-A",
    ) -> dict:
        base = fixture_catalog("API-A")
        chosen = (
            interfaces
            if interfaces is not None
            else [
                base["interfaces"][0],
                base["interfaces"][1],
                fixture_interface("API-B", "run_events"),
            ]
        )
        return {
            "schema_version": 1,
            "contract_id": "PlatformAPIContract",
            "catalog_id": catalog_id,
            "revision": revision,
            "delivery_wave": delivery_wave,
            "interfaces": copy.deepcopy(list(chosen)),
        }

    return _make


@pytest.fixture
def catalog(make_catalog) -> dict:
    return make_catalog()


@pytest.fixture
def registry(store, scope) -> SnapshotRegistry:
    return SnapshotRegistry(store, scope)


@pytest.fixture
def command_interface(catalog) -> dict:
    return catalog["interfaces"][0]


@pytest.fixture
def list_interface(catalog) -> dict:
    return catalog["interfaces"][1]


@pytest.fixture
def stream_interface(catalog) -> dict:
    return catalog["interfaces"][2]


@pytest.fixture
def make_principal(scope):
    def _make(
        *,
        roles: tuple = ("MEMBER",),
        capabilities: tuple = (),
        actor_type: str = "human",
        actor_id: str = "user-1",
        target_scope: dict | None = None,
        platform_admin: bool = False,
        workspaces: tuple = (),
        service_identity_ref: str | None = None,
    ) -> dict:
        acting = dict(target_scope or scope)
        return {
            **acting,
            "actor_id": actor_id,
            "actor_type": actor_type,
            "roles": list(roles),
            "capabilities": list(capabilities),
            "platform_admin": platform_admin,
            "workspaces": list(workspaces),
            "subject_ref": actor_id,
            "issuer_ref": "idp://trusted",
            "service_identity_ref": (
                service_identity_ref
                if service_identity_ref is not None
                else (
                    "identity://api-bff" if actor_type == "service" else None
                )
            ),
        }

    return _make


@pytest.fixture
def principal(make_principal) -> dict:
    return make_principal()


@pytest.fixture
def admin_principal(make_principal) -> dict:
    return make_principal(roles=("ADMIN",), platform_admin=True)


@pytest.fixture
def make_claims(scope):
    def _make(**overrides) -> dict:
        claims = {
            "sub": "user-1",
            "preferred_username": "user-1",
            "actor_type": "human",
            "iss": "idp://trusted",
            **scope,
            "roles": ["MEMBER"],
            "capabilities": [],
            "workspaces": [scope["workspace_id"]],
        }
        claims.update(overrides)
        return claims

    return _make


@pytest.fixture
def session(make_claims):
    return establish_session(make_claims(), verified=True)


@pytest.fixture
def make_actor():
    def _make(
        actor_id: str = "user-1",
        actor_type: str = "human",
        execution_identity: str | None = None,
    ) -> dict:
        return {
            "actor_id": actor_id,
            "actor_type": actor_type,
            "execution_identity": execution_identity,
        }

    return _make


@pytest.fixture
def make_error():
    def _make(**overrides) -> dict:
        error = {
            "code": "policy_denied",
            "http_status": 403,
            "message": "Not available in this scope.",
            "retryable": False,
            "correlation_id": "corr-1",
            "retry_after_seconds": None,
            "details_ref": None,
        }
        error.update(overrides)
        return error

    return _make


@pytest.fixture
def make_key():
    def _make(
        key: str = "key-1",
        domain: str = "task-create",
        payload: dict | None = None,
        expires_at: str | None = None,
    ) -> dict:
        out = {
            "key": key,
            "domain": domain,
            "payload_digest": content_digest(
                payload if payload is not None else {"task": "demo"},
            ),
        }
        if expires_at is not None:
            out["expires_at"] = expires_at
        return out

    return _make


@pytest.fixture
def frozen_interface():
    """Deep copy of one frozen M0-D interface by wave + name."""

    def _get(wave: str, name: str) -> dict:
        return fixture_interface(wave, name)

    return _get
