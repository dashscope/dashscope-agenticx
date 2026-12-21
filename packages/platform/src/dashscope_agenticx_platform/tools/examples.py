# -*- coding: utf-8 -*-
"""Installable HTTP/MCP/code plugin examples (M3-B, spec §16).

Each example is a complete, installable PluginArtifact + ToolDefinition (and a
ConnectionBinding for HTTP/MCP) that passes the T07 lifecycle validator and the
T06 ToolGateway guard — not a returns-200 demo. The three reference business
targets (read-only query, approval-required idempotent write, reconcilable
uncertain write) live in business/targets.py (M3-A); these examples wire the
plugin/tool/connection assets a developer contributes and an admin binds.

In-memory content doubles; real build/scan/network deferred to infra.
"""

from __future__ import annotations

import hashlib


def _digest(content: str) -> str:
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def _object_ref(ref: str, content: str) -> dict:
    return {"ref": ref, "digest": _digest(content), "schema_version": 1}


def _artifact(
    scope: dict,
    *,
    artifact_id: str,
    version: str,
    content: str,
    contains_code: bool,
    tool_refs: list[str],
    connector_refs: list[str],
    requested_capabilities: list[str],
) -> dict:
    artifact = {
        "schema_version": 1,
        "contract_id": "PluginArtifact",
        "artifact_id": artifact_id,
        "version": version,
        "publisher": "pub://internal-platform",
        "package_root": f"plugins/{artifact_id}",
        "content": content,
        "digest": _digest(content),
        "signature_state": "verified",
        "signature_support": "supported",
        "trust_policy_ref": None,
        "review_ref": None,
        "validation_report_ref": None,
        "dependency_lock_ref": _object_ref(
            f"obj://{artifact_id}/lock",
            "locked-deps",
        ),
        "contains_code": contains_code,
        "build_artifact_ref": (
            _object_ref(f"obj://{artifact_id}/build", "built")
            if contains_code
            else None
        ),
        "runtime_compat": ">=1.1.0,<2",
        "requested_capabilities": requested_capabilities,
        "capability_changes": [],
        "tool_refs": tool_refs,
        "connector_refs": connector_refs,
        "owner": "owner://platform-team",
        "visibility": "private",
        "installation_state": "DRAFT",
        "registered_at": "2026-12-16T00:00:00Z",
        "scope": dict(scope),
    }
    return artifact


def _tool(
    *,
    tool_id: str,
    tool_ref: str,
    artifact_id: str,
    artifact_digest: str,
    backend_type: str,
    effect: str,
    operation_ref: str,
    connector_ref: str | None,
    requested_capabilities: list[str],
    idempotency_mode: str = "none",
    idempotency_domain: str | None = None,
    reconciliation_mode: str = "none",
    domain_operation_port_ref: str | None = None,
    execution_profile_ref: str | None = None,
    step_manifest_ref: str | None = None,
) -> dict:
    return {
        "schema_version": 1,
        "contract_id": "ToolDefinition",
        "tool_id": tool_id,
        "tool_ref": tool_ref,
        "version": "1.0.0",
        "artifact_ref": artifact_id,
        "artifact_digest": artifact_digest,
        "description": f"{backend_type} example operation {operation_ref}",
        "effect": effect,
        "backend_type": backend_type,
        "connector_ref": connector_ref,
        "domain_operation_port_ref": domain_operation_port_ref,
        "operation_ref": operation_ref,
        "parameter_schema_ref": _object_ref(
            f"obj://{tool_id}/params",
            "{}",
        ),
        "output_schema_ref": _object_ref(f"obj://{tool_id}/output", "{}"),
        "requested_capabilities": requested_capabilities,
        "resource_selector": None,
        "concurrency_safe": False,
        "concurrency_validation_ref": None,
        "approval_requirement": "policy",
        "idempotency_mode": idempotency_mode,
        "idempotency_domain": idempotency_domain,
        "reconciliation_mode": reconciliation_mode,
        "receipt_query_ref": None,
        "business_operation_ref": None,
        "reversibility": "unknown",
        "compensation_ref": None,
        "version_policy": "pinned_digest",
        "runtime_compat": ">=1.1.0,<2",
        "execution_profile_ref": execution_profile_ref,
        "step_manifest_ref": step_manifest_ref,
        "timeout_seconds": 30,
        "registered_at": "2026-12-16T00:00:00Z",
    }


def _binding(
    scope: dict,
    *,
    binding_id: str,
    tool_ref: str,
    connector_ref: str,
    plugin_digest: str,
    remote_version_policy: str,
    verified_deployment_ref: str | None,
) -> dict:
    return {
        "schema_version": 1,
        "contract_id": "ConnectionBinding",
        "scope": dict(scope),
        "binding_id": binding_id,
        "revision": 0,
        "tool_ref": tool_ref,
        "tool_version": "1.0.0",
        "connector_ref": connector_ref,
        "plugin_digest": plugin_digest,
        "endpoint_ref": f"endpoint://{binding_id}",
        "credential_ref": f"cred://{binding_id}",
        "auth_profile_ref": f"authprofile://{binding_id}",
        "auth_mode": "service_scoped",
        "delegated_identity_ref": None,
        "expected_versions": {},
        "remote_version_policy": remote_version_policy,
        "verified_deployment_ref": verified_deployment_ref,
        "allowed_operations": ["query"],
        "allowed_resource_scope": ["tickets"],
        "authorization_freshness_profile_ref": f"freshness://{binding_id}",
        "network_policy_ref": f"netpol://{binding_id}",
        "data_policy_ref": None,
        "status": "active",
        "created_at": "2026-12-16T00:00:00Z",
        "updated_at": "2026-12-16T00:00:00Z",
    }


def http_example(scope: dict) -> dict:
    """Read-only internal ticket query over HTTP/OpenAPI."""
    content = "openapi: 3.1.0\npaths:\n  /tickets/{id}:\n    get: {}\n"
    artifact = _artifact(
        scope,
        artifact_id="ticket-http",
        version="1.0.0",
        content=content,
        contains_code=False,
        tool_refs=["tool://crm/query_customer"],
        connector_refs=["connector://ticket-http"],
        requested_capabilities=["crm.read"],
    )
    tool = _tool(
        tool_id="ticket-http-query",
        tool_ref="tool://crm/query_customer",
        artifact_id="ticket-http",
        artifact_digest=artifact["digest"],
        backend_type="http_openapi",
        effect="read",
        operation_ref="GET /tickets/{id}",
        connector_ref="connector://ticket-http",
        requested_capabilities=["crm.read"],
    )
    binding = _binding(
        scope,
        binding_id="bind-ticket-http",
        tool_ref=tool["tool_ref"],
        connector_ref="connector://ticket-http",
        plugin_digest=artifact["digest"],
        remote_version_policy="mutable_contract",
        verified_deployment_ref=None,
    )
    return {"artifact": artifact, "tool": tool, "binding": binding}


def mcp_example(scope: dict) -> dict:
    """Read-only MCP catalog tool with a pinned deployment guarantee."""
    content = "mcp-server: ticket-mcp\nprotocol: 2025-06-18\n"
    artifact = _artifact(
        scope,
        artifact_id="ticket-mcp",
        version="1.0.0",
        content=content,
        contains_code=False,
        tool_refs=["tool://mcp/query_ticket"],
        connector_refs=["connector://ticket-mcp"],
        requested_capabilities=["crm.read"],
    )
    tool = _tool(
        tool_id="ticket-mcp-query",
        tool_ref="tool://mcp/query_ticket",
        artifact_id="ticket-mcp",
        artifact_digest=artifact["digest"],
        backend_type="mcp",
        effect="read",
        operation_ref="query_ticket",
        connector_ref="connector://ticket-mcp",
        requested_capabilities=["crm.read"],
    )
    binding = _binding(
        scope,
        binding_id="bind-ticket-mcp",
        tool_ref=tool["tool_ref"],
        connector_ref="connector://ticket-mcp",
        plugin_digest=artifact["digest"],
        remote_version_policy="pinned_deployment",
        verified_deployment_ref="deploy://ticket-mcp@1.0.0",
    )
    return {"artifact": artifact, "tool": tool, "binding": binding}


def code_example(scope: dict) -> dict:
    """Controlled-code fixed program with a bounded pre-authorized step."""
    content = "def summarize(args):\n    return {'count': len(args['rows'])}\n"
    artifact = _artifact(
        scope,
        artifact_id="ticket-code",
        version="1.0.0",
        content=content,
        contains_code=True,
        tool_refs=["tool://code/summarize"],
        connector_refs=["connector://ticket-code"],
        requested_capabilities=["compute.read"],
    )
    tool = _tool(
        tool_id="ticket-code-summarize",
        tool_ref="tool://code/summarize",
        artifact_id="ticket-code",
        artifact_digest=artifact["digest"],
        backend_type="controlled_code",
        effect="read",
        operation_ref="summarize",
        connector_ref="connector://ticket-code",
        requested_capabilities=["compute.read"],
        execution_profile_ref="profile://ticket-code",
        step_manifest_ref="manifest://ticket-code",
    )
    return {"artifact": artifact, "tool": tool, "binding": None}
