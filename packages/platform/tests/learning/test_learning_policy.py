# -*- coding: utf-8 -*-
"""S05 LearningPolicy validation: schema + service invariants."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.assets._schema import schema_errors
from dashscope_agenticx_platform.learning import (
    LearningRejected,
    require_model_allowed,
    validate_learning_policy,
)


def test_factory_policy_schema_valid(make_policy):
    assert schema_errors("LearningPolicy", make_policy()) == []


def test_valid_policy_passes(make_policy):
    assert validate_learning_policy(make_policy()).valid


def test_schema_invalid_rejected(make_policy):
    result = validate_learning_policy(make_policy(priority="BOGUS"))
    assert not result.valid
    assert result.reason == "schema_invalid"


def test_disabled_policy_empty_lists(make_policy):
    pol = make_policy(
        enabled=False,
        triggers=[],
        allowed_task_kinds=[],
        allowed_candidate_types=[],
        allowed_sources=[],
    )
    assert schema_errors("LearningPolicy", pol) == []
    assert validate_learning_policy(pol).valid


def test_disabled_with_nonempty_lists_schema_invalid(make_policy):
    pol = make_policy(enabled=False, allowed_task_kinds=["business"])
    assert schema_errors("LearningPolicy", pol)
    assert not validate_learning_policy(pol).valid


def test_root_business_only_kinds(make_policy):
    pol = make_policy(allowed_task_kinds=["business", "diagnostic"])
    assert schema_errors("LearningPolicy", pol)


def test_business_content_requires_authorized_level(make_policy):
    pol = make_policy(
        min_evidence="BUSINESS_CONTENT_REQUIRED",
        allowed_content_level="METADATA",
    )
    assert schema_errors("LearningPolicy", pol)


def test_enabled_root_business_must_be_low(make_policy):
    pol = make_policy(priority="NORMAL")
    assert schema_errors("LearningPolicy", pol)
    assert not validate_learning_policy(pol).valid


def test_created_after_updated_rejected(make_policy):
    pol = make_policy(
        created_at="2026-02-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )
    result = validate_learning_policy(pol)
    assert not result.valid
    assert result.reason == "created_after_updated"


def test_learning_budget_never_business_quota(make_policy):
    result = validate_learning_policy(
        make_policy(),
        business_quota_ref="quota-learning-1",
    )
    assert not result.valid
    assert result.reason == "learning_budget_is_business_quota"


def test_learning_budget_distinct_from_business(make_policy):
    result = validate_learning_policy(
        make_policy(),
        business_quota_ref="quota-business-1",
    )
    assert result.valid


def test_learning_scope_wider_than_scope_rejected(make_policy, scope):
    wider = {**scope, "tenant_id": "t-other"}
    result = validate_learning_policy(make_policy(learning_scope=wider))
    assert not result.valid
    assert result.reason == "learning_scope_wider_than_scope"


def test_publication_scope_exceeds_authorization(make_policy):
    result = validate_learning_policy(
        make_policy(publication_scope="TENANT"),
        authorization_scope="WORKSPACE",
    )
    assert not result.valid
    assert result.reason == "publication_scope_exceeds_authorization"


def test_publication_scope_within_authorization(make_policy):
    result = validate_learning_policy(
        make_policy(publication_scope="WORKSPACE"),
        authorization_scope="TENANT",
    )
    assert result.valid


def test_export_authorized_only_requires_record(make_policy):
    result = validate_learning_policy(
        make_policy(export_policy="AUTHORIZED_ONLY"),
    )
    assert not result.valid
    assert result.reason == "export_requires_authorization"


def test_export_authorized_only_with_record(make_policy):
    result = validate_learning_policy(
        make_policy(export_policy="AUTHORIZED_ONLY"),
        export_authorization_ref="auth://export/1",
    )
    assert result.valid


def test_empty_allowed_models_no_generation(make_policy):
    pol = make_policy(allowed_models=[])
    with pytest.raises(LearningRejected) as exc:
        require_model_allowed(pol, "model-a")
    assert exc.value.reason == "model_not_allowed"


def test_model_not_in_allow_list(make_policy):
    with pytest.raises(LearningRejected):
        require_model_allowed(make_policy(), "model-x")


def test_allowed_model_passes(make_policy):
    require_model_allowed(make_policy(), "model-a")
