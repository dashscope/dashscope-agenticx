# -*- coding: utf-8 -*-
"""Shared fixtures for M3-A business target tests (in-memory, no DB)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.business import OperationLedger


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def ledger() -> OperationLedger:
    return OperationLedger()
