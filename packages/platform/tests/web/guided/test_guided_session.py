# -*- coding: utf-8 -*-
"""A6 script 5: session continuity and disclosure — re-login keeps the same
own tasks, a role switch invalidates the old cookie, the restart-loss
disclosure is server-authored, and the quick reconciliation preview keeps
its body-less contract and per-actor run isolation next to the guided BFF."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import time

from dashscope_agenticx_platform.web.preview import COOKIE

HEADERS = {"X-AgenticX-Preview": "1"}
EMPLOYEE = "north-employee"
APPROVER = "north-approver"


def test_relogin_continues_same_task(client, login, submit_read, wait_state):
    login(EMPLOYEE)
    created = submit_read("PKG-N-001", "read-1")
    wait_state(created["task_id"], {"advice_dispatch"})
    first = client.get(f"/api/guided/tasks/{created['task_id']}").json()
    login(EMPLOYEE)
    again = client.get(f"/api/guided/tasks/{created['task_id']}").json()
    assert again["task_id"] == created["task_id"]
    assert (
        again["business_state"]
        == first["business_state"]
        == ("advice_dispatch")
    )
    items = client.get("/api/guided/tasks").json()["items"]
    assert [t["task_id"] for t in items] == [created["task_id"]]


def test_role_switch_invalidates_old_cookie(client, login):
    login(EMPLOYEE)
    old_token = client.cookies.get(COOKIE)
    assert old_token
    login(APPROVER)
    me = client.get("/api/guided/me").json()
    assert me["persona"] == "approver"
    assert me["session"]["actor_id"] == APPROVER
    client.cookies.set(COOKIE, old_token)
    stale = client.get("/api/guided/me")
    assert stale.status_code == 401


def test_disclosure_is_server_authored(client, login):
    login(EMPLOYEE)
    me = client.get("/api/guided/me").json()
    disclosure = me["disclosure"]
    assert "本地企业引导试用" in disclosure
    assert "重启即失" in disclosure
    assert "合成宿主" in disclosure
    assert "离线 Provider" in disclosure
    health = client.get("/healthz").json()
    assert health == {"status": "ok", "mode": "local-preview"}


def test_browser_boundary_and_login_required(client):
    assert client.get("/api/guided/me").status_code == 401
    anonymous = client.post(
        "/api/login",
        json={"username": EMPLOYEE, "password": "demo-only"},
    )
    assert anonymous.status_code == 403


def test_quick_preview_regression(client, login):
    login("north-demo")
    with_body = client.post(
        "/api/runs",
        headers=HEADERS,
        json={"tenant_id": "south"},
    )
    assert with_body.status_code == 400
    submitted = client.post("/api/runs", headers=HEADERS)
    assert submitted.status_code == 202
    run_id = submitted.json()["id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] not in {"QUEUED", "RUNNING"}:
            assert run["status"] == "SUCCEEDED", run
            break
        time.sleep(0.05)
    else:
        raise AssertionError("quick preview run did not finish")
    # A guided persona is a different actor: legacy runs stay invisible.
    login(EMPLOYEE)
    assert client.get("/api/runs").json()["runs"] == []
    foreign = client.get(f"/api/runs/{run_id}")
    missing = client.get("/api/runs/nonexistent")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    assert client.get("/api/guided/tasks").json()["items"] == []
