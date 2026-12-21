# -*- coding: utf-8 -*-
"""Shared fixtures for M6 asset-governance tests (infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.assets import PublishFacts


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def evidence() -> dict:
    return {"ref": "obj://evidence/1", "digest": "sha256:" + "0" * 64}


@pytest.fixture
def publish_facts() -> PublishFacts:
    return PublishFacts(
        seed=False,
        verification_result="PASS",
        verification_evidenced=True,
        reviewer_id="reviewer-1",
        reviewer_type="human",
        reviewer_authorized=True,
        generator_id="learning-service",
        executable_tests_passed=True,
        is_new_version=True,
        overwrites_production=False,
        gray_binding=True,
        rollback_available=True,
        permission_diff_recorded=True,
        holdout_independent=True,
    )
