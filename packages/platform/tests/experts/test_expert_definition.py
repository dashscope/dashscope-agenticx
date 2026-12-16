# -*- coding: utf-8 -*-
"""E02/E03 ExpertDefinition validation: digest agreement, seed never published,
PUBLISHED requires RESOLVED execution_ref, pinned skill refs, fail-closed."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import copy

from dashscope_agenticx_platform.experts import validate_expert_definition


def test_valid_published_expert(expert_published):
    assert validate_expert_definition(expert_published).valid


def test_input_not_mutated(expert_published):
    before = copy.deepcopy(expert_published)
    validate_expert_definition(expert_published)
    assert expert_published == before


def test_digest_mismatch_rejected(make_expert):
    d = make_expert()
    d["expert_digest"] = "sha256:" + "f" * 64
    result = validate_expert_definition(d)
    assert result.reason == "digest_mismatch"


def test_artifact_digest_mismatch_rejected(make_expert):
    d = make_expert()
    d["execution_ref"]["artifact_ref"]["digest"] = "sha256:" + "e" * 64
    result = validate_expert_definition(d)
    assert result.reason == "artifact_digest_mismatch"


def test_seed_flag_mismatch_rejected(make_expert):
    d = make_expert(seed=False)
    d["execution_ref"]["seed"] = True
    result = validate_expert_definition(d)
    assert result.reason == "seed_flag_mismatch"


def test_published_requires_resolved_execution_ref(make_expert):
    d = make_expert(status="PUBLISHED")
    d["execution_ref"]["status"] = "SEEDED"
    result = validate_expert_definition(d)
    assert result.reason == "execution_ref_not_resolved"


def test_seed_approved_is_valid(make_expert):
    # Seed content may exist as a draft/approved reference, but is never
    # PUBLISHED.
    d = make_expert(status="APPROVED", seed=True)
    assert validate_expert_definition(d).valid


def test_seed_published_rejected_by_schema(make_expert):
    d = make_expert(status="PUBLISHED", seed=True)
    result = validate_expert_definition(d)
    assert result.status == "REJECTED"


def test_unpinned_skill_ref_rejected(make_expert):
    d = make_expert()
    d["skill_refs"] = [
        {
            "skill_id": "s",
            "skill_version": "1.0.0",
            "skill_digest": "sha256:" + "0" * 64,
        },
    ]
    d["skill_refs"][0]["skill_digest"] = "latest"
    assert validate_expert_definition(d).status == "REJECTED"


def test_credentials_in_task_scope_rejected(make_expert):
    d = make_expert()
    d["task_scope"] = "use sk-abcdefghijklmnopqrstuvwx to query CRM"
    result = validate_expert_definition(d)
    assert result.reason == "credentials_in_task_scope"
