# -*- coding: utf-8 -*-
"""Shared fixtures for guided-demo tests (infra-free, loopback only)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.dto import RunContext
from dashscope_agenticx_platform.web.guided.ticket_agent import (
    EXPERT_ID,
    EXPERT_VERSION,
    ticket_seed,
)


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
            expert_digest=ticket_seed().expert_digest,
            policy_ref="policy://guided-dispatch",
            policy_revision=1,
            quota_ref="quota://guided-demo",
            environment_ref="env://guided-demo",
            credential_refs=[],
            deadline="2026-12-17T09:00:00Z",
        )

    return _make
