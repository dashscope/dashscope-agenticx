# -*- coding: utf-8 -*-
"""A2: controlled ticket seed resolution + real Core loop over read-only
fixtures; acceptance is the independent hand-checked oracle, not the
provider's own completion."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import json
from dataclasses import asdict

import pytest
from dashscope_agenticx_platform.experts import SeedResolver
from dashscope_agenticx_platform.web.guided import ticket_agent
from dashscope_agenticx_platform.web.guided.fixtures import (
    FIXTURES,
    fresh_tickets,
    ticket_fixture,
)
from dashscope_agenticx_platform.web.guided.ticket_agent import (
    OWNERSHIP_TOOL,
    TICKET_TOOL,
    run_ticket_agent,
    seed_execution_ref,
    ticket_seed,
    ticket_seed_catalog,
)

from dashscope_agenticx.providers.base import LLMResponse

SCOPE = {
    "deployment_id": "preview",
    "tenant_id": "north",
    "workspace_id": "north-ops",
}


def test_seed_resolves_including_python_314():
    ref = seed_execution_ref(SCOPE)
    for python_version in (None, "3.14.0"):
        resolver = SeedResolver(
            ticket_seed_catalog(),
            runtime_version="1.1.0",
            python_version=python_version,
        )
        result = resolver.resolve(ref)
        assert result.resolved, result.reason
        assert result.ref["status"] == "RESOLVED"
        assert result.seed.system_prompt == ticket_seed().system_prompt


def test_seed_rejects_digest_mismatch_and_non_seed():
    resolver = SeedResolver(ticket_seed_catalog(), runtime_version="1.1.0")
    bad = seed_execution_ref(SCOPE)
    bad["expert_digest"] = "sha256:" + "ab" * 32
    assert resolver.resolve(bad).reason == "digest_mismatch"
    non_seed = seed_execution_ref(SCOPE)
    non_seed["seed"] = False
    assert resolver.resolve(non_seed).reason == "not_a_controlled_seed"


@pytest.mark.asyncio
@pytest.mark.parametrize("tenant_id", ["north", "south"])
async def test_clear_ownership_advises_dispatch(
    make_run_context,
    tmp_path,
    tenant_id,
):
    ticket_id = f"TK-{'N' if tenant_id == 'north' else 'S'}-001"
    events: list[dict] = []
    result = await run_ticket_agent(
        make_run_context(tenant_id),
        ticket_id,
        tmp_path / "ws",
        events.append,
    )
    fixture = ticket_fixture(tenant_id, ticket_id)
    assert result["advice"] == {
        "ticket_id": ticket_id,
        **asdict(fixture.expected),
    }
    assert result["advice"]["recommendation"] == "dispatch"
    assert result["advice"]["to_team"] == "team-b"
    assert result["acceptance"] == "VERIFIED"
    assert result["model_calls"] == 2
    assert result["expert_id"] == "expert-seed-ticket-dispatch"
    assert {event["tool"] for event in events if event["ok"]} == {
        TICKET_TOOL,
        OWNERSHIP_TOOL,
    }
    # Read-only: the authoritative ticket record is untouched.
    assert fixture.ticket == {
        "ticket_id": ticket_id,
        "owner_team": "team-a",
        "version": 1,
    }
    assert fresh_tickets(tenant_id)[ticket_id] == fixture.ticket


@pytest.mark.asyncio
@pytest.mark.parametrize("tenant_id", ["north", "south"])
async def test_conflicting_ownership_advises_manual(
    make_run_context,
    tmp_path,
    tenant_id,
):
    ticket_id = f"TK-{'N' if tenant_id == 'north' else 'S'}-002"
    result = await run_ticket_agent(
        make_run_context(tenant_id),
        ticket_id,
        tmp_path / "ws",
        lambda _event: None,
    )
    assert result["advice"]["recommendation"] == "manual"
    assert result["advice"]["to_team"] is None
    assert result["advice"]["reason"] == "ownership_sources_conflict"
    assert result["acceptance"] == "VERIFIED"


@pytest.mark.asyncio
async def test_wrong_advice_is_unverified(
    make_run_context,
    tmp_path,
    monkeypatch,
):
    class WrongProvider(ticket_agent.TicketOfflineProvider):
        async def chat(  # pylint: disable=unused-argument
            self,
            messages,
            tools=None,
            response_format=None,
        ):
            response = await super().chat(messages, tools, response_format)
            if response.content:
                advice = json.loads(response.content)
                advice["recommendation"] = "dispatch"
                advice["to_team"] = "team-b"
                return LLMResponse(content=json.dumps(advice))
            return response

    monkeypatch.setattr(ticket_agent, "TicketOfflineProvider", WrongProvider)
    result = await run_ticket_agent(
        make_run_context("north"),
        "TK-N-002",
        tmp_path / "ws",
        lambda _event: None,
    )
    assert result["advice"]["recommendation"] == "dispatch"
    assert result["acceptance"] == "UNVERIFIED"


@pytest.mark.asyncio
async def test_unknown_ticket_is_rejected(make_run_context, tmp_path):
    with pytest.raises(KeyError):
        await run_ticket_agent(
            make_run_context("north"),
            "TK-N-999",
            tmp_path / "ws",
            lambda _event: None,
        )


def test_fixtures_cover_both_tenants_and_holdout():
    assert set(FIXTURES) == {"north", "south"}
    for tenant_id, prefix in (("north", "N"), ("south", "S")):
        assert set(FIXTURES[tenant_id]) == {
            f"TK-{prefix}-001",
            f"TK-{prefix}-002",
            f"TK-{prefix}-003",
        }
        holdout = FIXTURES[tenant_id][f"TK-{prefix}-003"]
        assert holdout.expected.recommendation == "dispatch"
