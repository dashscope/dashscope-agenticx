# -*- coding: utf-8 -*-
"""Guided ticket-dispatch expert: controlled seed + read-only tools +
deterministic offline provider over the real Core event loop.

The seed is host-authored (ControlledSeedCatalog), never workspace-supplied,
and never PUBLISHED. Advice is an independent hand-checked oracle decision:
the provider's completion alone is not acceptance. No write tool exists here;
dispatch effects belong to DispatchWriteTarget behind approval.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import AsyncIterator, Callable

from dashscope_agenticx.agent import Agent
from dashscope_agenticx.audit import AuditLogger, bind_audit_logger
from dashscope_agenticx.config import Config
from dashscope_agenticx.events import AgentEventType
from dashscope_agenticx.executor import Executor
from dashscope_agenticx.memory.manager import MemoryManager
from dashscope_agenticx.providers.base import LLMChunk, LLMResponse, ToolCall
from dashscope_agenticx.skills.manager import SkillManager
from dashscope_agenticx.tools.registry import ToolDefinition, ToolRegistry
from dashscope_agenticx.workspace import bind_workspace_paths

from ...contracts.dto import RunContext
from ...experts.seed import ControlledSeedCatalog, SeedDefinition
from ...kernel import build_isolated_runtime
from ..dto import content_digest
from .fixtures import TicketFixture, ticket_fixture

EXPERT_ID = "expert-seed-ticket-dispatch"
EXPERT_VERSION = "0.1.0"
TICKET_TOOL = "demo_read_ticket"
OWNERSHIP_TOOL = "demo_read_ownership"
DISPATCH_TO_TEAM = "team-b"
SYSTEM_PROMPT = "核对合成工单与两个归属来源，仅使用本次运行提供的只读工具；证据冲突时转人工，绝不派发。"
USER_TASK = "核对当前工单的两个归属来源，给出派发或转人工建议。"

_TICKET_PARAMS = {
    "type": "object",
    "properties": {"ticket_id": {"type": "string"}},
    "required": ["ticket_id"],
}


def ticket_seed() -> SeedDefinition:
    digest = content_digest(
        {
            "expert_id": EXPERT_ID,
            "expert_version": EXPERT_VERSION,
            "system_prompt": SYSTEM_PROMPT,
            "allowed_tools": [TICKET_TOOL, OWNERSHIP_TOOL],
        },
    )
    return SeedDefinition(
        expert_id=EXPERT_ID,
        expert_version=EXPERT_VERSION,
        expert_digest=digest,
        artifact_ref={
            "ref": f"obj://artifacts/{EXPERT_ID}-{EXPERT_VERSION}",
            "digest": digest,
        },
        compatibility={
            "runtime_version_range": ">=1.1.0,<2.0.0",
            "python_range": ">=3.10,<3.15",
        },
        build_ref="build://plans/guided-ticket-dispatch",
        system_prompt=SYSTEM_PROMPT,
        allowed_tools=(TICKET_TOOL, OWNERSHIP_TOOL),
    )


def ticket_seed_catalog() -> ControlledSeedCatalog:
    catalog = ControlledSeedCatalog()
    catalog.author(ticket_seed())
    return catalog


def seed_execution_ref(scope: dict) -> dict:
    """Schema-valid ExpertExecutionRef pinned to the controlled seed."""
    seed = ticket_seed()
    return {
        "schema_version": 1,
        "contract_id": "ExpertExecutionRef",
        "scope": dict(scope),
        "expert_id": seed.expert_id,
        "expert_version": seed.expert_version,
        "expert_digest": seed.expert_digest,
        "artifact_ref": dict(seed.artifact_ref),
        "compatibility": dict(seed.compatibility),
        "build_ref": seed.build_ref,
        "seed": True,
        "status": "SEEDED",
    }


@dataclass(frozen=True)
class Advice:
    ticket_id: str
    recommendation: str
    to_team: str | None
    reason: str


class TicketOfflineProvider:
    """Deterministic Provider: request both tools, then advise on evidence."""

    def __init__(self, ticket_id: str) -> None:
        self.ticket_id = ticket_id
        self.calls = 0

    async def aclose(self) -> None:
        pass

    async def chat(  # pylint: disable=unused-argument
        self,
        messages: list[dict],
        tools=None,
        response_format=None,
    ) -> LLMResponse:
        self.calls += 1
        evidence = {
            msg["name"]: json.loads(msg["content"])
            for msg in messages
            if msg.get("role") == "tool"
            and msg.get("name") in (TICKET_TOOL, OWNERSHIP_TOOL)
        }
        if TICKET_TOOL not in evidence or OWNERSHIP_TOOL not in evidence:
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        "ticket",
                        TICKET_TOOL,
                        {"ticket_id": self.ticket_id},
                    ),
                    ToolCall(
                        "ownership",
                        OWNERSHIP_TOOL,
                        {"ticket_id": self.ticket_id},
                    ),
                ],
            )
        owners = {
            source["owner_team"]
            for source in evidence[OWNERSHIP_TOOL]["sources"]
        }
        if len(owners) == 1:
            advice = Advice(
                self.ticket_id,
                "dispatch",
                DISPATCH_TO_TEAM,
                "ownership_sources_agree",
            )
        else:
            advice = Advice(
                self.ticket_id,
                "manual",
                None,
                "ownership_sources_conflict",
            )
        return LLMResponse(content=json.dumps(asdict(advice)))

    async def chat_stream(
        self,
        messages: list[dict],
        tools=None,
        response_format=None,
    ) -> AsyncIterator[LLMChunk]:
        response = await self.chat(messages, tools, response_format)
        if response.tool_calls:
            yield LLMChunk(
                tool_calls=response.tool_calls,
                finish_reason="tool_calls",
            )
        else:
            yield LLMChunk(
                delta_content=response.content,
                finish_reason="end_turn",
            )


def _registry(fixture: TicketFixture) -> ToolRegistry:
    registry = ToolRegistry()

    @registry.register(
        ToolDefinition(
            name=TICKET_TOOL,
            description="读取本租户的合成工单（只读）",
            parameters=_TICKET_PARAMS,
        ),
    )
    def read_ticket(ticket_id: str) -> str:
        if ticket_id != fixture.ticket["ticket_id"]:
            raise KeyError(ticket_id)
        return json.dumps(fixture.evidence)

    @registry.register(
        ToolDefinition(
            name=OWNERSHIP_TOOL,
            description="读取工单归属的两个独立来源（只读）",
            parameters=_TICKET_PARAMS,
        ),
    )
    def read_ownership(ticket_id: str) -> str:
        if ticket_id != fixture.ticket["ticket_id"]:
            raise KeyError(ticket_id)
        return json.dumps(
            {
                "ticket_id": ticket_id,
                "sources": list(fixture.ownership_sources),
            },
        )

    return registry


async def run_ticket_agent(
    run_context: RunContext,
    ticket_id: str,
    workspace: Path,
    record: Callable[[dict], None],
) -> dict:
    """Run the real Core loop in an isolated runtime; advise, never write."""
    fixture = ticket_fixture(run_context.tenant_id, ticket_id)
    seed = ticket_seed()
    provider = TicketOfflineProvider(ticket_id)
    tools = _registry(fixture)
    isolated = build_isolated_runtime(
        run_context,
        workspace_root=workspace,
        config=Config(memory_enabled=False, session_persist=False),
        tool_root=workspace,
    )
    output: str | None = None
    completed_tools: set[str] = set()
    try:
        ctx = isolated.runtime.context
        with (
            bind_workspace_paths(isolated.workspace_paths),
            bind_audit_logger(
                AuditLogger(isolated.workspace_paths.audit_file),
            ),
        ):
            async with Agent(
                provider=provider,
                executor=Executor(),
                max_turns=3,
                system_prompt=seed.system_prompt,
                allow_delegate=False,
                allowed_tools=[TICKET_TOOL, OWNERSHIP_TOOL],
                hook_bus=ctx.hook_bus,
                memory_manager=MemoryManager(workspace),
                skill_manager=SkillManager(tool_registry=tools),
                session_manager=ctx.session_manager,
                tool_registry=tools,
                runtime_config=isolated.runtime.config,
                provider_name="offline",
                model_name="guided-ticket-fixture",
            ) as agent:
                async for event in agent.run_events(USER_TASK):
                    if event.type == AgentEventType.TOOL_FINISHED:
                        name = event.payload["name"]
                        ok = event.payload["success"]
                        if ok:
                            completed_tools.add(name)
                        record({"tool": name, "ok": ok})
                    elif event.type == AgentEventType.TURN_FINISHED:
                        output = event.payload["output"]
    finally:
        await isolated.aclose()
    advice = json.loads(output or "null")
    expected = {"ticket_id": ticket_id, **asdict(fixture.expected)}
    return {
        "advice": advice,
        "acceptance": (
            "VERIFIED"
            if advice == expected
            and completed_tools == {TICKET_TOOL, OWNERSHIP_TOOL}
            else "UNVERIFIED"
        ),
        "model_calls": provider.calls,
        "expert_id": seed.expert_id,
        "expert_version": seed.expert_version,
        "expert_digest": seed.expert_digest,
    }
