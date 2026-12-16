# -*- coding: utf-8 -*-
"""Spike ExecutionControlHost (M0-C): unwind, worker release, rebuild, reentry.

The host drives the REAL ``Agent.run_events`` loop. A RunSuspendRequest
unwinds through run_events (agent.py:1103 re-raise) after the coordinator has
committed batch + suspension + checkpoint in one journal transaction. Resume
rebuilds fresh Python objects from the journal (process-rebuild semantics),
re-enters the suspended batch WITHOUT re-calling the model, then continues
the loop with the legitimate replan call.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from dashscope_agenticx.events import AgentEventType

from ..contracts.errors import ApprovalRequired, RunSuspendRequest
from .gateway import SpikeGateway
from .host import PlatformExecutor, PlatformToolCoordinator, RunIdentity
from .store import Journal, digest_of


@dataclass
class TurnOutcome:
    status: str
    text: str
    suspend: RunSuspendRequest | None = None
    model_calls: int = 0


class SpikeControlHost:
    def __init__(
        self,
        journal: Journal,
        gateway: SpikeGateway,
        identity: RunIdentity,
        agent_factory: Callable[
            [PlatformExecutor, PlatformToolCoordinator],
            Any,
        ],
        effects: dict[str, str] | None = None,
        concurrency_safe: set[str] | None = None,
        call_counter: Callable[[], int] | None = None,
    ):
        self.journal = journal
        self.gateway = gateway
        self.identity = identity
        self.agent_factory = agent_factory
        self.effects = effects
        self.concurrency_safe = concurrency_safe
        self.call_counter = call_counter or (lambda: 0)
        self.worker_released = False
        self.resume_count = 0

    def _build(self) -> tuple[Any, PlatformToolCoordinator]:
        coordinator = PlatformToolCoordinator(
            self.journal,
            self.gateway,
            self.identity,
            effects=self.effects,
            concurrency_safe=self.concurrency_safe,
        )
        executor = PlatformExecutor(
            self.journal,
            self.gateway,
            self.identity,
            auto_approve=True,
        )
        agent = self.agent_factory(executor, coordinator)
        agent.tool_coordinator = coordinator
        return agent, coordinator

    async def _drive(self, agent: Any, user_input: str) -> TurnOutcome:
        chunks: list[str] = []
        try:
            async for event in agent.run_events(user_input):
                if event.type == AgentEventType.MESSAGE_DELTA:
                    payload = event.payload
                    if payload.get("kind") != "tool":
                        chunks.append(str(payload.get("text", "")))
        except RunSuspendRequest as req:
            self.worker_released = True
            return TurnOutcome(
                "suspended",
                "".join(chunks),
                req,
                self.call_counter(),
            )
        return TurnOutcome(
            "completed",
            "".join(chunks),
            None,
            self.call_counter(),
        )

    async def run_turn(self, user_input: str) -> TurnOutcome:
        agent, _ = self._build()
        return await self._drive(agent, user_input)

    async def resume(
        self,
        batch_id: str,
        continuation_input: str = "[resume] continue",
    ) -> TurnOutcome:
        record = self.journal.get_record(batch_id)
        if record is None:
            raise ValueError(f"unknown batch {batch_id}")
        suspension = self.journal.get_record(f"susp:{batch_id}")
        if suspension is None:
            raise ValueError(f"unknown suspension for batch {batch_id}")
        # Final Guard: authoritative approval facts re-verified BEFORE reentry.
        for ref in suspension["approval_refs"]:
            if self.gateway.approval_decision(ref) != "APPROVED":
                raise ApprovalRequired(f"approval not granted: {ref}")
        checkpoint_ref = suspension["last_model_checkpoint_ref"]
        checkpoint = self.journal.get_record(checkpoint_ref["ref"])
        if checkpoint is None:
            raise ValueError("checkpoint record missing; restore rejected")
        if checkpoint["state"] != "COMMITTED":
            raise ValueError("only COMMITTED checkpoints are restorable")
        if digest_of(checkpoint) != checkpoint_ref["digest"]:
            raise ValueError("checkpoint digest mismatch; restore rejected")
        history = self.journal.get_object(checkpoint["model_history_ref"])
        assistant_msg = self.journal.get_object(
            record["assistant_message_ref"],
        )

        agent, coordinator = self._build()
        agent.messages = list(history) + [assistant_msg]
        messages_with_system = [
            {"role": "system", "content": agent.system_prompt or ""},
            *agent.messages,
        ]
        await coordinator.resume_batch(agent, batch_id, messages_with_system)
        self.resume_count += 1
        self.worker_released = False
        return await self._drive(agent, continuation_input)
