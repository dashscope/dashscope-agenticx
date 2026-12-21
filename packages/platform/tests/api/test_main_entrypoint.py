# -*- coding: utf-8 -*-
"""``python -m ...platform.api``: required environment, DSN identity and the
liveness probe.

The startup path itself (pool created, used and closed on the serving loop)
runs in a child process with stubbed ``uvicorn``/``create_pool``: importing
the real adapters here would put a DB driver into the process-wide module
table that the Core independence guards assert on.
"""

# pylint: disable=protected-access
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from dashscope_agenticx_platform.api import __main__ as api_main
from dashscope_agenticx_platform.api.admin import create_admin_app

REQUIRED = (
    "AGENTICX_DATABASE_URL",
    "AGENTICX_OIDC_ISSUER",
    "AGENTICX_OIDC_AUDIENCE",
)
APP_DSN = "postgresql://agenticx_app:secret@db:5432/agenticx"
MIGRATION_DSN = "postgresql+asyncpg://owner:secret@db:5432/agenticx"

_SERVE_PROBE = """
import asyncio
import json
import os
import sys
import types

import dashscope_agenticx_platform.db.pg as pg
from dashscope_agenticx_platform.api import __main__ as api_main

events = []
scenario = os.environ["SCENARIO"]


class _Conn:
    async def fetchrow(self, query, *args):
        events.append(["role_check", id(asyncio.get_running_loop())])
        if scenario == "superuser":
            return {"superuser": True, "bypassrls": False, "owned_tables": 0}
        if scenario == "bypassrls":
            return {"superuser": False, "bypassrls": True, "owned_tables": 0}
        if scenario == "owner":
            return {"superuser": False, "bypassrls": False, "owned_tables": 2}
        return {"superuser": False, "bypassrls": False, "owned_tables": 0}


class _Acquire:
    async def __aenter__(self):
        return _Conn()

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _Pool:
    def acquire(self):
        return _Acquire()

    async def close(self):
        events.append(["close", id(asyncio.get_running_loop())])


async def _create_pool(dsn, **kwargs):
    loop = id(asyncio.get_running_loop())
    events.append(["create", loop, dsn])
    if scenario == "create_fails":
        raise RuntimeError("pool unavailable")
    return _Pool()


pg.create_pool = _create_pool


class _Config:
    def __init__(self, app, host=None, port=None):
        self.app = app
        self.host = host
        self.port = port


class _Server:
    def __init__(self, config):
        self.config = config

    async def serve(self):
        loop = id(asyncio.get_running_loop())
        events.append(["serve", loop, self.config.host, self.config.port])
        if scenario == "serve_fails":
            raise RuntimeError("serve crashed")


uvicorn = types.ModuleType("uvicorn")
uvicorn.Config = _Config
uvicorn.Server = _Server
sys.modules["uvicorn"] = uvicorn

sys.argv = ["api", "--host", "127.0.0.1", "--port", "8000"]
code = None
error = None
try:
    code = api_main.main()
except Exception as exc:
    error = type(exc).__name__
print(json.dumps({"code": code, "error": error, "events": events}))
"""


def _environment(**extra: str) -> dict:
    env = dict(os.environ)
    for name in REQUIRED:
        env[name] = "x"
    env["AGENTICX_DATABASE_URL"] = APP_DSN
    env.pop("ALEMBIC_DATABASE_URL", None)
    env.update(extra)
    return env


def _run_serve(scenario: str) -> dict:
    result = subprocess.run(
        [sys.executable, "-c", _SERVE_PROBE],
        capture_output=True,
        text=True,
        env=_environment(SCENARIO=scenario),
        check=True,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_every_required_setting_is_enforced():
    assert set(api_main._REQUIRED) == set(REQUIRED)


def test_missing_environment_is_fatal(monkeypatch, capsys):
    for name in REQUIRED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "argv", ["api"])
    assert api_main.main() == 2
    err = capsys.readouterr().err
    for name in REQUIRED:
        assert name in err


def test_migration_dsn_is_rejected(monkeypatch, capsys):
    for name in REQUIRED:
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("AGENTICX_DATABASE_URL", MIGRATION_DSN)
    monkeypatch.delenv("ALEMBIC_DATABASE_URL", raising=False)
    monkeypatch.setattr(sys, "argv", ["api"])
    assert api_main.main() == 2
    assert "asyncpg DSN" in capsys.readouterr().err


def test_application_dsn_must_not_reuse_the_migration_dsn(
    monkeypatch,
    capsys,
):
    for name in REQUIRED:
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("AGENTICX_DATABASE_URL", APP_DSN)
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", APP_DSN)
    monkeypatch.setattr(sys, "argv", ["api"])
    assert api_main.main() == 2
    assert "must not reuse ALEMBIC_DATABASE_URL" in capsys.readouterr().err


def _capture_serve(monkeypatch) -> dict:
    captured: dict = {}

    async def _fake_serve(host, port):
        captured["host"] = host
        captured["port"] = port

    monkeypatch.setattr(api_main, "_serve", _fake_serve)
    monkeypatch.setattr(sys, "argv", ["api"])
    for name in REQUIRED:
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("AGENTICX_DATABASE_URL", APP_DSN)
    monkeypatch.delenv("ALEMBIC_DATABASE_URL", raising=False)
    return captured


def test_host_defaults_to_loopback(monkeypatch):
    monkeypatch.delenv("AGENTICX_API_HOST", raising=False)
    captured = _capture_serve(monkeypatch)
    assert api_main.main() == 0
    assert captured == {"host": "127.0.0.1", "port": 8000}


def test_host_is_taken_from_the_environment(monkeypatch):
    monkeypatch.setenv("AGENTICX_API_HOST", "0.0.0.0")
    captured = _capture_serve(monkeypatch)
    assert api_main.main() == 0
    assert captured["host"] == "0.0.0.0"


def test_pool_is_created_served_and_closed_on_one_loop():
    captured = _run_serve("ok")
    assert captured["code"] == 0
    assert captured["error"] is None
    events = captured["events"]
    assert [event[0] for event in events] == [
        "create",
        "role_check",
        "serve",
        "close",
    ]
    assert {event[1] for event in events} == {events[0][1]}
    assert events[0][2] == APP_DSN
    serve = next(event for event in events if event[0] == "serve")
    assert serve[2:] == ["127.0.0.1", 8000]


@pytest.mark.parametrize("scenario", ["superuser", "bypassrls", "owner"])
def test_a_privileged_role_never_serves(scenario):
    captured = _run_serve(scenario)
    assert captured["error"] == "PrivilegeRejected"
    assert [event[0] for event in captured["events"]] == [
        "create",
        "role_check",
        "close",
    ]


def test_a_pool_that_cannot_be_created_never_starts_a_server():
    captured = _run_serve("create_fails")
    assert captured["error"] == "RuntimeError"
    assert [event[0] for event in captured["events"]] == ["create"]


def test_a_failing_server_still_closes_the_pool():
    captured = _run_serve("serve_fails")
    assert captured["error"] == "RuntimeError"
    events = captured["events"]
    assert [event[0] for event in events] == [
        "create",
        "role_check",
        "serve",
        "close",
    ]
    assert {event[1] for event in events} == {events[0][1]}


def test_healthz_is_a_public_liveness_probe():
    app = create_admin_app(
        verifier=None,
        authorizer=None,
        tenancy=None,
        identity=None,
        membership=None,
    )
    with TestClient(app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_sqlite_requires_oidc_before_creating_file(
    monkeypatch,
    tmp_path,
    capsys,
):
    path = tmp_path / "identity.sqlite3"
    _set_sqlite_args(monkeypatch, path)
    monkeypatch.delenv("AGENTICX_OIDC_ISSUER")
    assert api_main.main() == 2
    err = capsys.readouterr().err
    assert "AGENTICX_OIDC_ISSUER" in err
    assert "AGENTICX_DATABASE_URL" not in err
    assert not path.exists()


def _set_sqlite_args(monkeypatch, path, *args):
    monkeypatch.setattr(sys, "argv", ["api", "--sqlite", str(path), *args])
    monkeypatch.setenv("AGENTICX_OIDC_ISSUER", "https://issuer.invalid")
    monkeypatch.setenv("AGENTICX_OIDC_AUDIENCE", "agenticx-test")
    for name in (
        "AGENTICX_API_HOST",
        "AGENTICX_DATABASE_URL",
        "ALEMBIC_DATABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def test_sqlite_refuses_public_binding_or_mixed_config(
    monkeypatch,
    tmp_path,
    capsys,
):
    path = tmp_path / "identity.sqlite3"
    _set_sqlite_args(monkeypatch, path, "--host", "0.0.0.0")
    with pytest.raises(SystemExit) as error:
        api_main.main()
    assert error.value.code == 2
    assert "only supports 127.0.0.1 or ::1" in capsys.readouterr().err

    _set_sqlite_args(monkeypatch, path)
    monkeypatch.setenv("AGENTICX_DATABASE_URL", APP_DSN)
    with pytest.raises(SystemExit) as error:
        api_main.main()
    assert error.value.code == 2
    assert "cannot be combined with PostgreSQL URLs" in capsys.readouterr().err
    assert not path.exists()


def test_sqlite_entrypoint_serves_persistent_admin_routes_without_asyncpg(
    tmp_path,
):
    # No sockets, no IdP, and a subprocess guard against importing a PG driver.
    # Replace only transport/startup and token verification for this exercise.
    script = """
import os
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
from uvicorn import Server
from dashscope_agenticx_platform.api import __main__ as api_main
from dashscope_agenticx_platform.identity.oidc import OidcVerifier
from dashscope_agenticx_platform.identity.sqlite_stores import (
    SQLiteIdentityAdapter,
)

sys.modules['asyncpg'] = None
path = Path(sys.argv[1])
sys.argv = ['api', '--sqlite', str(path)]
for name in ('AGENTICX_DATABASE_URL', 'ALEMBIC_DATABASE_URL',
             'AGENTICX_API_HOST'):
    os.environ.pop(name, None)
os.environ.update(AGENTICX_OIDC_ISSUER='https://issuer.invalid',
                  AGENTICX_OIDC_AUDIENCE='agenticx-test')

scope = {'deployment_id': 'local', 'tenant_id': 'demo', 'workspace_id': 'ops'}

async def verified_claims(self, token):
    assert token == 'synthetic-token'
    return {**scope, 'sub': 'bootstrap', 'actor_type': 'human',
            'platform_admin': True}

async def serve(self):
    assert self.config.host == '127.0.0.1'
    body = {'tenant_id': 'demo'}
    headers = {'Authorization': 'Bearer synthetic-token'}
    transport = httpx.ASGITransport(app=self.config.app)
    async with httpx.AsyncClient(transport=transport,
                                 base_url='http://local.invalid') as client:
        anonymous = await client.post('/admin/tenants', json=body)
        assert anonymous.status_code == 401
        response = await client.post('/admin/tenants', json=body,
                                     headers=headers)
        assert response.status_code == 200, response.text
    reopened = await SQLiteIdentityAdapter.open(path)
    assert (await reopened.get_tenant(scope, 'demo'))['status'] == 'ACTIVE'

with patch.object(OidcVerifier, 'verify', verified_claims):
    with patch.object(Server, 'serve', serve):
        assert api_main.main() == 0
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path / "identity.sqlite3")],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
