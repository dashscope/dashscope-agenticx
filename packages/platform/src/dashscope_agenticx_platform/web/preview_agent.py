# -*- coding: utf-8 -*-
"""Offline, read-only Agent fixture for the loopback Web preview."""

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
from dashscope_agenticx.hooks import HookBus
from dashscope_agenticx.memory.manager import MemoryManager
from dashscope_agenticx.providers.base import LLMChunk, LLMResponse, ToolCall
from dashscope_agenticx.session import SessionManager
from dashscope_agenticx.skills.manager import SkillManager
from dashscope_agenticx.tools.registry import ToolDefinition, ToolRegistry
from dashscope_agenticx.workspace import WorkspacePaths, bind_workspace_paths

ORDERS = "demo_read_orders"
PAYMENTS = "demo_read_payments"
SYSTEM_PROMPT = "核对合成订单与收款，仅使用本次运行提供的只读工具。"
USER_TASK = "核对当前租户的示例订单和收款，汇总金额并列出差异订单。"


@dataclass(frozen=True)
class Report:
    order_count: int
    orders_total_cents: int
    payments_total_cents: int
    variance_cents: int
    exception_ids: tuple[str, ...]


@dataclass(frozen=True)
class Fixture:
    orders: tuple[tuple[str, int], ...]
    payments: tuple[tuple[str, int], ...]
    expected: Report  # Hand-checked independently of the provider's logic.


FIXTURES = {
    "north": Fixture(
        (("N-101", 12000), ("N-102", 8500), ("N-103", 16500)),
        (("N-101", 12000), ("N-102", 8000), ("N-103", 16500)),
        Report(3, 37000, 36500, 500, ("N-102",)),
    ),
    "south": Fixture(
        (("S-201", 9900), ("S-202", 14300)),
        (("S-201", 9900),),
        Report(2, 24200, 9900, 14300, ("S-202",)),
    ),
}


class OfflineProvider:
    """Deterministic Provider: request tools, then reconcile outputs."""

    def __init__(self) -> None:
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
            and msg.get("name") in (ORDERS, PAYMENTS)
        }
        if not evidence:
            return LLMResponse(
                tool_calls=[
                    ToolCall("orders", ORDERS, {}),
                    ToolCall("payments", PAYMENTS, {}),
                ],
            )
        orders = dict(evidence[ORDERS])
        payments = dict(evidence[PAYMENTS])
        ordered, paid = sum(orders.values()), sum(payments.values())
        report = Report(
            len(orders),
            ordered,
            paid,
            ordered - paid,
            tuple(
                sorted(
                    key
                    for key in orders.keys() | payments.keys()
                    if orders.get(key) != payments.get(key)
                ),
            ),
        )
        return LLMResponse(content=json.dumps(asdict(report)))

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


def _registry(fixture: Fixture) -> ToolRegistry:
    registry = ToolRegistry()

    @registry.register(ToolDefinition(ORDERS, "读取本租户的合成订单"))
    def read_orders() -> str:
        return json.dumps(fixture.orders)

    @registry.register(ToolDefinition(PAYMENTS, "读取本租户的合成收款"))
    def read_payments() -> str:
        return json.dumps(fixture.payments)

    return registry


async def run_preview_agent(
    tenant_id: str,
    workspace: Path,
    record: Callable[[dict], None],
) -> dict:
    """Run the real Core event loop with exactly two scoped fixture tools."""
    fixture = FIXTURES[tenant_id]
    provider = OfflineProvider()
    tools = _registry(fixture)
    paths = WorkspacePaths.from_root(workspace, tool_root=workspace)
    output: str | None = None
    completed_tools: set[str] = set()
    with (
        bind_workspace_paths(paths),
        bind_audit_logger(AuditLogger(paths.audit_file)),
    ):
        async with Agent(
            provider=provider,
            executor=Executor(),
            max_turns=3,
            system_prompt=SYSTEM_PROMPT,
            allow_delegate=False,
            allowed_tools=[ORDERS, PAYMENTS],
            hook_bus=HookBus(paths.hooks_file),
            memory_manager=MemoryManager(workspace),
            skill_manager=SkillManager(tool_registry=tools),
            session_manager=SessionManager(workspace),
            tool_registry=tools,
            runtime_config=Config(memory_enabled=False, session_persist=False),
            provider_name="offline",
            model_name="preview-fixture",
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
    report = json.loads(output or "null")
    # Compare JSON-shaped values; the offline provider's completion is not
    # on its own an acceptance signal, and no cloud usage is simulated.
    expected = json.loads(json.dumps(asdict(fixture.expected)))
    return {
        "report": report,
        "acceptance": (
            "VERIFIED"
            if report == expected and completed_tools == {ORDERS, PAYMENTS}
            else "UNVERIFIED"
        ),
        "model_calls": provider.calls,
    }
