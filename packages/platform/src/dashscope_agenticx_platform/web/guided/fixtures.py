# -*- coding: utf-8 -*-
"""Dual-tenant synthetic ticket fixtures with hand-checked expected advice.

Expected advice is independent of the provider logic (same discipline as
preview_agent.FIXTURES.expected): the two ownership sources agreeing means
dispatchable; a conflict means manual-only and is never dispatched.
TK-*-003 is the holdout ticket reserved for candidate evaluation (batch B).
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
class TicketFixture:
    ticket: dict
    evidence: dict
    ownership_sources: tuple[dict, ...]
    expected: ExpectedAdvice


_AGREE = ExpectedAdvice("dispatch", "team-b", "ownership_sources_agree")
_CONFLICT = ExpectedAdvice("manual", None, "ownership_sources_conflict")


def _make(
    tenant_id: str,
    suffix: str,
    owners: tuple[str, str],
    expected: ExpectedAdvice,
) -> TicketFixture:
    prefix = "N" if tenant_id == "north" else "S"
    ticket_id = f"TK-{prefix}-{suffix}"
    return TicketFixture(
        ticket={
            "ticket_id": ticket_id,
            "owner_team": owners[0],
            "version": 1,
        },
        evidence={
            "ticket_id": ticket_id,
            "title": "工单归属复核",
            "requester": f"{tenant_id}-employee",
        },
        ownership_sources=tuple(
            {"source": source, "owner_team": owner}
            for source, owner in zip(
                ("ticket-system", "ownership-registry"),
                owners,
            )
        ),
        expected=expected,
    )


FIXTURES: dict[str, dict[str, TicketFixture]] = {
    "north": {
        "TK-N-001": _make("north", "001", ("team-a", "team-a"), _AGREE),
        "TK-N-002": _make("north", "002", ("team-a", "team-c"), _CONFLICT),
        "TK-N-003": _make("north", "003", ("team-a", "team-a"), _AGREE),
    },
    "south": {
        "TK-S-001": _make("south", "001", ("team-a", "team-a"), _AGREE),
        "TK-S-002": _make("south", "002", ("team-a", "team-c"), _CONFLICT),
        "TK-S-003": _make("south", "003", ("team-a", "team-a"), _AGREE),
    },
}


def ticket_fixture(tenant_id: str, ticket_id: str) -> TicketFixture:
    return FIXTURES[tenant_id][ticket_id]


def fresh_tickets(tenant_id: str) -> dict[str, dict]:
    """Authoritative ticket records for one tenant (fresh mutable copies)."""
    return {
        ticket_id: copy.deepcopy(fixture.ticket)
        for ticket_id, fixture in FIXTURES[tenant_id].items()
    }
