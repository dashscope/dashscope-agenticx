# -*- coding: utf-8 -*-
"""S05/S11 LearningTrigger build/validate/dedup/throttle/snapshot pinning."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.assets._schema import schema_errors
from dashscope_agenticx_platform.learning import (
    LearningRejected,
    TriggerLedger,
    guard_snapshot,
    may_fire,
)


def test_factory_trigger_schema_valid(make_trigger):
    assert schema_errors("LearningTrigger", make_trigger()) == []


def test_auto_allowed_trigger_fields(make_trigger):
    trigger = make_trigger()
    assert trigger["admission"] == "AUTO_ALLOWED"
    assert trigger["exclusion_reason"] is None
    assert trigger["source_task_kind"] == "business"
    assert trigger["dedup_key"]


def test_child_run_trigger_excluded(make_trigger):
    trigger = make_trigger(is_child_run=True)
    assert trigger["admission"] == "EXCLUDED"
    assert trigger["exclusion_reason"] == "child_run"
    assert schema_errors("LearningTrigger", trigger) == []


def test_non_business_trigger_excluded(make_trigger):
    trigger = make_trigger(source_task_kind="diagnostic")
    assert trigger["admission"] == "EXCLUDED"
    assert trigger["exclusion_reason"] == "non_business_kind"
    assert schema_errors("LearningTrigger", trigger) == []


def test_manual_trigger_requires_authorization(make_trigger):
    trigger = make_trigger(
        source_task_kind="diagnostic",
        manual_selected=True,
        authorization_ref="auth://correction/1",
    )
    assert trigger["admission"] == "REQUIRES_AUTHORIZATION"
    assert trigger["exclusion_reason"] is None
    assert schema_errors("LearningTrigger", trigger) == []


def test_learning_output_trigger_excluded(make_trigger):
    trigger = make_trigger(is_learning_output=True)
    assert trigger["admission"] == "EXCLUDED"
    assert trigger["exclusion_reason"] == "learning_output_not_source"


def test_snapshot_match_passes(make_trigger):
    trigger = make_trigger()
    guard_snapshot(trigger, trigger["source_snapshot_digest"])


def test_snapshot_mismatch_rejected(make_trigger):
    trigger = make_trigger()
    with pytest.raises(LearningRejected) as exc:
        guard_snapshot(trigger, "sha256:" + "f" * 64)
    assert exc.value.reason == "snapshot_mismatch"


def test_dedup_redelivery_reuses_trigger(make_trigger):
    ledger = TriggerLedger()
    trigger = make_trigger()
    _, created1 = ledger.register(trigger)
    reused, created2 = ledger.register(make_trigger())
    assert created1 is True
    assert created2 is False
    assert reused["trigger_id"] == trigger["trigger_id"]


def test_policy_revision_new_key_new_trigger(make_trigger):
    ledger = TriggerLedger()
    _, created1 = ledger.register(make_trigger(learning_policy_revision=1))
    _, created2 = ledger.register(make_trigger(learning_policy_revision=2))
    assert created1 is True
    assert created2 is True


def test_may_fire_all_clear(make_trigger):
    ok, reason = may_fire(1000.0, 0.0, 0.0, 0, make_trigger())
    assert ok is True
    assert reason is None


def test_may_fire_cooldown_blocks(make_trigger):
    trigger = make_trigger(cooldown_seconds=10)
    ok, reason = may_fire(5.0, 0.0, None, 0, trigger)
    assert ok is False
    assert reason == "cooldown_not_elapsed"


def test_may_fire_cooldown_elapsed(make_trigger):
    trigger = make_trigger(cooldown_seconds=10)
    ok, _ = may_fire(20.0, 0.0, None, 0, trigger)
    assert ok is True


def test_may_fire_min_interval_blocks(make_trigger):
    trigger = make_trigger(min_trigger_interval_seconds=5)
    ok, reason = may_fire(100.0, None, 98.0, 0, trigger)
    assert ok is False
    assert reason == "min_interval_not_elapsed"


def test_may_fire_max_jobs_blocks(make_trigger):
    trigger = make_trigger(max_jobs=2)
    ok, reason = may_fire(1000.0, 0.0, 0.0, 2, trigger)
    assert ok is False
    assert reason == "max_jobs_exceeded"


def test_may_fire_no_prior_timestamps(make_trigger):
    ok, reason = may_fire(0.0, None, None, 0, make_trigger())
    assert ok is True
    assert reason is None
