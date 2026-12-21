# -*- coding: utf-8 -*-
"""M8 API-A common DTOs (infra-independent, frozen-contract driven).

Every shape mirrors the FROZEN common core ``$defs`` (ErrorModel,
IdempotencyKey, ActorRef, Scope) or the M0-D ``Pagination`` descriptor;
field sets are consistency-tested against the schemas so Python never
drifts into a second hand-written model.

``execution_state`` is summary-level public state. Diagnostic/learning
content and reconciliation detail are DIFFERENT authorizations: they are
withheld unless the principal holds the independent capability, and a
record whose verification is UNVERIFIED is never rendered as success.

No HTTP server, browser bundle or database driver is imported here.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, fields
from typing import Any

from ..assets._schema import contract_validator
from ..contracts.errors import ContractError
from ..skills.definition import DefinitionValidation

EXECUTION_STATES = frozenset(
    {
        "NOT_EXECUTED",
        "EXECUTING",
        "EXECUTED",
        "ACCEPTED",
        "FAILED",
        "BLOCKED_BY_AUTH",
    },
)
VERIFICATION_STATES = frozenset({"PASS", "FAIL", "UNVERIFIED"})
USAGE_STATES = frozenset({"known", "unknown", "pending"})
SUCCESS_EXECUTION_STATES = frozenset({"EXECUTED", "ACCEPTED"})

# Independent capabilities (frozen AuthorizationMatrix enum) gating content
# that summary access never implies.
DIAGNOSTIC_CAPABILITY = "investigation"
LEARNING_CAPABILITY = "body_read"
RECONCILIATION_CAPABILITY = "reconciliation_read"


class WebRejected(ContractError):
    """A Web/BFF contract rule failed (fail-closed, non-sensitive reason)."""

    code = "web_rejected"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def content_digest(payload: Any) -> str:
    """Canonical sha256 digest of a JSON payload (approval/submit binding)."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def core_def_schema(def_name: str) -> dict:
    """Frozen common ``$defs`` entry as a self-contained schema (no copy)."""
    core = contract_validator("core", batch="common").schema
    return {"$ref": f"#/$defs/{def_name}", "$defs": core["$defs"]}


def core_def_properties(def_name: str) -> set[str]:
    """Property names of a frozen common ``$defs`` entry."""
    core = contract_validator("core", batch="common").schema
    return set(core["$defs"][def_name]["properties"])


def core_def_errors(def_name: str, instance: dict) -> list[str]:
    """Schema violations of an instance against a frozen common ``$def``."""
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(core_def_schema(def_name))
    return [e.message for e in validator.iter_errors(instance)]


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def _unknown_fields(cls: Any, data: dict) -> list[str]:
    known = {f.name for f in fields(cls)}
    return sorted(set(data) - known)


@dataclass(frozen=True)
class Scope:
    """Tenant/workspace isolation scope (common core ``Scope``)."""

    deployment_id: str
    tenant_id: str
    workspace_id: str

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Scope":
        unknown = _unknown_fields(cls, data)
        if unknown:
            raise WebRejected("unknown_scope_fields")
        errors = core_def_errors("Scope", data)
        if errors:
            raise WebRejected("scope_invalid")
        return cls(**data)

    def key(self) -> tuple[str, str, str]:
        return (self.deployment_id, self.tenant_id, self.workspace_id)


@dataclass(frozen=True)
class ActorRef:
    """Authenticated initiator (common core ``ActorRef``).

    ``execution_identity`` is recorded separately and never steals the
    initiator attribution.
    """

    actor_id: str
    actor_type: str
    execution_identity: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ActorRef":
        if _unknown_fields(cls, data):
            raise WebRejected("unknown_actor_fields")
        if core_def_errors("ActorRef", data):
            raise WebRejected("actor_ref_invalid")
        return cls(**data)


@dataclass(frozen=True)
class ErrorModel:
    """Unified API error (common core ``ErrorModel``), never per-interface.

    ``message`` is non-sensitive: no body content, tokens or cross-tenant
    details. ``details_ref`` is a reference whose access is authorized
    separately; it is never inlined here.
    """

    code: str
    http_status: int
    message: str
    retryable: bool
    correlation_id: str
    retry_after_seconds: int | None = None
    details_ref: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ErrorModel":
        if _unknown_fields(cls, data):
            raise WebRejected("unknown_error_fields")
        if core_def_errors("ErrorModel", data):
            raise WebRejected("error_model_invalid")
        return cls(**data)


@dataclass(frozen=True)
class IdempotencyKey:
    """Caller-generated, domain-scoped key (common core ``IdempotencyKey``).

    ``expires_at`` is OPTIONAL in the frozen schema and never null: when it
    is absent the key is bounded by the interface's declared TTL, so
    ``to_dict`` omits it rather than emitting an invalid null.
    """

    key: str
    domain: str
    payload_digest: str
    expires_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out = {f.name: getattr(self, f.name) for f in fields(self)}
        if out["expires_at"] is None:
            out.pop("expires_at")
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IdempotencyKey":
        if _unknown_fields(cls, data):
            raise WebRejected("unknown_idempotency_fields")
        if core_def_errors("IdempotencyKey", data):
            raise WebRejected("idempotency_key_invalid")
        return cls(**data)


@dataclass(frozen=True)
class CursorPage:
    """One cursor page of a list response.

    ``has_more``/``next_cursor`` are the only continuation promise: no exact
    global total and no global total order across streams is claimed.
    """

    items: tuple[dict, ...]
    next_cursor: str | None
    has_more: bool
    page_size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [dict(i) for i in self.items],
            "next_cursor": self.next_cursor,
            "has_more": self.has_more,
            "page_size": self.page_size,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CursorPage":
        if _unknown_fields(cls, data):
            raise WebRejected("unknown_page_fields")
        if data["page_size"] < 1:
            raise WebRejected("page_size_invalid")
        if data["has_more"] and not data["next_cursor"]:
            raise WebRejected("has_more_without_cursor")
        if not data["has_more"] and data["next_cursor"]:
            raise WebRejected("cursor_without_has_more")
        return cls(
            items=tuple(dict(i) for i in data["items"]),
            next_cursor=data["next_cursor"],
            has_more=data["has_more"],
            page_size=data["page_size"],
        )


def validate_page_request(
    pagination: dict,
    request: dict,
) -> DefinitionValidation:
    """Validate a page request against the FROZEN Pagination descriptor.

    Only declared sort fields/directions and filter fields/operators are
    accepted; ``max_page_size`` is a hard bound and a cursor is only legal
    when the interface declares ``cursor_based``.
    """
    allowed = {"cursor", "page_size", "sort", "filters"}
    unknown = sorted(set(request) - allowed)
    if unknown:
        return _reject("unknown_page_field", unknown)
    if not pagination.get("cursor_based") and request.get("cursor"):
        return _reject("cursor_not_declared")
    size = request.get("page_size", pagination["max_page_size"])
    if not isinstance(size, int) or isinstance(size, bool):
        return _reject("page_size_invalid")
    if size < 1 or size > pagination["max_page_size"]:
        return _reject("page_size_out_of_range")
    declared_sort = {
        (s["field"], s["direction"]) for s in pagination.get("sort", [])
    }
    for sort in request.get("sort", []):
        if (sort.get("field"), sort.get("direction")) not in declared_sort:
            return _reject("sort_not_declared")
    declared_filters = {
        f["field"]: set(f["operators"]) for f in pagination.get("filters", [])
    }
    for flt in request.get("filters", []):
        field_name = flt.get("field")
        operators = declared_filters.get(field_name)
        if operators is None or flt.get("operator") not in operators:
            return _reject("filter_not_declared")
    return DefinitionValidation("VALID")


@dataclass(frozen=True)
class PublicState:
    """Public record state: execution summary vs gated diagnostic content.

    ``execution_state``/``verification``/``usage_state`` are summary fields.
    ``diagnostic_ref``, ``learning_ref`` and ``reconciliation_ref`` point at
    content authorized INDEPENDENTLY; they are withheld (not inlined) when
    the principal lacks the capability. Unknown usage / 暂记 (pending) /
    reconciliation responsibility are surfaced, never hidden.
    """

    record_id: str
    execution_state: str
    verification: str
    usage_state: str
    diagnostic_ref: str | None = None
    learning_ref: str | None = None
    reconciliation_ref: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PublicState":
        if _unknown_fields(cls, data):
            raise WebRejected("unknown_public_state_fields")
        state = cls(**data)
        if state.execution_state not in EXECUTION_STATES:
            raise WebRejected("invalid_execution_state")
        if state.verification not in VERIFICATION_STATES:
            raise WebRejected("invalid_verification_state")
        if state.usage_state not in USAGE_STATES:
            raise WebRejected("invalid_usage_state")
        return state

    @property
    def success(self) -> bool:
        """UNVERIFIED (or FAIL) is NEVER success, whatever execution says."""
        return (
            self.execution_state in SUCCESS_EXECUTION_STATES
            and self.verification == "PASS"
        )

    def visible(self, capabilities: frozenset[str]) -> dict[str, Any]:
        """Render only what this principal is authorized to see."""
        out: dict[str, Any] = {
            "record_id": self.record_id,
            "execution_state": self.execution_state,
            "verification": self.verification,
            "usage_state": self.usage_state,
            "success": self.success,
            "withheld": [],
        }
        gated = (
            ("diagnostic", self.diagnostic_ref, DIAGNOSTIC_CAPABILITY),
            ("learning", self.learning_ref, LEARNING_CAPABILITY),
            (
                "reconciliation",
                self.reconciliation_ref,
                RECONCILIATION_CAPABILITY,
            ),
        )
        for kind, ref, capability in gated:
            if ref is None:
                continue
            if capability in capabilities:
                out[f"{kind}_ref"] = ref
            else:
                out["withheld"].append(kind)
        return out
