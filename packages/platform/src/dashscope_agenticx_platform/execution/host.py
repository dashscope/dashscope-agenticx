# -*- coding: utf-8 -*-
"""Minimal runnable platform host adapter over the REAL Runtime Loop (M0-C).

No Runtime source is modified. Integration seams:
- PlatformExecutor subclasses Executor and overrides _async_check_permission
  so gateway admission/re-verification runs BEFORE the AUTO/auto_approve fast
  path (executor.py:590-594). RunSuspendRequest raised there propagates intact
  through execute_detailed's ``except BaseException: raise`` (executor.py:481).
- PlatformToolCoordinator subclasses ToolCoordinator: persists the batch
  record before any body execution, forces serial dispatch for
  write/unknown/mixed/pending-approval batches, and never renders a control
  exception as tool text nor closes unanswered tool_calls as Cancelled.
"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from dashscope_agenticx.engine import ToolBatchResult, ToolCoordinator
from dashscope_agenticx.events import ToolDisplayText
from dashscope_agenticx.executor import Executor
from dashscope_agenticx.providers.base import ToolCall
from dashscope_agenticx.tools.registry import ToolDefinition

from ..contracts.errors import RunSuspendRequest, SuspendReason
from .gateway import ActionContext, Decision, SpikeGateway
from .store import Journal, digest_of

_CURRENT_ACTION: contextvars.ContextVar[
    ActionContext | None
] = contextvars.ContextVar(
    "agenticx_platform_action",
    default=None,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _later(seconds: int = 3600) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(
        timespec="seconds",
    )


@dataclass(frozen=True)
class RunIdentity:
    scope: dict
    task_id: str
    run_id: str
    environment_ref: str
    deployment_recovery_generation: int = 1
    fencing_token: int = 1
    policy_revision: int = 1
    expert_digest: str = "sha256:" + "0" * 64
    workspace_revision: int = 0


class PlatformExecutor(Executor):
    """Sender-side re-verification + DispatchClaim commit before the body."""

    def __init__(
        self,
        journal: Journal,
        gateway: SpikeGateway,
        identity: RunIdentity,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.journal = journal
        self.gateway = gateway
        self.identity = identity

    async def _async_check_permission(
        self,
        tool_def: ToolDefinition,
        arguments: dict,
    ) -> bool:
        ctx = _CURRENT_ACTION.get()
        if ctx is None:
            return await super()._async_check_permission(tool_def, arguments)
        admission = self.gateway.reverify_send(ctx)
        if admission.decision is Decision.REQUIRE_APPROVAL:
            raise RunSuspendRequest(
                reason=SuspendReason.WAIT_APPROVAL,
                run_id=ctx.run_id,
                batch_id=ctx.batch_id,
                action_ref=ctx.action_id,
                approval_ref=ctx.approval_ref,
                resume_cursor_ref=ctx.batch_id,
            )
        if admission.decision is Decision.DENY:
            return False
        self._commit_claim(ctx)
        return True

    def _commit_claim(self, ctx: ActionContext) -> None:
        identity = self.identity
        attempt_id = f"attempt:{ctx.action_id}:1"
        claim_id = f"claim:{ctx.action_id}:1"

        def mut(state: dict) -> None:
            claim = {
                "schema_version": 1,
                "contract_id": "DispatchClaim",
                "scope": identity.scope,
                "claim_id": claim_id,
                "action_id": ctx.action_id,
                "attempt_id": attempt_id,
                "run_id": ctx.run_id,
                "fencing_token": identity.fencing_token,
                "deployment_recovery_generation": (
                    identity.deployment_recovery_generation
                ),
                "revocation_epoch": 0,
                "authorization_evidence_ref": "authz:spike:1",
                "approval_ref": ctx.approval_ref,
                "budget_reservation_ref": "reservation:spike",
                "sender_binding": "spike-worker",
                "state": "CLAIMED",
                "claimed_at": _now(),
                "expires_at": _later(),
                "proof_ref": None,
            }
            self.journal.put_record(state, claim_id, claim)
            action = state["records"][ctx.action_id]
            action["state"] = "DISPATCHED"
            action["dispatch_claim_ref"] = claim_id
            action["current_attempt_id"] = attempt_id
            action["updated_at"] = _now()

        self.journal.commit(mut)


@dataclass
class _BatchState:
    batch_id: str
    step_id: str
    contexts: list[ActionContext]
    tool_calls: list[ToolCall]
    record: dict
    admissions: list = field(default_factory=list)
    results: dict[str, Any] = field(default_factory=dict)


class PlatformToolCoordinator(ToolCoordinator):
    def __init__(
        self,
        journal: Journal,
        gateway: SpikeGateway,
        identity: RunIdentity,
        effects: dict[str, str] | None = None,
        concurrency_safe: set[str] | None = None,
    ):
        self.journal = journal
        self.gateway = gateway
        self.identity = identity
        self.effects = effects or {}
        self.concurrency_safe = concurrency_safe or set()
        self.last_checkpoint_ref: dict | None = None
        self.last_checkpoint_revision: int | None = None
        self._step = 0
        self.suspensions: list[str] = []

    # -- checkpoint helpers -------------------------------------------------

    def _publish_checkpoint(
        self,
        state: dict,
        history: list[dict],
        pending: list[str],
        completed: list[str],
    ) -> dict:
        identity = self.identity
        revision = (
            0
            if self.last_checkpoint_revision is None
            else self.last_checkpoint_revision + 1
        )
        history_ref = self.journal.put_object(state, history)
        checkpoint_id = f"checkpoint:{identity.run_id}:{revision}"
        if self.last_checkpoint_ref is not None:
            prev_id = (
                f"checkpoint:{identity.run_id}:{self.last_checkpoint_revision}"
            )
            state["records"][prev_id]["state"] = "SUPERSEDED"
        checkpoint = {
            "schema_version": 1,
            "contract_id": "RunCheckpointManifest",
            "scope": identity.scope,
            "task_id": identity.task_id,
            "run_id": identity.run_id,
            "deployment_recovery_generation": (
                identity.deployment_recovery_generation
            ),
            "revision": revision,
            "previous_revision": self.last_checkpoint_revision,
            "fencing_token": identity.fencing_token,
            "expert_digest": identity.expert_digest,
            "tool_binding_revisions": {},
            "policy_revision": identity.policy_revision,
            "execution_environment_ref": identity.environment_ref,
            "environment_generation": 1,
            "workspace_revision": identity.workspace_revision,
            "model_history_ref": history_ref,
            "pending_action_refs": pending,
            "completed_result_refs": completed,
            "artifact_manifest_ref": None,
            "content_digests": [history_ref["digest"]],
            "state": "COMMITTED",
        }
        self.journal.put_record(state, checkpoint_id, checkpoint)
        self.last_checkpoint_ref = {
            "ref": checkpoint_id,
            "digest": digest_of(checkpoint),
            "schema_version": 1,
        }
        self.last_checkpoint_revision = revision
        return checkpoint

    def _restore_checkpoint_cursor(self) -> bool:
        committed = [
            r
            for r in self.journal.records_of("RunCheckpointManifest")
            if r["run_id"] == self.identity.run_id
            and r["state"] == "COMMITTED"
        ]
        if not committed:
            return False
        latest = max(committed, key=lambda r: r["revision"])
        self.last_checkpoint_revision = latest["revision"]
        self.last_checkpoint_ref = {
            "ref": f"checkpoint:{self.identity.run_id}:{latest['revision']}",
            "digest": digest_of(latest),
            "schema_version": 1,
        }
        return True

    def _ensure_baseline(self, agent: Any) -> None:
        if self.last_checkpoint_ref is not None:
            return
        if self._restore_checkpoint_cursor():
            return
        history = list(agent.messages[:-1])
        self.journal.commit(
            lambda state: self._publish_checkpoint(state, history, [], []),
        )

    # -- batch open / admission ---------------------------------------------

    def _open_batch(
        self,
        agent: Any,
        tool_calls: list[ToolCall],
    ) -> _BatchState:
        self._step += 1
        identity = self.identity
        step_id = f"step:{identity.run_id}:{self._step}"
        batch_id = f"batch:{identity.run_id}:{self._step}"
        assistant_msg = agent.messages[-1]
        contexts = [
            ActionContext(
                run_id=identity.run_id,
                batch_id=batch_id,
                action_id=f"{batch_id}:a{i}",
                tool_name=call.name,
                arguments=call.arguments,
                effect=self.effects.get(call.name, "unknown"),
                concurrency_safe=call.name in self.concurrency_safe,
                fencing_token=identity.fencing_token,
            )
            for i, call in enumerate(tool_calls)
        ]
        admissions = [self.gateway.admit(ctx) for ctx in contexts]
        for ctx, admission in zip(contexts, admissions):
            ctx.approval_ref = admission.approval_ref
        parallel = (
            len(tool_calls) > 1
            and all(a.decision is Decision.ALLOW for a in admissions)
            and all(
                ctx.effect == "read" and ctx.concurrency_safe
                for ctx in contexts
            )
        )
        mode = "parallel_readonly" if parallel else "serial"
        self._ensure_baseline(agent)

        def mut(state: dict) -> None:
            assistant_ref = self.journal.put_object(state, assistant_msg)
            action_refs = []
            digests = []
            for ctx, admission in zip(contexts, admissions):
                arguments_ref = self.journal.put_object(state, ctx.arguments)
                action = {
                    "schema_version": 1,
                    "contract_id": "ToolAction",
                    "scope": identity.scope,
                    "action_id": ctx.action_id,
                    "task_id": identity.task_id,
                    "run_id": identity.run_id,
                    "batch_ref": batch_id,
                    "tool_ref": ctx.tool_name,
                    "tool_version": "1",
                    "effect": ctx.effect,
                    "arguments_ref": arguments_ref,
                    "arguments_digest": arguments_ref["digest"],
                    "state": "WAITING_APPROVAL"
                    if admission.decision is Decision.REQUIRE_APPROVAL
                    else "PROPOSED",
                    "approval_ref": admission.approval_ref,
                    "fencing_token": identity.fencing_token,
                    "output_state": "pending",
                    "created_at": _now(),
                    "updated_at": _now(),
                }
                if ctx.effect in {"write", "unknown"}:
                    action["idempotency"] = {
                        "key": f"idem:{ctx.action_id}",
                        "domain": "tool",
                        "payload_digest": arguments_ref["digest"],
                        "expires_at": _later(),
                    }
                self.journal.put_record(state, ctx.action_id, action)
                action_refs.append(ctx.action_id)
                digests.append(arguments_ref["digest"])
            record = {
                "schema_version": 1,
                "contract_id": "ToolBatchRecord",
                "scope": identity.scope,
                "run_id": identity.run_id,
                "step_id": step_id,
                "batch_id": batch_id,
                "assistant_message_ref": assistant_ref,
                "ordered_tool_call_ids": [c.id for c in tool_calls],
                "action_refs": action_refs,
                "arguments_digests": digests,
                "dispatch_mode": mode,
                "terminal_result_refs": [],
                "pending_action_refs": list(action_refs),
                "last_model_checkpoint_ref": None,
                "state": "OPEN",
                "revision": 0,
                "fencing_token": identity.fencing_token,
            }
            self.journal.put_record(state, batch_id, record)

        self.journal.commit(mut)
        record = self.journal.get_record(batch_id)
        return _BatchState(
            batch_id,
            step_id,
            contexts,
            list(tool_calls),
            record,
            admissions,
        )

    # -- terminal result / suspend ------------------------------------------

    def _record_result(
        self,
        batch: _BatchState,
        ctx: ActionContext,
        value: Any,
        ok: bool = True,
    ) -> None:
        def mut(state: dict) -> None:
            result_ref = self.journal.put_object(
                state,
                {"tool_call_id": ctx.action_id, "text": str(value)},
            )
            action = state["records"][ctx.action_id]
            action["state"] = "SUCCEEDED" if ok else "FAILED"
            action["result_ref"] = result_ref
            action["output_state"] = "delivered"
            action["updated_at"] = _now()
            if action.get("dispatch_claim_ref"):
                claim = state["records"][action["dispatch_claim_ref"]]
                claim["state"] = (
                    "SEND_CONFIRMED" if ok else "SEND_FAILED_DEFINITE"
                )
            record = state["records"][batch.batch_id]
            record["terminal_result_refs"].append(result_ref)
            record["pending_action_refs"] = [
                a for a in record["pending_action_refs"] if a != ctx.action_id
            ]
            record["revision"] += 1
            record["state"] = "DRAINING"

        self.journal.commit(mut)
        batch.results[ctx.action_id] = value

    def _suspend(
        self,
        batch: _BatchState,
        reason: SuspendReason,
        pending: list[str],
        approval_refs: list[str],
        child_refs: list[str] | None = None,
    ) -> RunSuspendRequest:
        identity = self.identity
        suspension_id = f"susp:{batch.batch_id}"
        resume_mode = {
            SuspendReason.WAIT_APPROVAL: "RESUME_BATCH",
            SuspendReason.WAIT_CHILDREN: "RESUME_CHILDREN",
            SuspendReason.WAIT_EXTERNAL: "RESUME_EXTERNAL",
        }[reason]

        def mut(state: dict) -> None:
            record = state["records"][batch.batch_id]
            record["state"] = (
                "WAITING_APPROVAL"
                if reason is SuspendReason.WAIT_APPROVAL
                else "PARTIAL"
            )
            record["pending_action_refs"] = pending
            record["revision"] += 1
            for action_id in pending:
                action = state["records"][action_id]
                if action["state"] == "PROPOSED" and action.get(
                    "approval_ref",
                ):
                    action["state"] = "WAITING_APPROVAL"
                    action["updated_at"] = _now()
            # F3: the SAME transaction re-checks authoritative facts. If the
            # approval/child fact already exists, never enter WAITING.
            facts_ready = bool(approval_refs) and all(
                state["approvals"].get(ref, {}).get("decision") == "APPROVED"
                for ref in approval_refs
            )
            suspension = {
                "schema_version": 1,
                "contract_id": "SuspensionRecord",
                "scope": identity.scope,
                "run_id": identity.run_id,
                "suspension_id": suspension_id,
                "reason": reason.value,
                "last_model_checkpoint_ref": self.last_checkpoint_ref,
                "batch_ref": batch.batch_id,
                "child_refs": child_refs or [],
                "pending_actions": pending,
                "approval_refs": approval_refs,
                "environment_ref": identity.environment_ref,
                "resume_mode": resume_mode,
                "resume_cursor_ref": batch.batch_id,
                "revision": 0,
                "fencing_token": identity.fencing_token,
                "state": "WAKE_PENDING" if facts_ready else "WAITING",
                "created_at": _now(),
                "updated_at": _now(),
            }
            self.journal.put_record(state, suspension_id, suspension)
            if facts_ready:
                state["outbox"].append(
                    {
                        "kind": "wakeup",
                        "suspension_id": suspension_id,
                        "revision": 0,
                    },
                )

        self.journal.commit(mut)
        self.suspensions.append(suspension_id)
        return RunSuspendRequest(
            reason=reason,
            run_id=identity.run_id,
            batch_id=batch.batch_id,
            action_ref=pending[0] if pending else None,
            approval_ref=approval_refs[0] if approval_refs else None,
            resume_cursor_ref=batch.batch_id,
        )

    def _complete_batch(self, agent: Any, batch: _BatchState) -> None:
        def mut(state: dict) -> None:
            self._publish_checkpoint(
                state,
                list(agent.messages),
                [],
                list(batch.results.keys()),
            )
            record = state["records"][batch.batch_id]
            record["state"] = "COMPLETED"
            record["pending_action_refs"] = []
            record["last_model_checkpoint_ref"] = self.last_checkpoint_ref
            record["revision"] += 1

        self.journal.commit(mut)

    # -- dispatch ------------------------------------------------------------

    async def _run_action(
        self,
        agent: Any,
        ctx: ActionContext,
        call: ToolCall,
    ) -> Any:
        token = _CURRENT_ACTION.set(ctx)
        try:
            return await agent._execute_tool(call)  # pylint: disable=W0212
        finally:
            _CURRENT_ACTION.reset(token)

    async def execute(
        self,
        agent: Any,
        tool_calls: list[ToolCall],
        messages_with_system: list[dict],
    ) -> ToolBatchResult:
        batch = self._open_batch(agent, tool_calls)
        result = ToolBatchResult()
        if batch.record["dispatch_mode"] == "parallel_readonly":
            import asyncio

            values = await asyncio.gather(
                *[
                    self._run_action(agent, ctx, call)
                    for ctx, call in zip(batch.contexts, tool_calls)
                ],
                return_exceptions=True,
            )
            suspend = next(
                (v for v in values if isinstance(v, RunSuspendRequest)),
                None,
            )
            if suspend is not None:
                for ctx, call, value in zip(
                    batch.contexts,
                    tool_calls,
                    values,
                ):
                    if isinstance(value, BaseException):
                        continue
                    self._record_result(batch, ctx, value)
                    batch.record = self.journal.get_record(batch.batch_id)
                pending = [
                    ctx.action_id
                    for ctx, v in zip(batch.contexts, values)
                    if isinstance(v, BaseException)
                ]
                approval_refs = [
                    ctx.approval_ref
                    for ctx in batch.contexts
                    if ctx.action_id in pending and ctx.approval_ref
                ]
                raise self._suspend(
                    batch,
                    SuspendReason.WAIT_APPROVAL,
                    pending,
                    approval_refs,
                )
            for ctx, call, value in zip(batch.contexts, tool_calls, values):
                self._record_result(batch, ctx, value)
                self._append_tool_message(
                    agent,
                    call,
                    value,
                    result,
                    messages_with_system,
                )
        else:
            for ctx, call, admission in zip(
                batch.contexts,
                tool_calls,
                batch.admissions,
            ):
                if admission.decision is Decision.REQUIRE_APPROVAL:
                    pending = [
                        c.action_id
                        for c in batch.contexts
                        if c.action_id not in batch.results
                    ]
                    approval_refs = [
                        c.approval_ref
                        for c in batch.contexts
                        if c.action_id in pending and c.approval_ref
                    ]
                    raise self._suspend(
                        batch,
                        SuspendReason.WAIT_APPROVAL,
                        pending,
                        approval_refs,
                    )
                if admission.decision is Decision.DENY:
                    self._record_result(
                        batch,
                        ctx,
                        "Cancelled (policy deny)",
                        ok=False,
                    )
                    self._append_tool_message(
                        agent,
                        call,
                        "Cancelled (policy deny)",
                        result,
                        messages_with_system,
                    )
                    continue
                value = await self._run_action(agent, ctx, call)
                ok = not str(value).startswith("Error:")
                self._record_result(batch, ctx, value, ok=ok)
                self._append_tool_message(
                    agent,
                    call,
                    value,
                    result,
                    messages_with_system,
                )
        self._complete_batch(agent, batch)
        return result

    def _append_tool_message(
        self,
        agent: Any,
        call: ToolCall,
        value: Any,
        result: ToolBatchResult,
        messages_with_system: list[dict],
    ) -> None:
        result.output.append(
            ToolDisplayText(
                f"\n[{call.name}] →\n{value}\n",
                call.id,
                call.name,
            ),
        )
        tool_msg = agent._tool_message(call, value)  # pylint: disable=W0212
        agent.messages.append(tool_msg)
        messages_with_system.append(tool_msg)

    # -- resume ---------------------------------------------------------------

    async def resume_batch(
        self,
        agent: Any,
        batch_id: str,
        messages_with_system: list[dict],
    ) -> ToolBatchResult:
        record = self.journal.get_record(batch_id)
        if record is None:
            raise ValueError(f"unknown batch {batch_id}")
        self._restore_checkpoint_cursor()
        contexts = []
        calls = []
        for i, action_id in enumerate(record["action_refs"]):
            action = self.journal.get_record(action_id)
            if action is None:
                raise ValueError(f"unknown action {action_id}")
            arguments = self.journal.get_object(action["arguments_ref"])
            call = ToolCall(
                id=record["ordered_tool_call_ids"][i],
                name=action["tool_ref"],
                arguments=arguments,
            )
            contexts.append(
                ActionContext(
                    run_id=record["run_id"],
                    batch_id=batch_id,
                    action_id=action_id,
                    tool_name=action["tool_ref"],
                    arguments=arguments,
                    effect=action["effect"],
                    concurrency_safe=action["tool_ref"]
                    in self.concurrency_safe,
                    fencing_token=record["fencing_token"],
                    approval_ref=action.get("approval_ref"),
                ),
            )
            calls.append(call)
        batch = _BatchState(
            batch_id,
            record["step_id"],
            contexts,
            calls,
            record,
        )
        suspension_id = f"susp:{batch_id}"
        if self.journal.get_record(suspension_id) is not None:

            def mark_resuming(state: dict) -> None:
                s = state["records"][suspension_id]
                s["state"] = "RESUMING"
                s["revision"] += 1
                s["updated_at"] = _now()

            self.journal.commit(mark_resuming)
        result = ToolBatchResult()
        for ctx, call in zip(contexts, calls):
            action = self.journal.get_record(ctx.action_id)
            if action is None:
                raise ValueError(f"unknown action {ctx.action_id}")
            if action["state"] in {"SUCCEEDED", "FAILED", "DENIED"}:
                value = self.journal.get_object(action["result_ref"])["text"]
                batch.results[ctx.action_id] = value
                self._append_tool_message(
                    agent,
                    call,
                    value,
                    result,
                    messages_with_system,
                )
                continue
            admission = self.gateway.admit(ctx)
            granted = (
                admission.decision is Decision.REQUIRE_APPROVAL
                and ctx.approval_ref is not None
                and self.gateway.approval_decision(ctx.approval_ref)
                == "APPROVED"
            )
            if admission.decision is not Decision.ALLOW and not granted:
                pending = [
                    c.action_id
                    for c in contexts
                    if c.action_id not in batch.results
                ]
                approval_refs = [
                    c.approval_ref
                    for c in contexts
                    if c.action_id in pending and c.approval_ref
                ]
                raise self._suspend(
                    batch,
                    SuspendReason.WAIT_APPROVAL,
                    pending,
                    approval_refs,
                )
            value = await self._run_action(agent, ctx, call)
            ok = not str(value).startswith("Error:")
            self._record_result(batch, ctx, value, ok=ok)
            self._append_tool_message(
                agent,
                call,
                value,
                result,
                messages_with_system,
            )
        self._complete_batch(agent, batch)
        if self.journal.get_record(suspension_id) is not None:

            def mut(state: dict) -> None:
                s = state["records"][suspension_id]
                s["state"] = "RESOLVED"
                s["revision"] += 1
                s["updated_at"] = _now()

            self.journal.commit(mut)
        return result
