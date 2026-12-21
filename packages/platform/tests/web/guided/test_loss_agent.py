# -*- coding: utf-8 -*-
"""Batch 2: controlled parcel-loss seed + real Core loop over read-only loss
fixtures; acceptance is the independent hand-checked oracle (a broken chain
is claimable, a complete chain is not), never the provider's own completion."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import json
from dataclasses import asdict

import pytest
from dashscope_agenticx_platform.experts import SeedResolver
from dashscope_agenticx_platform.web.guided import agents
from dashscope_agenticx_platform.web.guided.agents import (
    CHAIN_TOOL,
    LOSS_TOOL,
    expected_chain,
    expected_loss_advice,
    guided_seed_catalog,
    loss_seed,
    loss_seed_execution_ref,
    run_loss_agent,
)
from dashscope_agenticx_platform.web.guided.fixtures import (
    claim_id,
    parcel_fixture,
)

from dashscope_agenticx.providers.base import LLMResponse

SCOPE = {
    "deployment_id": "preview",
    "tenant_id": "north",
    "workspace_id": "north-ops",
}


def test_loss_seed_resolves():
    resolver = SeedResolver(guided_seed_catalog(), runtime_version="1.1.0")
    result = resolver.resolve(loss_seed_execution_ref(SCOPE))
    assert result.resolved, result.reason
    assert result.seed.system_prompt == loss_seed().system_prompt
    assert result.ref["expert_id"] == "expert-seed-parcel-loss"


def test_claim_id_maps_loss_to_claim():
    assert claim_id("LST-N-001") == "CLM-N-101"
    assert claim_id("LST-S-001") == "CLM-S-101"


@pytest.mark.asyncio
@pytest.mark.parametrize("tenant_id", ["north", "south"])
async def test_broken_chain_advises_claim(
    make_run_context,
    tmp_path,
    tenant_id,
):
    ticket_id = f"LST-{'N' if tenant_id == 'north' else 'S'}-001"
    events: list[dict] = []
    result = await run_loss_agent(
        make_run_context(tenant_id),
        ticket_id,
        tmp_path / "ws",
        events.append,
    )
    fixture = parcel_fixture(tenant_id, ticket_id)
    assert result["advice"] == {
        "ticket_id": ticket_id,
        **asdict(fixture.expected),
    }
    assert result["advice"]["recommendation"] == "dispatch"
    assert result["advice"]["to_team"] == "claims-hub"
    assert result["advice"]["reason"] == "chain_break_at_hub"
    assert result["acceptance"] == "VERIFIED"
    assert result["model_calls"] == 2
    assert {event["tool"] for event in events if event["ok"]} == {
        CHAIN_TOOL,
        LOSS_TOOL,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("tenant_id", ["north", "south"])
async def test_complete_chain_advises_manual(
    make_run_context,
    tmp_path,
    tenant_id,
):
    ticket_id = f"LST-{'N' if tenant_id == 'north' else 'S'}-002"
    result = await run_loss_agent(
        make_run_context(tenant_id),
        ticket_id,
        tmp_path / "ws",
        lambda _event: None,
    )
    assert result["advice"]["recommendation"] == "manual"
    assert result["advice"]["to_team"] is None
    assert result["advice"]["reason"] == "chain_complete_not_lost"
    assert result["acceptance"] == "VERIFIED"


@pytest.mark.asyncio
async def test_wrong_loss_advice_is_unverified(
    make_run_context,
    tmp_path,
    monkeypatch,
):
    class WrongProvider(agents.LossOfflineProvider):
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
                advice["to_team"] = "claims-hub"
                return LLMResponse(content=json.dumps(advice))
            return response

    monkeypatch.setattr(agents, "LossOfflineProvider", WrongProvider)
    result = await run_loss_agent(
        make_run_context("north"),
        "LST-N-002",
        tmp_path / "ws",
        lambda _event: None,
    )
    assert result["advice"]["recommendation"] == "dispatch"
    assert result["acceptance"] == "UNVERIFIED"


def test_loss_oracle_is_independent_of_provider():
    broken = parcel_fixture("north", "LST-N-001")
    assert expected_loss_advice(broken) == {
        "ticket_id": "LST-N-001",
        "recommendation": "dispatch",
        "to_team": "claims-hub",
        "reason": "chain_break_at_hub",
    }
    complete = parcel_fixture("north", "LST-N-002")
    assert expected_loss_advice(complete)["recommendation"] == "manual"


def test_loss_chain_is_structural_and_owner_visible():
    broken = expected_chain(parcel_fixture("north", "LST-N-001"))
    assert broken["issue"] == "chain_break"
    assert broken["break_node"] == "hub-b"
    assert broken["status_center"] == "in_transit"
    assert "reason" not in broken
    assert "to_team" not in broken
    complete = expected_chain(parcel_fixture("south", "LST-S-002"))
    assert complete["issue"] == "chain_complete"
    assert "break_node" not in complete
    assert any(s["scan"] == "签收" for s in complete["scans"])
