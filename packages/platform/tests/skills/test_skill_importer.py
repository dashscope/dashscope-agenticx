# -*- coding: utf-8 -*-
"""S01 legacy importer: Markdown + skill.toml/prompt.md -> DRAFT, compat mode,
never auto-verified, no code execution, pinned digest (#1)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.skills import (
    import_directory,
    import_markdown,
    validate_skill_definition,
)


@pytest.fixture
def owner() -> dict:
    return {
        "actor_id": "user-1",
        "actor_type": "human",
        "execution_identity": None,
    }


def test_markdown_import_is_valid_draft(scope, owner):
    imported = import_markdown(
        "# Invoice reconciliation\n\nSteps to reconcile invoices.",
        skill_id="skill-md",
        skill_version="1.0.0",
        scope=scope,
        owner=owner,
    )
    assert imported.compat_mode
    assert not imported.verified
    assert imported.definition["status"] == "DRAFT"
    assert validate_skill_definition(imported.definition).valid
    assert imported.definition["skill_digest"].startswith("sha256:")


def test_markdown_digest_is_pinned_to_content(scope, owner):
    a = import_markdown(
        "body A",
        skill_id="s",
        skill_version="1",
        scope=scope,
        owner=owner,
    )
    b = import_markdown(
        "body B",
        skill_id="s",
        skill_version="1",
        scope=scope,
        owner=owner,
    )
    assert a.definition["skill_digest"] != b.definition["skill_digest"]
    assert a.definition["method_ref"]["digest"] == a.definition["skill_digest"]


def test_directory_import_reads_metadata_and_prompt(tmp_path, scope, owner):
    (tmp_path / "skill.toml").write_text(
        'name = "skill-dir"\nversion = "2.0.0"\n'
        'description = "Directory package skill."\n'
        'tools = ["read_invoice"]\n',
        encoding="utf-8",
    )
    (tmp_path / "prompt.md").write_text(
        "# Method\n\nDo the work.",
        encoding="utf-8",
    )
    # An executable tools.py is present but must NOT be imported/executed.
    (tmp_path / "tools.py").write_text(
        "raise RuntimeError('must never execute on import')\n",
        encoding="utf-8",
    )
    imported = import_directory(tmp_path, scope=scope, owner=owner)
    assert imported.definition["skill_id"] == "skill-dir"
    assert imported.definition["skill_version"] == "2.0.0"
    assert imported.definition["tool_dependencies"] == [
        "tool://skill-dir/read_invoice",
    ]
    assert validate_skill_definition(imported.definition).valid
    assert imported.method_body == "# Method\n\nDo the work."


def test_import_sharing_scope_private(scope, owner):
    imported = import_markdown(
        "body",
        skill_id="s",
        skill_version="1",
        scope=scope,
        owner=owner,
    )
    assert imported.definition["sharing_scope"] == "PRIVATE"
