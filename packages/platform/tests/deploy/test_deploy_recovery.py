# -*- coding: utf-8 -*-
"""A06/R04 RecoveryManifest: independent authority startup check, generation
ordering, lifecycle guards, NORMAL preconditions, receipt inventory human
exits, maintenance window and rollback data preservation."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.deploy import (
    DeployRejected,
    check_startup,
    deploy_schema_errors,
    guard_normal,
    guard_receipt_inventory,
    guard_rollback,
    guard_transition,
    maintenance_window_plan,
    validate_recovery_manifest,
)

_STATES = [
    "RECOVERY_LOCKED",
    "INVENTORY_IN_PROGRESS",
    "RESYNC_IN_PROGRESS",
    "NORMAL",
    "RECOVERY_FAILED",
]


@pytest.mark.parametrize("state", _STATES)
def test_factory_schema_valid(make_recovery, state):
    manifest = make_recovery(state)
    assert deploy_schema_errors("RecoveryManifest", manifest, "M0-D") == []
    assert validate_recovery_manifest(manifest).valid


def test_schema_invalid_rejected(make_recovery):
    manifest = make_recovery()
    del manifest["recovery_authority_ref"]
    result = validate_recovery_manifest(manifest)
    assert result.reason == "schema_invalid"


@pytest.mark.parametrize("previous", [7, 8])
def test_generation_must_increase(make_recovery, previous):
    manifest = make_recovery(previous_generation=previous)
    result = validate_recovery_manifest(manifest)
    assert result.reason == "generation_not_increasing"


def test_first_activation_null_previous(make_recovery):
    assert validate_recovery_manifest(
        make_recovery(previous_generation=None),
    ).valid


def test_authority_must_be_independent_of_db(make_recovery):
    manifest = make_recovery()
    manifest["recovery_authority_ref"] = manifest["db_recovery_point"][
        "db_point_ref"
    ]
    result = validate_recovery_manifest(manifest)
    assert result.reason == "authority_not_independent"


def test_startup_verified(make_recovery):
    manifest = make_recovery()
    assert check_startup(manifest, 7, True) == "VERIFIED"


def test_startup_generation_mismatch_locks(make_recovery):
    assert check_startup(make_recovery(), 6, True) == "RECOVERY_LOCKED"


def test_startup_missing_generation_locks(make_recovery):
    assert check_startup(make_recovery(), None, True) == "RECOVERY_LOCKED"


def test_startup_bad_signature_locks(make_recovery):
    assert check_startup(make_recovery(), 7, False) == "RECOVERY_LOCKED"


def test_guard_normal_passes(make_recovery):
    guard_normal(make_recovery("NORMAL"))


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        ("authorization_resynced", "authorization_not_resynced"),
        ("budget_cursor_reconciled", "budget_cursor_not_reconciled"),
        ("scheduling_open", "scheduling_closed"),
    ],
)
def test_guard_normal_preconditions(make_recovery, field, reason):
    manifest = make_recovery("NORMAL")
    manifest[field] = False
    with pytest.raises(DeployRejected) as exc:
        guard_normal(manifest)
    assert exc.value.reason == reason


def test_guard_normal_requires_startup_verification(make_recovery):
    manifest = make_recovery("NORMAL")
    manifest["startup_verification"]["verified"] = False
    with pytest.raises(DeployRejected) as exc:
        guard_normal(manifest)
    assert exc.value.reason == "startup_not_verified"


def test_guard_normal_requires_admin_signout(make_recovery):
    manifest = make_recovery("NORMAL")
    manifest["admin_signout"]["signed_out"] = False
    with pytest.raises(DeployRejected) as exc:
        guard_normal(manifest)
    assert exc.value.reason == "admin_signout_required"


def test_guard_normal_forbids_auto_cross_domain_resume(make_recovery):
    manifest = make_recovery("NORMAL")
    manifest["auto_cross_domain_resume"] = True
    with pytest.raises(DeployRejected) as exc:
        guard_normal(manifest)
    assert exc.value.reason == "auto_cross_domain_resume_forbidden"


def test_lifecycle_chain_to_normal(make_recovery):
    assert guard_transition(make_recovery(), "INVENTORY_IN_PROGRESS")
    inventory = make_recovery("INVENTORY_IN_PROGRESS")
    assert guard_transition(inventory, "RESYNC_IN_PROGRESS")
    resync = make_recovery("NORMAL")
    resync["state"] = "RESYNC_IN_PROGRESS"
    assert guard_transition(resync, "NORMAL") == "NORMAL"


def test_lifecycle_skip_rejected(make_recovery):
    with pytest.raises(DeployRejected) as exc:
        guard_transition(make_recovery(), "NORMAL")
    assert exc.value.reason == "illegal_recovery_transition"


def test_normal_is_terminal(make_recovery):
    with pytest.raises(DeployRejected) as exc:
        guard_transition(make_recovery("NORMAL"), "RECOVERY_LOCKED")
    assert exc.value.reason == "illegal_recovery_transition"


def test_transition_to_normal_checks_preconditions(make_recovery):
    resync = make_recovery("RESYNC_IN_PROGRESS")
    with pytest.raises(DeployRejected) as exc:
        guard_transition(resync, "NORMAL")
    assert exc.value.reason == "startup_not_verified"


def test_recovery_failed_requires_gap_report(make_recovery):
    locked = make_recovery()
    with pytest.raises(DeployRejected) as exc:
        guard_transition(locked, "RECOVERY_FAILED")
    assert exc.value.reason == "gap_report_required"
    locked["gap_report_ref"] = "gap://report-1"
    assert guard_transition(locked, "RECOVERY_FAILED") == "RECOVERY_FAILED"


def test_receipt_inventory_clean(make_recovery):
    assert guard_receipt_inventory(make_recovery()) is None


@pytest.mark.parametrize("status", ["MISSING", "UNKNOWN"])
def test_receipt_inventory_routes_to_human(make_recovery, status):
    manifest = make_recovery()
    manifest["external_receipt_inventory"][0]["receipt_status"] = status
    assert guard_receipt_inventory(manifest) == "MANUAL_RECONCILIATION"


def test_receipt_inventory_unrecoverable_original(make_recovery):
    manifest = make_recovery()
    manifest["external_receipt_inventory"][0]["original_operation_ref"] = None
    assert guard_receipt_inventory(manifest) == "MANUAL_RECONCILIATION"


def test_gap_report_exit_requires_ref(make_recovery):
    manifest = make_recovery()
    manifest["external_receipt_inventory"][0]["receipt_status"] = "UNKNOWN"
    manifest["original_operation_missing_exit"] = "GAP_REPORT"
    with pytest.raises(DeployRejected) as exc:
        guard_receipt_inventory(manifest)
    assert exc.value.reason == "gap_report_required"
    manifest["gap_report_ref"] = "gap://report-1"
    assert guard_receipt_inventory(manifest) == "GAP_REPORT"


def test_found_receipt_requires_ref(make_recovery):
    manifest = make_recovery()
    manifest["external_receipt_inventory"][0]["receipt_ref"] = None
    with pytest.raises(DeployRejected) as exc:
        guard_receipt_inventory(manifest)
    assert exc.value.reason == "found_receipt_missing_ref"


def test_unresolved_receipts_block_normal(make_recovery):
    manifest = make_recovery("NORMAL")
    manifest["external_receipt_inventory"][0]["receipt_status"] = "UNKNOWN"
    with pytest.raises(DeployRejected) as exc:
        guard_receipt_inventory(manifest)
    assert exc.value.reason == "unresolved_receipts_in_normal"


def test_maintenance_window_plan():
    plan = maintenance_window_plan(
        ["run-1", "run-2"],
        ["approval-1"],
        ["op-unknown-1"],
    )
    assert plan["mode"] == "MAINTENANCE_WINDOW"
    assert plan["new_admission_stopped"] is True
    assert plan["rolling_upgrade_promised"] is False
    assert plan["bounded_window_required"] is True
    assert plan["rpo_rto_declared"] is True
    assert plan["pause_required"] is True
    assert plan["human_responsibility_required"] is True
    assert plan["auto_cross_domain_resume"] is False
    assert plan["pending_approvals_preserved"] == ["approval-1"]
    assert plan["unknown_to_reconcile"] == ["op-unknown-1"]
    assert plan["in_flight_actions"] == [
        {"ref": "run-1", "action": "DRAIN_OR_ISOLATE"},
        {"ref": "run-2", "action": "DRAIN_OR_ISOLATE"},
    ]


def test_maintenance_window_empty_inputs():
    plan = maintenance_window_plan([], [], [])
    assert not plan["in_flight_actions"]
    assert not plan["pending_approvals_preserved"]
    assert not plan["unknown_to_reconcile"]


def test_rollback_never_deletes_new_data():
    with pytest.raises(DeployRejected) as exc:
        guard_rollback({"deletes_new_data": True})
    assert exc.value.reason == "rollback_deletes_new_data"


def test_rollback_no_repeated_rc_to_final_migration():
    with pytest.raises(DeployRejected) as exc:
        guard_rollback({"reapply_rc_to_final_migration": True})
    assert exc.value.reason == "repeated_rc_to_final_migration"


def test_rollback_safe_plan_passes():
    guard_rollback(
        {"deletes_new_data": False, "reapply_rc_to_final_migration": False},
    )
