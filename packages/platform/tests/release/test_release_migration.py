# -*- coding: utf-8 -*-
"""R04 migration/rollback drill guard tests (M10, infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.release.build_matrix import ReleaseRejected
from dashscope_agenticx_platform.release.migration import (
    guard_migration,
    guard_mixed_version,
    maintenance_signout,
)


def test_guard_migration_clean_facts_pass():
    guard_migration({"rc_to_final_applied": True})
    guard_migration({})


def test_guard_migration_rollback_never_deletes_new_data():
    with pytest.raises(ReleaseRejected) as exc:
        guard_migration({"deletes_new_data": True})
    assert exc.value.reason == "rollback_deletes_new_data"
    assert exc.value.code == "release_rejected"


def test_guard_migration_reapply_rc_to_final_rejected():
    with pytest.raises(ReleaseRejected) as exc:
        guard_migration({"reapply_rc_to_final_migration": True})
    assert exc.value.reason == "repeated_rc_to_final_migration"


def test_guard_migration_already_applied_again_rejected():
    facts = {"rc_to_final_applied": True, "apply_rc_to_final_again": True}
    with pytest.raises(ReleaseRejected) as exc:
        guard_migration(facts)
    assert exc.value.reason == "repeated_rc_to_final_migration"


def test_guard_migration_applied_once_is_fine():
    guard_migration(
        {"rc_to_final_applied": True, "apply_rc_to_final_again": False},
    )


def test_maintenance_signout_full_plan(declaration):
    plan = maintenance_signout(
        ["run-1", "run-2"],
        ["approval-1"],
        ["receipt-unknown-1"],
        declaration,
    )
    assert plan["mode"] == "MAINTENANCE_WINDOW"
    assert plan["new_admission_stopped"] is True
    assert plan["rolling_upgrade_promised"] is False
    assert plan["bounded_window_required"] is True
    assert plan["rpo_rto_declared"] is True
    assert plan["pause_required"] is True
    assert plan["human_responsibility_required"] is True
    assert plan["auto_cross_domain_resume"] is False
    assert plan["signed_out"] is True
    assert plan["window_minutes"] == 120
    assert plan["rpo"] == "15m"
    assert plan["rto"] == "60m"
    assert plan["human_owner_ref"] == "oncall://release-owner"
    assert plan["in_flight_actions"] == [
        {"ref": "run-1", "action": "DRAIN_OR_ISOLATE"},
        {"ref": "run-2", "action": "DRAIN_OR_ISOLATE"},
    ]
    assert plan["pending_approvals_preserved"] == ["approval-1"]
    assert plan["unknown_to_reconcile"] == ["receipt-unknown-1"]


def test_maintenance_signout_rejects_rolling_promise(declaration):
    declaration["rolling_upgrade_promised"] = True
    with pytest.raises(ReleaseRejected) as exc:
        maintenance_signout([], [], [], declaration)
    assert exc.value.reason == "rolling_upgrade_not_promised"


@pytest.mark.parametrize("window", [None, 0, -5, "120", True, 1.5])
def test_maintenance_signout_requires_bounded_window(declaration, window):
    declaration["window_minutes"] = window
    with pytest.raises(ReleaseRejected) as exc:
        maintenance_signout([], [], [], declaration)
    assert exc.value.reason == "maintenance_window_unbounded"


@pytest.mark.parametrize("missing", ["rpo", "rto"])
def test_maintenance_signout_requires_rpo_rto(declaration, missing):
    declaration[missing] = None
    with pytest.raises(ReleaseRejected) as exc:
        maintenance_signout([], [], [], declaration)
    assert exc.value.reason == "rpo_rto_not_declared"


def test_maintenance_signout_requires_human_owner(declaration):
    declaration["human_owner_ref"] = ""
    with pytest.raises(ReleaseRejected) as exc:
        maintenance_signout([], [], [], declaration)
    assert exc.value.reason == "human_responsibility_missing"


def test_mixed_version_opens_only_when_both_drills_pass():
    guard_mixed_version(True, True)


@pytest.mark.parametrize(
    ("forward", "backward"),
    [(False, True), (True, False), (False, False)],
)
def test_mixed_version_closed_without_both_drills(forward, backward):
    with pytest.raises(ReleaseRejected) as exc:
        guard_mixed_version(forward, backward)
    assert exc.value.reason == "mixed_version_not_verified"
