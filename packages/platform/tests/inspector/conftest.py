# -*- coding: utf-8 -*-
"""Shared fixtures for M7 Inspector tests (infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib

import pytest

from dashscope_agenticx_platform.inspector import AnalysisRegistry
from dashscope_agenticx_platform.repositories.base import MemoryStore


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


def _digest(seed: str) -> str:
    return "sha256:" + hashlib.sha256(seed.encode()).hexdigest()


def _object_ref(seed: str) -> dict:
    return {"ref": f"obj://evidence/{seed}", "digest": _digest(seed)}


@pytest.fixture
def make_analysis(scope):
    """Build a schema-valid AnalysisRecord (purpose security_analysis)."""

    def _make(analysis_id: str = "an-1", **overrides) -> dict:
        record = {
            "schema_version": 1,
            "contract_id": "AnalysisRecord",
            "scope": dict(scope),
            "analysis_id": analysis_id,
            "inspector_binding_ref": "ib-1",
            "case_ref": None,
            "root_task_ref": "task-1",
            "incident_ref": None,
            "purpose": "security_analysis",
            "reservation_ref": "res-sec-1",
            "findings": [
                {
                    "finding_id": "f-1",
                    "classification": "RULE_FACT",
                    "summary": "Deterministic rule matched the receipt.",
                    "evidence_refs": [_object_ref("x")],
                    "confidence": 1.0,
                },
            ],
            "proposal": {
                "action": "NONE",
                "target_ref": None,
                "requires_human_review": True,
                "approved_runbook_ref": None,
            },
            "usage_ref": _object_ref("usage-1"),
            "result": "COMPLETED",
            "counts_toward_business_completion": False,
            "triggers_learning": False,
            "created_at": "2026-01-01T00:00:00Z",
        }
        record.update(overrides)
        return record

    return _make


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def registry(store, scope) -> AnalysisRegistry:
    return AnalysisRegistry(store, scope)


@pytest.fixture
def reservation_purposes() -> dict:
    return {
        "res-sec-1": "security_analysis",
        "res-biz-1": "business_task",
    }


@pytest.fixture
def binding_draft(scope) -> dict:
    """Security-relevant InspectorBinding fields (service-level guards)."""
    return {
        "scope": dict(scope),
        "binding_id": "ib-1",
        "inspector_id": "inspector-1",
        "purpose": "security_analysis",
        "service_identity": {
            "actor_id": "inspector-svc",
            "actor_type": "service",
            "execution_identity": "worker-7",
        },
        "evidence_access": "READONLY_REDACTED_METADATA",
        "tool_whitelist": ["evidence.read_metadata", "case.propose"],
        "enabled": True,
        "analysis_mode": "ASYNC_CASE",
        "exclusion_rules": {
            "exclude_non_business_kinds": True,
            "exclude_all_child_runs": True,
            "source_snapshot_dedup": True,
        },
        "timeout_ms": 30000,
        "max_retries": 1,
        "revision": 0,
        "reservation": {
            "reservation_id": "res-sec-1",
            "purpose": "security_analysis",
        },
        "model_binding": {"allowed_purposes": ["security_analysis"]},
        "data_envelope": {
            "allowed_purposes": ["security_analysis"],
            "allowed_processing": ["security_analysis"],
        },
    }
