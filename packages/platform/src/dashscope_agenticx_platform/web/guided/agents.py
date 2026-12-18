# -*- coding: utf-8 -*-
"""Guided parcel-investigation experts: controlled seeds + read-only tools +
deterministic offline providers over the real Core event loop.

The status expert reconciles the status-center snapshot against the whole
chain of scans (intake -> hub -> linehaul -> last-mile). A clean delivery scan
with a lagging status center is correctable; conflicting last-mile reports are
manual-only. Seeds are host-authored (ControlledSeedCatalog), never
workspace-supplied, and never PUBLISHED. Advice is an independent hand-checked
oracle decision: the provider's completion alone is not acceptance. No write
tool exists here; correction effects belong to DispatchWriteTarget behind
approval.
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
from .fixtures import ParcelFixture, parcel_fixture

EXPERT_ID = "expert-seed-parcel-status"
EXPERT_VERSION = "0.1.0"
CANDIDATE_VERSION = "0.2.0"
STATUS_TOOL = "demo_read_status_snapshot"
CHAIN_TOOL = "demo_read_chain_scans"
CORRECT_TO_STATUS = "delivered"
# Candidate v0.2.0 rule change: a clean delivery scan is corrected to the
# re-confirmed signed state (deterministic tie-break), an explainable diff.
CANDIDATE_TO_STATUS = "signed"
SYSTEM_PROMPT = "核对状态中心快照与全链路扫描证据，仅使用本次运行提供的只读工具；末端报告冲突时转人工，绝不擅自修改状态。"
USER_TASK = "核对当前包裹的状态中心与全链路扫描，给出状态修正或转人工建议。"

LOSS_EXPERT_ID = "expert-seed-parcel-loss"
LOSS_EXPERT_VERSION = "0.1.0"
LOSS_TOOL = "demo_read_loss_report"
CLAIMS_TO_STATUS = "claims-hub"
LOSS_SYSTEM_PROMPT = "沿全链路扫描定位断点并核对客户报失，仅使用本次运行提供的只读工具；链路完整未丢失时转人工，绝不擅自开立理赔。"
LOSS_USER_TASK = "排查当前包裹的全链路扫描断点与客户报失，给出开立理赔或转人工建议。"

_PARCEL_PARAMS = {
    "type": "object",
    "properties": {"ticket_id": {"type": "string"}},
    "required": ["ticket_id"],
}


def status_seed() -> SeedDefinition:
    digest = content_digest(
        {
            "expert_id": EXPERT_ID,
            "expert_version": EXPERT_VERSION,
            "system_prompt": SYSTEM_PROMPT,
            "allowed_tools": [STATUS_TOOL, CHAIN_TOOL],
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
        build_ref="build://plans/guided-parcel-status",
        system_prompt=SYSTEM_PROMPT,
        allowed_tools=(STATUS_TOOL, CHAIN_TOOL),
    )


def guided_seed_catalog() -> ControlledSeedCatalog:
    catalog = ControlledSeedCatalog()
    catalog.author(status_seed())
    catalog.author(loss_seed())
    return catalog


def loss_seed() -> SeedDefinition:
    digest = content_digest(
        {
            "expert_id": LOSS_EXPERT_ID,
            "expert_version": LOSS_EXPERT_VERSION,
            "system_prompt": LOSS_SYSTEM_PROMPT,
            "allowed_tools": [CHAIN_TOOL, LOSS_TOOL],
        },
    )
    return SeedDefinition(
        expert_id=LOSS_EXPERT_ID,
        expert_version=LOSS_EXPERT_VERSION,
        expert_digest=digest,
        artifact_ref={
            "ref": f"obj://artifacts/{LOSS_EXPERT_ID}-{LOSS_EXPERT_VERSION}",
            "digest": digest,
        },
        compatibility={
            "runtime_version_range": ">=1.1.0,<2.0.0",
            "python_range": ">=3.10,<3.15",
        },
        build_ref="build://plans/guided-parcel-loss",
        system_prompt=LOSS_SYSTEM_PROMPT,
        allowed_tools=(CHAIN_TOOL, LOSS_TOOL),
    )


def loss_seed_execution_ref(scope: dict) -> dict:
    """Schema-valid ExpertExecutionRef pinned to the controlled loss seed."""
    seed = loss_seed()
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


def seed_execution_ref(scope: dict) -> dict:
    """Schema-valid ExpertExecutionRef pinned to the controlled seed."""
    seed = status_seed()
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


def candidate_digest() -> str:
    return content_digest(
        {
            "expert_id": EXPERT_ID,
            "expert_version": CANDIDATE_VERSION,
            "system_prompt": SYSTEM_PROMPT,
            "allowed_tools": [STATUS_TOOL, CHAIN_TOOL],
            "correct_to_status": CANDIDATE_TO_STATUS,
        },
    )


def digest_for_version(expert_version: str) -> str:
    if expert_version == EXPERT_VERSION:
        return status_seed().expert_digest
    if expert_version == CANDIDATE_VERSION:
        return candidate_digest()
    raise ValueError(f"unknown expert version {expert_version!r}")


def rule_for_version(expert_version: str) -> str:
    """The declared correction target of one pinned version (fail-closed)."""
    if expert_version == EXPERT_VERSION:
        return CORRECT_TO_STATUS
    if expert_version == CANDIDATE_VERSION:
        return CANDIDATE_TO_STATUS
    raise ValueError(f"unknown expert version {expert_version!r}")


def candidate_execution_ref(scope: dict) -> dict:
    digest = candidate_digest()
    return {
        "schema_version": 1,
        "contract_id": "ExpertExecutionRef",
        "scope": dict(scope),
        "expert_id": EXPERT_ID,
        "expert_version": CANDIDATE_VERSION,
        "expert_digest": digest,
        "artifact_ref": {
            "ref": f"obj://artifacts/{EXPERT_ID}-{CANDIDATE_VERSION}",
            "digest": digest,
        },
        "compatibility": dict(status_seed().compatibility),
        "build_ref": "build://plans/guided-parcel-status-candidate",
        "seed": False,
        "status": "RESOLVED",
    }


def candidate_definition(scope: dict, *, status: str = "DRAFT") -> dict:
    """Host-authored candidate asset (seed=False); content != baseline."""
    digest = candidate_digest()
    ref = candidate_execution_ref(scope)
    return {
        "schema_version": 1,
        "contract_id": "ExpertDefinition",
        "scope": dict(scope),
        "expert_id": EXPERT_ID,
        "expert_version": CANDIDATE_VERSION,
        "expert_digest": digest,
        "execution_ref": ref,
        "task_scope": "合成包裹状态全链路核对与修正建议（只读，候选复核确认规则）。",
        "inputs_ref": {"ref": "obj://schemas/guided-parcel-inputs"},
        "outputs_ref": {"ref": "obj://schemas/guided-parcel-outputs"},
        "tool_requirements": [
            {"ref": f"obj://tools/{STATUS_TOOL}"},
            {"ref": f"obj://tools/{CHAIN_TOOL}"},
        ],
        "connection_requirements": [],
        "skill_refs": [],
        "memory_policy_ref": {"ref": "obj://memory/guided-disabled"},
        "acceptance_ref": {"ref": "obj://acceptance/guided-parcel"},
        "owner": {
            "actor_id": "guided-developer",
            "actor_type": "human",
            "execution_identity": None,
        },
        "maintenance": {
            "requirements": "候选规则变化需独立 holdout 评测与人工复核。",
            "review_owner": {
                "actor_id": "guided-approver",
                "actor_type": "human",
                "execution_identity": None,
            },
        },
        "compatibility": dict(status_seed().compatibility),
        "build_ref": ref["build_ref"],
        "seed": False,
        "status": status,
    }


def _last_mile(fixture: ParcelFixture) -> tuple[bool, bool]:
    last = [
        scan for scan in fixture.chain_scans if scan["system"] == "last-mile"
    ]
    signed = any(scan["scan"] == "签收" for scan in last)
    refused = any(scan["scan"] == "拒收" for scan in last)
    return signed, refused


def expected_advice(fixture: ParcelFixture, *, to_team: str) -> dict:
    """Independent hand-derived oracle: chain evidence + the declared rule."""
    signed, refused = _last_mile(fixture)
    if signed and not refused:
        return {
            "ticket_id": fixture.parcel["ticket_id"],
            "recommendation": "dispatch",
            "to_team": to_team,
            "reason": "delivery_scan_status_lag",
        }
    return {
        "ticket_id": fixture.parcel["ticket_id"],
        "recommendation": "manual",
        "to_team": None,
        "reason": "last_mile_reports_conflict",
    }


def expected_loss_advice(fixture: ParcelFixture) -> dict:
    """Independent hand-derived oracle: a broken chain with a loss report is
    claimable; a complete chain (signed) is not lost and is manual-only."""
    signed = any(scan["scan"] == "签收" for scan in fixture.chain_scans)
    if not signed:
        return {
            "ticket_id": fixture.parcel["ticket_id"],
            "recommendation": "dispatch",
            "to_team": CLAIMS_TO_STATUS,
            "reason": "chain_break_at_hub",
        }
    return {
        "ticket_id": fixture.parcel["ticket_id"],
        "recommendation": "manual",
        "to_team": None,
        "reason": "chain_complete_not_lost",
    }


def expected_chain(fixture: ParcelFixture) -> dict:
    """Structural whole-chain timeline derived from the fixture (no body)."""
    dispatch = fixture.expected.recommendation == "dispatch"
    if fixture.scenario == "lost_trace":
        chain = {
            "ticket_id": fixture.parcel["ticket_id"],
            "scans": list(fixture.chain_scans),
            "status_center": fixture.parcel["owner_team"],
            "issue": "chain_break" if dispatch else "chain_complete",
        }
        if fixture.chain_break is not None:
            chain["break_node"] = fixture.chain_break
        return chain
    return {
        "ticket_id": fixture.parcel["ticket_id"],
        "scans": list(fixture.chain_scans),
        "status_center": fixture.parcel["owner_team"],
        "issue": "status_lag" if dispatch else "reports_conflict",
    }


@dataclass(frozen=True)
class Advice:
    ticket_id: str
    recommendation: str
    to_team: str | None
    reason: str


class StatusOfflineProvider:
    """Deterministic Provider: request both tools, then advise on evidence."""

    def __init__(
        self,
        ticket_id: str,
        to_status: str = CORRECT_TO_STATUS,
    ) -> None:
        self.ticket_id = ticket_id
        self.to_status = to_status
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
            and msg.get("name") in (STATUS_TOOL, CHAIN_TOOL)
        }
        if STATUS_TOOL not in evidence or CHAIN_TOOL not in evidence:
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        "status",
                        STATUS_TOOL,
                        {"ticket_id": self.ticket_id},
                    ),
                    ToolCall(
                        "chain",
                        CHAIN_TOOL,
                        {"ticket_id": self.ticket_id},
                    ),
                ],
            )
        last = [
            scan
            for scan in evidence[CHAIN_TOOL]["scans"]
            if scan["system"] == "last-mile"
        ]
        signed = any(scan["scan"] == "签收" for scan in last)
        refused = any(scan["scan"] == "拒收" for scan in last)
        if signed and not refused:
            advice = Advice(
                self.ticket_id,
                "dispatch",
                self.to_status,
                "delivery_scan_status_lag",
            )
        else:
            advice = Advice(
                self.ticket_id,
                "manual",
                None,
                "last_mile_reports_conflict",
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


def _registry(fixture: ParcelFixture) -> ToolRegistry:
    registry = ToolRegistry()

    @registry.register(
        ToolDefinition(
            name=STATUS_TOOL,
            description="读取本租户包裹的状态中心快照（只读）",
            parameters=_PARCEL_PARAMS,
        ),
    )
    def read_status(ticket_id: str) -> str:
        if ticket_id != fixture.parcel["ticket_id"]:
            raise KeyError(ticket_id)
        return json.dumps(
            {
                **fixture.evidence,
                "status_center": fixture.parcel["owner_team"],
            },
        )

    @registry.register(
        ToolDefinition(
            name=CHAIN_TOOL,
            description="读取包裹全链路扫描证据（只读）",
            parameters=_PARCEL_PARAMS,
        ),
    )
    def read_chain(ticket_id: str) -> str:
        if ticket_id != fixture.parcel["ticket_id"]:
            raise KeyError(ticket_id)
        return json.dumps(
            {
                "ticket_id": ticket_id,
                "scans": list(fixture.chain_scans),
            },
        )

    return registry


async def run_status_agent(
    run_context: RunContext,
    ticket_id: str,
    workspace: Path,
    record: Callable[[dict], None],
) -> dict:
    """Run the real Core loop in an isolated runtime; advise, never write."""
    fixture = parcel_fixture(run_context.tenant_id, ticket_id)
    seed = status_seed()
    to_status = rule_for_version(run_context.expert_version)
    provider = StatusOfflineProvider(ticket_id, to_status)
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
                allowed_tools=[STATUS_TOOL, CHAIN_TOOL],
                hook_bus=ctx.hook_bus,
                memory_manager=MemoryManager(workspace),
                skill_manager=SkillManager(tool_registry=tools),
                session_manager=ctx.session_manager,
                tool_registry=tools,
                runtime_config=isolated.runtime.config,
                provider_name="offline",
                model_name="guided-parcel-fixture",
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
    expected = expected_advice(fixture, to_team=to_status)
    return {
        "advice": advice,
        "acceptance": (
            "VERIFIED"
            if advice == expected
            and completed_tools == {STATUS_TOOL, CHAIN_TOOL}
            else "UNVERIFIED"
        ),
        "model_calls": provider.calls,
        "expert_id": run_context.expert_id,
        "expert_version": run_context.expert_version,
        "expert_digest": run_context.expert_digest,
    }


class LossOfflineProvider:
    """Deterministic Provider: request chain + loss report, then advise."""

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
            and msg.get("name") in (CHAIN_TOOL, LOSS_TOOL)
        }
        if CHAIN_TOOL not in evidence or LOSS_TOOL not in evidence:
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        "chain",
                        CHAIN_TOOL,
                        {"ticket_id": self.ticket_id},
                    ),
                    ToolCall(
                        "loss",
                        LOSS_TOOL,
                        {"ticket_id": self.ticket_id},
                    ),
                ],
            )
        signed = any(
            scan["scan"] == "签收" for scan in evidence[CHAIN_TOOL]["scans"]
        )
        if not signed:
            advice = Advice(
                self.ticket_id,
                "dispatch",
                CLAIMS_TO_STATUS,
                "chain_break_at_hub",
            )
        else:
            advice = Advice(
                self.ticket_id,
                "manual",
                None,
                "chain_complete_not_lost",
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


def _loss_registry(fixture: ParcelFixture) -> ToolRegistry:
    registry = ToolRegistry()

    @registry.register(
        ToolDefinition(
            name=CHAIN_TOOL,
            description="读取包裹全链路扫描证据（只读）",
            parameters=_PARCEL_PARAMS,
        ),
    )
    def read_chain(ticket_id: str) -> str:
        if ticket_id != fixture.parcel["ticket_id"]:
            raise KeyError(ticket_id)
        return json.dumps(
            {
                "ticket_id": ticket_id,
                "scans": list(fixture.chain_scans),
            },
        )

    @registry.register(
        ToolDefinition(
            name=LOSS_TOOL,
            description="读取客户报失记录（只读）",
            parameters=_PARCEL_PARAMS,
        ),
    )
    def read_loss(ticket_id: str) -> str:
        if ticket_id != fixture.parcel["ticket_id"]:
            raise KeyError(ticket_id)
        return json.dumps(fixture.loss_report or {"ticket_id": ticket_id})

    return registry


async def run_loss_agent(
    run_context: RunContext,
    ticket_id: str,
    workspace: Path,
    record: Callable[[dict], None],
) -> dict:
    """Run the real Core loop in an isolated runtime; advise, never write."""
    fixture = parcel_fixture(run_context.tenant_id, ticket_id)
    seed = loss_seed()
    provider = LossOfflineProvider(ticket_id)
    tools = _loss_registry(fixture)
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
                allowed_tools=[CHAIN_TOOL, LOSS_TOOL],
                hook_bus=ctx.hook_bus,
                memory_manager=MemoryManager(workspace),
                skill_manager=SkillManager(tool_registry=tools),
                session_manager=ctx.session_manager,
                tool_registry=tools,
                runtime_config=isolated.runtime.config,
                provider_name="offline",
                model_name="guided-parcel-loss-fixture",
            ) as agent:
                async for event in agent.run_events(LOSS_USER_TASK):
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
    expected = expected_loss_advice(fixture)
    return {
        "advice": advice,
        "acceptance": (
            "VERIFIED"
            if advice == expected
            and completed_tools == {CHAIN_TOOL, LOSS_TOOL}
            else "UNVERIFIED"
        ),
        "model_calls": provider.calls,
        "expert_id": run_context.expert_id,
        "expert_version": run_context.expert_version,
        "expert_digest": run_context.expert_digest,
    }
