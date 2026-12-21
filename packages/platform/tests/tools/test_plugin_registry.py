# -*- coding: utf-8 -*-
"""T01 immutable, scope-isolated plugin artifact registry tests (M3-A)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import hashlib

import pytest
from dashscope_agenticx_platform.tools import (
    PluginRegistry,
    TamperDetected,
    UnknownVersion,
)


def _digest(content: str) -> str:
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def _register(registry, scope, content="body-A", **kw):
    args = {
        "artifact_id": "plugin-1",
        "version": "1.0.0",
        "content": content,
        "declared_digest": _digest(content),
    }
    args.update(kw)
    return registry.register(
        scope,
        args.pop("artifact_id"),
        args.pop("version"),
        **args,
    )


def test_register_starts_draft(scope):
    record = _register(PluginRegistry(), scope)
    assert record["installation_state"] == "DRAFT"
    assert record["artifact_digest"] == _digest("body-A")


def test_declared_digest_mismatch_rejected(scope):
    registry = PluginRegistry()
    with pytest.raises(TamperDetected):
        _register(registry, scope, declared_digest="sha256:forged")


def test_same_version_new_content_rejected(scope):
    registry = PluginRegistry()
    _register(registry, scope, content="body-A")
    with pytest.raises(TamperDetected):
        _register(registry, scope, content="body-B")


def test_unknown_version_rejected(scope):
    registry = PluginRegistry()
    with pytest.raises(UnknownVersion):
        registry.get(scope, "plugin-1", "9.9.9")


def test_same_name_isolated_per_tenant(scope):
    registry = PluginRegistry()
    _register(registry, scope)
    other = dict(scope, tenant_id="t-2")
    with pytest.raises(UnknownVersion):
        registry.get(other, "plugin-1", "1.0.0")


def test_advance_installation_state(scope):
    registry = PluginRegistry()
    _register(registry, scope)
    record = registry.advance(scope, "plugin-1", "1.0.0", "ACTIVE")
    assert record["installation_state"] == "ACTIVE"
