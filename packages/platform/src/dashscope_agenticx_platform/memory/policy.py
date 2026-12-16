# -*- coding: utf-8 -*-
"""P02 — MemoryPolicy validation (M7, infra-independent).

Retrieval/trimming/curation policy defaults are LIGHTWEIGHT (mode=METADATA,
small budgets, short time slice). This validates a MemoryPolicy against the
frozen M0-E schema plus the service rules the schema cannot express:

* per_item_budget <= total_budget;
* mode=OFF disables retrieval entirely (zero budgets/time, no sources) —
  the schema enforces this and the service guards it again;
* mandatory policy/permissions are never trimmable memory (enforced at
  retrieval: such kinds are never injected nor dropped as context).

Fail-closed REJECTED with a reason code, mirroring the M6 validators.
"""

from __future__ import annotations

from ..assets._schema import schema_errors
from ..skills.definition import DefinitionValidation


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def validate_memory_policy(policy: dict) -> DefinitionValidation:
    """Validate schema + semantic invariants; never mutate the input."""
    errors = schema_errors("MemoryPolicy", policy)
    if errors:
        return _reject("schema_invalid", errors)

    if policy["per_item_budget"] > policy["total_budget"]:
        return _reject("per_item_exceeds_total")

    if policy["mode"] == "OFF" and (
        policy["total_budget"]
        or policy["per_item_budget"]
        or policy["time_budget_ms"]
        or policy["allowed_sources"]
    ):
        return _reject("off_must_be_zero")

    return DefinitionValidation("VALID")
