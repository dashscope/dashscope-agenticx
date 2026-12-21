# -*- coding: utf-8 -*-
"""Shared fixtures for M6 Skills tests (infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from dashscope_agenticx_platform.repositories.base import MemoryStore
from dashscope_agenticx_platform.skills import SkillRegistry

_FIXTURES = (
    Path(__file__).resolve().parents[2]
    / "contracts"
    / "fixtures"
    / "M0-E"
    / "SkillDefinition"
    / "valid"
)


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def skill_draft() -> dict:
    return json.loads((_FIXTURES / "draft-private.json").read_text("utf-8"))


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def registry(store, scope) -> SkillRegistry:
    return SkillRegistry(store, scope)


def _digest_for(skill_id: str, version: str) -> str:
    raw = hashlib.sha256(f"{skill_id}@{version}".encode()).hexdigest()
    return "sha256:" + raw


@pytest.fixture
def make_skill(scope):
    """Build a valid SkillDefinition with pinned id/version/digest/deps."""

    def _make(
        skill_id: str,
        version: str = "1.0.0",
        deps: tuple = (),
        status: str = "DRAFT",
    ) -> dict:
        digest = _digest_for(skill_id, version)
        return {
            "schema_version": 1,
            "contract_id": "SkillDefinition",
            "scope": dict(scope),
            "skill_id": skill_id,
            "skill_version": version,
            "skill_digest": digest,
            "artifact_ref": {
                "ref": f"obj://artifacts/{skill_id}-{version}",
                "digest": digest,
            },
            "inputs_ref": {"ref": f"obj://schemas/{skill_id}-inputs"},
            "outputs_ref": {"ref": f"obj://schemas/{skill_id}-outputs"},
            "method_ref": {
                "ref": f"obj://methods/{skill_id}",
                "digest": digest,
            },
            "applicability": f"Test skill {skill_id}.",
            "stop_conditions": ["Stop when the source is unavailable."],
            "tool_dependencies": [],
            "connection_dependencies": [],
            "skill_dependencies": [
                {
                    "skill_id": d[0],
                    "skill_version": d[1],
                    "skill_digest": _digest_for(d[0], d[1]),
                }
                for d in deps
            ],
            "acceptance_ref": {"ref": f"obj://acceptance/{skill_id}"},
            "owner": {
                "actor_id": "user-1",
                "actor_type": "human",
                "execution_identity": None,
            },
            "sharing_scope": "PRIVATE",
            "provenance": {
                "source": "manual_authored",
                "source_ref": None,
                "human_diff_ref": None,
            },
            "compatibility": {
                "runtime_version_range": ">=1.1.0,<2.0.0",
                "python_range": ">=3.10,<3.14",
            },
            "status": status,
        }

    return _make
