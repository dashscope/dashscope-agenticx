# -*- coding: utf-8 -*-
"""A06/R04 — RecoveryManifest validation + recovery lifecycle guards (M9).

The independent disaster-recovery authority contract (plan §4.3.8, §17 A06,
security spec §6, failure-window matrix "platform DB rollback, business DB
not rolled back"):

* generation + signing trust material come from ``recovery_authority_ref``,
  NEVER from a rolled-back DB; startup compares the independent generation
  and verifies the rotated signature — missing/inconsistent => RECOVERY_LOCKED
  (old Grants/Sessions/service credentials/environments cannot revive);
* lifecycle RECOVERY_LOCKED -> INVENTORY_IN_PROGRESS -> RESYNC_IN_PROGRESS ->
  NORMAL; NORMAL requires startup verification, admin sign-out, authorization
  re-sync, budget/cursor reconciliation and scheduling_open;
* ``auto_cross_domain_resume`` is fixed false; a customer system that cannot
  support inventory yields a GapReport and stays locked;
* MISSING/UNKNOWN external receipts exit via the manifest's
  ``original_operation_missing_exit`` to a responsible human — never erased
  by minting a new operation;
* R04 first version is a bounded maintenance window (stop admission, drain or
  isolate in-flight, reconcile UNKNOWN, preserve pending approvals), never a
  rolling-upgrade promise; rollback never deletes new data and RC->final
  migrations are never repeated.

Pure logic over frozen JSON; no cloud resource or DB driver.
"""

from __future__ import annotations

from ..skills.definition import DefinitionValidation
from ._schema import deploy_schema_errors
from .manifest import DeployRejected

_RECOVERY_EDGES: dict[str, set[str]] = {
    "RECOVERY_LOCKED": {"INVENTORY_IN_PROGRESS", "RECOVERY_FAILED"},
    "INVENTORY_IN_PROGRESS": {"RESYNC_IN_PROGRESS", "RECOVERY_FAILED"},
    "RESYNC_IN_PROGRESS": {"NORMAL", "RECOVERY_FAILED"},
    "NORMAL": set(),
    "RECOVERY_FAILED": set(),
}
_HUMAN_EXITS = ("BLOCKED_BY_AUTH", "MANUAL_RECONCILIATION", "GAP_REPORT")


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def validate_recovery_manifest(manifest: dict) -> DefinitionValidation:
    """Schema + numeric/independence rules the schema cannot express."""
    errors = deploy_schema_errors("RecoveryManifest", manifest, "M0-D")
    if errors:
        return _reject("schema_invalid", errors)
    previous = manifest["previous_generation"]
    current = manifest["deployment_recovery_generation"]
    if previous is not None and previous >= current:
        return _reject("generation_not_increasing")
    # The authority must be independent of the rolled-back platform DB.
    if (
        manifest["recovery_authority_ref"]
        == manifest["db_recovery_point"]["db_point_ref"]
    ):
        return _reject("authority_not_independent")
    return DefinitionValidation("VALID")


def check_startup(
    manifest: dict,
    independent_generation: int | None,
    signature_valid: bool,
) -> str:
    """Startup/new-admission check against the INDEPENDENT authority.

    Returns ``RECOVERY_LOCKED`` when the authority generation is missing or
    inconsistent, or the rotated signature does not verify; ``VERIFIED``
    otherwise (the lifecycle then continues per the manifest state).
    """
    if independent_generation is None:
        return "RECOVERY_LOCKED"
    if independent_generation != manifest["deployment_recovery_generation"]:
        return "RECOVERY_LOCKED"
    if not signature_valid:
        return "RECOVERY_LOCKED"
    return "VERIFIED"


def guard_normal(manifest: dict) -> None:
    """NORMAL requires every precondition; raise on the first unmet one."""
    verification = manifest["startup_verification"]
    if not (
        verification["verified"]
        and verification["generation_match"]
        and verification["signature_verified"]
    ):
        raise DeployRejected("startup_not_verified")
    signout = manifest["admin_signout"]
    if not (
        signout["signed_out"]
        and signout["admin_actor_ref"]
        and signout["signout_ref"]
        and signout["signed_out_at"]
    ):
        raise DeployRejected("admin_signout_required")
    if not manifest["authorization_resynced"]:
        raise DeployRejected("authorization_not_resynced")
    if not manifest["budget_cursor_reconciled"]:
        raise DeployRejected("budget_cursor_not_reconciled")
    if not manifest["scheduling_open"]:
        raise DeployRejected("scheduling_closed")
    if manifest["auto_cross_domain_resume"]:
        raise DeployRejected("auto_cross_domain_resume_forbidden")


def guard_receipt_inventory(manifest: dict) -> str | None:
    """Route MISSING/UNKNOWN receipts (or an unrecoverable original key) to a
    responsible human via ``original_operation_missing_exit``; return the exit
    code, or None when the inventory is clean. Never erases an operation."""
    inventory = manifest["external_receipt_inventory"]
    for entry in inventory:
        if entry["receipt_status"] == "FOUND" and not entry["receipt_ref"]:
            raise DeployRejected("found_receipt_missing_ref")
    unresolved = [
        e
        for e in inventory
        if e["receipt_status"] != "FOUND"
        or e["original_operation_ref"] is None
    ]
    if not unresolved:
        return None
    exit_code = manifest["original_operation_missing_exit"]
    if exit_code not in _HUMAN_EXITS:
        raise DeployRejected("missing_exit_not_human_routed")
    if exit_code == "GAP_REPORT" and not manifest.get("gap_report_ref"):
        raise DeployRejected("gap_report_required")
    if manifest["state"] == "NORMAL":
        raise DeployRejected("unresolved_receipts_in_normal")
    return exit_code


def guard_transition(manifest: dict, to_state: str) -> str:
    """Frozen recovery lifecycle guard; entering NORMAL re-checks every
    precondition and the receipt inventory."""
    frm = manifest["state"]
    if to_state not in _RECOVERY_EDGES.get(frm, set()):
        raise DeployRejected("illegal_recovery_transition")
    if to_state == "NORMAL":
        candidate = dict(manifest)
        candidate["state"] = "NORMAL"
        guard_normal(candidate)
        guard_receipt_inventory(candidate)
    if to_state == "RECOVERY_FAILED" and not manifest.get("gap_report_ref"):
        raise DeployRejected("gap_report_required")
    return to_state


def maintenance_window_plan(
    in_flight: list,
    pending_approvals: list,
    unknown: list,
) -> dict:
    """R04 first version: a BOUNDED maintenance window, never a rolling
    upgrade promise. Stop new admission, drain or safely isolate in-flight
    work, reconcile UNKNOWN, preserve pending approvals, declare RPO/RTO,
    pause and human responsibility."""
    return {
        "mode": "MAINTENANCE_WINDOW",
        "new_admission_stopped": True,
        "rolling_upgrade_promised": False,
        "bounded_window_required": True,
        "rpo_rto_declared": True,
        "pause_required": True,
        "human_responsibility_required": True,
        "auto_cross_domain_resume": False,
        "in_flight_actions": [
            {"ref": ref, "action": "DRAIN_OR_ISOLATE"} for ref in in_flight
        ],
        "pending_approvals_preserved": list(pending_approvals),
        "unknown_to_reconcile": list(unknown),
    }


def guard_rollback(facts: dict) -> None:
    """Rollback never deletes new data; RC->final migrations are applied once
    and never repeated."""
    if facts.get("deletes_new_data"):
        raise DeployRejected("rollback_deletes_new_data")
    if facts.get("reapply_rc_to_final_migration"):
        raise DeployRejected("repeated_rc_to_final_migration")
