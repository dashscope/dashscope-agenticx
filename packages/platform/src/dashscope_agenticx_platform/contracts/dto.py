# -*- coding: utf-8 -*-
"""Core DTO stubs with schema round-trip (M0-B).

Field sets are consistency-tested against contracts/schemas/M0-B/*.schema.json
so Python and the single-authority schemas never drift. Nested common types
stay plain dicts here; validation against the schema happens at the boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any


@dataclass(frozen=True)
class RunContext:
    schema_version: int
    contract_id: str
    deployment_id: str
    deployment_recovery_generation: int
    tenant_id: str
    workspace_id: str
    actor_id: str
    actor_type: str
    source_client: str
    execution_identity: str | None
    delivery_profile_ref: str | None
    host_context_ref: str | None
    host_adapter_revision: str | None
    task_id: str
    run_id: str
    parent_run_id: str | None
    session_id: str
    expert_id: str
    expert_version: str
    expert_digest: str
    policy_ref: str
    policy_revision: int
    quota_ref: str
    environment_ref: str
    credential_refs: list[str]
    deadline: str

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunContext":
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown RunContext fields: {sorted(unknown)}")
        return cls(**data)


@dataclass
class ToolAction:
    schema_version: int
    contract_id: str
    scope: dict
    action_id: str
    task_id: str
    run_id: str
    tool_ref: str
    tool_version: str
    effect: str
    arguments_ref: dict
    arguments_digest: str
    state: str
    fencing_token: int
    output_state: str
    created_at: str
    updated_at: str
    batch_ref: str | None = None
    action_lineage_ref: str | None = None
    operation_id: str | None = None
    binding_ref: str | None = None
    expected_versions: dict = field(default_factory=dict)
    approval_ref: str | None = None
    idempotency: dict | None = None
    current_attempt_id: str | None = None
    dispatch_claim_ref: str | None = None
    result_ref: dict | None = None
    receipt_ref: str | None = None
    error_code: str | None = None
    budget: dict | None = None

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ToolAction":
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown ToolAction fields: {sorted(unknown)}")
        return cls(**data)
