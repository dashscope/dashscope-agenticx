# -*- coding: utf-8 -*-
"""B1: the admin concurrency route — policy_change-gated, idempotent,
audited, and enforced at admit_and_claim (never a second admission path).
The queue reason stays record-derived; a cap change only affects future
admissions and is tenant-scoped."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio
import threading

from dashscope_agenticx_platform.web.guided import worker as worker_module

HEADERS = {"X-AgenticX-Preview": "1"}
ADMIN = "north-admin"
EMPLOYEE = "north-employee"
PATH = "/api/guided/admin/concurrency"


def set_cap(client, value, key=None):
    return client.post(
        PATH,
        headers=HEADERS,
        json={
            "max_concurrent": value,
            "idempotency_key": key or f"cap-{value}",
        },
    )


def test_admin_sets_cap_with_audit(client, guided, login):
    login(ADMIN)
    response = set_cap(client, 1)
    assert response.status_code == 201, response.text
    assert response.json() == {"max_concurrent": 1}
    north = guided.tenants["north"]
    assert north.scheduler.max_concurrent == 1
    replay = set_cap(client, 1)
    assert replay.status_code == 200
    assert replay.json() == {"max_concurrent": 1}
    conflict = set_cap(client, 3, key="cap-1")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "idempotency_payload_conflict"
    assert north.scheduler.max_concurrent == 1
    events = [
        entry
        for entry in north.audit.list_audits()
        if entry["event_type"] == "concurrency_changed"
    ]
    assert len(events) == 1
    assert events[0]["actor_id"] == ADMIN
    assert events[0]["decision"] == "ALLOW"
    assert events[0]["detail_ref"] == "admin://concurrency/1"
    login("north-auditor")
    timeline = client.get("/api/guided/audit").json()["items"]
    assert any(
        entry["event_type"] == "concurrency_changed" for entry in timeline
    )


def test_cap_requires_policy_change(client, guided, login):
    for username in (
        EMPLOYEE,
        "north-employee2",
        "north-approver",
        "north-developer",
        "north-auditor",
    ):
        login(username)
        response = set_cap(client, 1)
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "capability_required"
    assert guided.tenants["north"].scheduler.max_concurrent == 2


def test_invalid_cap_is_rejected(client, guided, login):
    anonymous = set_cap(client, 1)
    assert anonymous.status_code == 401
    login(ADMIN)
    for value in (0, 9, 1.5):
        response = set_cap(client, value)
        assert response.status_code == 422, response.text
        assert response.json() == {"detail": "invalid_request"}
    forged = client.post(
        PATH,
        headers=HEADERS,
        json={
            "max_concurrent": 1,
            "idempotency_key": "cap-1",
            "tenant_id": "south",
        },
    )
    assert forged.status_code == 422
    assert guided.tenants["north"].scheduler.max_concurrent == 2


def test_cap_change_is_tenant_scoped(client, guided, login):
    login(ADMIN)
    assert set_cap(client, 1).status_code == 201
    login("south-admin")
    assert set_cap(client, 4).status_code == 201
    assert guided.tenants["north"].scheduler.max_concurrent == 1
    assert guided.tenants["south"].scheduler.max_concurrent == 4


def test_http_cap_change_enforced_at_admission(
    client,
    login,
    submit_read,
    wait_state,
    monkeypatch,
):
    gate = threading.Event()
    original = worker_module.run_status_agent

    async def stalled(*args):
        while not gate.is_set():
            await asyncio.sleep(0.02)
        return await original(*args)

    monkeypatch.setattr(worker_module, "run_status_agent", stalled)
    login(ADMIN)
    assert set_cap(client, 1).status_code == 201
    login(EMPLOYEE)
    first = submit_read("PKG-N-001", "read-1")
    wait_state(first["task_id"], {"executing"})
    second = submit_read("PKG-N-001", "read-2")
    view = client.get(f"/api/guided/tasks/{second['task_id']}").json()
    assert view["business_state"] == "queued"
    assert view["queue"] == {
        "code": "concurrency_cap",
        "running": 1,
        "max_concurrent": 1,
        "position": 1,
    }
    gate.set()
    wait_state(first["task_id"], {"advice_dispatch"})
    wait_state(second["task_id"], {"advice_dispatch"})
