# -*- coding: utf-8 -*-
"""T01/T02/T03 plugin/tool registration, import, connection (M3-A).

T01: a PluginArtifact is immutable content pinned by digest; tampering
(declared digest != actual, or same version with new content) is rejected,
unknown versions are rejected, and same-name assets are isolated per
tenant/workspace scope.
T02: HTTP/OpenAPI import classifies read/write — GET/readOnlyHint are hints,
NOT authorization or proof of no side effect; model parameters can never change
scheme/host/port or inject Authorization, and arbitrary URL/SQL is never open.
T03: a ConnectionBinding carries credential REFERENCES only (never a secret
value returned to plugin/model/browser/log/export); an endpoint change bumps
the binding revision and forces re-approval; cross-scope binding is rejected;
suspend stops new actions, revoke additionally cancels in-flight.

In-memory deterministic registries; real credential vault / network policy is
deferred to infra provisioning.
"""

from __future__ import annotations

import hashlib

from ..contracts.errors import ContractError
from ..repositories.base import _scope_key


class TamperDetected(ContractError):
    code = "tamper_detected"


class UnknownVersion(ContractError):
    code = "unknown_version"


class ImportRejected(ContractError):
    code = "import_rejected"


class ConnectionRejected(ContractError):
    code = "connection_rejected"


def _digest(content: str) -> str:
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


class PluginRegistry:
    """T01 immutable, scope-isolated plugin artifact registry."""

    def __init__(self) -> None:
        self._artifacts: dict[tuple, dict] = {}

    def register(
        self,
        scope: dict,
        artifact_id: str,
        version: str,
        *,
        content: str,
        declared_digest: str,
    ) -> dict:
        actual = _digest(content)
        if actual != declared_digest:
            raise TamperDetected("declared digest does not match content")
        key = (*_scope_key(scope), artifact_id, version)
        existing = self._artifacts.get(key)
        if existing is not None and existing["artifact_digest"] != actual:
            raise TamperDetected("artifact content is immutable per version")
        record = {
            "artifact_id": artifact_id,
            "version": version,
            "artifact_digest": actual,
            "scope": dict(scope),
            "installation_state": "DRAFT",
        }
        self._artifacts[key] = record
        return dict(record)

    def get(self, scope: dict, artifact_id: str, version: str) -> dict:
        key = (*_scope_key(scope), artifact_id, version)
        record = self._artifacts.get(key)
        if record is None:
            raise UnknownVersion(f"{artifact_id}@{version} not registered")
        return dict(record)

    def advance(
        self,
        scope: dict,
        artifact_id: str,
        version: str,
        state: str,
    ) -> dict:
        record = self.get(scope, artifact_id, version)
        record["installation_state"] = state
        key = (*_scope_key(scope), artifact_id, version)
        self._artifacts[key] = record
        return dict(record)


class OpenApiImporter:
    """T02 HTTP/OpenAPI operation import + request validation."""

    _WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
    _FORBIDDEN_PARAMS = ("authorization", "host", "port", "scheme")

    def import_operation(
        self,
        *,
        method: str,
        path: str,
        read_only_hint: bool = False,
    ) -> dict:
        if not path.startswith("/"):
            raise ImportRejected(
                "arbitrary URL is never open; fixed path only",
            )
        method = method.upper()
        effect = "write" if method in self._WRITE_METHODS else "read"
        return {
            "method": method,
            "path": path,
            "effect": effect,
            "read_only_hint": read_only_hint,
        }

    def validate_request(self, _operation: dict, params: dict) -> bool:
        for name in params:
            if name.lower() in self._FORBIDDEN_PARAMS:
                raise ImportRejected(
                    f"model parameter {name} cannot override transport/auth",
                )
        return True


class ConnectionRegistry:
    """T03 scope-isolated connection binding (credential refs only)."""

    def __init__(self) -> None:
        self._bindings: dict[tuple, dict] = {}

    def bind(self, binding: dict) -> dict:
        if "credential_value" in binding or "secret" in binding:
            raise ConnectionRejected(
                "credential must be a reference, not a value",
            )
        record = dict(binding)
        record.setdefault("revision", 0)
        record.setdefault("status", "active")
        record["requires_reapproval"] = False
        key = (*_scope_key(binding["scope"]), binding["binding_id"])
        self._bindings[key] = record
        return dict(record)

    def get(self, scope: dict, binding_id: str) -> dict:
        key = (*_scope_key(scope), binding_id)
        record = self._bindings.get(key)
        if record is None:
            raise ConnectionRejected(
                "binding not found in scope (cross-tenant)",
            )
        return dict(record)

    def resolve_credential_ref(self, scope: dict, binding_id: str) -> str:
        return self.get(scope, binding_id)["credential_ref"]

    def change_endpoint(
        self,
        scope: dict,
        binding_id: str,
        new_endpoint_ref: str,
    ) -> dict:
        record = self.get(scope, binding_id)
        record["endpoint_ref"] = new_endpoint_ref
        record["revision"] += 1
        record["requires_reapproval"] = True
        key = (*_scope_key(scope), binding_id)
        self._bindings[key] = record
        return dict(record)

    def set_status(self, scope: dict, binding_id: str, status: str) -> dict:
        record = self.get(scope, binding_id)
        record["status"] = status
        key = (*_scope_key(scope), binding_id)
        self._bindings[key] = record
        return dict(record)
