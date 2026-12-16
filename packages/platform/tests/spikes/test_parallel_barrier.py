# -*- coding: utf-8 -*-
"""B04 spike 2: parallel batch barrier + ordered pairing + partial resume.

parallel_readonly is only for verified concurrency-safe read-only no-approval
batches; write/unknown/mixed/pending-approval batches are serial. The model
checkpoint is published only after the WHOLE batch has terminal results in
the original order. A control exception inside gather is never rendered as
tool text nor closed as Cancelled.
"""

# pylint: disable=unused-variable
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.execution import (
    Admission,
    Decision,
    Journal,
    SpikeControlHost,
    SpikeGateway,
)

from helpers import final_response, response_with_calls, tool_call


def _host(
    tmp_path,
    identity,
    agent_factory,
    responses,
    rules,
    effects,
    concurrency_safe=None,
):
    build, fake = agent_factory(responses)
    journal = Journal(tmp_path / "journal.json")
    gateway = SpikeGateway(journal, rules=rules)
    host = SpikeControlHost(
        journal,
        gateway,
        identity,
        build,
        effects=effects,
        concurrency_safe=concurrency_safe or set(),
        call_counter=lambda: len(fake.calls),
    )
    return host, journal, gateway, fake


def _tool_order(journal, run_id):
    checkpoints = [
        r
        for r in journal.records_of("RunCheckpointManifest")
        if r["run_id"] == run_id and r["state"] == "COMMITTED"
    ]
    latest = max(checkpoints, key=lambda r: r["revision"])
    history = journal.get_object(latest["model_history_ref"])
    return [m["tool_call_id"] for m in history if m.get("role") == "tool"]


@pytest.mark.asyncio
async def test_parallel_readonly_ordered_pairing(
    tmp_path,
    identity,
    agent_factory,
    side_effects,
):
    responses = [
        response_with_calls(
            tool_call("read_note", "a", "tc-0"),
            tool_call("read_note", "b", "tc-1"),
            tool_call("read_note", "c", "tc-2"),
        ),
        final_response("ok"),
    ]
    host, journal, gateway, fake = _host(
        tmp_path,
        identity,
        agent_factory,
        responses,
        rules={},
        effects={"read_note": "read"},
        concurrency_safe={"read_note"},
    )
    outcome = await host.run_turn("read three")
    assert outcome.status == "completed"
    batch = journal.records_of("ToolBatchRecord")[0]
    assert batch["dispatch_mode"] == "parallel_readonly"
    assert batch["state"] == "COMPLETED"
    assert batch["last_model_checkpoint_ref"] is not None
    assert _tool_order(journal, identity.run_id) == ["tc-0", "tc-1", "tc-2"]
    assert sorted(side_effects["reads"]) == ["a", "b", "c"]
    assert len(fake.calls) == 2


@pytest.mark.asyncio
async def test_mixed_batch_is_serial(
    tmp_path,
    identity,
    agent_factory,
    side_effects,
):
    responses = [
        response_with_calls(
            tool_call("read_note", "a", "tc-0"),
            tool_call("write_note", "b", "tc-1"),
        ),
        final_response("ok"),
    ]
    host, journal, gateway, fake = _host(
        tmp_path,
        identity,
        agent_factory,
        responses,
        rules={},
        effects={"read_note": "read", "write_note": "write"},
        concurrency_safe={"read_note"},
    )
    outcome = await host.run_turn("mixed")
    assert outcome.status == "completed"
    batch = journal.records_of("ToolBatchRecord")[0]
    assert batch["dispatch_mode"] == "serial"
    assert _tool_order(journal, identity.run_id) == ["tc-0", "tc-1"]
    assert side_effects["writes"] == ["b"]


@pytest.mark.asyncio
async def test_pending_approval_serial_reuses_completed_sibling(
    tmp_path,
    identity,
    agent_factory,
    side_effects,
):
    responses = [
        response_with_calls(
            tool_call("read_note", "a", "tc-0"),
            tool_call("write_note", "b", "tc-1"),
        ),
        final_response("ok"),
    ]
    host, journal, gateway, fake = _host(
        tmp_path,
        identity,
        agent_factory,
        responses,
        rules={"write_note": Decision.REQUIRE_APPROVAL},
        effects={"read_note": "read", "write_note": "write"},
        concurrency_safe={"read_note"},
    )
    outcome = await host.run_turn("mixed approval")
    assert outcome.status == "suspended"
    batch_id = outcome.suspend.batch_id
    batch = journal.get_record(batch_id)
    assert batch["dispatch_mode"] == "serial"
    assert batch["state"] == "WAITING_APPROVAL"
    assert len(batch["terminal_result_refs"]) == 1
    assert batch["pending_action_refs"] == [f"{batch_id}:a1"]
    assert batch["last_model_checkpoint_ref"] is None
    assert side_effects["reads"] == ["a"]
    assert side_effects["writes"] == []

    gateway.approve(f"approval:{batch_id}:a1")
    resumed = await host.resume(batch_id)
    assert resumed.status == "completed"
    # Completed sibling reused, not re-executed.
    assert side_effects["reads"] == ["a"]
    assert side_effects["writes"] == ["b"]
    assert _tool_order(journal, identity.run_id) == ["tc-0", "tc-1"]
    assert len(fake.calls) == 2


@pytest.mark.asyncio
async def test_sender_suspend_inside_gather_not_rendered_as_text(
    tmp_path,
    identity,
    agent_factory,
    side_effects,
):
    responses = [
        response_with_calls(
            tool_call("read_note", "a", "tc-0"),
            tool_call("read_note", "b", "tc-1"),
            tool_call("read_note", "c", "tc-2"),
        ),
        final_response("ok"),
    ]
    build, fake = agent_factory(responses)
    journal = Journal(tmp_path / "journal.json")

    class FlakyGateway(SpikeGateway):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.failed_once = False

        def reverify_send(self, ctx):
            if ctx.action_id.endswith(":a1") and not self.failed_once:
                self.failed_once = True
                return Admission(
                    Decision.REQUIRE_APPROVAL,
                    approval_ref=f"approval:{ctx.action_id}",
                    reason="sender re-check",
                )
            return super().reverify_send(ctx)

    gateway = FlakyGateway(journal, rules={})
    host = SpikeControlHost(
        journal,
        gateway,
        identity,
        build,
        effects={"read_note": "read"},
        concurrency_safe={"read_note"},
        call_counter=lambda: len(fake.calls),
    )
    outcome = await host.run_turn("read three")
    assert outcome.status == "suspended"
    batch_id = outcome.suspend.batch_id
    batch = journal.get_record(batch_id)
    assert batch["dispatch_mode"] == "parallel_readonly"
    assert f"{batch_id}:a1" in batch["pending_action_refs"]
    assert len(batch["terminal_result_refs"]) == 2
    assert sorted(side_effects["reads"]) == ["a", "c"]
    # No fake "Error:" tool text was committed for the suspended action.
    for ref in batch["terminal_result_refs"]:
        assert "RunSuspendRequest" not in journal.get_object(ref)["text"]

    resumed = await host.resume(batch_id)
    assert resumed.status == "completed"
    assert sorted(side_effects["reads"]) == ["a", "b", "c"]
    assert _tool_order(journal, identity.run_id) == ["tc-0", "tc-1", "tc-2"]
