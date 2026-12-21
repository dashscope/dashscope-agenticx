# -*- coding: utf-8 -*-
"""M1 compatibility kernel: isolated run contexts (C01-C04), Core independence
from the platform DB, and the C06/C07 platform execution adapter formalized
over the real Agent loop via the M0-C SpikeControlHost seam."""

# pylint: disable=unused-argument,protected-access
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dashscope_agenticx_platform.contracts.dto import RunContext
from dashscope_agenticx_platform.execution import (
    Decision,
    Journal,
    RunIdentity,
    SpikeControlHost,
    SpikeGateway,
)
from dashscope_agenticx_platform.kernel import (
    build_isolated_runtime,
    platform_agent_factory,
)

from dashscope_agenticx.config import Config
from dashscope_agenticx.providers.base import LLMChunk, LLMResponse, ToolCall
from dashscope_agenticx.providers.profile import ProviderChain, ProviderProfile
from dashscope_agenticx.tools.registry import ToolDefinition
from dashscope_agenticx.workspace import (
    bound_workspace_paths,
    effective_tool_root,
)
from dashscope_agenticx.skills.store import get_skills_dir
from dashscope_agenticx.platforms.local.memory import _workspace_memory_dir


class ScriptedProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def chat_stream(self, messages, tools=None, response_format=None):
        self.calls.append(messages)
        index = min(len(self.calls) - 1, len(self.responses) - 1)
        response = self.responses[index]
        if response.content:
            yield LLMChunk(delta_content=response.content)
        for call in response.tool_calls:
            yield LLMChunk(tool_calls=[call])
        yield LLMChunk(
            finish_reason="tool_calls" if response.tool_calls else "end_turn",
        )

    async def chat(self, messages, tools=None, response_format=None):
        self.calls.append(messages)
        index = min(len(self.calls) - 1, len(self.responses) - 1)
        return self.responses[index]


def provider_chain(fake):
    profile = ProviderProfile(
        name="tongyi",
        provider="tongyi",
        model="kernel-model",
        api_key="sk-fake",
        base_url=None,
        protocol="openai",
    )
    chain = ProviderChain([profile])
    chain._instances[0] = fake
    return chain


def _run_context(run_id, tenant_id, workspace_id):
    return RunContext(
        schema_version=1,
        contract_id="RunContext",
        deployment_id="dep-kernel",
        deployment_recovery_generation=0,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        actor_id="actor-kernel",
        actor_type="USER",
        source_client="sdk",
        execution_identity=None,
        delivery_profile_ref=None,
        host_context_ref=None,
        host_adapter_revision=None,
        task_id=f"task-{run_id}",
        run_id=run_id,
        parent_run_id=None,
        session_id=f"session-{run_id}",
        expert_id="expert-kernel",
        expert_version="1",
        expert_digest="sha256:kernel",
        policy_ref="policy-kernel",
        policy_revision=1,
        quota_ref="quota-kernel",
        environment_ref="env-kernel",
        credential_refs=[],
        deadline="2026-12-15T00:00:00Z",
    )


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-fake")
    monkeypatch.setenv("AGENTICX_DISABLE_MIGRATION", "1")
    monkeypatch.setenv("AGENTICX_ACCEPTANCE", "0")
    monkeypatch.chdir(tmp_path)


def _config():
    return Config(user_name="kernel-user", memory_enabled=True)


def test_two_isolated_runtimes_do_not_share_state(tmp_path):
    a = build_isolated_runtime(
        _run_context("run-a", "tenant-a", "ws-a"),
        workspace_root=tmp_path / "a",
        config=_config(),
        tool_root=tmp_path / "a",
    )
    b = build_isolated_runtime(
        _run_context("run-b", "tenant-b", "ws-b"),
        workspace_root=tmp_path / "b",
        config=_config(),
        tool_root=tmp_path / "b",
    )
    try:
        assert a.workspace_paths is not b.workspace_paths
        assert (
            a.runtime.context.tool_registry
            is not b.runtime.context.tool_registry
        )
        assert (
            a.runtime.context.skill_manager
            is not b.runtime.context.skill_manager
        )
        assert (
            a.runtime.context.session_manager
            is not b.runtime.context.session_manager
        )
        assert (
            a.runtime.context.session_manager.workspace_dir == tmp_path / "a"
        )
        assert (
            b.runtime.context.session_manager.workspace_dir == tmp_path / "b"
        )
        assert (
            a.runtime.context.audit_logger._path
            == a.workspace_paths.audit_file
        )
        assert (
            b.runtime.context.audit_logger._path
            == b.workspace_paths.audit_file
        )
        # Memory providers are file-based and rooted in each workspace.
        assert a.runtime.memory._dir == a.workspace_paths.memory_dir
        assert b.runtime.memory._dir == b.workspace_paths.memory_dir

        with a.activate():
            assert bound_workspace_paths() is a.workspace_paths
            assert get_skills_dir() == a.workspace_paths.skills_dir
            assert _workspace_memory_dir() == a.workspace_paths.memory_dir
            assert effective_tool_root() == a.workspace_paths.tool_root
            with b.activate():
                assert bound_workspace_paths() is b.workspace_paths
                assert get_skills_dir() == b.workspace_paths.skills_dir
                assert effective_tool_root() == b.workspace_paths.tool_root
            assert bound_workspace_paths() is a.workspace_paths
        assert bound_workspace_paths() is None
    finally:
        import asyncio

        asyncio.run(a.aclose())
        asyncio.run(b.aclose())


def test_omitted_tool_root_binds_workspace_not_cwd(tmp_path):
    # Finding 7: without an explicit tool_root the platform factory must bind
    # each Run to its own workspace root, never the shared process cwd.
    a = build_isolated_runtime(
        _run_context("run-a", "tenant-a", "ws-a"),
        workspace_root=tmp_path / "a",
        config=_config(),
    )
    b = build_isolated_runtime(
        _run_context("run-b", "tenant-b", "ws-b"),
        workspace_root=tmp_path / "b",
        config=_config(),
    )
    try:
        assert a.workspace_paths.tool_root == tmp_path / "a"
        assert b.workspace_paths.tool_root == tmp_path / "b"
        assert a.workspace_paths.tool_root != b.workspace_paths.tool_root
        with a.activate():
            assert effective_tool_root() == tmp_path / "a"
            assert effective_tool_root() != Path.cwd()
            with b.activate():
                assert effective_tool_root() == tmp_path / "b"
                assert effective_tool_root() != Path.cwd()
    finally:
        import asyncio

        asyncio.run(a.aclose())
        asyncio.run(b.aclose())


def test_core_runtime_uses_file_backends_not_platform_db(tmp_path):
    isolated = build_isolated_runtime(
        _run_context("run-solo", "tenant-solo", "ws-solo"),
        workspace_root=tmp_path / "solo",
        config=_config(),
    )
    try:
        # Core memory backend is the local file provider, not a DB client.
        assert type(isolated.runtime.memory).__name__ == "LocalMemoryClient"
        assert "sqlalchemy" not in sys.modules
    finally:
        import asyncio

        asyncio.run(isolated.aclose())


def _tool_call(name, text, call_id):
    return ToolCall(id=call_id, name=name, arguments={"text": text})


def _response_with_calls(*calls):
    return LLMResponse(content="", tool_calls=list(calls))


def _final_response(text="done"):
    return LLMResponse(content=text)


@pytest.mark.asyncio
async def test_platform_factory_suspend_resume_over_real_loop(tmp_path):
    isolated = build_isolated_runtime(
        _run_context("run-kernel", "tenant-kernel", "ws-kernel"),
        workspace_root=tmp_path / "kernel",
        config=_config(),
        tool_root=tmp_path / "kernel",
    )
    writes = []

    def write_note(text: str) -> str:
        writes.append(text)
        return f"wrote:{text}"

    isolated.runtime.context.tool_registry.register(
        ToolDefinition(
            name="write_note",
            description="Write a note (side effect).",
            func=write_note,
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        ),
    )
    fake = ScriptedProvider(
        [
            _response_with_calls(_tool_call("write_note", "durable", "tc-1")),
            _final_response("all done"),
        ],
    )
    factory = platform_agent_factory(
        isolated,
        provider=provider_chain(fake),
        system_prompt="You are the M1 kernel assistant.",
    )
    identity = RunIdentity(
        scope={
            "deployment_id": "dep-kernel",
            "tenant_id": "tenant-kernel",
            "workspace_id": "ws-kernel",
        },
        task_id="task-run-kernel",
        run_id="run-kernel",
        environment_ref="env-kernel",
    )
    journal_path = tmp_path / "journal.json"
    journal = Journal(journal_path)
    gateway = SpikeGateway(
        journal,
        rules={"write_note": Decision.REQUIRE_APPROVAL},
    )
    host = SpikeControlHost(
        journal,
        gateway,
        identity,
        factory,
        effects={"write_note": "write"},
        call_counter=lambda: len(fake.calls),
    )
    try:
        with isolated.activate():
            outcome = await host.run_turn("write a note")
            assert outcome.status == "suspended"
            batch_id = outcome.suspend.batch_id
            gateway.approve(f"approval:{batch_id}:a0")
            resumed = await host.resume(batch_id)
        assert resumed.status == "completed"
        assert "all done" in resumed.text
        assert writes == ["durable"]
        assert journal.get_record(batch_id)["state"] == "COMPLETED"
    finally:
        await isolated.aclose()
