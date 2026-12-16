# -*- coding: utf-8 -*-
"""S01 SkillDefinition validation: schema + pinned deps + provenance + no
credentials in narrative; fail-closed, input never mutated."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import copy

from dashscope_agenticx_platform.skills import validate_skill_definition


def test_valid_draft(skill_draft):
    assert validate_skill_definition(skill_draft).valid


def test_input_not_mutated(skill_draft):
    before = copy.deepcopy(skill_draft)
    validate_skill_definition(skill_draft)
    assert skill_draft == before


def test_schema_invalid_rejected(skill_draft):
    bad = dict(skill_draft)
    del bad["skill_digest"]
    result = validate_skill_definition(bad)
    assert result.status == "REJECTED"
    assert result.reason == "schema_invalid"


def test_unpinned_dependency_rejected(skill_draft):
    bad = dict(skill_draft)
    bad["skill_dependencies"] = [
        {
            "skill_id": "x",
            "skill_version": "1.0.0",
            "skill_digest": "sha256:" + "0" * 64,
        },
    ]
    bad["skill_dependencies"][0]["skill_digest"] = "main"
    # schema rejects a non-sha256 digest first.
    assert validate_skill_definition(bad).status == "REJECTED"


def test_credentials_in_narrative_rejected(skill_draft):
    bad = dict(skill_draft)
    bad["applicability"] = "call sk-abcdefghijklmnopqrstuvwx for invoices"
    result = validate_skill_definition(bad)
    assert result.reason == "credentials_in_narrative"


def test_generated_with_human_diff_rejected(skill_draft):
    bad = dict(skill_draft)
    bad["provenance"] = {
        "source": "generated",
        "source_ref": "learning://job/1",
        "human_diff_ref": "obj://diff/1",
    }
    assert validate_skill_definition(bad).status == "REJECTED"


def test_manual_curated_requires_human_diff(skill_draft):
    bad = dict(skill_draft)
    bad["provenance"] = {
        "source": "manual_curated",
        "source_ref": "learning://job/1",
        "human_diff_ref": None,
    }
    assert validate_skill_definition(bad).status == "REJECTED"


def test_manual_curated_with_diff_valid(skill_draft):
    good = dict(skill_draft)
    good["provenance"] = {
        "source": "manual_curated",
        "source_ref": "learning://job/1",
        "human_diff_ref": "obj://diff/1",
    }
    assert validate_skill_definition(good).valid
