# -*- coding: utf-8 -*-
"""E02/E03 — ExpertDefinition validation (M6, infra-independent).

The full expert asset composes ON TOP of the minimal frozen M0-B
ExpertExecutionRef; M2/E00a resolves the base ref read-only and M6 extends the
management lifecycle without a second resolver (plan §14 E02/E03). This checks
the cross-field invariants the schema cannot express:

* expert_digest == execution_ref.expert_digest ==
  execution_ref.artifact_ref.digest — a mismatch is REJECTED, never silently
  substituted;
* seed agrees with execution_ref.seed; seed content can NEVER be PUBLISHED;
* a PUBLISHED expert requires execution_ref.status == RESOLVED;
* skill_refs pin FIXED skill versions; inline narrative carries no secrets.

Fail-closed with reason codes, mirroring the seed resolver. No execution.
"""

from __future__ import annotations

from ..assets._schema import schema_errors
from ..assets.contribution import scan_sensitive
from ..skills.definition import DefinitionValidation


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def validate_expert_definition(definition: dict) -> DefinitionValidation:
    """Validate schema + semantic invariants; never mutate the input."""
    errors = schema_errors("ExpertDefinition", definition)
    if errors:
        return _reject("schema_invalid", errors)

    execution_ref = definition["execution_ref"]
    digest = definition["expert_digest"]
    if digest != execution_ref["expert_digest"]:
        return _reject("digest_mismatch")
    if digest != execution_ref["artifact_ref"].get("digest"):
        return _reject("artifact_digest_mismatch")
    if definition["seed"] != execution_ref.get("seed"):
        return _reject("seed_flag_mismatch")

    status = definition["status"]
    if status == "PUBLISHED":
        if definition["seed"]:
            return _reject("seed_never_published")
        if execution_ref.get("status") != "RESOLVED":
            return _reject("execution_ref_not_resolved")

    for ref in definition.get("skill_refs", []):
        if not ref.get("skill_digest", "").startswith("sha256:"):
            return _reject("skill_ref_not_pinned")

    task_scope = definition.get("task_scope")
    if isinstance(task_scope, str) and scan_sensitive(task_scope):
        return _reject("credentials_in_task_scope")

    return DefinitionValidation("VALID")
