# -*- coding: utf-8 -*-
"""B04 spike 5: full process rebuild between suspend and resume.

Host A suspends and is discarded. Host B is built from scratch over the same
durable journal file (new Journal/Gateway/Coordinator/Agent objects) and
resumes without any in-memory state from A. Proves recovery depends only on
committed records, and the checkpoint cursor chains across the rebuild.
"""

from __future__ import annotations

import pytest

from dashscope_agenticx_platform.execution import (
    Decision,
    Journal,
    SpikeControlHost,
    SpikeGateway,
)

from helpers import final_response, response_with_calls, tool_call


@pytest.mark.asyncio
async def test_resume_after_full_process_rebuild(
    tmp_path,
    identity,
    agent_factory,
    side_effects,
):
    journal_path = tmp_path / "journal.json"
    responses_a = [
        response_with_calls(tool_call("write_note", "durable", "tc-1")),
        final_response("all done"),
    ]
    build_a, fake_a = agent_factory(responses_a)
    journal_a = Journal(journal_path)
    gateway_a = SpikeGateway(
        journal_a,
        rules={"write_note": Decision.REQUIRE_APPROVAL},
    )
    host_a = SpikeControlHost(
        journal_a,
        gateway_a,
        identity,
        build_a,
        effects={"write_note": "write"},
        call_counter=lambda: len(fake_a.calls),
    )
    outcome = await host_a.run_turn("write a note")
    assert outcome.status == "suspended"
    batch_id = outcome.suspend.batch_id
    gateway_a.approve(f"approval:{batch_id}:a0")
    baseline_revision = journal_a.state()["records"]["checkpoint:run-spike:0"][
        "revision"
    ]

    # --- process rebuild: nothing from host_a survives except the journal ---
    del host_a, gateway_a, journal_a, build_a
    responses_b = [final_response("all done")]
    build_b, fake_b = agent_factory(responses_b)
    journal_b = Journal(journal_path)
    gateway_b = SpikeGateway(
        journal_b,
        rules={"write_note": Decision.REQUIRE_APPROVAL},
    )
    host_b = SpikeControlHost(
        journal_b,
        gateway_b,
        identity,
        build_b,
        effects={"write_note": "write"},
        call_counter=lambda: len(fake_b.calls),
    )
    resumed = await host_b.resume(batch_id)
    assert resumed.status == "completed"
    assert "all done" in resumed.text
    assert side_effects["writes"] == ["durable"]
    assert len(fake_a.calls) == 1
    assert len(fake_b.calls) == 1
    batch = journal_b.get_record(batch_id)
    assert batch["state"] == "COMPLETED"
    # Checkpoint cursor chained across the rebuild instead of restarting at 0.
    new_checkpoint_ref = batch["last_model_checkpoint_ref"]
    new_checkpoint = journal_b.get_record(new_checkpoint_ref["ref"])
    assert new_checkpoint["revision"] == baseline_revision + 1
    assert new_checkpoint["previous_revision"] == baseline_revision
    assert (
        journal_b.get_record("checkpoint:run-spike:0")["state"] == "SUPERSEDED"
    )
    assert journal_b.get_record(f"susp:{batch_id}")["state"] == "RESOLVED"
