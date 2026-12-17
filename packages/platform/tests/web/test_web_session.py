# -*- coding: utf-8 -*-
"""UI-C01/C02: trusted-only session identity, tenant/workspace context, and
credential hygiene (no token in URL/logs, no API key to the browser)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import time

import pytest
from dashscope_agenticx_platform.web import (
    DEFAULT_TENANT,
    WebRejected,
    establish_session,
    guard_browser_payload,
    redact_for_browser,
    redact_log,
    resolve_tenant,
    safe_url,
    switch_tenant,
    switch_workspace,
)
from dashscope_agenticx_platform.web.preview import create_preview_app
from dashscope_agenticx_platform.web.session import guard_session_claims
from fastapi.testclient import TestClient

_SECRET = "sk-0123456789abcdef0123"
_PREVIEW_HEADERS = {"X-AgenticX-Preview": "1"}


def test_session_comes_from_verified_claims(make_claims, scope):
    session = establish_session(make_claims(), verified=True)
    assert session.scope == scope
    assert session.actor["actor_id"] == "user-1"
    assert session.actor["actor_type"] == "human"
    assert session.principal["issuer_ref"] == "idp://trusted"
    assert session.roles == ("MEMBER",)


def test_unverified_claims_are_rejected(make_claims):
    with pytest.raises(WebRejected) as exc:
        establish_session(make_claims(), verified=False)
    assert exc.value.reason == "untrusted_auth_claims"


@pytest.mark.parametrize("source", ["browser", "model", "client", ""])
def test_untrusted_identity_source_is_rejected(make_claims, source):
    with pytest.raises(WebRejected) as exc:
        establish_session(make_claims(), verified=True, source=source)
    assert exc.value.reason == "untrusted_identity_source"


@pytest.mark.parametrize(
    "supplied",
    [
        {"tenant_id": "t-2"},
        {"workspace_id": "ws-2"},
        {"actor_id": "attacker"},
        {"actor_type": "service"},
        {"roles": ["OWNER"]},
        {"capabilities": ["body_read"]},
        {"platform_admin": True},
        {"sub": "attacker"},
    ],
)
def test_browser_supplied_identity_is_rejected(make_claims, supplied):
    with pytest.raises(WebRejected) as exc:
        establish_session(make_claims(), verified=True, request=supplied)
    assert exc.value.reason == "client_supplied_identity_rejected"


def test_benign_request_context_is_allowed(make_claims):
    session = establish_session(
        make_claims(),
        verified=True,
        request={"page_size": 10, "cursor": "cur-1"},
    )
    assert session.scope["tenant_id"] == "t-1"


def test_remote_default_tenant_string_is_rejected(make_claims):
    claims = make_claims(tenant_id=DEFAULT_TENANT)
    with pytest.raises(WebRejected) as exc:
        establish_session(claims, verified=True, remote=True)
    assert exc.value.reason == "remote_default_tenant_rejected"
    with pytest.raises(WebRejected):
        resolve_tenant(DEFAULT_TENANT, remote=True)


def test_local_deployment_default_tenant_is_allowed(make_claims):
    session = establish_session(
        make_claims(tenant_id=DEFAULT_TENANT),
        verified=True,
        remote=False,
    )
    assert session.scope["tenant_id"] == DEFAULT_TENANT
    assert resolve_tenant(DEFAULT_TENANT, remote=False) == DEFAULT_TENANT


@pytest.mark.parametrize(
    "missing",
    ["deployment_id", "tenant_id", "workspace_id", "actor_type"],
)
def test_missing_identity_claim_is_rejected(make_claims, missing):
    claims = make_claims()
    claims.pop(missing)
    with pytest.raises(WebRejected) as exc:
        establish_session(claims, verified=True)
    assert exc.value.reason == "missing_identity_claim"


def test_missing_subject_is_rejected(make_claims):
    claims = make_claims()
    claims.pop("sub")
    claims.pop("preferred_username")
    with pytest.raises(WebRejected) as exc:
        establish_session(claims, verified=True)
    assert exc.value.reason == "missing_subject_claim"


def test_worker_actor_type_is_not_a_web_subject(make_claims):
    with pytest.raises(WebRejected) as exc:
        establish_session(make_claims(actor_type="worker"), verified=True)
    assert exc.value.reason == "unsupported_actor_type"


def test_service_requires_trusted_service_identity(make_claims):
    with pytest.raises(WebRejected) as exc:
        establish_session(make_claims(actor_type="service"), verified=True)
    assert exc.value.reason == "service_identity_required"
    session = establish_session(
        make_claims(
            actor_type="service",
            service_identity_ref="identity://api-bff",
        ),
        verified=True,
        source="mtls",
    )
    assert session.actor_type == "service"
    assert session.principal["service_identity_ref"] == "identity://api-bff"


def test_execution_identity_never_steals_attribution(make_claims):
    session = establish_session(
        make_claims(execution_identity="worker-9"),
        verified=True,
    )
    assert session.actor["actor_id"] == "user-1"
    assert session.actor["execution_identity"] == "worker-9"


def test_session_never_carries_a_token(make_claims):
    claims = make_claims(access_token=_SECRET, api_key=_SECRET)
    with pytest.raises(WebRejected) as exc:
        guard_session_claims(claims)
    assert exc.value.reason == "credential_in_auth_claims"
    session = establish_session(claims, verified=True)
    assert "access_token" not in session.principal
    assert "api_key" not in session.principal
    assert _SECRET not in str(session.browser_view())


@pytest.mark.parametrize("field", ["token", "access_token", "api_key"])
def test_token_in_url_is_rejected(field):
    with pytest.raises(WebRejected) as exc:
        safe_url("/api/v1/tasks", {field: _SECRET})
    assert exc.value.reason == "token_in_url"


def test_credential_looking_url_value_is_rejected():
    with pytest.raises(WebRejected) as exc:
        safe_url("/api/v1/tasks", {"q": _SECRET})
    assert exc.value.reason == "credential_in_url"
    with pytest.raises(WebRejected):
        safe_url(f"/api/v1/tasks/{_SECRET}")


def test_safe_url_keeps_ordinary_query_params():
    url = safe_url("/api/v1/tasks", {"page_size": 10, "cursor": "cur-1"})
    assert url == "/api/v1/tasks?page_size=10&cursor=cur-1"
    assert safe_url("/api/v1/tasks") == "/api/v1/tasks"


def test_redact_log_removes_tokens_and_secrets():
    entry = {
        "authorization": f"Bearer {_SECRET}",
        "api_key": _SECRET,
        "message": f"upstream rejected {_SECRET}",
        "nested": {"password": "hunter2"},
        "path": "/api/v1/tasks",
    }
    redacted = redact_log(entry)
    assert redacted["authorization"] == "[REDACTED]"
    assert redacted["api_key"] == "[REDACTED]"
    assert _SECRET not in redacted["message"]
    assert redacted["nested"]["password"] == "[REDACTED]"
    assert redacted["path"] == "/api/v1/tasks"
    assert _SECRET not in str(redacted)


def test_api_key_never_reaches_the_browser():
    payload = {"config": {"api_key": _SECRET}, "records": [{"id": "r-1"}]}
    with pytest.raises(WebRejected) as exc:
        guard_browser_payload(payload)
    assert exc.value.reason == "api_key_to_browser"
    cleaned = redact_for_browser(payload)
    assert "api_key" not in cleaned["config"]
    assert cleaned["records"] == [{"id": "r-1"}]
    guard_browser_payload(cleaned)


def test_browser_view_is_non_sensitive(session):
    view = session.browser_view()
    assert view["scope"]["tenant_id"] == "t-1"
    assert view["actor_type"] == "human"
    assert "token" not in view
    assert "api_key" not in view
    guard_browser_payload(view)


def test_workspace_switch_requires_entitlement(make_claims):
    session = establish_session(make_claims(), verified=True)
    with pytest.raises(WebRejected) as exc:
        switch_workspace(session, "ws-2")
    assert exc.value.reason == "workspace_not_entitled"
    entitled = establish_session(
        make_claims(workspaces=["ws-1", "ws-2"]),
        verified=True,
    )
    switched = switch_workspace(entitled, "ws-2")
    assert switched.scope["workspace_id"] == "ws-2"
    assert switched.scope["tenant_id"] == "t-1"
    assert switch_workspace(entitled, "ws-1") is entitled


def test_cross_tenant_context_switch_is_rejected(session):
    with pytest.raises(WebRejected) as exc:
        switch_tenant(session, "t-2")
    assert exc.value.reason == "cross_tenant_context_rejected"
    assert switch_tenant(session, "t-1") is session


def _preview_login(client, username):
    return client.post(
        "/api/login",
        headers=_PREVIEW_HEADERS,
        json={"username": username, "password": "demo-only"},
    )


def _preview_completed_run(client):
    response = client.post("/api/runs", headers=_PREVIEW_HEADERS)
    assert response.status_code == 202
    assert response.json()["status"] == "QUEUED"
    run_id = response.json()["id"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.get(f"/api/runs/{run_id}")
        assert response.status_code == 200
        run = response.json()
        if run["status"] not in {"QUEUED", "RUNNING"}:
            assert run["status"] == "SUCCEEDED", run
            return run
        time.sleep(0.02)
    raise AssertionError("preview worker did not finish")


def test_preview_agent_runs_and_results_are_isolated():
    with TestClient(
        create_preview_app(),
        base_url="http://127.0.0.1",
    ) as client:
        assert client.get("/api/runs").status_code == 401
        assert (
            _preview_login(client, "north-demo").json()["scope"]["tenant_id"]
            == "north"
        )
        north = _preview_completed_run(client)
        assert north["result"]["report"]["variance_cents"] == 500
        assert north["result"]["report"]["exception_ids"] == ["N-102"]
        assert north["result"]["acceptance"] == "VERIFIED"
        assert north["result"]["model_calls"] == 2
        assert {event["tool"] for event in north["events"] if event["ok"]} == {
            "demo_read_orders",
            "demo_read_payments",
        }

        assert (
            client.post("/api/logout", headers=_PREVIEW_HEADERS).status_code
            == 204
        )
        assert client.get("/api/me").status_code == 401
        assert (
            _preview_login(client, "south-demo").json()["scope"]["tenant_id"]
            == "south"
        )
        assert client.get("/api/runs").json()["runs"] == []
        foreign = client.get(f"/api/runs/{north['id']}")
        missing = client.get("/api/runs/nonexistent")
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json()
        south = _preview_completed_run(client)
        assert south["result"]["report"]["variance_cents"] == 14300
        assert south["result"]["report"]["exception_ids"] == ["S-202"]
        assert south["result"]["acceptance"] == "VERIFIED"
        assert [
            run["id"] for run in client.get("/api/runs").json()["runs"]
        ] == [south["id"]]


def test_preview_rejects_identity_and_cross_origin_writes():
    with TestClient(
        create_preview_app(),
        base_url="http://127.0.0.1",
    ) as client:
        assert client.get("/").status_code == 200
        assert client.get("/assets/preview.js").status_code == 200
        assert client.get("/assets/preview.css").status_code == 200
        assert (
            client.get("/", headers={"Host": "example.org"}).status_code == 400
        )
        assert client.post("/api/login").status_code == 403
        bad = client.post(
            "/api/login",
            headers=_PREVIEW_HEADERS,
            json={"username": "north-demo", "password": "wrong"},
        )
        assert bad.status_code == 401
        forged = client.post(
            "/api/login",
            headers=_PREVIEW_HEADERS,
            json={
                "username": "north-demo",
                "password": "demo-only",
                "tenant_id": "south",
            },
        )
        assert forged.status_code == 422
        assert forged.json() == {"detail": "invalid_request"}
        logged_in = _preview_login(client, "north-demo")
        assert "httponly" in logged_in.headers["Set-Cookie"].lower()
        assert "samesite=strict" in logged_in.headers["Set-Cookie"].lower()
        assert client.post("/api/runs").status_code == 403
        forged_run = client.post(
            "/api/runs",
            headers=_PREVIEW_HEADERS,
            json={"tenant_id": "south"},
        )
        assert forged_run.status_code == 400
        assert client.get("/api/runs").json()["runs"] == []
