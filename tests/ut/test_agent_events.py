# -*- coding: utf-8 -*-
"""Typed AgentEvent stream regressions for the 1.0 runtime API."""

from __future__ import annotations

import pytest

from dashscope_agenticx.agent import Agent
from dashscope_agenticx.engine import (
    ModelInvoker,
    RunGuards,
    SessionPersistence,
    ToolCoordinator,
)
from dashscope_agenticx.events import (
    AgentEvent,
    AgentEventEnvelope,
    AgentEventType,
)
from dashscope_agenticx.executor import Executor
from dashscope_agenticx.providers.base import LLMChunk, ToolCall
from dashscope_agenticx.tools.registry import (
    PermissionLevel,
    ToolDefinition,
    ToolRegistry,
)


@pytest.mark.asyncio
async def test_reasoning_events_are_typed_and_redacted():
    class Provider:
        async def chat(self, *args, **kwargs):
            from dashscope_agenticx.providers.base import LLMResponse

            return LLMResponse(content="summary")

        async def chat_stream(self, *args, **kwargs):
            yield LLMChunk(
                delta_reasoning_content="password=private-value",
                delta_content="done",
                finish_reason="stop",
            )

    agent = Agent(Provider(), Executor(), system_prompt="events")
    events = [event async for event in agent.run_events("think")]
    reasoning = [
        event
        for event in events
        if event.type == AgentEventType.REASONING_DELTA
    ]
    assert len(reasoning) == 1
    assert "private-value" not in reasoning[0].payload["text"]


@pytest.mark.asyncio
async def test_agent_context_manager_closes_provider_and_prevents_reuse():
    from unittest.mock import AsyncMock

    provider = AsyncMock()
    agent = Agent(provider, Executor(), system_prompt="events")
    async with agent:
        pass
    await agent.aclose()
    provider.aclose.assert_awaited_once()
    with pytest.raises(RuntimeError, match="closed"):
        await anext(agent.run_events("after close"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    ["create_plan", "complete_step", "clear_plan"],
)
async def test_successful_plan_tools_emit_snapshots(name):
    local_registry = ToolRegistry()
    agent = Agent(
        _TextProvider(),
        Executor(auto_approve=True),
        system_prompt="events",
        tool_registry=local_registry,
    )
    tracker = agent.memory_manager.session.plan
    tracker.create_plan("password=private-value", ["first", "second"])

    async def update():
        if name == "create_plan":
            return tracker.create_plan("password=private-value", ["new"])
        if name == "complete_step":
            tracker.mark_step_complete(0)
        else:
            tracker.clear_plan()
        return "updated"

    local_registry.register(
        ToolDefinition(
            name=name,
            description="plan update",
            func=update,
            permission=PermissionLevel.AUTO,
        ),
    )
    events = []
    agent._event_sink = events.append
    await agent._execute_tool(ToolCall(id="plan", name=name, arguments={}))
    changes = [
        event for event in events if event.type == AgentEventType.PLAN_UPDATED
    ]
    assert len(changes) == 1
    assert "private-value" not in str(changes[0].payload)
    if name == "clear_plan":
        assert changes[0].payload["plan"] is None
    elif name == "complete_step":
        assert changes[0].payload["plan"]["steps"][0]["completed"]


@pytest.mark.asyncio
async def test_compression_emits_message_counts(monkeypatch):
    from unittest.mock import AsyncMock

    agent = Agent(_TextProvider(), Executor(), system_prompt="events")
    agent.messages = [{"role": "user", "content": "old"}] * 4
    compressed = [{"role": "user", "content": "summary"}]
    monkeypatch.setattr(
        "dashscope_agenticx.compression.compress_messages",
        AsyncMock(return_value=compressed),
    )
    events = []
    agent._event_sink = events.append
    await agent._auto_compress()
    assert events[0].type == AgentEventType.COMPRESSION_COMPLETED
    assert events[0].payload == {"old_count": 4, "new_count": 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_provider_fallback_emits_redacted_transition(streaming):
    from unittest.mock import AsyncMock

    from dashscope_agenticx.events import bind_provider_event_sink
    from dashscope_agenticx.providers.base import LLMResponse
    from dashscope_agenticx.providers.profile import (
        ProviderChain,
        ProviderProfile,
    )

    class Failing:
        async def chat_stream(self, *args, **kwargs):
            raise RuntimeError("timeout password=private-value")
            yield LLMChunk()

    first = Failing()
    first.chat = AsyncMock(
        side_effect=RuntimeError("timeout password=private-value"),
    )
    second = _TextProvider()
    second.chat = AsyncMock(return_value=LLMResponse(content="done"))
    profiles = [
        ProviderProfile(
            name=name,
            provider="openai",
            model=name,
            api_key="test",
        )
        for name in ("primary", "backup")
    ]
    chain = ProviderChain(profiles)
    chain._instances = {0: first, 1: second}
    events = []
    with bind_provider_event_sink(
        lambda kind, payload: events.append((kind, payload)),
    ):
        if streaming:
            assert [chunk async for chunk in chain.chat_stream([])]
        else:
            await chain.chat([])
    assert len(events) == 1
    assert events[0][0] == AgentEventType.PROVIDER_SWITCHED
    assert events[0][1]["to"]["provider"] == "backup"
    assert "private-value" not in str(events)


class _TextProvider:
    async def chat(self, *args, **kwargs):
        raise AssertionError("streaming path expected")

    async def chat_stream(self, messages, tools=None, response_format=None):
        del messages, tools, response_format
        yield LLMChunk(delta_content="hello ")
        yield LLMChunk(
            delta_content="world",
            usage={
                "input_tokens": 3,
                "output_tokens": 2,
                "total_tokens": 5,
            },
            finish_reason="stop",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["write_file", "delegate", "subagent_invoke"])
async def test_child_tool_restrictions_are_enforced_at_execution(name):
    from unittest.mock import MagicMock

    action = MagicMock(return_value="executed")
    local_registry = ToolRegistry()
    local_registry.register(
        ToolDefinition(
            name=name,
            description="restricted",
            func=action,
            permission=PermissionLevel.AUTO,
        ),
    )
    agent = Agent(
        _TextProvider(),
        Executor(auto_approve=True),
        system_prompt="restricted",
        tool_registry=local_registry,
        allowed_tools=["read_file"],
        allow_delegate=False,
    )
    result = await agent._execute_tool(
        ToolCall(id="blocked", name=name, arguments={}),
    )
    assert "not allowed" in result
    action.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wrapped,truncated",
    [(True, False), (False, False), (True, True)],
)
async def test_model_invoker_recovers_arguments_before_trace_and_permission(
    wrapped,
    truncated,
):
    from unittest.mock import MagicMock

    runtime_registry = ToolRegistry()
    runtime_registry.register(
        ToolDefinition(
            name="run_command",
            description="run",
            permission=PermissionLevel.CONFIRM,
            parameters={
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        ),
    )
    arguments = (
        {"arguments": '{"command": "pwd"}'} if wrapped else {"command": "pwd"}
    )

    class Provider:
        async def chat_stream(self, *args, **kwargs):
            yield LLMChunk(
                tool_calls=[
                    ToolCall(
                        id="one",
                        name="run_command",
                        arguments=arguments,
                        truncated=truncated,
                    ),
                ],
                finish_reason="tool_calls",
            )

    agent = Agent(
        Provider(),
        Executor(),
        system_prompt="test",
        tool_registry=runtime_registry,
    )
    trace = MagicMock()
    agent.trace_logger = trace
    invocations = [item async for item in ModelInvoker().invoke(agent, [], [])]
    invocation = invocations[-1]
    expected = arguments if truncated else {"command": "pwd"}
    assert invocation.tool_calls[0].arguments == expected
    assert (
        trace.log_llm_call.call_args.kwargs["response"]["tool_calls"][0][
            "arguments"
        ]
        == expected
    )
    assert agent.executor.get_stats()["api_calls"] == 1
    assert agent.executor.get_stats()["usage_calls"] == 0


@pytest.mark.asyncio
async def test_model_usage_chunks_count_one_api_call():
    class Provider(_TextProvider):
        async def chat_stream(self, *args, **kwargs):
            yield LLMChunk(
                usage={
                    "input_tokens": 10,
                    "output_tokens": 1,
                    "total_tokens": 11,
                },
            )
            yield LLMChunk(
                delta_content="done",
                usage={
                    "input_tokens": 10,
                    "output_tokens": 2,
                    "total_tokens": 12,
                },
                finish_reason="stop",
            )

    agent = Agent(
        Provider(),
        Executor(),
        system_prompt="test",
        tool_registry=ToolRegistry(),
    )
    events = [event async for event in agent.run_events("test")]
    stats = agent.executor.get_stats()
    assert stats["api_calls"] == stats["usage_calls"] == 1
    assert stats["token_usage"]["total_tokens"] == 12
    assert (
        len(
            [
                event
                for event in events
                if event.type == AgentEventType.USAGE_UPDATED
            ],
        )
        == 2
    )


def test_event_envelope_name_and_engine_components_are_public():
    assert AgentEvent is AgentEventEnvelope
    event = AgentEventEnvelope(type=AgentEventType.RUN_STARTED)
    assert event.schema_version == "1.0"
    assert AgentEventType.PERMISSION_REQUESTED.value == "permission.requested"
    assert AgentEventType.ARTIFACT_CREATED.value == "artifact.created"

    agent = Agent(
        _TextProvider(),
        Executor(auto_approve=True),
        system_prompt="events",
    )
    assert isinstance(agent.model_invoker, ModelInvoker)
    assert isinstance(agent.tool_coordinator, ToolCoordinator)
    assert isinstance(agent.run_guards, RunGuards)
    assert isinstance(agent.session_persistence, SessionPersistence)


@pytest.mark.asyncio
async def test_run_events_emits_typed_ordered_metadata():
    agent = Agent(
        _TextProvider(),
        Executor(auto_approve=True),
        system_prompt="events",
        runtime_id="runtime-1",
        agent_id="agent-1",
    )

    events = [event async for event in agent.run_events("say hello")]
    types = [event.type for event in events]

    assert types[0] == AgentEventType.RUN_STARTED
    assert AgentEventType.MESSAGE_DELTA in types
    assert AgentEventType.USAGE_UPDATED in types
    assert types[-1] == AgentEventType.TURN_FINISHED
    assert [event.sequence for event in events] == list(
        range(1, len(events) + 1),
    )
    assert {event.runtime_id for event in events} == {"runtime-1"}
    assert {event.agent_id for event in events} == {"agent-1"}
    assert len({event.run_id for event in events}) == 1
    assert len({event.turn_id for event in events}) == 1
    assert events[-1].payload["output"] == "hello world"


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["ok", "x" * 9000])
async def test_run_events_emits_tool_lifecycle(value):
    runtime_registry = ToolRegistry()

    async def echo(value: str):
        return f"echo:{value}"

    runtime_registry.register(
        ToolDefinition(
            name="mcp_event_echo",
            description="echo",
            permission=PermissionLevel.AUTO,
            func=echo,
            parameters={
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
            },
        ),
    )

    class Provider:
        def __init__(self):
            self.calls = 0

        async def chat(self, *args, **kwargs):
            raise AssertionError("streaming path expected")

        async def chat_stream(
            self,
            messages,
            tools=None,
            response_format=None,
        ):
            del messages, tools, response_format
            self.calls += 1
            if self.calls == 1:
                yield LLMChunk(
                    tool_calls=[
                        ToolCall(
                            id="echo-1",
                            name="mcp_event_echo",
                            arguments={"value": value},
                        ),
                    ],
                    finish_reason="tool_calls",
                )
            else:
                yield LLMChunk(delta_content="done", finish_reason="stop")

    agent = Agent(
        Provider(),
        Executor(auto_approve=True),
        system_prompt="events",
        tool_registry=runtime_registry,
    )
    events = [event async for event in agent.run_events("echo")]

    started = [e for e in events if e.type == AgentEventType.TOOL_STARTED]
    finished = [e for e in events if e.type == AgentEventType.TOOL_FINISHED]
    assert len(started) == 1
    assert len(finished) == 1
    assert started[0].payload["tool_call_id"] == "echo-1"
    assert finished[0].payload["success"] is True
    expected = f"echo:{value}"
    assert finished[0].payload["result"] == expected[:8000]
    assert finished[0].payload["result_truncated"] is (len(expected) > 8000)
    tool_deltas = [
        event
        for event in events
        if event.type == AgentEventType.MESSAGE_DELTA
        and event.payload.get("kind") == "tool"
    ]
    assert len(tool_deltas) == 1
    assert tool_deltas[0].payload["tool_call_id"] == "echo-1"
    assert tool_deltas[0].payload["name"] == "mcp_event_echo"
    preview = expected[:200] + "..." if len(expected) > 200 else expected
    assert (
        tool_deltas[0].payload["text"] == f"\n[mcp_event_echo] →\n{preview}\n"
    )


@pytest.mark.asyncio
async def test_run_events_emits_permission_lifecycle():
    runtime_registry = ToolRegistry()

    async def guarded(secret: str):
        return "ok"

    runtime_registry.register(
        ToolDefinition(
            name="guarded",
            description="guarded",
            permission=PermissionLevel.CONFIRM,
            func=guarded,
            parameters={
                "type": "object",
                "properties": {"secret": {"type": "string"}},
                "required": ["secret"],
            },
        ),
    )

    class Provider:
        def __init__(self):
            self.calls = 0

        async def chat(self, *args, **kwargs):
            raise AssertionError("streaming path expected")

        async def chat_stream(
            self,
            messages,
            tools=None,
            response_format=None,
        ):
            del messages, tools, response_format
            self.calls += 1
            if self.calls == 1:
                yield LLMChunk(
                    tool_calls=[
                        ToolCall(
                            id="guarded-1",
                            name="guarded",
                            arguments={"secret": "sk-sensitive-value"},
                        ),
                    ],
                    finish_reason="tool_calls",
                )
            else:
                yield LLMChunk(delta_content="done", finish_reason="stop")

    agent = Agent(
        Provider(),
        Executor(auto_approve=True),
        system_prompt="events",
        tool_registry=runtime_registry,
    )
    events = [event async for event in agent.run_events("guarded")]
    requested = [
        event
        for event in events
        if event.type == AgentEventType.PERMISSION_REQUESTED
    ]
    resolved = [
        event
        for event in events
        if event.type == AgentEventType.PERMISSION_RESOLVED
    ]
    assert len(requested) == 1
    assert len(resolved) == 1
    assert requested[0].payload["tool"] == "guarded"
    assert "sk-sensitive-value" not in str(requested[0].payload)
    assert resolved[0].payload["allowed"] is True


@pytest.mark.asyncio
async def test_run_events_emits_sandbox_status(monkeypatch):
    from dashscope_agenticx import sandbox

    runtime_registry = ToolRegistry()

    async def run_command(command: str):
        return command

    runtime_registry.register(
        ToolDefinition(
            name="run_command",
            description="shell",
            permission=PermissionLevel.AUTO,
            func=run_command,
            parameters={
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        ),
    )
    monkeypatch.setattr(sandbox, "is_enabled", lambda: True)
    monkeypatch.setattr(sandbox, "detect_backend", lambda: sandbox.BWRAP)

    class Provider:
        def __init__(self):
            self.calls = 0

        async def chat(self, *args, **kwargs):
            raise AssertionError("streaming path expected")

        async def chat_stream(
            self,
            messages,
            tools=None,
            response_format=None,
        ):
            del messages, tools, response_format
            self.calls += 1
            if self.calls == 1:
                yield LLMChunk(
                    tool_calls=[
                        ToolCall(
                            id="shell-1",
                            name="run_command",
                            arguments={"command": "echo ok"},
                        ),
                    ],
                    finish_reason="tool_calls",
                )
            else:
                yield LLMChunk(delta_content="done", finish_reason="stop")

    agent = Agent(
        Provider(),
        Executor(auto_approve=True),
        system_prompt="events",
        tool_registry=runtime_registry,
    )
    events = [event async for event in agent.run_events("shell")]
    statuses = [
        event
        for event in events
        if event.type == AgentEventType.SANDBOX_STATUS
    ]
    assert len(statuses) == 1
    assert statuses[0].payload == {
        "enabled": True,
        "available": True,
        "active": True,
        "backend": "bwrap",
    }


@pytest.mark.asyncio
async def test_run_events_emits_artifact_before_turn_finished(
    tmp_path,
    monkeypatch,
):
    from dashscope_agenticx import deliverable

    artifact = tmp_path / "report.txt"
    artifact.write_text("result", encoding="utf-8")
    monkeypatch.setattr(
        deliverable,
        "collect_deliverables",
        lambda messages: [artifact],
    )
    agent = Agent(
        _TextProvider(),
        Executor(auto_approve=True),
        system_prompt="events",
    )
    events = [event async for event in agent.run_events("report")]
    types = [event.type for event in events]
    artifact_event = next(
        event
        for event in events
        if event.type == AgentEventType.ARTIFACT_CREATED
    )
    assert artifact_event.payload == {
        "path": str(artifact.resolve()),
        "name": "report.txt",
        "size": 6,
    }
    assert types.index(AgentEventType.ARTIFACT_CREATED) < types.index(
        AgentEventType.TURN_FINISHED,
    )


@pytest.mark.asyncio
async def test_run_events_emits_error_before_reraising():
    class Provider:
        async def chat(self, *args, **kwargs):
            raise AssertionError("streaming path expected")

        async def chat_stream(
            self,
            messages,
            tools=None,
            response_format=None,
        ):
            del messages, tools, response_format
            raise ValueError("provider exploded")
            yield  # pragma: no cover

    agent = Agent(
        Provider(),
        Executor(auto_approve=True),
        system_prompt="events",
    )
    events = []
    with pytest.raises(ValueError, match="provider exploded"):
        async for event in agent.run_events("fail"):
            events.append(event)

    error = [event for event in events if event.type == AgentEventType.ERROR]
    assert len(error) == 1
    assert error[0].payload["error_type"] == "ValueError"
    assert "provider exploded" in error[0].payload["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_procedural_paths_are_opt_in_and_omit_raw_turn_data(
    enabled,
    monkeypatch,
    tmp_path,
):
    import json

    monkeypatch.chdir(tmp_path)
    if enabled:
        monkeypatch.setenv("AGENTICX_RECORD_PATHS", "1")
    else:
        monkeypatch.delenv("AGENTICX_RECORD_PATHS", raising=False)

    class Provider(_TextProvider):
        calls = 0

        async def chat_stream(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield LLMChunk(
                    delta_reasoning_content="private-reasoning-marker",
                    tool_calls=[
                        ToolCall(
                            id="raw-provider-call-id",
                            name="run_command",
                            arguments={
                                "command": "gh run view private-run --log-failed",
                            },
                        ),
                    ],
                    finish_reason="tool_calls",
                )
            else:
                yield LLMChunk(
                    delta_content="private-answer",
                    finish_reason="stop",
                )

    tools = ToolRegistry()
    tools.register(
        ToolDefinition(
            name="run_command",
            description="inspect run",
            func=lambda command: "private-tool-output [exit code: 1]",
            permission=PermissionLevel.AUTO,
        ),
    )
    agent = Agent(
        Provider(),
        Executor(),
        memory=None,
        system_prompt="events",
        tool_registry=tools,
    )
    # The CLI text projection must record paths even with factual memory off.
    output = "".join(
        [text async for text in agent.run_stream("private-request")],
    )
    assert "private-answer" in output
    files = list((tmp_path / ".agenticx" / "procedural-paths").glob("*.json"))
    assert len(files) == int(enabled)
    if not enabled:
        return
    text = files[0].read_text(encoding="utf-8")
    assert all(
        secret not in text
        for secret in (
            "private-request",
            "private-reasoning-marker",
            "raw-provider-call-id",
            "private-run",
            "private-tool-output",
            "private-answer",
        )
    )
    record = json.loads(text)
    assert record["turn_state"] == "completed"
    assert record["status"] == "candidate"
    start, finish = record["events"]
    assert (start["kind"], start["action"]) == (
        "action.started",
        "ci.read_logs",
    )
    assert finish["kind"] == "action.finished"
    assert finish["action_seq"] == start["seq"]
    assert (finish["ok"], finish["signal"], finish["exit_code"]) == (
        False,
        "exit_code",
        1,
    )
    assert finish["at_ms"] >= start["at_ms"]


@pytest.mark.asyncio
async def test_procedural_path_records_refusal_without_running_tool(
    monkeypatch,
    tmp_path,
):
    import json

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTICX_RECORD_PATHS", "1")
    agent = Agent(_TextProvider(), Executor(), allowed_tools=["read_file"])

    async def refused_stream(_):
        outcome = await agent._execute_tool(
            ToolCall(
                id="raw-id",
                name="run_command",
                arguments={"command": "gh run rerun private-target"},
            ),
        )
        assert "not allowed" in outcome
        yield "stopped"

    monkeypatch.setattr(agent, "_run_text_stream", refused_stream)
    for _ in range(2):
        assert [event async for event in agent.run_events("test refusal")]
    records = []
    for path in (tmp_path / ".agenticx" / "procedural-paths").glob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert "private-target" not in text
        record = json.loads(text)
        records.append(record)
        (event,) = record["events"]
        assert event["kind"] == "action.skipped"
        assert event["action"] == "ci.rerun"
        assert event["reason"] == "not_allowed"
    assert sorted(r["turn_index"] for r in records) == [1, 2]
    assert len({r["series_id"] for r in records}) == 1
    assert len({r["run_id"] for r in records}) == 2


@pytest.mark.asyncio
async def test_interrupted_procedural_path_is_not_complete(
    monkeypatch,
    tmp_path,
):
    import json

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTICX_RECORD_PATHS", "1")
    agent = Agent(_TextProvider(), Executor())

    async def partial_stream(_):
        agent._emit_event(
            AgentEventType.TOOL_STARTED,
            {"name": "read_file", "tool_call_id": "pending"},
        )
        yield "partial"

    monkeypatch.setattr(agent, "_run_text_stream", partial_stream)
    events = agent.run_events("test interruption")
    assert (await anext(events)).type == AgentEventType.RUN_STARTED
    assert (await anext(events)).type == AgentEventType.TOOL_STARTED
    await events.aclose()
    (path,) = (tmp_path / ".agenticx" / "procedural-paths").glob("*.json")
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["turn_state"] == "interrupted"
    assert record["status"] == "candidate"
    assert [event["kind"] for event in record["events"]] == ["action.started"]


def test_procedural_path_allows_only_safe_fields_and_bounds_events(tmp_path):
    import json

    from dashscope_agenticx.procedural_paths import PathRecorder

    recorder = PathRecorder(tmp_path, "a" * 32)
    recorder.observe(
        AgentEventType.PERMISSION_RESOLVED,
        {
            "tool": "write_file",
            "outcome": "denied",
            "arguments": {"path": "private-file"},
        },
    )
    recorder.observe(
        AgentEventType.PLAN_UPDATED,
        {
            "plan": {
                "goal": "private-goal",
                "steps": [{"description": "private-step", "completed": True}],
            },
        },
    )
    recorder.verification(ok=False, withheld=True)
    for _ in range(300):
        recorder.observe(
            AgentEventType.TOOL_STARTED,
            {"name": "custom-private-tool"},
        )
    path = recorder.save("completed")
    text = path.read_text(encoding="utf-8")
    record = json.loads(text)
    assert "private" not in text
    assert record["status"] == "candidate"
    assert len(record["events"]) == 256
    assert record["truncated_events"] == 47
    denied, plan, check, custom = record["events"][:4]
    assert denied["kind"] == "permission.blocked"
    assert (plan["steps"], plan["completed"]) == (1, 1)
    assert (
        check["kind"] == "check.observed"
        and check["answer_withheld"]
        and not check["passed"]
    )
    assert custom["action"] == "tool.other"


@pytest.mark.parametrize("component", [".agenticx", "procedural-paths"])
def test_procedural_path_refuses_redirected_storage(component, tmp_path):
    from dashscope_agenticx.procedural_paths import PathRecorder

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    other = tmp_path / "unrelated"
    other.mkdir()
    link = workspace / ".agenticx"
    if component == "procedural-paths":
        link.mkdir()
        link /= component
    try:
        link.symlink_to(other, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks unavailable")
    recorder = PathRecorder(workspace, "b" * 32)
    recorder.refusal("read_file", {}, "not_allowed")
    with pytest.raises(OSError, match="symlink"):
        recorder.save("completed")
    assert not list(other.iterdir())


@pytest.fixture
def reviewed_path_trace(tmp_path):
    from dashscope_agenticx.path_library import PathLibrary
    from dashscope_agenticx.procedural_paths import PathRecorder

    library = PathLibrary(tmp_path)
    recorder = PathRecorder(tmp_path, "e" * 32)
    for identifier, command, success in (
        ("failed", "gh run rerun private-run", False),
        ("logs", "gh run view private-run --log-failed", True),
        ("settings", "gh api private-page", True),
    ):
        recorder.observe(
            AgentEventType.TOOL_STARTED,
            {
                "tool_call_id": identifier,
                "name": "run_command",
                "arguments": {"command": command},
            },
        )
        recorder.observe(
            AgentEventType.TOOL_FINISHED,
            {
                "tool_call_id": identifier,
                "success": success,
                "signal_kind": "exit_code",
                "exit_code": 0 if success else 1,
                "result": "private-output",
            },
        )
    recorder.verification(ok=True, withheld=False)
    trace = recorder.save("completed")
    receipt = dict(
        schema_version=1,
        verdict="passed",
        run_id=recorder.run_id,
        trace_sha256=library.trace_digest(recorder.run_id),
        verifier="fixture-review-v1",
        evidence_id="qdr-008.replay-a",
        card_id="pages-diagnosis",
        scope="ci.docs-pages.v1",
        branch="inspect-settings",
        trigger=["deploy.not-found"],
        stop_if=["permission.denied"],
        verify=["checks.passed"],
        step_starts=[3, 5],
    )
    return library, trace, receipt


def test_path_library_pins_verified_branch_and_preserves_old_snapshot(
    reviewed_path_trace,
):
    library, trace, receipt = reviewed_path_trace
    original = trace.read_bytes()
    empty = library.freeze([])
    first = library.promote(receipt)
    assert library.promote(receipt) == first
    card = library.card(first)
    assert card["status"] == "verified"
    assert card["steps"] == [
        {"action": "ci.read_logs", "trace_step": 3},
        {"action": "gh.api", "trace_step": 5},
    ]
    assert "private" not in str(card)
    early = library.freeze([first])
    second = library.promote(
        {**receipt, "verify": ["checks.passed", "pages.zh.ok"]},
    )
    assert second != first
    late = library.freeze([second])
    assert late != early
    assert library.snapshot(empty)["cards"] == []
    assert library.snapshot(early)["cards"][0]["revision"] == first
    assert library.snapshot(late)["cards"][0]["revision"] == second
    with pytest.raises(ValueError, match="one revision per card branch"):
        library.freeze([first, second])
    assert trace.read_bytes() == original


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"verdict": "failed"}, "passing independent"),
        ({"trace_sha256": "f" * 64}, "trace hash mismatch"),
        ({"step_starts": [1]}, "successful routable"),
        ({"step_starts": [2]}, "successful routable"),
        ({"step_starts": [5, 3]}, "ordered unique"),
        ({"scope": "curl http://example.test"}, "invalid receipt tag"),
    ],
)
def test_path_library_refuses_unverified_steps_or_mismatched_receipts(
    reviewed_path_trace,
    changes,
    message,
):
    library, trace, receipt = reviewed_path_trace
    assert (
        trace.exists()
    )  # Even a trace with a passing built-in check needs a separate receipt.
    with pytest.raises(ValueError, match=message):
        library.promote({**receipt, **changes})
    assert not (library.workspace / ".agenticx" / "path-library").exists()


@pytest.mark.parametrize(
    "field, value",
    [("turn_state", "interrupted"), ("truncated_events", 1)],
)
def test_path_library_does_not_promote_incomplete_trace(
    reviewed_path_trace,
    field,
    value,
):
    import json

    library, trace, receipt = reviewed_path_trace
    candidate = json.loads(trace.read_text())
    candidate[field] = value
    trace.write_text(json.dumps(candidate))
    with pytest.raises(ValueError, match="completed, untruncated"):
        library.promote(
            {
                **receipt,
                "trace_sha256": library.trace_digest(receipt["run_id"]),
            },
        )


def test_path_library_detects_tampering_in_pinned_card(reviewed_path_trace):
    library, _, receipt = reviewed_path_trace
    card = library.promote(receipt)
    snapshot = library.freeze([card])
    path = (
        library.workspace
        / ".agenticx"
        / "path-library"
        / "cards"
        / f"{card}.json"
    )
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="hash mismatch"):
        library.snapshot(snapshot)
    with pytest.raises(ValueError, match="existing revision is corrupt"):
        library.promote(receipt)


def test_path_library_refuses_receipt_or_storage_outside_workspace(
    reviewed_path_trace,
    tmp_path,
):
    import json

    library, _, receipt = reviewed_path_trace
    file = tmp_path / "receipt.json"
    file.write_text(json.dumps(receipt))
    store = tmp_path / ".agenticx" / "path-library"
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    with pytest.raises(ValueError, match="local workspace file"):
        library.promote_file(tmp_path.parent / "not-in-workspace.json")
    try:
        store.symlink_to(unrelated, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks unavailable")
    with pytest.raises(ValueError, match="path directory is a symlink"):
        library.promote_file(file)
    assert not list(unrelated.iterdir())
