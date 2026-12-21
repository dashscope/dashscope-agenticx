# -*- coding: utf-8 -*-
"""Shared fixtures for M7 learning tests (infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib

import pytest

from dashscope_agenticx_platform.learning import (
    CandidateRegistry,
    LearningJobRegistry,
    build_candidate,
    build_trigger,
)
from dashscope_agenticx_platform.repositories.base import MemoryStore


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def candidate_registry(store, scope) -> CandidateRegistry:
    return CandidateRegistry(store, scope)


@pytest.fixture
def job_registry(store, scope) -> LearningJobRegistry:
    return LearningJobRegistry(store, scope)


def digest(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode("utf-8")).hexdigest()


@pytest.fixture
def budget_ref() -> dict:
    return {"quota_ref": "quota-learning-1"}


@pytest.fixture
def reviewer() -> dict:
    return {"actor_id": "reviewer-1", "actor_type": "human"}


@pytest.fixture
def make_policy(scope, budget_ref, reviewer):
    """Build a schema-valid enabled ROOT_BUSINESS_ONLY LOW LearningPolicy."""

    def _make(**overrides) -> dict:
        policy = {
            "schema_version": 1,
            "contract_id": "LearningPolicy",
            "scope": dict(scope),
            "policy_id": "lp-1",
            "enabled": True,
            "allowed_sources": ["origin://root-business"],
            "allowed_content_level": "AUTHORIZED_CONTENT",
            "learning_scope": dict(scope),
            "allowed_task_kinds": ["business"],
            "allowed_event_kinds": ["task.terminal", "oracle.verified"],
            "source_origin_policy": "ROOT_BUSINESS_ONLY",
            "allowed_candidate_types": ["SKILL", "MEMORY"],
            "triggers": ["trigger-rule-1"],
            "min_evidence": "BUSINESS_CONTENT_REQUIRED",
            "dedup_policy": "SOURCE_REVISION",
            "max_jobs": 2,
            "budget": dict(budget_ref),
            "time_limit_ms": 60000,
            "priority": "LOW",
            "retention_days": 30,
            "cooldown_seconds": 10,
            "min_trigger_interval_seconds": 5,
            "source_snapshot_dedup_key": "dedup-template-1",
            "allowed_models": ["model-a"],
            "validation_policy_ref": {"ref": "obj://validation/policy-1"},
            "review_owner": dict(reviewer),
            "publication_scope": "WORKSPACE",
            "export_policy": "NONE",
            "revision": 1,
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
        }
        policy.update(overrides)
        return policy

    return _make


@pytest.fixture
def make_trigger(scope, budget_ref):
    """Build a schema-valid AUTO_ALLOWED root-business LearningTrigger."""

    def _make(**overrides) -> dict:
        params = {
            "scope": dict(scope),
            "trigger_id": "trig-1",
            "source_task_kind": "business",
            "source_origin": "origin://root-business/task-1",
            "is_root_task": True,
            "is_child_run": False,
            "source_snapshot_digest": digest("snapshot-1"),
            "base_skill_digest": digest("base-skill-1"),
            "learning_policy_revision": 1,
            "candidate_type": "SKILL",
            "policy_enabled": True,
            "source_origin_trusted": True,
            "window_budget_ref": dict(budget_ref),
            "cooldown_seconds": 10,
            "min_trigger_interval_seconds": 5,
            "max_jobs": 2,
        }
        params.update(overrides)
        return build_trigger(**params)

    return _make


@pytest.fixture
def make_candidate(scope):
    """Build a schema-valid DRAFT Candidate."""

    def _make(**overrides) -> dict:
        params = {
            "scope": dict(scope),
            "candidate_id": "cand-1",
            "candidate_type": "SKILL",
            "content_digest": digest("content-1"),
            "base_skill_digest": digest("base-skill-1"),
            "source_records": ["obj://evidence/1"],
            "permission_diff_ref": {"ref": "obj://diff/1"},
            "test_set_ref": {"ref": "obj://testset/1"},
            "version": 1,
            "provenance": "generated",
        }
        params.update(overrides)
        return build_candidate(**params)

    return _make
