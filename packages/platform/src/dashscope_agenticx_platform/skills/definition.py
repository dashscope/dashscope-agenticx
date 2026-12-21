# -*- coding: utf-8 -*-
"""S01 — SkillDefinition validation (M6, infra-independent).

Skills are standalone versioned assets, not a file directory under an Expert
(plan §14, Skills spec §3). This validates a SkillDefinition against the frozen
M0-E schema and the cross-field invariants the schema cannot express:

* version content is immutable; ``skill_digest`` is pinned (never main/latest);
* skill_dependencies pin FIXED versions (id+version+digest);
* a Skill grants NO permissions and carries NO credentials — inline narrative
  (applicability/stop conditions) must hold no secrets or internal addresses;
* provenance: ``generated`` carries no human diff, ``manual_curated`` records
  one.

Fail-closed: any violation yields REJECTED with a reason code, mirroring the
M2/E00a seed resolver. No model, gateway or database driver is touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..assets._schema import schema_errors
from ..assets.contribution import scan_sensitive


@dataclass(frozen=True)
class DefinitionValidation:
    status: str  # VALID | REJECTED
    reason: str | None = None
    errors: tuple[str, ...] = field(default_factory=tuple)

    @property
    def valid(self) -> bool:
        return self.status == "VALID"


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def validate_skill_definition(definition: dict) -> DefinitionValidation:
    """Validate schema + semantic invariants; never mutate the input."""
    errors = schema_errors("SkillDefinition", definition)
    if errors:
        return _reject("schema_invalid", errors)

    for dep in definition.get("skill_dependencies", []):
        if not dep.get("skill_digest", "").startswith("sha256:"):
            return _reject("dependency_not_pinned")

    inline = " ".join(
        [definition.get("applicability", "")]
        + list(definition.get("stop_conditions", [])),
    )
    if scan_sensitive(inline):
        return _reject("credentials_in_narrative")

    provenance = definition.get("provenance", {})
    source = provenance.get("source")
    if source == "generated" and provenance.get("human_diff_ref") is not None:
        return _reject("generated_cannot_have_human_diff")
    if source == "manual_curated" and not provenance.get("human_diff_ref"):
        return _reject("manual_curated_requires_human_diff")

    return DefinitionValidation("VALID")
