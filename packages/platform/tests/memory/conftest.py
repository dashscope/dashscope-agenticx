# -*- coding: utf-8 -*-
"""Shared fixtures for M7 Memory tests (infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib

import pytest

from dashscope_agenticx_platform.memory import MemoryRegistry
from dashscope_agenticx_platform.repositories.base import MemoryStore

_SOURCE_PREFIX = {
    "business_result": "oracle://business-result/",
    "user_correction": "correction://user/",
    "manual": "curation://manual/",
    "derived": "memory://parent/",
}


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
def registry(store, scope) -> MemoryRegistry:
    return MemoryRegistry(store, scope)


def _digest(seed: str) -> str:
    return "sha256:" + hashlib.sha256(seed.encode("utf-8")).hexdigest()


@pytest.fixture
def make_record(scope):
    """Build a schema-valid MemoryRecord (pointer-only, pinned digest)."""

    def _make(
        memory_id: str = "mem-1",
        *,
        kind: str = "fact",
        source_type: str = "business_result",
        verified: bool | None = None,
        confidence: float = 0.9,
        source_ref: str | None = None,
        source_revision: int = 1,
        validity: str = "VALID",
        expires_at: str | None = None,
        supersedes: str | None = None,
        digest: str | None = None,
        authorization_ref: str | None = None,
        source_task_ref: str | None = "task://root-1",
        content_schema_version: int = 1,
    ) -> dict:
        if verified is None:
            verified = source_type in {
                "business_result",
                "user_correction",
                "manual",
            }
        if source_ref is None:
            source_ref = _SOURCE_PREFIX[source_type] + memory_id
        if source_type == "manual" and authorization_ref is None:
            authorization_ref = f"authz://curation/{memory_id}"
        return {
            "schema_version": 1,
            "contract_id": "MemoryRecord",
            "scope": dict(scope),
            "memory_id": memory_id,
            "kind": kind,
            "content_ref": {
                "ref": f"obj://memory/{memory_id}",
                "digest": digest or _digest(memory_id),
                "schema_version": content_schema_version,
            },
            "source_ref": source_ref,
            "source_revision": source_revision,
            "validity": validity,
            "verified": verified,
            "confidence": confidence,
            "expires_at": expires_at,
            "supersedes": supersedes,
            "provenance": {
                "source_type": source_type,
                "source_task_ref": source_task_ref,
                "authorization_ref": authorization_ref,
            },
            "created_at": "2026-12-16T00:00:00Z",
            "updated_at": "2026-12-16T00:00:00Z",
        }

    return _make


@pytest.fixture
def make_policy(scope):
    """Build a schema-valid lightweight MemoryPolicy (METADATA default)."""

    def _make(
        policy_id: str = "mempol-1",
        *,
        mode: str = "METADATA",
        total_budget: int = 4096,
        per_item_budget: int = 512,
        relevance_threshold: float = 0.6,
        allowed_sources: list[str] | None = None,
        time_budget_ms: int = 50,
        min_version: str | None = None,
        pin_digest: bool = True,
        dedup_policy: str = "SOURCE_REVISION",
        curation_strategy: str = "AUTOMATIC_CANDIDATE",
        revision: int = 0,
    ) -> dict:
        if allowed_sources is None:
            allowed_sources = [
                "oracle://",
                "correction://",
                "curation://",
                "memory://",
            ]
        return {
            "schema_version": 1,
            "contract_id": "MemoryPolicy",
            "scope": dict(scope),
            "policy_id": policy_id,
            "mode": mode,
            "total_budget": total_budget,
            "per_item_budget": per_item_budget,
            "relevance_threshold": relevance_threshold,
            "allowed_sources": list(allowed_sources),
            "time_budget_ms": time_budget_ms,
            "version_filter": {
                "min_version": min_version,
                "pin_digest": pin_digest,
            },
            "dedup_policy": dedup_policy,
            "curation_strategy": curation_strategy,
            "revision": revision,
            "created_at": "2026-12-16T00:00:00Z",
            "updated_at": "2026-12-16T00:00:00Z",
        }

    return _make
