# -*- coding: utf-8 -*-
"""Shared fixtures for M6 expert-management tests (infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

_FIXTURES = (
    Path(__file__).resolve().parents[2]
    / "contracts"
    / "fixtures"
    / "M0-E"
    / "ExpertDefinition"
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
def expert_published() -> dict:
    return json.loads(
        (_FIXTURES / "published-production.json").read_text("utf-8"),
    )


@pytest.fixture
def make_expert(expert_published):
    """Clone the valid published expert, overriding status/seed/identity."""

    def _make(
        expert_id: str = "expert-0001",
        version: str = "1.0.0",
        status: str = "DRAFT",
        seed: bool = False,
    ) -> dict:
        d = copy.deepcopy(expert_published)
        d["expert_id"] = expert_id
        d["expert_version"] = version
        d["status"] = status
        d["seed"] = seed
        d["execution_ref"]["expert_id"] = expert_id
        d["execution_ref"]["expert_version"] = version
        d["execution_ref"]["seed"] = seed
        d["execution_ref"]["status"] = "RESOLVED"
        return d

    return _make
