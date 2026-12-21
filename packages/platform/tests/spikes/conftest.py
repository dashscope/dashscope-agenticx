# -*- coding: utf-8 -*-
"""Shared fixtures for M0-C execution spikes.

Builds a REAL Agent (real Executor subclass, real ToolCoordinator subclass,
real run_events loop) against a scripted provider and an isolated agenticx
home, so spikes never touch the developer's real config or the network.
"""

# pylint: disable=redefined-outer-name,unused-argument,protected-access
from __future__ import annotations

import importlib

import pytest

from dashscope_agenticx_platform.execution import RunIdentity

from dashscope_agenticx.agent import Agent
from dashscope_agenticx.providers.base import LLMChunk, LLMResponse
from dashscope_agenticx.providers.profile import ProviderChain, ProviderProfile
from dashscope_agenticx.session import SessionManager, set_session_manager
from dashscope_agenticx.tools.registry import ToolDefinition, ToolRegistry


class ScriptedProvider:
    """Deterministic provider: one scripted LLMResponse per model call."""

    def __init__(self, responses: list[LLMResponse]):
        self.responses = list(responses)
        self.calls: list[list[dict]] = []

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


def provider_chain(fake) -> ProviderChain:
    profile = ProviderProfile(
        name="tongyi",
        provider="tongyi",
        model="spike-model",
        api_key="sk-fake",
        base_url=None,
        protocol="openai",
    )
    chain = ProviderChain([profile])
    chain._instances[0] = fake
    return chain


def _patch(monkeypatch, module_name, attr, value):
    monkeypatch.setattr(importlib.import_module(module_name), attr, value)


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTICX_DISABLE_MIGRATION", "1")
    monkeypatch.setenv("AGENTICX_ACCEPTANCE", "0")
    home = tmp_path / "home"
    home.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    global_agenticx = home / ".agenticx"
    workspace_agenticx = workspace / ".agenticx"
    for attr, value in {
        "CONFIG_DIR": global_agenticx,
        "CONFIG_FILE": global_agenticx / "config.toml",
        "WORKSPACE_DIR": workspace_agenticx,
        "WORKSPACE_CONFIG_FILE": workspace_agenticx / "config.toml",
        "WORKSPACE_SYSTEM_PROMPT_FILE": workspace_agenticx
        / "system-prompt.md",
    }.items():
        _patch(monkeypatch, "dashscope_agenticx.config", attr, value)
    _patch(
        monkeypatch,
        "dashscope_agenticx.agent",
        "WORKSPACE_DIR",
        workspace_agenticx,
    )
    _patch(
        monkeypatch,
        "dashscope_agenticx.extensions",
        "GLOBAL_EXTENSIONS_FILE",
        global_agenticx / "custom-extensions.toml",
    )
    _patch(
        monkeypatch,
        "dashscope_agenticx.extensions",
        "WORKSPACE_EXTENSIONS_FILE",
        workspace_agenticx / "custom-extensions.toml",
    )
    _patch(
        monkeypatch,
        "dashscope_agenticx.audit",
        "_AUDIT_FILE",
        workspace_agenticx / "audit.log",
    )
    _patch(
        monkeypatch,
        "dashscope_agenticx.session",
        "WORKSPACE_DIR",
        workspace_agenticx,
    )
    _patch(
        monkeypatch,
        "dashscope_agenticx.platforms.local.history",
        "WORKSPACE_DIR",
        workspace_agenticx,
    )
    monkeypatch.chdir(workspace)
    set_session_manager(SessionManager(workspace_agenticx))
    return {"home": home, "workspace": workspace}


@pytest.fixture
def side_effects():
    return {"writes": [], "reads": []}


@pytest.fixture
def registry(side_effects, isolated_home):
    reg = ToolRegistry()

    def read_note(text: str) -> str:
        side_effects["reads"].append(text)
        return f"read:{text}"

    def write_note(text: str) -> str:
        side_effects["writes"].append(text)
        target = isolated_home["workspace"] / "note.txt"
        target.write_text(text, encoding="utf-8")
        return f"wrote:{text}"

    reg.register(
        ToolDefinition(
            name="read_note",
            description="Read a note (read-only, concurrency safe).",
            func=read_note,
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        ),
    )
    reg.register(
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
    return reg


@pytest.fixture
def identity():
    return RunIdentity(
        scope={
            "deployment_id": "dep-spike",
            "tenant_id": "tenant-spike",
            "workspace_id": "ws-spike",
        },
        task_id="task-spike",
        run_id="run-spike",
        environment_ref="env-lease-spike",
    )


@pytest.fixture
def agent_factory(registry):
    def _make(responses):
        fake = ScriptedProvider(responses)

        def build(executor, coordinator):
            agent = Agent(
                provider=provider_chain(fake),
                executor=executor,
                max_turns=6,
                provider_name="tongyi",
                model_name="spike-model",
                system_prompt="You are the M0-C spike assistant.",
                tool_registry=registry,
            )
            agent.tool_coordinator = coordinator
            return agent

        return build, fake

    return _make
