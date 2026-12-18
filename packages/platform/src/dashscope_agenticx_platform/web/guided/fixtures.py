# -*- coding: utf-8 -*-
"""Dual-tenant synthetic parcel fixtures with hand-checked expected advice.

The business problem is cross-system state reconciliation: the last-mile
system holds a delivery scan while the status center still shows in-transit.
Expected advice is independent of the provider logic (same discipline as
preview_agent.FIXTURES.expected): a clean delivery scan means the status is
correctable; conflicting last-mile reports mean manual-only, never corrected.
PKG-*-003 is the holdout parcel reserved for candidate evaluation (batch B).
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


_LAG = ExpectedAdvice("dispatch", "delivered", "delivery_scan_status_lag")
_CONFLICT = ExpectedAdvice("manual", None, "last_mile_reports_conflict")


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


FIXTURES: dict[str, dict[str, ParcelFixture]] = {
    "north": {
        "PKG-N-001": _make("north", "001", _LAG),
        "PKG-N-002": _make("north", "002", _CONFLICT, conflict=True),
        "PKG-N-003": _make("north", "003", _LAG),
    },
    "south": {
        "PKG-S-001": _make("south", "001", _LAG),
        "PKG-S-002": _make("south", "002", _CONFLICT, conflict=True),
        "PKG-S-003": _make("south", "003", _LAG),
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
