# -*- coding: utf-8 -*-
"""T04 MCP catalog/session lifecycle + remote version policy tests (M3-B)."""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.tools import (
    McpCatalog,
    McpProtocolMismatch,
    McpSessionDenied,
    RemoteVersionPolicy,
    RemoteVersionUnproven,
)

DIGEST_A = "sha256:" + "aa" * 32
DIGEST_B = "sha256:" + "bb" * 32


def _tools():
    return [
        {
            "name": "query_ticket",
            "schema_digest": DIGEST_A,
            "read_only_hint": True,
        },
    ]


def _open(sessions, scope, **kw):
    base = {
        "session_id": "s-1",
        "scope": scope,
        "subject_id": "user-1",
        "binding_id": "bind-1",
        "transport": "http",
        "epoch": 0,
        "target_ref": "endpoint://crm",
        "network_policy_ok": True,
    }
    base.update(kw)
    return sessions.open(**base)


def test_negotiate_matches_version_and_intersects_capabilities():
    agreed = McpCatalog.negotiate(
        server_protocol_version="2025-06-18",
        client_protocol_version="2025-06-18",
        server_capabilities=["tools", "prompts"],
        client_capabilities=["tools"],
    )
    assert agreed["protocol_version"] == "2025-06-18"
    assert agreed["capabilities"] == ["tools"]


def test_negotiate_rejects_protocol_mismatch():
    with pytest.raises(McpProtocolMismatch):
        McpCatalog.negotiate(
            server_protocol_version="2025-06-18",
            client_protocol_version="2024-11-05",
            server_capabilities=["tools"],
            client_capabilities=["tools"],
        )


def test_catalog_not_auto_visible_without_authorized_binding(catalog, scope):
    catalog.register_remote_tools(
        scope,
        "srv-1",
        _tools(),
        protocol_version="2025-06-18",
    )
    assert catalog.get(scope, "srv-1", "query_ticket")["visibility"] == (
        "catalog_only"
    )
    with pytest.raises(McpSessionDenied):
        catalog.expose(
            scope,
            "srv-1",
            "query_ticket",
            binding_id="bind-1",
            authorized=False,
        )
    exposed = catalog.expose(
        scope,
        "srv-1",
        "query_ticket",
        binding_id="bind-1",
        authorized=True,
    )
    assert exposed["visibility"] == "bound"


def test_read_only_hint_never_upgrades_unknown_effect(catalog, scope):
    catalog.register_remote_tools(
        scope,
        "srv-1",
        _tools(),
        protocol_version="2025-06-18",
    )
    tool = catalog.get(scope, "srv-1", "query_ticket")
    assert tool["read_only_hint"] is True
    assert tool["effect"] == "unknown"


def test_catalog_isolated_per_scope(catalog, scope, other_scope):
    catalog.register_remote_tools(
        scope,
        "srv-1",
        _tools(),
        protocol_version="2025-06-18",
    )
    with pytest.raises(McpSessionDenied):
        catalog.get(other_scope, "srv-1", "query_ticket")


def test_remote_change_requires_revalidation_and_pins_snapshot(
    catalog,
    scope,
):
    catalog.register_remote_tools(
        scope,
        "srv-1",
        _tools(),
        protocol_version="2025-06-18",
    )
    catalog.pin_snapshot(scope, "srv-1", "run-1")
    result = catalog.notify_change(
        scope,
        "srv-1",
        "query_ticket",
        new_schema_digest=DIGEST_B,
    )
    assert result["changed"] is True
    assert result["requires_revalidation"] is True
    assert result["in_flight_snapshot_pinned"] is True


def test_http_session_rejects_user_token_passthrough(sessions, scope):
    with pytest.raises(McpSessionDenied):
        _open(sessions, scope, user_token="bearer-xyz")


def test_http_session_requires_target_and_network_policy(sessions, scope):
    with pytest.raises(McpSessionDenied):
        _open(sessions, scope, target_ref=None)
    with pytest.raises(McpSessionDenied):
        _open(sessions, scope, network_policy_ok=False)


def test_stdio_requires_controlled_environment(sessions, scope):
    with pytest.raises(McpSessionDenied):
        _open(sessions, scope, transport="controlled_stdio")
    record = _open(
        sessions,
        scope,
        transport="controlled_stdio",
        controlled_environment=True,
    )
    assert record["state"] == "OPEN"


def test_session_rejects_stale_epoch(sessions, scope, authority):
    _open(sessions, scope)
    authority.revoke(scope)
    with pytest.raises(McpSessionDenied):
        sessions.call(
            "s-1",
            scope=scope,
            subject_id="user-1",
            binding_id="bind-1",
            epoch=0,
        )


def test_session_rejects_mixed_tenant_reuse(sessions, scope, other_scope):
    _open(sessions, scope)
    with pytest.raises(McpSessionDenied):
        sessions.call(
            "s-1",
            scope=other_scope,
            subject_id="user-1",
            binding_id="bind-1",
            epoch=0,
        )


def test_session_rejects_subject_and_binding_mismatch(sessions, scope):
    _open(sessions, scope)
    with pytest.raises(McpSessionDenied):
        sessions.call(
            "s-1",
            scope=scope,
            subject_id="user-2",
            binding_id="bind-1",
            epoch=0,
        )
    with pytest.raises(McpSessionDenied):
        sessions.call(
            "s-1",
            scope=scope,
            subject_id="user-1",
            binding_id="bind-2",
            epoch=0,
        )


@pytest.mark.parametrize(
    "close",
    ["disconnect", "process_exit", "error", "auth_failure"],
)
def test_closed_session_cannot_be_reused(sessions, scope, close):
    _open(sessions, scope)
    getattr(sessions, close)("s-1")
    with pytest.raises(McpSessionDenied):
        sessions.call(
            "s-1",
            scope=scope,
            subject_id="user-1",
            binding_id="bind-1",
            epoch=0,
        )


def test_pinned_deployment_requires_verified_ref():
    with pytest.raises(RemoteVersionUnproven) as exc:
        RemoteVersionPolicy.resolve("pinned_deployment")
    assert exc.value.gap_report["status"] == "unsupported"
    profile = RemoteVersionPolicy.resolve(
        "pinned_deployment",
        verified_deployment_ref="deploy://crm@1",
    )
    assert profile["remote_behavior_fixed"] is True


def test_mutable_contract_cannot_claim_verified_deployment():
    with pytest.raises(RemoteVersionUnproven):
        RemoteVersionPolicy.resolve(
            "mutable_contract",
            verified_deployment_ref="deploy://crm@1",
        )
    profile = RemoteVersionPolicy.resolve("mutable_contract")
    assert profile["remote_behavior_fixed"] is False


def test_strict_pinning_cannot_downgrade_to_mutable():
    with pytest.raises(RemoteVersionUnproven) as exc:
        RemoteVersionPolicy.resolve("mutable_contract", strict_pinning=True)
    assert exc.value.gap_report["capability"] == "strict_pinning"
