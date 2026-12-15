# -*- coding: utf-8 -*-
"""E00a — controlled seed build plan + factory (M2, infra-independent).

Turns a RESOLVED seed into a build plan and constructs an isolated core Runtime
per scope through the M1 IO-free adapter (``build_isolated_runtime``). Two
scopes (e.g. two tenants) build two runtimes that share no registry/session/
config/memory/tool-root/credentials.

This is construction ONLY. It never runs the agent, never calls a model or
gateway, and never touches a business connection or production sandbox. The
returned ``agent_factory`` seam is where M3-A injects real provider/gateway
adapters; M4-B verifies execution. "build passes" != "execution success".
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..contracts.dto import RunContext
from ..kernel import (
    IsolatedRuntime,
    build_isolated_runtime,
    platform_agent_factory,
)
from .seed import ResolutionResult


class BuildRejected(ValueError):
    """A build was attempted on a non-RESOLVED seed."""


@dataclass(frozen=True)
class BuildPlan:
    build_ref: str
    expert_id: str
    expert_version: str
    expert_digest: str
    scope: dict
    system_prompt: str
    allowed_tools: tuple[str, ...]


def build_plan(result: ResolutionResult) -> BuildPlan:
    if not result.resolved or result.seed is None:
        raise BuildRejected(
            f"cannot build a {result.status} seed ({result.reason})",
        )
    seed = result.seed
    return BuildPlan(
        build_ref=seed.build_ref,
        expert_id=seed.expert_id,
        expert_version=seed.expert_version,
        expert_digest=seed.expert_digest,
        scope=dict(result.ref["scope"]),
        system_prompt=seed.system_prompt,
        allowed_tools=seed.allowed_tools,
    )


def _build_run_context(plan: BuildPlan) -> RunContext:
    """Construction-time context (not a live run) for the isolated runtime."""
    scope = plan.scope
    tag = f"{plan.expert_id}-{plan.expert_version}"
    return RunContext(
        schema_version=1,
        contract_id="RunContext",
        deployment_id=scope["deployment_id"],
        deployment_recovery_generation=0,
        tenant_id=scope["tenant_id"],
        workspace_id=scope["workspace_id"],
        actor_id="build-authority",
        actor_type="system",
        source_client="sdk",
        execution_identity=None,
        delivery_profile_ref=None,
        host_context_ref=None,
        host_adapter_revision=None,
        task_id=f"build-task-{tag}",
        run_id=f"build-{tag}",
        parent_run_id=None,
        session_id=f"build-session-{tag}",
        expert_id=plan.expert_id,
        expert_version=plan.expert_version,
        expert_digest=plan.expert_digest,
        policy_ref="policy-build",
        policy_revision=1,
        quota_ref="quota-build",
        environment_ref="env-build",
        credential_refs=[],
        deadline="2026-12-15T00:00:00Z",
    )


@dataclass
class BuildResult:
    plan: BuildPlan
    isolated: IsolatedRuntime
    build_passed: bool = True

    def agent_factory(
        self,
        provider: Any,
        *,
        max_turns: int = 6,
        session_id: str | None = None,
    ) -> Callable[..., Any]:
        """The M3-A injection seam: bind real adapters to the seed prompt.

        Calling this constructs the agent factory closure; it does NOT execute
        the agent or call the model.
        """
        return platform_agent_factory(
            self.isolated,
            provider=provider,
            system_prompt=self.plan.system_prompt,
            max_turns=max_turns,
            session_id=session_id,
        )

    async def aclose(self) -> None:
        await self.isolated.aclose()


class SeedBuildFactory:
    """Constructs isolated runtimes for resolved seeds. No execution."""

    def build(
        self,
        result: ResolutionResult,
        *,
        workspace_root: Path | str,
        config: Any = None,
        tool_root: Path | str | None = None,
        secret_backend: Any = None,
    ) -> BuildResult:
        plan = build_plan(result)
        isolated = build_isolated_runtime(
            _build_run_context(plan),
            workspace_root=workspace_root,
            config=config,
            tool_root=tool_root,
            secret_backend=secret_backend,
        )
        return BuildResult(plan=plan, isolated=isolated)
