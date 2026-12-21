# -*- coding: utf-8 -*-
"""B04 spike 1: approval unwind + reentry on the real Loop.

Proves: gateway admission runs before the AUTO fast path; RunSuspendRequest
unwinds through Executor/ToolCoordinator/run_events without being swallowed;
batch + suspension + checkpoint commit in one transaction; the worker is
released; resume rebuilds from durable records, reuses the original batch
(no model re-generation), executes the pending action exactly once, and
continues the loop with the legitimate replan call.
"""

# pylint: disable=redefined-outer-name,unused-variable
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.contracts.errors import ApprovalRequired
from dashscope_agenticx_platform.execution import (
    Decision,
    Journal,
    SpikeControlHost,
    SpikeGateway,
)

from helpers import final_response, response_with_calls, tool_call


@pytest.fixture
def host(tmp_path, identity, agent_factory, side_effects):
    responses = [
        response_with_calls(tool_call("write_note", "hello", "tc-1")),
        final_response("all done"),
    ]
    build, fake = agent_factory(responses)
    journal = Journal(tmp_path / "journal.json")
    gateway = SpikeGateway(
        journal,
        rules={"write_note": Decision.REQUIRE_APPROVAL},
    )
    host = SpikeControlHost(
        journal,
        gateway,
        identity,
        build,
        effects={"write_note": "write", "read_note": "read"},
        call_counter=lambda: len(fake.calls),
    )
    return host, journal, gateway, fake, side_effects


@pytest.mark.asyncio
async def test_suspend_unwinds_and_persists(host):
    host, journal, gateway, fake, side_effects = host
    outcome = await host.run_turn("write a note")
    assert outcome.status == "suspended"
    assert outcome.suspend.reason.value == "WAIT_APPROVAL"
    assert host.worker_released is True
    # The write body never ran before approval.
    assert side_effects["writes"] == []
    batch_id = outcome.suspend.batch_id
    batch = journal.get_record(batch_id)
    assert batch["state"] == "WAITING_APPROVAL"
    assert batch["pending_action_refs"] == [f"{batch_id}:a0"]
    assert batch["last_model_checkpoint_ref"] is None
    suspension = journal.get_record(f"susp:{batch_id}")
    assert suspension["state"] == "WAITING"
    assert suspension["resume_cursor_ref"] == batch_id
    assert suspension["approval_refs"] == [f"approval:{batch_id}:a0"]
    # One model call produced the batch; no tool message was faked.
    assert len(fake.calls) == 1
    action = journal.get_record(f"{batch_id}:a0")
    assert action["state"] == "WAITING_APPROVAL"


@pytest.mark.asyncio
async def test_resume_reentry_no_model_regeneration(host):
    host, journal, gateway, fake, side_effects = host
    outcome = await host.run_turn("write a note")
    batch_id = outcome.suspend.batch_id
    gateway.approve(f"approval:{batch_id}:a0")
    resumed = await host.resume(batch_id)
    assert resumed.status == "completed"
    assert "all done" in resumed.text
    # Exactly one execution of the write across suspend+resume.
    assert side_effects["writes"] == ["hello"]
    assert gateway.dispatches == [f"{batch_id}:a0"]
    # Model calls: original batch + legitimate replan. No re-generation.
    assert len(fake.calls) == 2
    batch = journal.get_record(batch_id)
    assert batch["state"] == "COMPLETED"
    assert batch["pending_action_refs"] == []
    assert batch["last_model_checkpoint_ref"] is not None
    suspension = journal.get_record(f"susp:{batch_id}")
    assert suspension["state"] == "RESOLVED"
    action = journal.get_record(f"{batch_id}:a0")
    assert action["state"] == "SUCCEEDED"
    assert action["dispatch_claim_ref"] is not None
    claim = journal.get_record(action["dispatch_claim_ref"])
    assert claim["state"] == "SEND_CONFIRMED"


@pytest.mark.asyncio
async def test_resume_without_approval_is_rejected(host):
    host, journal, gateway, fake, side_effects = host
    outcome = await host.run_turn("write a note")
    with pytest.raises(ApprovalRequired):
        await host.resume(outcome.suspend.batch_id)
    assert side_effects["writes"] == []
    assert len(fake.calls) == 1


@pytest.mark.asyncio
async def test_revoked_approval_blocks_sender(host):
    host, journal, gateway, fake, side_effects = host
    outcome = await host.run_turn("write a note")
    approval_ref = f"approval:{outcome.suspend.batch_id}:a0"
    gateway.approve(approval_ref)
    gateway.revoke(approval_ref)
    with pytest.raises(ApprovalRequired):
        await host.resume(outcome.suspend.batch_id)
    assert side_effects["writes"] == []


@pytest.mark.asyncio
async def test_allow_path_runs_without_suspension(
    tmp_path,
    identity,
    agent_factory,
    side_effects,
):
    responses = [
        response_with_calls(tool_call("write_note", "fast", "tc-1")),
        final_response("ok"),
    ]
    build, fake = agent_factory(responses)
    journal = Journal(tmp_path / "journal.json")
    gateway = SpikeGateway(journal, rules={"write_note": Decision.ALLOW})
    host = SpikeControlHost(
        journal,
        gateway,
        identity,
        build,
        effects={"write_note": "write"},
        call_counter=lambda: len(fake.calls),
    )
    outcome = await host.run_turn("write a note")
    assert outcome.status == "completed"
    assert side_effects["writes"] == ["fast"]
    assert len(fake.calls) == 2
