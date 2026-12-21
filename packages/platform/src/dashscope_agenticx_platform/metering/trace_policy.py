# -*- coding: utf-8 -*-
"""M5-B U06 trace content policy + U09 data policies (infra-independent).

U06: trace metadata never carries body/credentials or other sensitive fields
(tool arguments, SQL, URL, path, error text are not laundered into "metadata");
content is referenced by ObjectRef, never inline; cross-tenant export is
rejected; the in-memory buffer is bounded and evicts oldest entries.

U09: four data policies (off / metadata / referenced / diagnostic). Even when
diagnostic Trace is OFF the required execution_state is still recorded —
metering and security audit never disappear because tracing was disabled.
Refusing content persistence never claims the content is recoverable, and
revoked content can never be restored through derived memory or replayed on
export. Recovery content access needs separate authorization, never automatic.

In-memory policy logic; real ObjectStore retention/delete and SLS export are
deferred to infra provisioning.
"""

from __future__ import annotations

from ..contracts.errors import ContractError
from ..repositories.base import _scope_key

_POLICIES = ("off", "metadata", "referenced", "diagnostic")
_CONTENT_POLICIES = ("referenced", "diagnostic")
_SENSITIVE_FIELDS = frozenset(
    {
        "body",
        "content",
        "credential",
        "credentials",
        "secret",
        "password",
        "token",
        "api_key",
        "sql",
        "url",
        "path",
        "error_text",
        "arguments",
        "tool_arguments",
    },
)


class TracePolicyViolation(ContractError):
    code = "trace_policy_violation"


class TraceBuffer:
    """Bounded in-memory trace buffer; evicts oldest beyond capacity."""

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise TracePolicyViolation(
                "trace buffer capacity must be positive",
            )
        self._capacity = capacity
        self._entries: list[dict] = []

    def append(self, entry: dict) -> None:
        self._entries.append(dict(entry))
        if len(self._entries) > self._capacity:
            self._entries.pop(0)

    def entries(self) -> list[dict]:
        return [dict(e) for e in self._entries]

    def __len__(self) -> int:
        return len(self._entries)


class TracePolicy:
    """Content/retention/export gate over one scope's diagnostic trace."""

    def __init__(
        self,
        policy: str,
        *,
        scope: dict,
        buffer_capacity: int = 1000,
    ) -> None:
        if policy not in _POLICIES:
            raise TracePolicyViolation(f"unknown trace data policy {policy}")
        self._policy = policy
        self._scope = dict(scope)
        self._buffer = TraceBuffer(buffer_capacity)
        self._revoked: set[str] = set()

    @property
    def policy(self) -> str:
        return self._policy

    def record(
        self,
        *,
        event_type: str,
        metadata: dict,
        execution_state: str | None,
        body_ref: str | None = None,
        scope: dict | None = None,
    ) -> dict:
        # execution_state is required even when diagnostic Trace is OFF.
        if execution_state is None:
            raise TracePolicyViolation(
                "execution_state is required even when trace is off",
            )
        target = scope or self._scope
        if _scope_key(target) != _scope_key(self._scope):
            raise TracePolicyViolation("cross-tenant trace record rejected")
        sensitive = [k for k in metadata if k in _SENSITIVE_FIELDS]
        if sensitive:
            raise TracePolicyViolation(
                f"metadata cannot carry sensitive fields {sorted(sensitive)}",
            )
        if self._policy == "off":
            return {
                "recorded": False,
                "execution_state": execution_state,
                "reason": "trace_off",
            }
        if self._policy == "metadata" and body_ref is not None:
            raise TracePolicyViolation(
                "metadata policy stores no content reference",
            )
        entry = {
            "event_type": event_type,
            "metadata": dict(metadata),
            "execution_state": execution_state,
            "body_ref": body_ref,
            "scope": dict(self._scope),
        }
        self._buffer.append(entry)
        return {
            "recorded": True,
            "execution_state": execution_state,
            "entry": entry,
        }

    def export(self, *, requesting_scope: dict) -> list[dict]:
        if _scope_key(requesting_scope) != _scope_key(self._scope):
            raise TracePolicyViolation("cross-tenant trace export rejected")
        # Revoked bodies are never replayed on export.
        return [
            e
            for e in self._buffer.entries()
            if e["body_ref"] not in self._revoked
        ]

    def revoke(self, body_ref: str) -> None:
        self._revoked.add(body_ref)

    def can_recover_content(self) -> bool:
        # Refusing persistence (off/metadata) never claims recoverable content.
        return self._policy in _CONTENT_POLICIES

    def authorize_recovery_content(
        self,
        *,
        body_ref: str,
        authorized_by: str,
    ) -> bool:
        if not authorized_by:
            raise TracePolicyViolation(
                "recovery content access needs an authorizer",
            )
        if body_ref in self._revoked:
            raise TracePolicyViolation(
                "revoked content cannot be recovered via derived memory",
            )
        if not self.can_recover_content():
            raise TracePolicyViolation(
                "policy refused persistence; content is not recoverable",
            )
        return True
