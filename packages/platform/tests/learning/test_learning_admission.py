# -*- coding: utf-8 -*-
"""S11 admission single-source-of-truth + anti-recursion + dedup_key."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.learning import (
    LearningRejected,
    decide_admission,
    dedup_key,
    task_kinds,
)
from dashscope_agenticx_platform.learning.trigger import TriggerLedger

_NON_BUSINESS = (
    "expert_evaluation",
    "skill_learning",
    "diagnostic",
    "maintenance",
    "security_analysis",
)


def _auto(**overrides) -> tuple[str, str | None]:
    base = {
        "source_task_kind": "business",
        "is_root_task": True,
        "is_child_run": False,
        "policy_enabled": True,
        "source_origin_trusted": True,
    }
    base.update(overrides)
    return decide_admission(**base)


def test_root_business_auto_allowed():
    assert _auto() == ("AUTO_ALLOWED", None)


def test_frozen_kind_enum_single_sourced():
    assert task_kinds() == frozenset(
        {
            "business",
            "expert_evaluation",
            "skill_learning",
            "diagnostic",
            "maintenance",
            "security_analysis",
        },
    )


@pytest.mark.parametrize("kind", _NON_BUSINESS)
def test_non_business_never_auto(kind):
    admission, reason = _auto(source_task_kind=kind)
    assert admission == "EXCLUDED"
    assert reason == "non_business_kind"


@pytest.mark.parametrize("kind", tuple(task_kinds()))
def test_every_child_run_never_auto(kind):
    admission, reason = _auto(source_task_kind=kind, is_child_run=True)
    assert admission == "EXCLUDED"
    assert reason == "child_run"


def test_business_child_run_excluded():
    admission, reason = _auto(is_child_run=True)
    assert admission == "EXCLUDED"
    assert reason == "child_run"


def test_non_root_excluded():
    admission, reason = _auto(is_root_task=False)
    assert admission == "EXCLUDED"
    assert reason == "non_root_task"


def test_learning_output_never_source():
    admission, reason = _auto(is_learning_output=True)
    assert admission == "EXCLUDED"
    assert reason == "learning_output_not_source"


def test_learning_output_not_relaxed_by_manual():
    admission, reason = _auto(
        is_learning_output=True,
        manual_selected=True,
        authorization_ref="auth://1",
    )
    assert admission == "EXCLUDED"
    assert reason == "learning_output_not_source"


def test_policy_disabled_excluded():
    admission, reason = _auto(policy_enabled=False)
    assert admission == "EXCLUDED"
    assert reason == "policy_disabled"


def test_untrusted_origin_excluded():
    admission, reason = _auto(source_origin_trusted=False)
    assert admission == "EXCLUDED"
    assert reason == "unknown_origin"


def test_unknown_kind_excluded():
    admission, reason = _auto(source_task_kind="bogus_kind")
    assert admission == "EXCLUDED"
    assert reason == "unknown_kind"


def test_manual_with_authorization_requires_authorization():
    admission, reason = _auto(
        source_task_kind="diagnostic",
        manual_selected=True,
        authorization_ref="auth://correction/1",
    )
    assert admission == "REQUIRES_AUTHORIZATION"
    assert reason is None


def test_manual_child_requires_authorization_not_auto():
    admission, _ = _auto(
        is_child_run=True,
        manual_selected=True,
        authorization_ref="auth://1",
    )
    assert admission == "REQUIRES_AUTHORIZATION"


def test_manual_without_authorization_falls_through():
    admission, reason = _auto(
        source_task_kind="diagnostic",
        manual_selected=True,
        authorization_ref=None,
    )
    assert admission == "EXCLUDED"
    assert reason == "non_business_kind"


def test_manual_never_yields_auto_for_non_business():
    admission, _ = _auto(
        source_task_kind="maintenance",
        manual_selected=True,
        authorization_ref="auth://1",
    )
    assert admission != "AUTO_ALLOWED"


def test_dedup_key_deterministic(scope):
    args = (scope, "sha256:" + "a" * 64, "sha256:" + "b" * 64, 1, "SKILL")
    assert dedup_key(*args) == dedup_key(*args)


def test_dedup_key_binds_each_component(scope):
    base = (scope, "sha256:" + "a" * 64, "sha256:" + "b" * 64, 1, "SKILL")
    key = dedup_key(*base)
    assert dedup_key(*base[:1], "sha256:" + "c" * 64, *base[2:]) != key
    assert dedup_key(*base[:2], "sha256:" + "d" * 64, *base[3:]) != key
    assert dedup_key(*base[:3], 2, *base[4:]) != key
    assert dedup_key(*base[:4], "MEMORY") != key
    other_scope = {**scope, "tenant_id": "t-2"}
    assert dedup_key(other_scope, *base[1:]) != key


def test_dedup_key_null_base_skill(scope):
    key = dedup_key(scope, "sha256:" + "a" * 64, None, 1, "MEMORY")
    assert isinstance(key, str) and key


def test_redelivery_proposes_once(make_trigger):
    ledger = TriggerLedger()
    trigger = make_trigger()
    first, created1 = ledger.register(trigger)
    again, created2 = ledger.register(make_trigger())
    assert created1 is True
    assert created2 is False
    assert first["dedup_key"] == again["dedup_key"]
    assert ledger.contains(trigger["dedup_key"])


def test_policy_revision_change_new_key(make_trigger):
    t1 = make_trigger(learning_policy_revision=1)
    t2 = make_trigger(learning_policy_revision=2)
    assert t1["dedup_key"] != t2["dedup_key"]


def test_learning_rejected_reason():
    err = LearningRejected("some_reason")
    assert err.code == "learning_rejected"
    assert err.reason == "some_reason"
