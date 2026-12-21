# -*- coding: utf-8 -*-
"""E04 config round-trip preserves permission fields; upgrade diff categorizes
input/output, tool-permission, dependency and acceptance changes."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import copy

from dashscope_agenticx_platform.experts import (
    config_diff,
    from_form,
    permission_fields_preserved,
    round_trip,
    to_form,
)


def test_round_trip_preserves_permission_fields(expert_published):
    rebuilt = round_trip(expert_published)
    assert permission_fields_preserved(expert_published, rebuilt)
    assert (
        rebuilt["tool_requirements"] == expert_published["tool_requirements"]
    )
    assert rebuilt["skill_refs"] == expert_published["skill_refs"]
    assert (
        rebuilt["connection_requirements"]
        == expert_published["connection_requirements"]
    )


def test_round_trip_preserves_identity(expert_published):
    rebuilt = round_trip(expert_published)
    assert rebuilt["expert_digest"] == expert_published["expert_digest"]
    assert rebuilt["execution_ref"] == expert_published["execution_ref"]
    assert rebuilt["status"] == expert_published["status"]


def test_form_edit_does_not_drop_permissions(expert_published):
    form = to_form(expert_published)
    form["task_scope"] = "Updated task range."
    rebuilt = from_form(form, expert_published)
    assert rebuilt["task_scope"] == "Updated task range."
    assert permission_fields_preserved(expert_published, rebuilt)


def test_diff_detects_tool_permission_change(expert_published):
    new = copy.deepcopy(expert_published)
    new["tool_requirements"] = [
        *expert_published["tool_requirements"],
        "tool://crm/delete",
    ]
    diff = config_diff(expert_published, new)
    assert "tool://crm/delete" in diff.tools_added
    assert diff.permission_fields_changed


def test_diff_detects_skill_dependency_change(expert_published):
    new = copy.deepcopy(expert_published)
    new["skill_refs"] = []
    diff = config_diff(expert_published, new)
    assert diff.skill_refs_changed
    assert diff.permission_fields_changed


def test_diff_detects_acceptance_and_io_change(expert_published):
    new = copy.deepcopy(expert_published)
    new["acceptance_ref"] = {"ref": "obj://acceptance/v2"}
    new["inputs_ref"] = {"ref": "obj://schemas/inputs-v2"}
    diff = config_diff(expert_published, new)
    assert diff.acceptance_changed
    assert diff.inputs_changed
    assert not diff.permission_fields_changed


def test_identical_config_no_diff(expert_published):
    diff = config_diff(expert_published, copy.deepcopy(expert_published))
    assert not diff.permission_fields_changed
    assert not diff.inputs_changed
    assert not diff.tools_added
    assert not diff.tools_removed
