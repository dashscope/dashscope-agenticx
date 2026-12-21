# -*- coding: utf-8 -*-
"""R04 — migration/rollback drill guards + mode signout (M10 prep).

Reuses the frozen M9 recovery rules: rollback never deletes new data and
RC->final migrations are applied exactly once (never repeated at the formal
release). The first version signs out a BOUNDED maintenance window — stop
new admission, drain or safely isolate in-flight work, reconcile UNKNOWN,
preserve pending approvals, declare RPO/RTO, pause and human responsibility
— never a rolling-upgrade promise. Mixed-version operation opens ONLY after
both forward and backward compatibility drills pass.

The real DB/ObjectStore migration drill, backup/restore and rollback
execution are infra-dependent and deferred; this is the pure guard logic.
"""

from __future__ import annotations

from ..deploy.manifest import DeployRejected
from ..deploy.recovery import guard_rollback, maintenance_window_plan
from .build_matrix import ReleaseRejected


def guard_migration(facts: dict) -> None:
    """RC->final migration is applied once; rollback never deletes new data.

    Delegates the frozen rollback facts to ``deploy.guard_rollback`` and
    additionally rejects re-running an already-applied RC->final migration.
    """
    try:
        guard_rollback(facts)
    except DeployRejected as exc:
        raise ReleaseRejected(exc.reason) from exc
    if facts.get("rc_to_final_applied") and facts.get(
        "apply_rc_to_final_again",
    ):
        raise ReleaseRejected("repeated_rc_to_final_migration")


def maintenance_signout(
    in_flight: list,
    pending_approvals: list,
    unknown: list,
    declaration: dict,
) -> dict:
    """Sign out the bounded maintenance-window mode (never rolling).

    The declaration must bound the window (positive minutes), declare
    RPO/RTO and a responsible human, and must not promise a rolling
    upgrade. In-flight work is drained or isolated, pending approvals are
    preserved and UNKNOWN receipts are routed to reconciliation.
    """
    if declaration.get("rolling_upgrade_promised"):
        raise ReleaseRejected("rolling_upgrade_not_promised")
    window = declaration.get("window_minutes")
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        raise ReleaseRejected("maintenance_window_unbounded")
    rpo = declaration.get("rpo")
    rto = declaration.get("rto")
    if not rpo or not rto:
        raise ReleaseRejected("rpo_rto_not_declared")
    owner = declaration.get("human_owner_ref")
    if not owner:
        raise ReleaseRejected("human_responsibility_missing")
    plan = maintenance_window_plan(in_flight, pending_approvals, unknown)
    plan.update(
        {
            "window_minutes": window,
            "rpo": rpo,
            "rto": rto,
            "human_owner_ref": owner,
            "signed_out": True,
        },
    )
    return plan


def guard_mixed_version(forward_pass: bool, backward_pass: bool) -> None:
    """Mixed-version operation opens only when BOTH drills passed."""
    if not (forward_pass and backward_pass):
        raise ReleaseRejected("mixed_version_not_verified")
