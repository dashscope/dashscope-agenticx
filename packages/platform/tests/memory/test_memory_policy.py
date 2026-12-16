# -*- coding: utf-8 -*-
"""P02 MemoryPolicy validation: budget cross-field rule, OFF hard limits and
the frozen schema gates."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

from dashscope_agenticx_platform.memory import validate_memory_policy


def test_default_policy_valid(make_policy):
    validation = validate_memory_policy(make_policy())
    assert validation.valid
    assert not validation.errors


def test_per_item_exceeds_total(make_policy):
    policy = make_policy(total_budget=100, per_item_budget=200)
    validation = validate_memory_policy(policy)
    assert not validation.valid
    assert validation.reason == "per_item_exceeds_total"


def test_per_item_equal_total_valid(make_policy):
    assert validate_memory_policy(
        make_policy(total_budget=512, per_item_budget=512),
    ).valid


def test_off_with_budget_schema_invalid(make_policy):
    validation = validate_memory_policy(make_policy(mode="OFF"))
    assert not validation.valid
    assert validation.reason == "schema_invalid"


def test_off_zeroed_valid(make_policy):
    policy = make_policy(
        mode="OFF",
        total_budget=0,
        per_item_budget=0,
        time_budget_ms=0,
        allowed_sources=[],
    )
    assert validate_memory_policy(policy).valid


def test_unknown_mode_rejected(make_policy):
    assert not validate_memory_policy(make_policy(mode="FULL_BODY")).valid


def test_negative_budget_rejected(make_policy):
    assert not validate_memory_policy(make_policy(total_budget=-1)).valid


def test_duplicate_allowed_sources_rejected(make_policy):
    policy = make_policy(allowed_sources=["oracle://", "oracle://"])
    assert not validate_memory_policy(policy).valid


def test_version_filter_requires_both_keys(make_policy):
    policy = make_policy()
    del policy["version_filter"]["pin_digest"]
    assert not validate_memory_policy(policy).valid


def test_relevance_threshold_out_of_range(make_policy):
    assert not validate_memory_policy(
        make_policy(relevance_threshold=1.2),
    ).valid


def test_negative_revision_rejected(make_policy):
    assert not validate_memory_policy(make_policy(revision=-1)).valid


def test_validation_never_mutates_input(make_policy):
    policy = make_policy()
    snapshot = dict(policy)
    validate_memory_policy(policy)
    assert policy == snapshot
