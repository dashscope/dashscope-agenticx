# -*- coding: utf-8 -*-
"""Shared fixtures for M3-A/M3-B tool tests (in-memory, no infra)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.gateway import (
    RevocationAuthority,
    ToolGateway,
)
from dashscope_agenticx_platform.tools import (
    BackendDataGuard,
    McpCatalog,
    McpSessionManager,
    PluginLifecycle,
    PluginRegistry,
)


@pytest.fixture
def scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-1",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def other_scope() -> dict:
    return {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-1",
    }


@pytest.fixture
def authority() -> RevocationAuthority:
    return RevocationAuthority()


@pytest.fixture
def registry() -> PluginRegistry:
    return PluginRegistry()


@pytest.fixture
def lifecycle(registry) -> PluginLifecycle:
    return PluginLifecycle(registry)


@pytest.fixture
def gateway(authority) -> ToolGateway:
    return ToolGateway(authority)


@pytest.fixture
def catalog() -> McpCatalog:
    return McpCatalog()


@pytest.fixture
def sessions(authority) -> McpSessionManager:
    return McpSessionManager(authority)


@pytest.fixture
def data_guard(authority) -> BackendDataGuard:
    return BackendDataGuard(authority)


@pytest.fixture
def envelope(scope):
    def _make(**kw) -> dict:
        base = {
            "envelope_id": "env-1",
            "scope": dict(scope),
            "classification": "internal",
            "origin": "trusted_connector",
            "revocation_epoch": 0,
            "allowed_purposes": ["business"],
            "allowed_processing": ["model_input", "egress"],
            "allowed_egress_binding_refs": ["egress-1"],
            "derived_from_envelope_refs": [],
        }
        base.update(kw)
        return base

    return _make


@pytest.fixture
def model_binding(scope):
    def _make(**kw) -> dict:
        base = {
            "binding_id": "model-1",
            "egress_binding_ref": "egress-1",
            "scope": dict(scope),
            "revocation_epoch": 0,
            "allowed_classifications": ["public", "internal"],
            "allowed_purposes": ["business"],
            "required_capabilities": ["tool_calling"],
            "capability_reject": "capability_reject",
        }
        base.update(kw)
        return base

    return _make


@pytest.fixture
def egress_binding(scope):
    def _make(**kw) -> dict:
        base = {
            "binding_id": "egress-1",
            "scope": dict(scope),
            "revocation_epoch": 0,
            "allowed_destination_refs": ["dest-1"],
            "allowed_classifications": ["public", "internal"],
            "direct_send_allowed": False,
        }
        base.update(kw)
        return base

    return _make
