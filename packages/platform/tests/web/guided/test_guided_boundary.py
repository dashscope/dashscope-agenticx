# -*- coding: utf-8 -*-
"""B4: fixed-program reference environment + egress precheck. The backend
runs ONLY declared programs (read-only schema validation), denies unsupported
capabilities BEFORE dispatch with no host fallback, and rejects undeclared
programs / non-ACTIVE leases. The egress precheck fires all three in-process
guards fail-closed with zero external requests. WAITING_APPROVAL never occupies
a concurrency slot."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio

import pytest
from dashscope_agenticx_platform.contracts.errors import (
    CapabilityDenied,
    ControlUnsupported,
)
from dashscope_agenticx_platform.environment.errors import ActiveOperations
from dashscope_agenticx_platform.web.guided.composition import Tx
from dashscope_agenticx_platform.web.guided.programs import PROGRAM_REF

HEADERS = {"X-AgenticX-Preview": "1"}
DEVELOPER = "north-developer"
ADMIN = "north-admin"
EMPLOYEE = "north-employee"
APPROVER = "north-approver"
PROGRAM_PATH = "/api/guided/environment/program"
PRECHECK_PATH = "/api/guided/boundary/egress-precheck"


def run_program(client, key="prog-1", caps=None, program_ref=None):
    payload = {"ticket_id": "PKG-N-001", "idempotency_key": key}
    if caps is not None:
        payload["requested_capabilities"] = caps
    if program_ref is not None:
        payload["program_ref"] = program_ref
    return client.post(PROGRAM_PATH, headers=HEADERS, json=payload)


def precheck(client, key="pre-1"):
    return client.post(
        PRECHECK_PATH,
        headers=HEADERS,
        json={"idempotency_key": key},
    )


def set_cap(client, value, key=None):
    return client.post(
        "/api/guided/admin/concurrency",
        headers=HEADERS,
        json={
            "max_concurrent": value,
            "idempotency_key": key or f"cap-{value}",
        },
    )


def test_fixed_program_runs_snapshots_and_stops(client, guided, login):
    login(DEVELOPER)
    response = run_program(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["program_ref"] == PROGRAM_REF
    assert body["output"] == {
        "program_ref": PROGRAM_REF,
        "valid": True,
        "errors": [],
    }
    assert body["snapshot_ref"].startswith("sha256:")
    assert body["lease_state"] == "RELEASED"
    assert body["strong_sandbox"] is False
    assert body["backend_profile"] == "reference_minimal"
    north = guided.tenants["north"]
    env_id = body["environment_id"]
    assert north.leases.get_lease(env_id)["state"] == "RELEASED"
    record = north.store.get(north.scope, "ProgramRun", env_id)
    assert record["snapshot_ref"] == body["snapshot_ref"]
    # Read-only: the parcel is untouched.
    assert north.tickets["PKG-N-001"]["version"] == 1
    assert north.tickets["PKG-N-001"]["owner_team"] == "in_transit"
    events = [
        e
        for e in north.audit.list_audits()
        if e["event_type"] == "program_executed"
    ]
    assert len(events) == 1
    assert events[0]["actor_id"] == DEVELOPER
    replay = run_program(client)
    assert replay.status_code == 200
    assert replay.json() == body
    fresh = run_program(client, key="prog-2")
    assert fresh.status_code == 201
    assert fresh.json()["environment_id"] != env_id


def test_denied_capability_unsupported_before_dispatch(client, guided, login):
    login(DEVELOPER)
    north = guided.tenants["north"]
    for capability in (
        "production_network_isolation",
        "arbitrary_continuation",
        "dynamic_inner_approval",
    ):
        response = run_program(
            client,
            key=f"cap-{capability}",
            caps=[capability],
        )
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "control_unsupported"
    # No execution, no host fallback: nothing was allocated or recorded.
    assert north.leases.list_leases() == []
    assert north.store.list(north.scope, "ProgramRun") == []
    assert not any(
        e["event_type"] == "program_executed"
        for e in north.audit.list_audits()
    )


def test_undeclared_program_rejected(client, guided, login):
    login(DEVELOPER)
    response = run_program(client, program_ref="arbitrary-code-v9")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "capability_denied"
    assert guided.tenants["north"].leases.list_leases() == []


def test_backend_capability_and_state_guards(guided):
    north = guided.tenants["north"]
    backend = north.environment
    for capability in (
        "production_network_isolation",
        "arbitrary_continuation",
        "dynamic_inner_approval",
    ):
        with pytest.raises(ControlUnsupported):
            backend.check_capability(capability)
    env_id = "env-guard"

    async def scenario():
        async with Tx(north.scope) as uow:
            lease = backend.allocate(
                uow,
                environment_id=env_id,
                root_task_id=env_id,
                run_id=env_id,
                expires_at="2026-12-17T09:00:00Z",
                scope=north.scope,
            )
        async with Tx(north.scope) as uow:
            attached = backend.attach(
                uow,
                env_id,
                run_id=env_id,
                fencing_token=1,
                expected_generation=lease["generation"],
            )
        with pytest.raises(CapabilityDenied):
            backend.run_fixed_program(
                env_id,
                program_ref="not-declared",
                inputs={"payload": {}},
            )
        async with Tx(north.scope) as uow:
            backend.stop(
                uow,
                env_id,
                preserve_snapshots=False,
                expected_revision=attached["revision"],
                expected_generation=attached["generation"],
            )
        with pytest.raises(ActiveOperations):
            backend.run_fixed_program(
                env_id,
                program_ref=PROGRAM_REF,
                inputs={"payload": {}},
            )

    asyncio.run(scenario())


def test_egress_precheck_blocked_zero_external(client, guided, login):
    login(DEVELOPER)
    response = precheck(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body == {
        "provider": "offline",
        "blocked": True,
        "reasons": [
            "model_admission_denied",
            "data_boundary_violation",
            "egress_blocked",
        ],
        "external_requests": 0,
    }
    replay = precheck(client)
    assert replay.status_code == 200
    assert replay.json() == body
    north = guided.tenants["north"]
    events = [
        e
        for e in north.audit.list_audits()
        if e["event_type"] == "egress_prechecked"
    ]
    assert len(events) == 1
    assert events[0]["decision"] == "DENY"


def test_boundary_panel_facts(client, login):
    login(DEVELOPER)
    panel = client.get("/api/guided/boundary", headers=HEADERS)
    assert panel.status_code == 200, panel.text
    body = panel.json()
    assert body["concurrency"]["max_concurrent"] == 2
    assert body["environment"]["strong_sandbox"] is False
    assert body["environment"]["declared_programs"] == [PROGRAM_REF]
    assert body["egress"]["provider"] == "offline"
    assert body["egress"]["external_requests"] == 0
    login(ADMIN)
    assert set_cap(client, 1).status_code == 201
    client.post(
        "/api/guided/admin/fault",
        headers=HEADERS,
        json={"lose_response": True, "idempotency_key": "fault-1"},
    )
    admin_panel = client.get("/api/guided/boundary", headers=HEADERS).json()
    assert admin_panel["concurrency"]["max_concurrent"] == 1
    assert admin_panel["fault"]["lose_response"] is True
    login(EMPLOYEE)
    denied = client.get("/api/guided/boundary", headers=HEADERS)
    assert denied.status_code == 403
    assert denied.json()["code"] == "denied"


def test_program_and_precheck_capability_gated(client, login):
    for username in (EMPLOYEE, APPROVER):
        login(username)
        program = run_program(client)
        assert program.status_code == 403
        assert program.json()["code"] == "capability_required"
        check = precheck(client)
        assert check.status_code == 403
        assert check.json()["code"] == "capability_required"


def test_waiting_approval_does_not_occupy_slot(
    client,
    guided,
    login,
    submit_read,
    wait_state,
):
    login(ADMIN)
    assert set_cap(client, 1).status_code == 201
    login(EMPLOYEE)
    read = submit_read("PKG-N-001", "read-slot")
    wait_state(read["task_id"], {"advice_dispatch"})
    applied = client.post(
        f"/api/guided/tasks/{read['task_id']}/dispatch-apply",
        headers=HEADERS,
        json={
            "idempotency_key": "apply-slot",
            "expected_version": 1,
            "params": {"to_team": "delivered"},
        },
    )
    assert applied.status_code == 201, applied.text
    write_id = applied.json()["task_id"]
    wait_state(write_id, {"awaiting_approval"})
    # cap=1, one run WAITING_APPROVAL: a new read must still be admitted.
    other = submit_read("PKG-N-001", "read-other")
    view = wait_state(other["task_id"], {"advice_dispatch"})
    assert view["business_state"] == "advice_dispatch"
    north = guided.tenants["north"]
    assert north.scheduler.max_concurrent == 1
    write_run = next(
        r for r in north.runs.list_runs() if r["task_id"] == write_id
    )
    assert write_run["state"] == "WAITING_APPROVAL"
