# -*- coding: utf-8 -*-
"""A2: controlled parcel-status seed resolution + real Core loop over
read-only fixtures; acceptance is the independent hand-checked oracle, not
the provider's own completion."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import json
from dataclasses import asdict

import pytest
from dashscope_agenticx_platform.experts import SeedResolver
from dashscope_agenticx_platform.web.guided import agents
from dashscope_agenticx_platform.web.guided.agents import (
    CHAIN_TOOL,
    STATUS_TOOL,
    expected_chain,
    guided_seed_catalog,
    run_status_agent,
    seed_execution_ref,
    status_seed,
)
from dashscope_agenticx_platform.web.guided.fixtures import (
    FIXTURES,
    fresh_parcels,
    parcel_fixture,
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
            guided_seed_catalog(),
            runtime_version="1.1.0",
            python_version=python_version,
        )
        result = resolver.resolve(ref)
        assert result.resolved, result.reason
        assert result.ref["status"] == "RESOLVED"
        assert result.seed.system_prompt == status_seed().system_prompt


def test_seed_rejects_digest_mismatch_and_non_seed():
    resolver = SeedResolver(guided_seed_catalog(), runtime_version="1.1.0")
    bad = seed_execution_ref(SCOPE)
    bad["expert_digest"] = "sha256:" + "ab" * 32
    assert resolver.resolve(bad).reason == "digest_mismatch"
    non_seed = seed_execution_ref(SCOPE)
    non_seed["seed"] = False
    assert resolver.resolve(non_seed).reason == "not_a_controlled_seed"


@pytest.mark.asyncio
@pytest.mark.parametrize("tenant_id", ["north", "south"])
async def test_clear_status_advises_dispatch(
    make_run_context,
    tmp_path,
    tenant_id,
):
    ticket_id = f"PKG-{'N' if tenant_id == 'north' else 'S'}-001"
    events: list[dict] = []
    result = await run_status_agent(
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
    assert result["advice"]["to_team"] == "delivered"
    assert result["acceptance"] == "VERIFIED"
    assert result["model_calls"] == 2
    assert result["expert_id"] == "expert-seed-parcel-status"
    assert {event["tool"] for event in events if event["ok"]} == {
        STATUS_TOOL,
        CHAIN_TOOL,
    }
    # Read-only: the authoritative status-center record is untouched.
    assert fixture.parcel == {
        "ticket_id": ticket_id,
        "owner_team": "in_transit",
        "version": 1,
    }
    assert fresh_parcels(tenant_id)[ticket_id] == fixture.parcel


@pytest.mark.asyncio
@pytest.mark.parametrize("tenant_id", ["north", "south"])
async def test_conflicting_reports_advises_manual(
    make_run_context,
    tmp_path,
    tenant_id,
):
    ticket_id = f"PKG-{'N' if tenant_id == 'north' else 'S'}-002"
    result = await run_status_agent(
        make_run_context(tenant_id),
        ticket_id,
        tmp_path / "ws",
        lambda _event: None,
    )
    assert result["advice"]["recommendation"] == "manual"
    assert result["advice"]["to_team"] is None
    assert result["advice"]["reason"] == "last_mile_reports_conflict"
    assert result["acceptance"] == "VERIFIED"


@pytest.mark.asyncio
async def test_wrong_advice_is_unverified(
    make_run_context,
    tmp_path,
    monkeypatch,
):
    class WrongProvider(agents.StatusOfflineProvider):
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
                advice["to_team"] = "delivered"
                return LLMResponse(content=json.dumps(advice))
            return response

    monkeypatch.setattr(agents, "StatusOfflineProvider", WrongProvider)
    result = await run_status_agent(
        make_run_context("north"),
        "PKG-N-002",
        tmp_path / "ws",
        lambda _event: None,
    )
    assert result["advice"]["recommendation"] == "dispatch"
    assert result["acceptance"] == "UNVERIFIED"


@pytest.mark.asyncio
async def test_unknown_parcel_is_rejected(make_run_context, tmp_path):
    with pytest.raises(KeyError):
        await run_status_agent(
            make_run_context("north"),
            "PKG-N-999",
            tmp_path / "ws",
            lambda _event: None,
        )


def test_fixtures_cover_both_tenants_and_holdout():
    assert set(FIXTURES) == {"north", "south"}
    for tenant_id, prefix in (("north", "N"), ("south", "S")):
        assert set(FIXTURES[tenant_id]) == {
            f"PKG-{prefix}-001",
            f"PKG-{prefix}-002",
            f"PKG-{prefix}-003",
            f"LST-{prefix}-001",
            f"LST-{prefix}-002",
        }
        holdout = FIXTURES[tenant_id][f"PKG-{prefix}-003"]
        assert holdout.expected.recommendation == "dispatch"
        loss = FIXTURES[tenant_id][f"LST-{prefix}-001"]
        assert loss.scenario == "lost_trace"
        assert loss.chain_break == "hub-b"


def test_expected_chain_is_structural_and_owner_visible():
    lag = expected_chain(parcel_fixture("north", "PKG-N-001"))
    assert lag["issue"] == "status_lag"
    assert lag["status_center"] == "in_transit"
    assert lag["ticket_id"] == "PKG-N-001"
    systems = [scan["system"] for scan in lag["scans"]]
    assert systems == [
        "intake-system",
        "hub-scan",
        "linehaul",
        "last-mile",
        "last-mile",
    ]
    conflict = expected_chain(parcel_fixture("north", "PKG-N-002"))
    assert conflict["issue"] == "reports_conflict"
    last = [s for s in conflict["scans"] if s["system"] == "last-mile"]
    assert {s["scan"] for s in last} == {"派送", "签收", "拒收"}


def test_expected_chain_carries_no_root_cause_body():
    chain = expected_chain(parcel_fixture("south", "PKG-S-001"))
    assert "reason" not in chain
    assert "recommendation" not in chain
    assert "to_team" not in chain
