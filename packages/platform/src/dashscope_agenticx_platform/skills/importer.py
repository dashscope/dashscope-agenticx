# -*- coding: utf-8 -*-
"""S01 — legacy skill format importer (M6, infra-independent).

Adapts the existing single-file Markdown and ``skill.toml + prompt.md``
directory packages into a SkillDefinition DRAFT (Skills spec §3.1/§12,
acceptance #1). Loading semantics are preserved: an old skill without
acceptance can run in compat mode but is NEVER marked platform-verified.
Download/install/load/execute are distinct stages — the importer reads
metadata and instructions only; it never imports or executes
``tools.py``/hooks, and never inlines credentials.

The method body is returned alongside the definition so a controlled
ObjectStore (infra) can persist it; the definition carries refs + a pinned
content digest.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path

_DEFAULT_COMPATIBILITY = {
    "runtime_version_range": ">=1.1.0,<2.0.0",
    "python_range": ">=3.10,<3.14",
}


def _digest(content: str) -> str:
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ImportedSkill:
    definition: dict
    method_body: str
    compat_mode: bool
    verified: bool = False


def _draft(
    *,
    skill_id: str,
    skill_version: str,
    scope: dict,
    owner: dict,
    method_body: str,
    applicability: str,
    tool_dependencies: list,
) -> ImportedSkill:
    digest = _digest(method_body)
    tag = f"{skill_id}-{skill_version}"
    definition = {
        "schema_version": 1,
        "contract_id": "SkillDefinition",
        "scope": dict(scope),
        "skill_id": skill_id,
        "skill_version": skill_version,
        "skill_digest": digest,
        "artifact_ref": {"ref": f"obj://artifacts/{tag}", "digest": digest},
        "inputs_ref": {"ref": f"obj://schemas/{tag}-inputs"},
        "outputs_ref": {"ref": f"obj://schemas/{tag}-outputs"},
        "method_ref": {"ref": f"obj://methods/{tag}", "digest": digest},
        "applicability": applicability or f"Imported legacy skill {skill_id}.",
        "stop_conditions": [],
        "tool_dependencies": tool_dependencies,
        "connection_dependencies": [],
        "skill_dependencies": [],
        "acceptance_ref": {"ref": f"obj://acceptance/{tag}"},
        "owner": dict(owner),
        "sharing_scope": "PRIVATE",
        "provenance": {
            "source": "manual_authored",
            "source_ref": None,
            "human_diff_ref": None,
        },
        "compatibility": dict(_DEFAULT_COMPATIBILITY),
        "status": "DRAFT",
    }
    return ImportedSkill(definition, method_body, compat_mode=True)


def import_markdown(
    text: str,
    *,
    skill_id: str,
    skill_version: str,
    scope: dict,
    owner: dict,
    applicability: str | None = None,
) -> ImportedSkill:
    """Import a single-file Markdown skill (instructions only)."""
    return _draft(
        skill_id=skill_id,
        skill_version=skill_version,
        scope=scope,
        owner=owner,
        method_body=text,
        applicability=applicability or "",
        tool_dependencies=[],
    )


def import_directory(
    path: Path | str,
    *,
    scope: dict,
    owner: dict,
) -> ImportedSkill:
    """Import a ``skill.toml + prompt.md`` directory package.

    Only metadata and the prompt are read. ``tools.py``/``hooks.toml`` are
    never imported or executed here; declared tool needs become demand-only
    refs.
    """
    base = Path(path)
    meta = tomllib.loads((base / "skill.toml").read_text(encoding="utf-8"))
    body = (base / "prompt.md").read_text(encoding="utf-8")
    skill_id = meta.get("name") or base.name
    skill_version = str(meta.get("version", "0.0.0"))
    tools = [f"tool://{skill_id}/{t}" for t in meta.get("tools", [])]
    return _draft(
        skill_id=skill_id,
        skill_version=skill_version,
        scope=scope,
        owner=owner,
        method_body=body,
        applicability=meta.get("description", ""),
        tool_dependencies=tools,
    )
