# -*- coding: utf-8 -*-
"""M1 compatibility kernel: isolated run contexts + platform execution adapter.

Maps the §9 / C01-C07 obligations onto the 1.0 core without modifying the
Core agent loop:

- C01 immutable ``RunContext`` + a default entry factory
  (:func:`build_isolated_runtime`).
- C02 backend injection — session/skill/hook/audit/credential backends are
  injected through the core ``RuntimeBuilder``/``RuntimeContext`` seams.
- C03 module-global remediation — directory/credential/tool-root sources
  consult the bound ``WorkspacePaths`` (core ``workspace`` module) instead of
  import-time constants; unbound legacy behavior is unchanged.
- C04 explicit execution environment — ``WorkspacePaths.tool_root`` confines
  file/shell tools per context.
- C06 Agent execution boundary / checkpoint adaptation and C07
  RunSuspendRequest propagation + ResumeTicket reentry are formalized by
  :func:`platform_agent_factory`, which wraps the M0-C ``SpikeControlHost``
  post-construction injection seam.

The invasive ``agent.py``/``engine.py`` hardening (R2 gather swallow, R3
failure message pollution, R5 mid-batch resume seam) is deferred until those
files are clean; this kernel uses injection + post-construction assignment
only.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from dashscope_agenticx.config import Config
from dashscope_agenticx.runtime import Runtime, RuntimeBuilder
from dashscope_agenticx.workspace import WorkspacePaths

from .contracts.dto import RunContext

if TYPE_CHECKING:
    from .execution.host import PlatformExecutor, PlatformToolCoordinator


@dataclass
class IsolatedRuntime:
    """One run context bound to its own workspace, registries and backends."""

    run_context: RunContext
    workspace_paths: WorkspacePaths
    runtime: Runtime

    def create_agent(
        self,
        system_prompt: str,
        session_id: str | None = None,
        *,
        oneshot: bool = False,
    ) -> Any:
        return self.runtime.create_agent(
            system_prompt,
            session_id,
            oneshot=oneshot,
        )

    def activate(self, *, tool_registry=None):
        return self.runtime.activate(tool_registry=tool_registry)

    async def aclose(self) -> None:
        await self.runtime.aclose()


def build_isolated_runtime(
    run_context: RunContext,
    *,
    workspace_root: Path | str,
    config: Config | None = None,
    tool_root: Path | str | None = None,
    secret_backend: Any = None,
    extensions_prepared: bool = False,
) -> IsolatedRuntime:
    """Build a fully isolated core Runtime for one immutable RunContext.

    Two calls with different ``workspace_root`` values in the same process
    never share registry/session/config/memory/tool-root/credentials. The core
    Runtime depends on no platform database — backends are injected, and the
    default local backends are file/in-memory only.
    """
    # A platform Run must never fall back to the process cwd for its tool
    # root: bind it to the host-authorized workspace root unless explicitly
    # overridden. Core keeps its local cwd default for non-platform use.
    effective_tool_root = (
        tool_root if tool_root is not None else workspace_root
    )
    paths = WorkspacePaths.from_root(
        workspace_root,
        tool_root=effective_tool_root,
    )
    cfg = config if config is not None else Config()
    runtime = RuntimeBuilder(
        cfg,
        workspace_paths=paths,
        secret_backend=secret_backend,
        extensions_prepared=extensions_prepared,
    ).build()
    return IsolatedRuntime(
        run_context=run_context,
        workspace_paths=paths,
        runtime=runtime,
    )


def platform_agent_factory(
    isolated: IsolatedRuntime,
    *,
    provider: Any,
    system_prompt: str,
    max_turns: int = 6,
    session_id: str | None = None,
) -> Callable[[PlatformExecutor, PlatformToolCoordinator], Any]:
    """C02/C06/C07 seam for ``SpikeControlHost``.

    Builds a real Core Agent wired to the isolated context's injected backends,
    then attaches the platform executor/coordinator by post-construction
    assignment (the same seam ``execution/control.py`` uses). The Core agent
    loop is never modified.
    """
    ctx = isolated.runtime.context

    def build(
        executor: PlatformExecutor,
        coordinator: PlatformToolCoordinator,
    ) -> Any:
        from dashscope_agenticx.agent import Agent

        session_path = None
        if session_id:
            session_path = ctx.session_manager.get_history_path(session_id)
        agent = Agent(
            provider=provider,
            executor=executor,
            max_turns=max_turns,
            provider_name="tongyi",
            model_name="kernel-model",
            system_prompt=system_prompt,
            session_path=session_path,
            hook_bus=ctx.hook_bus,
            tool_registry=ctx.tool_registry,
            skill_manager=ctx.skill_manager,
            session_manager=ctx.session_manager,
            runtime_config=isolated.runtime.config,
            runtime_id=ctx.runtime_id,
            capability_tools=ctx.capability_tools,
        )
        agent.tool_coordinator = coordinator
        return agent

    return build


def main() -> int:
    """Fail-closed worker entrypoint (the deploy worker image CMD).

    The production worker vertical slice — PG queue claim, isolated runtime,
    unique sender, audit/Outbox and recovery — is NOT wired, so this refuses
    to run instead of exiting 0 and letting the container report itself
    healthy.
    """
    print(
        "agenticx worker entrypoint is not wired: the production worker loop "
        "is gated (no PG queue/model/audit/Outbox vertical slice)",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
