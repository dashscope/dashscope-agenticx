# -*- coding: utf-8 -*-
"""S02 — skill dependency composition (M6, infra-independent).

Resolves the pinned dependency graph of a skill (Skills spec §4.1, acceptance
#4). Dependencies pin FIXED versions (id+version+digest); the graph is checked
for missing dependencies, version conflicts, cycles and a maximum depth, and a
dependency whose digest disagrees with the catalog is rejected. Resolution is
read-only: it never installs, executes or auto-upgrades a skill, and it never
merges author permissions (capability math lives in :mod:`capabilities`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

GetDefinition = Callable[[str, str], dict | None]


class CompositionError(ValueError):
    """A dependency graph failed a structural check."""

    def __init__(self, reason: str, detail: str | None = None) -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class PinnedSkill:
    skill_id: str
    skill_version: str
    skill_digest: str


def resolve_dependencies(
    root: dict,
    get_definition: GetDefinition,
    *,
    max_depth: int = 8,
) -> tuple[PinnedSkill, ...]:
    """Return dependencies-first pinned closure of ``root`` or raise.

    ``get_definition(skill_id, skill_version)`` is the read-only catalog lookup
    (the registry implements it). The root itself is included last.
    """
    required: dict[str, str] = {}
    ordered: list[PinnedSkill] = []
    seen: set[tuple[str, str]] = set()

    def visit(definition: dict, path: tuple[str, ...], depth: int) -> None:
        sid = definition["skill_id"]
        version = definition["skill_version"]
        digest = definition["skill_digest"]
        if sid in required and required[sid] != version:
            raise CompositionError(
                "version_conflict",
                f"{sid} requires {required[sid]} and {version}",
            )
        required[sid] = version
        if sid in path:
            raise CompositionError(
                "dependency_cycle",
                " -> ".join([*path, sid]),
            )
        if depth > max_depth:
            raise CompositionError("max_depth_exceeded", sid)
        key = (sid, version)
        if key in seen:
            return
        seen.add(key)
        for dep in definition.get("skill_dependencies", []):
            dep_id = dep["skill_id"]
            dep_version = dep["skill_version"]
            dep_def = get_definition(dep_id, dep_version)
            if dep_def is None:
                raise CompositionError(
                    "missing_dependency",
                    f"{dep_id}@{dep_version}",
                )
            if dep_def["skill_digest"] != dep["skill_digest"]:
                raise CompositionError(
                    "digest_mismatch",
                    f"{dep_id}@{dep_version}",
                )
            visit(dep_def, (*path, sid), depth + 1)
        ordered.append(PinnedSkill(sid, version, digest))

    visit(root, (), 0)
    return tuple(ordered)
