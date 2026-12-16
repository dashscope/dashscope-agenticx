# -*- coding: utf-8 -*-
"""Fixtures for real-PostgreSQL integration tests (provisioned infra only).

These tests are GATED on ``AGENTICX_TEST_PG_DSN`` (the ``agenticx_app``
business
role DSN). When it is unset the whole integration suite skips, so CI without a
database stays green. The target database must already be migrated to head
(0005) with the two roles created; migrations run as the
migrator/superuser, not
as the app role under test.

Each test uses a fresh ``deployment_id`` so runs never interfere and RLS keeps
them isolated; no global truncate is required. Record builders live in
``pg_records``.
"""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio

from dashscope_agenticx_platform.db.pg import create_pool


@pytest.fixture
def pg_dsn() -> str:
    dsn = os.environ.get("AGENTICX_TEST_PG_DSN")
    if not dsn:
        pytest.skip("AGENTICX_TEST_PG_DSN not set; real-Postgres infra absent")
    assert dsn is not None
    return dsn


@pytest_asyncio.fixture
async def pg_pool(pg_dsn):
    pool = await create_pool(pg_dsn, min_size=2, max_size=8)
    try:
        yield pool
    finally:
        await pool.close()


@pytest.fixture
def deployment_id() -> str:
    return f"dep-{uuid.uuid4().hex[:12]}"


@pytest.fixture(scope="session")
def oidc_config() -> dict:
    """Gate on ``AGENTICX_TEST_OIDC_BASE`` (e.g. http://127.0.0.1:8080).

    Idempotently provisions the local dev Keycloak realm/clients/users ONCE
    per session and returns the integration config. Session scope avoids
    repeatedly re-PUTting the client. (Token verification tolerates IdP/host
    clock skew via OidcVerifier leeway; see identity/oidc.py.) Skips when no
    IdP base is configured.
    """
    base = os.environ.get("AGENTICX_TEST_OIDC_BASE")
    if not base:
        pytest.skip("AGENTICX_TEST_OIDC_BASE not set; real-IdP infra absent")
    from kc_provision import provision

    return provision(base.rstrip("/"))
