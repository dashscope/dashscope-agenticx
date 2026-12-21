# -*- coding: utf-8 -*-
"""T04 MCP catalog/session lifecycle + remote version policy (M3-B).

Explicit protocol version + capability negotiation; a remote catalog is NOT
auto-visible to every tenant — exposure requires an authorized binding. MCP
readOnlyHint annotations are hints, never authorization. Sessions and auth
are isolated per tenant/subject/binding (no shared full-power connection); a
mixed-tenant session is rejected. Remote tool changes re-validate
schema/permission; in-flight Runs pin the catalog snapshot and revocation is
enforced separately. HTTP mode validates identity/target/network policy and
never passes an arbitrary user token through; stdio starts only in a
controlled environment (real process deferred to T10b).

remote_version_policy (M0-D, spec §8.2.1): pinned_deployment requires a
verified versioned endpoint/deployment identity; mutable_contract pins
platform metadata only. Strict/high-risk policy cannot downgrade to
mutable_contract; no proof rejects the guarantee with a GapReport.

In-memory transport double; real MCP stdio process / HTTP server deferred to
infra provisioning.
"""

from __future__ import annotations

from ..contracts.errors import ContractError
from ..gateway import RevocationAuthority
from ..repositories.base import _scope_key


class McpProtocolMismatch(ContractError):
    code = "mcp_protocol_mismatch"


class McpSessionDenied(ContractError):
    code = "mcp_session_denied"


class RemoteVersionUnproven(ContractError):
    """The remote-implementation guarantee cannot be proven; carries a gap."""

    code = "remote_version_unproven"

    def __init__(self, message: str, *, gap_report: dict) -> None:
        super().__init__(message)
        self.gap_report = gap_report


def _gap(capability: str, reason: str) -> dict:
    return {
        "capability": capability,
        "status": "unsupported",
        "reason": reason,
        "mode_restriction": "read_only_or_suggestion",
    }


class RemoteVersionPolicy:
    """pinned_deployment vs mutable_contract guarantee (spec §8.2.1)."""

    @staticmethod
    def resolve(
        remote_version_policy: str,
        *,
        verified_deployment_ref: str | None = None,
        strict_pinning: bool = False,
    ) -> dict:
        if remote_version_policy == "pinned_deployment":
            if not verified_deployment_ref:
                raise RemoteVersionUnproven(
                    "pinned_deployment needs a verified deployment identity",
                    gap_report=_gap(
                        "pinned_deployment",
                        "no verified versioned endpoint/deployment ref",
                    ),
                )
            return {
                "remote_version_policy": "pinned_deployment",
                "verified_deployment_ref": verified_deployment_ref,
                "remote_behavior_fixed": True,
            }
        if remote_version_policy == "mutable_contract":
            if verified_deployment_ref:
                raise RemoteVersionUnproven(
                    "mutable_contract must not claim a verified deployment",
                    gap_report=_gap(
                        "mutable_contract",
                        "local schema snapshot conflated with remote impl",
                    ),
                )
            if strict_pinning:
                raise RemoteVersionUnproven(
                    "strict/high-risk policy cannot downgrade to mutable",
                    gap_report=_gap(
                        "strict_pinning",
                        "mutable_contract cannot prove fixed remote impl",
                    ),
                )
            return {
                "remote_version_policy": "mutable_contract",
                "verified_deployment_ref": None,
                "remote_behavior_fixed": False,
            }
        raise RemoteVersionUnproven(
            f"unknown remote_version_policy {remote_version_policy}",
            gap_report=_gap("remote_version_policy", "unknown policy"),
        )


class McpCatalog:
    """Negotiated, scope-isolated MCP catalog (not auto-visible)."""

    def __init__(self) -> None:
        self._tools: dict[tuple, dict] = {}
        self._snapshots: dict[tuple, str] = {}

    @staticmethod
    def negotiate(
        *,
        server_protocol_version: str,
        client_protocol_version: str,
        server_capabilities: list[str],
        client_capabilities: list[str],
    ) -> dict:
        if server_protocol_version != client_protocol_version:
            raise McpProtocolMismatch(
                "explicit protocol version must match exactly",
            )
        agreed = sorted(
            set(server_capabilities) & set(client_capabilities),
        )
        return {
            "protocol_version": server_protocol_version,
            "capabilities": agreed,
        }

    def register_remote_tools(
        self,
        scope: dict,
        server_id: str,
        tools: list[dict],
        *,
        protocol_version: str,
    ) -> list[dict]:
        registered = []
        for tool in tools:
            # readOnlyHint is a hint, never authorization: an unreviewed
            # remote tool stays effect=unknown (never auto-read).
            effect = tool.get("effect", "unknown")
            if tool.get("read_only_hint") and effect == "unknown":
                effect = "unknown"
            key = (*_scope_key(scope), server_id, tool["name"])
            record = {
                "server_id": server_id,
                "name": tool["name"],
                "schema_digest": tool["schema_digest"],
                "effect": effect,
                "read_only_hint": bool(tool.get("read_only_hint")),
                "protocol_version": protocol_version,
                "visibility": "catalog_only",
                "requires_revalidation": False,
            }
            self._tools[key] = record
            registered.append(dict(record))
        return registered

    def expose(
        self,
        scope: dict,
        server_id: str,
        tool_name: str,
        *,
        binding_id: str,
        authorized: bool,
    ) -> dict:
        key = (*_scope_key(scope), server_id, tool_name)
        record = self._tools.get(key)
        if record is None:
            raise McpSessionDenied("remote tool not in this scope's catalog")
        if not authorized:
            raise McpSessionDenied(
                "catalog is not auto-visible; binding must be authorized",
            )
        record = dict(record)
        record["visibility"] = "bound"
        record["binding_id"] = binding_id
        self._tools[key] = record
        return dict(record)

    def pin_snapshot(self, scope: dict, server_id: str, run_id: str) -> str:
        digest = "|".join(
            sorted(
                rec["schema_digest"]
                for key, rec in self._tools.items()
                if key[:3] == _scope_key(scope) and key[3] == server_id
            ),
        )
        snap_key = (*_scope_key(scope), server_id, run_id)
        self._snapshots[snap_key] = digest
        return digest

    def notify_change(
        self,
        scope: dict,
        server_id: str,
        tool_name: str,
        *,
        new_schema_digest: str,
    ) -> dict:
        key = (*_scope_key(scope), server_id, tool_name)
        record = self._tools.get(key)
        if record is None:
            raise McpSessionDenied("remote tool not in this scope's catalog")
        changed = record["schema_digest"] != new_schema_digest
        record = dict(record)
        record["schema_digest"] = new_schema_digest
        # A change signal is not proof of no-change; new admission must
        # re-validate schema/permission. In-flight Runs keep their snapshot.
        record["requires_revalidation"] = changed
        self._tools[key] = record
        return {
            "changed": changed,
            "requires_revalidation": changed,
            "in_flight_snapshot_pinned": bool(self._snapshots),
        }

    def get(self, scope: dict, server_id: str, tool_name: str) -> dict:
        key = (*_scope_key(scope), server_id, tool_name)
        record = self._tools.get(key)
        if record is None:
            raise McpSessionDenied("remote tool not in this scope's catalog")
        return dict(record)


class McpSessionManager:
    """Per tenant/subject/binding isolated MCP sessions (no shared conn)."""

    _TRANSPORTS = ("http", "controlled_stdio")

    def __init__(self, authority: RevocationAuthority) -> None:
        self._authority = authority
        self._sessions: dict[str, dict] = {}

    def open(
        self,
        *,
        session_id: str,
        scope: dict,
        subject_id: str,
        binding_id: str,
        transport: str,
        epoch: int,
        target_ref: str | None = None,
        network_policy_ok: bool = True,
        user_token: str | None = None,
        controlled_environment: bool = False,
    ) -> dict:
        if transport not in self._TRANSPORTS:
            raise McpSessionDenied(f"unsupported transport {transport}")
        if not self._authority.is_current(scope, epoch):
            raise McpSessionDenied("stale revocation epoch; fail closed")
        if transport == "http":
            if user_token is not None:
                raise McpSessionDenied(
                    "arbitrary user token passthrough is forbidden",
                )
            if not target_ref or not network_policy_ok:
                raise McpSessionDenied(
                    "HTTP mode must validate target + network policy",
                )
        if transport == "controlled_stdio" and not controlled_environment:
            raise McpSessionDenied(
                "stdio starts only in a controlled environment",
            )
        record = {
            "session_id": session_id,
            "scope": dict(scope),
            "subject_id": subject_id,
            "binding_id": binding_id,
            "transport": transport,
            "state": "OPEN",
        }
        self._sessions[session_id] = record
        return dict(record)

    def _live(self, session_id: str) -> dict:
        record = self._sessions.get(session_id)
        if record is None or record["state"] != "OPEN":
            raise McpSessionDenied("session not open (closed/exit/error)")
        return record

    def call(
        self,
        session_id: str,
        *,
        scope: dict,
        subject_id: str,
        binding_id: str,
        epoch: int,
    ) -> dict:
        record = self._live(session_id)
        if _scope_key(record["scope"]) != _scope_key(scope):
            raise McpSessionDenied("mixed-tenant session reuse rejected")
        if record["subject_id"] != subject_id:
            raise McpSessionDenied("session subject mismatch")
        if record["binding_id"] != binding_id:
            raise McpSessionDenied("session binding mismatch")
        if not self._authority.is_current(scope, epoch):
            raise McpSessionDenied("stale revocation epoch; fail closed")
        return {"session_id": session_id, "ok": True}

    def _close(self, session_id: str, state: str) -> dict:
        record = self._sessions.get(session_id)
        if record is None:
            raise McpSessionDenied("unknown session")
        record = dict(record)
        record["state"] = state
        self._sessions[session_id] = record
        return dict(record)

    def disconnect(self, session_id: str) -> dict:
        return self._close(session_id, "DISCONNECTED")

    def process_exit(self, session_id: str) -> dict:
        return self._close(session_id, "PROCESS_EXITED")

    def error(self, session_id: str) -> dict:
        return self._close(session_id, "ERROR")

    def auth_failure(self, session_id: str) -> dict:
        return self._close(session_id, "AUTH_FAILED")
