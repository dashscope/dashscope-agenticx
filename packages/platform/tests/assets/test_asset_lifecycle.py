# -*- coding: utf-8 -*-
"""E05/S04 lifecycle: frozen Candidate transitions + publish preconditions,
no self-approval, seed never published, rollback preserves in-flight
versions."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

from dataclasses import replace

import pytest

from dashscope_agenticx_platform.assets import (
    AssetLifecycle,
    PublishRejected,
    guard_publish,
    guard_revoke,
    plan_rollback,
)
from dashscope_agenticx_platform.contracts.errors import IllegalTransition


def test_legal_review_chain():
    lc = AssetLifecycle()
    assert (
        lc.transition("DRAFT", "submit_validation", "VALIDATING")
        == "VALIDATING"
    )
    assert (
        lc.transition("VALIDATING", "validation_passed", "REVIEW") == "REVIEW"
    )
    assert lc.transition("REVIEW", "human_approve", "APPROVED") == "APPROVED"
    assert lc.transition("APPROVED", "publish", "PUBLISHED") == "PUBLISHED"
    assert lc.transition("PUBLISHED", "revoke", "REVOKED") == "REVOKED"


def test_no_auto_promotion_draft_to_published():
    lc = AssetLifecycle()
    with pytest.raises(IllegalTransition):
        lc.transition("DRAFT", "publish", "PUBLISHED")


def test_terminal_rejected_cannot_reverse():
    lc = AssetLifecycle()
    with pytest.raises(IllegalTransition):
        lc.transition("REJECTED", "human_approve", "APPROVED")
    assert lc.is_terminal("REJECTED")


def test_revoked_never_republished():
    lc = AssetLifecycle()
    with pytest.raises(IllegalTransition):
        lc.transition("REVOKED", "publish", "PUBLISHED")


def test_valid_publish_facts_pass(publish_facts):
    guard_publish(publish_facts)  # no raise


@pytest.mark.parametrize(
    "override,reason",
    [
        ({"seed": True}, "seed_never_published"),
        ({"verification_result": "UNVERIFIED"}, "acceptance_not_verified"),
        ({"verification_evidenced": False}, "acceptance_not_verified"),
        ({"holdout_independent": False}, "holdout_contaminated"),
        ({"permission_diff_recorded": False}, "permission_diff_required"),
        ({"reviewer_authorized": False}, "reviewer_unauthorized"),
        ({"reviewer_type": "service"}, "reviewer_unauthorized"),
        ({"reviewer_id": "learning-service"}, "no_self_approval"),
        ({"executable_tests_passed": False}, "executable_tests_failed"),
        ({"is_new_version": False}, "must_be_new_version"),
        ({"overwrites_production": True}, "must_be_new_version"),
        ({"gray_binding": False}, "gray_binding_required"),
        ({"rollback_available": False}, "rollback_required"),
    ],
)
def test_publish_preconditions(publish_facts, override, reason):
    with pytest.raises(PublishRejected) as exc:
        guard_publish(replace(publish_facts, **override))
    assert exc.value.reason == reason


def test_rollback_preserves_in_flight_versions():
    plan = plan_rollback("2.0.0", "1.0.0", ("2.0.0",))
    assert plan.new_binding_version == "1.0.0"
    assert plan.in_flight_versions == ("2.0.0",)
    assert plan.in_flight_unchanged


def test_rollback_to_current_rejected():
    with pytest.raises(PublishRejected) as exc:
        plan_rollback("1.0.0", "1.0.0", ())
    assert exc.value.reason == "rollback_target_is_current"


def test_revoke_requires_reason():
    with pytest.raises(PublishRejected) as exc:
        guard_revoke(None)
    assert exc.value.reason == "revocation_reason_required"
    guard_revoke("source withdrawn")
