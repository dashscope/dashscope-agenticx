# -*- coding: utf-8 -*-
"""Shared fixtures for guided-demo tests (infra-free, loopback only)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import time

import pytest
from dashscope_agenticx_platform.contracts.dto import RunContext
from dashscope_agenticx_platform.web.guided.agents import (
    EXPERT_ID,
    EXPERT_VERSION,
    status_seed,
)
from dashscope_agenticx_platform.web.preview import create_preview_app
from fastapi.testclient import TestClient

HEADERS = {"X-AgenticX-Preview": "1"}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-fake")
    monkeypatch.setenv("AGENTICX_DISABLE_MIGRATION", "1")
    monkeypatch.setenv("AGENTICX_ACCEPTANCE", "0")
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def make_run_context():
    def _make(tenant_id: str = "north", *, run_id: str = "run-1"):
        return RunContext(
            schema_version=1,
            contract_id="RunContext",
            deployment_id="preview",
            deployment_recovery_generation=0,
            tenant_id=tenant_id,
            workspace_id=f"{tenant_id}-ops",
            actor_id=f"{tenant_id}-employee",
            actor_type="human",
            source_client="web",
            execution_identity="identity://guided-worker",
            delivery_profile_ref=None,
            host_context_ref=None,
            host_adapter_revision=None,
            task_id=f"task-{run_id}",
            run_id=run_id,
            parent_run_id=None,
            session_id=f"session-{run_id}",
            expert_id=EXPERT_ID,
            expert_version=EXPERT_VERSION,
            expert_digest=status_seed().expert_digest,
            policy_ref="policy://guided-dispatch",
            policy_revision=1,
            quota_ref="quota://guided-demo",
            environment_ref="env://guided-demo",
            credential_refs=[],
            deadline="2026-12-17T09:00:00Z",
        )

    return _make


@pytest.fixture
def app():
    return create_preview_app()


@pytest.fixture
def client(app):
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


@pytest.fixture
def guided(app):
    return app.state.guided


@pytest.fixture
def login(client):
    def _login(username):
        response = client.post(
            "/api/login",
            headers=HEADERS,
            json={"username": username, "password": "demo-only"},
        )
        assert response.status_code == 200, response.text
        return response.json()

    return _login


@pytest.fixture
def submit_read(client):
    def _submit(ticket_id, key):
        response = client.post(
            "/api/guided/tasks",
            headers=HEADERS,
            json={
                "scenario": "status_reconcile",
                "ticket_id": ticket_id,
                "idempotency_key": key,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    return _submit


@pytest.fixture
def submit_loss(client):
    def _submit(ticket_id, key):
        response = client.post(
            "/api/guided/tasks",
            headers=HEADERS,
            json={
                "scenario": "lost_trace",
                "ticket_id": ticket_id,
                "idempotency_key": key,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    return _submit


@pytest.fixture
def wait_state(client):
    def _wait(task_id, states, *, timeout=15.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = client.get(f"/api/guided/tasks/{task_id}")
            assert response.status_code == 200, response.text
            view = response.json()
            if view["business_state"] in states:
                return view
            time.sleep(0.05)
        raise AssertionError(f"{task_id} never reached {states}")

    return _wait
