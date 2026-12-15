# -*- coding: utf-8 -*-
"""Shared fixtures for M3-A tool registry tests (in-memory, no infra)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }
