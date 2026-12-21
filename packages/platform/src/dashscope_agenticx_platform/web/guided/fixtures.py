# -*- coding: utf-8 -*-
"""Dual-tenant synthetic parcel fixtures with hand-checked expected advice.

Two cross-system investigations share one governance skeleton. The status
family (PKG-*) reconciles a lagging status center against a clean last-mile
delivery scan; conflicting last-mile reports are manual-only. The loss family
(LST-*) traces a chain that breaks mid-linehaul against a customer loss report;
a complete chain is not lost and is manual-only. Expected advice is independent
of the provider logic (same discipline as preview_agent.FIXTURES.expected).
PKG-*-003 is the holdout parcel reserved for candidate evaluation. The claim a
confirmed loss opens (CLM-*) is created later behind approval, never seeded.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass


@dataclass(frozen=True)
class ExpectedAdvice:
    recommendation: str  # "dispatch" | "manual"
    to_team: str | None
    reason: str


@dataclass(frozen=True)
class ParcelFixture:
    parcel: dict
    evidence: dict
    chain_scans: tuple[dict, ...]
    expected: ExpectedAdvice
    scenario: str = "status_reconcile"
    chain_break: str | None = None
    loss_report: dict | None = None


_LAG = ExpectedAdvice("dispatch", "delivered", "delivery_scan_status_lag")
_CONFLICT = ExpectedAdvice("manual", None, "last_mile_reports_conflict")
_BREAK = ExpectedAdvice("dispatch", "claims-hub", "chain_break_at_hub")
_COMPLETE = ExpectedAdvice("manual", None, "chain_complete_not_lost")


def claim_id(loss_id: str) -> str:
    """The claim a confirmed loss opens (created behind approval)."""
    prefix = loss_id.split("-")[1]
    return f"CLM-{prefix}-101"


def _chain(*, conflict: bool) -> tuple[dict, ...]:
    scans = [
        {"system": "intake-system", "node": "hub-a", "scan": "揽收"},
        {"system": "hub-scan", "node": "hub-b", "scan": "分拨"},
        {"system": "linehaul", "node": "hub-b", "scan": "干线发车"},
        {"system": "last-mile", "node": "hub-c", "scan": "派送"},
    ]
    if conflict:
        scans.append({"system": "last-mile", "node": "hub-c", "scan": "签收"})
        scans.append({"system": "last-mile", "node": "hub-c", "scan": "拒收"})
    else:
        scans.append({"system": "last-mile", "node": "hub-c", "scan": "签收"})
    return tuple(scans)


def _loss_chain(*, complete: bool) -> tuple[dict, ...]:
    scans = [
        {"system": "intake-system", "node": "hub-a", "scan": "揽收"},
        {"system": "hub-scan", "node": "hub-b", "scan": "分拨"},
    ]
    if complete:
        scans.extend(
            [
                {"system": "linehaul", "node": "hub-b", "scan": "干线发车"},
                {"system": "last-mile", "node": "hub-c", "scan": "派送"},
                {"system": "last-mile", "node": "hub-c", "scan": "签收"},
            ],
        )
    return tuple(scans)


def _make(
    tenant_id: str,
    suffix: str,
    expected: ExpectedAdvice,
    *,
    conflict: bool = False,
) -> ParcelFixture:
    prefix = "N" if tenant_id == "north" else "S"
    ticket_id = f"PKG-{prefix}-{suffix}"
    return ParcelFixture(
        parcel={
            "ticket_id": ticket_id,
            "owner_team": "in_transit",
            "version": 1,
        },
        evidence={
            "ticket_id": ticket_id,
            "title": "包裹状态全链路核对",
            "requester": f"{tenant_id}-employee",
        },
        chain_scans=_chain(conflict=conflict),
        expected=expected,
    )


def _make_loss(
    tenant_id: str,
    suffix: str,
    expected: ExpectedAdvice,
    *,
    complete: bool = False,
) -> ParcelFixture:
    prefix = "N" if tenant_id == "north" else "S"
    ticket_id = f"LST-{prefix}-{suffix}"
    return ParcelFixture(
        parcel={
            "ticket_id": ticket_id,
            "owner_team": "in_transit",
            "version": 1,
        },
        evidence={
            "ticket_id": ticket_id,
            "title": "包裹丢失全链路排查",
            "requester": f"{tenant_id}-employee",
        },
        chain_scans=_loss_chain(complete=complete),
        expected=expected,
        scenario="lost_trace",
        chain_break=None if complete else "hub-b",
        loss_report={
            "ticket_id": ticket_id,
            "reported_lost": True,
            "channel": "customer-service",
        },
    )


FIXTURES: dict[str, dict[str, ParcelFixture]] = {
    "north": {
        "PKG-N-001": _make("north", "001", _LAG),
        "PKG-N-002": _make("north", "002", _CONFLICT, conflict=True),
        "PKG-N-003": _make("north", "003", _LAG),
        "LST-N-001": _make_loss("north", "001", _BREAK),
        "LST-N-002": _make_loss("north", "002", _COMPLETE, complete=True),
    },
    "south": {
        "PKG-S-001": _make("south", "001", _LAG),
        "PKG-S-002": _make("south", "002", _CONFLICT, conflict=True),
        "PKG-S-003": _make("south", "003", _LAG),
        "LST-S-001": _make_loss("south", "001", _BREAK),
        "LST-S-002": _make_loss("south", "002", _COMPLETE, complete=True),
    },
}


def parcel_fixture(tenant_id: str, ticket_id: str) -> ParcelFixture:
    return FIXTURES[tenant_id][ticket_id]


def fresh_parcels(tenant_id: str) -> dict[str, dict]:
    """Authoritative status-center records for one tenant (fresh copies)."""
    return {
        ticket_id: copy.deepcopy(fixture.parcel)
        for ticket_id, fixture in FIXTURES[tenant_id].items()
    }
