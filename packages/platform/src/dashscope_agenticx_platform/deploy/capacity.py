# -*- coding: utf-8 -*-
"""A06 — deterministic capacity/fairness/rate-limit admission policy (M9).

Pure admission logic (plan §17 A06, §5 failure-window matrix):

* per-tenant fairness — deterministic integer max-min allocation with a
  rotation offset so no tenant permanently starves another (>=2 workers,
  >=3 tenants scenarios);
* concurrency caps and per-tenant rate limits really block;
* hard budget enforcement — over-budget admission is denied, and UNKNOWN
  holds stay counted against the budget until reconciled;
* UNKNOWN settlement — a hold is never blindly released by TTL and never
  permanently frozen without explanation: an unproven outcome stays held and
  is routed to a responsible human.

No scheduler, queue or cloud resource is touched; real load tests are
infra-dependent and deferred.
"""

from __future__ import annotations

from .manifest import DeployRejected


def _deny(reason: str) -> dict:
    return {"allowed": False, "reason": reason}


def admit(request: dict, tenant_state: dict, budget: dict) -> dict:
    """Deterministic admission decision: allow, or deny with a non-sensitive
    reason code. UNKNOWN budget stays counted (never blind TTL release)."""
    if tenant_state.get("scheduling_open") is False:
        return _deny("scheduling_closed")
    active = int(tenant_state.get("active", 0))
    if active >= int(tenant_state.get("max_concurrency", 0)):
        return _deny("concurrency_cap")
    fair_cap = tenant_state.get("fair_share_cap")
    if fair_cap is not None and active >= int(fair_cap):
        return _deny("fair_share_cap")
    if int(tenant_state.get("rate_window_used", 0)) >= int(
        tenant_state.get("rate_limit", 0),
    ):
        return _deny("rate_limited")
    spent = (
        float(budget.get("used", 0))
        + float(budget.get("reserved", 0))
        + float(budget.get("unknown_pending", 0))
    )
    if spent + float(request.get("amount", 0)) > float(budget.get("limit", 0)):
        return _deny("budget_exhausted")
    return {"allowed": True, "reason": None}


def fair_share(tenants: dict, capacity: int, *, rotation: int = 0) -> dict:
    """Deterministic integer max-min fair allocation of ``capacity`` slots.

    ``tenants`` maps tenant_id -> demand (>=0). Small demands are satisfied
    first; the remainder is water-filled across the hungry tenants. The
    ``rotation`` offset rotates the tie-break order across windows so an
    unfavored tenant is never permanently starved.
    """
    if capacity < 0:
        raise DeployRejected("negative_capacity")
    if any(demand < 0 for demand in tenants.values()):
        raise DeployRejected("negative_demand")
    base = sorted(tenants)
    offset = rotation % len(base) if base else 0
    rotated = base[offset:] + base[:offset]
    order = sorted(rotated, key=lambda t: tenants[t])
    alloc = {t: 0 for t in order}
    remaining = capacity
    for i, tenant in enumerate(order):
        share = remaining // (len(order) - i)
        give = min(tenants[tenant], share)
        alloc[tenant] = give
        remaining -= give
    hungry = [t for t in order if alloc[t] < tenants[t]]
    while remaining > 0 and hungry:
        progressed = False
        for tenant in hungry:
            if remaining == 0:
                break
            if alloc[tenant] < tenants[tenant]:
                alloc[tenant] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break
    return alloc


def settle_unknown(hold: dict) -> dict:
    """Settle an UNKNOWN/missing-receipt hold. TTL expiry alone NEVER releases
    it; an unproven outcome stays held (still budget-counted) and is routed to
    a responsible human — never a permanent unexplained freeze."""
    receipt = hold.get("receipt_status", "UNKNOWN")
    if receipt == "FOUND":
        return {
            "decision": "COMMIT",
            "release": False,
            "reason": "receipt_found",
        }
    if receipt == "MISSING" and hold.get("no_send_proof"):
        return {
            "decision": "RELEASE",
            "release": True,
            "reason": "no_send_proof",
        }
    return {
        "decision": "HOLD",
        "release": False,
        "reason": "manual_reconciliation",
        "human_review": True,
        "ttl_expired": bool(hold.get("ttl_expired")),
    }
