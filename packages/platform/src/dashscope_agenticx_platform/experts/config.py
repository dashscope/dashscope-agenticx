# -*- coding: utf-8 -*-
"""E04 — expert config bidirectional editing + diff (M6, infra-independent).

Page and Git config are the SAME schema entry (plan §14 E04). This provides a
form round-trip that never drops permission-bearing fields (tool/connection
requirements, pinned skill refs, memory policy) and a categorized upgrade diff
(input/output, tool-permission, dependency, acceptance) so a production binding
upgrade shows exactly what changed. Pinning the digest in the registry keeps an
in-flight Run on its admitted version — an edit never pollutes a running Run.
"""

from __future__ import annotations

from dataclasses import dataclass

_EDITABLE = (
    "task_scope",
    "inputs_ref",
    "outputs_ref",
    "tool_requirements",
    "connection_requirements",
    "skill_refs",
    "memory_policy_ref",
    "acceptance_ref",
    "maintenance",
)
_PERMISSION_FIELDS = (
    "tool_requirements",
    "connection_requirements",
    "skill_refs",
    "memory_policy_ref",
)


def _tool_key(item) -> str:
    return item["ref"] if isinstance(item, dict) else str(item)


def to_form(definition: dict) -> dict:
    """Extract the editable config surface (identity/digest/pins excluded)."""
    return {key: definition[key] for key in _EDITABLE if key in definition}


def from_form(form: dict, base: dict) -> dict:
    """Rebuild a definition from an edited form over a base, preserving every
    identity/permission field the form does not carry."""
    rebuilt = dict(base)
    for key in _EDITABLE:
        if key in form:
            rebuilt[key] = form[key]
    return rebuilt


def round_trip(definition: dict) -> dict:
    """form -> definition round-trip; permission fields are never lost."""
    return from_form(to_form(definition), definition)


@dataclass(frozen=True)
class ConfigDiff:
    inputs_changed: bool
    outputs_changed: bool
    tools_added: tuple[str, ...]
    tools_removed: tuple[str, ...]
    connections_changed: bool
    skill_refs_changed: bool
    acceptance_changed: bool
    permission_fields_changed: bool


def config_diff(old: dict, new: dict) -> ConfigDiff:
    """Categorized upgrade diff between two expert config versions."""
    old_tools = {_tool_key(t) for t in old.get("tool_requirements", [])}
    new_tools = {_tool_key(t) for t in new.get("tool_requirements", [])}
    added = tuple(sorted(new_tools - old_tools))
    removed = tuple(sorted(old_tools - new_tools))
    connections_changed = old.get("connection_requirements") != new.get(
        "connection_requirements",
    )
    skill_refs_changed = old.get("skill_refs") != new.get("skill_refs")
    permission_changed = bool(
        added
        or removed
        or connections_changed
        or skill_refs_changed
        or old.get("memory_policy_ref") != new.get("memory_policy_ref"),
    )
    return ConfigDiff(
        inputs_changed=old.get("inputs_ref") != new.get("inputs_ref"),
        outputs_changed=old.get("outputs_ref") != new.get("outputs_ref"),
        tools_added=added,
        tools_removed=removed,
        connections_changed=connections_changed,
        skill_refs_changed=skill_refs_changed,
        acceptance_changed=old.get("acceptance_ref")
        != new.get("acceptance_ref"),
        permission_fields_changed=permission_changed,
    )


def permission_fields_preserved(original: dict, rebuilt: dict) -> bool:
    """True when every permission-bearing field survived a round-trip/edit."""
    return all(
        original.get(field) == rebuilt.get(field)
        for field in _PERMISSION_FIELDS
    )
