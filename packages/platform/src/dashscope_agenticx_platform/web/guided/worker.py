# -*- coding: utf-8 -*-
"""Repository-fact-driven async worker for the guided demo.

One loopback worker drives both tenants from authoritative records only:
admit/claim (fencing + lease), run the read expert in an isolated runtime,
suspend write runs for approval (releasing the run slot), resume only after
epoch/approval re-verification, dispatch through the unique sender, then
confirm the business receipt and project acceptance. Approval TTL expiry is
swept here because the frozen Approval record has no expiry field (the BFF
and this worker enforce TTL/duty separation; disclosed in the handbook).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from ...assets.verification import Check, OracleSpec, verify
from ...business import VersionConflict
from ...contracts.dto import RunContext
from ...contracts.errors import ContractError
from ...gateway import REQUIRE_APPROVAL
from ..dto import content_digest
from .accounts import WORKER_ID, WORKER_IDENTITY_REF
from .composition import (
    DISPATCH_TOOL_REF,
    GuidedState,
    TenantContext,
    Tx,
    must_exist,
)
from .projection import EVAL_KIND, READ_KIND
from .agents import (
    EXPERT_VERSION,
    digest_for_version,
    run_loss_agent,
    run_status_agent,
)

APPROVAL_TTL_SECONDS = 300
LEASE_SECONDS = 60
AGENT_TIMEOUT_SECONDS = 30
GRANT_TTL_SECONDS = 120
RECEIPT_WINDOW_SECONDS = 300
BUSINESS_DOMAIN = "tickets"
ACCEPTANCE_RULE_VERSION = "acceptance-v1"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _later(seconds: int) -> str:
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _age_seconds(created_at: str, now: str) -> float:
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return (
        datetime.strptime(now, fmt) - datetime.strptime(created_at, fmt)
    ).total_seconds()


def _lease_renewal(run: dict, expires: str):
    def renew(new: dict) -> None:
        new["fencing_token"] = run["fencing_token"] + 1
        new["lease_owner"] = WORKER_ID
        new["lease_expires_at"] = expires

    return renew


def _audit(
    ctx: TenantContext,
    uow,
    *,
    event_type: str,
    actor_id: str,
    actor_type: str,
    idempotency_key: str,
    task_id: str | None = None,
    run_id: str | None = None,
    action_ref: str | None = None,
    decision: str = "ALLOW",
    detail_ref: str | None = None,
) -> None:
    ctx.audit.record(
        uow,
        audit_id=f"audit-{idempotency_key}",
        idempotency_key=idempotency_key,
        event_type=event_type,
        actor_id=actor_id,
        actor_type=actor_type,
        decision=decision,
        audit_required=True,
        policy_ref=ctx.policy["policy_ref"],
        policy_revision=ctx.policy["revision"],
        task_id=task_id,
        run_id=run_id,
        action_ref=action_ref,
        detail_ref=detail_ref,
    )


class GuidedWorker:
    """Drives queued runs, suspensions and receipts from records only."""

    def __init__(
        self,
        state: GuidedState,
        *,
        approval_ttl_seconds: int = APPROVAL_TTL_SECONDS,
    ) -> None:
        self._state = state
        self._approval_ttl = approval_ttl_seconds
        self._stopped = asyncio.Event()

    def stop(self) -> None:
        self._stopped.set()

    async def run(self, *, poll_seconds: float = 0.2) -> None:
        while not self._stopped.is_set():
            await self.tick()
            await asyncio.sleep(poll_seconds)

    async def tick(self) -> None:
        """One deterministic pass over every tenant (tests drive this)."""
        for ctx in self._state.tenants.values():
            await self._sweep_expired(ctx)
            await self._admit_queued(ctx)
            await self._resume_pending(ctx)

    def _run_context(
        self,
        ctx: TenantContext,
        task: dict,
        run: dict,
    ) -> RunContext:
        return RunContext(
            schema_version=1,
            contract_id="RunContext",
            deployment_id=ctx.scope["deployment_id"],
            deployment_recovery_generation=ctx.recovery.current_generation(
                ctx.scope,
            ),
            tenant_id=ctx.scope["tenant_id"],
            workspace_id=ctx.scope["workspace_id"],
            actor_id=task["actor_id"],
            actor_type=task["actor_type"],
            source_client="web",
            execution_identity=WORKER_IDENTITY_REF,
            delivery_profile_ref=None,
            host_context_ref=None,
            host_adapter_revision=None,
            task_id=task["task_id"],
            run_id=run["run_id"],
            parent_run_id=None,
            session_id=f"session-{run['run_id']}",
            expert_id=task["expert_id"],
            expert_version=task["expert_version"],
            expert_digest=task["expert_digest"],
            policy_ref=ctx.policy["policy_ref"],
            policy_revision=ctx.policy["revision"],
            quota_ref="quota://guided-demo",
            environment_ref="env://guided-demo",
            credential_refs=[],
            deadline=_later(AGENT_TIMEOUT_SECONDS + 30),
        )

    async def _admit_queued(self, ctx: TenantContext) -> None:
        for queued in ctx.scheduler.queued_runs():
            task = must_exist(ctx.tasks.get_task(queued["task_id"]))
            try:
                async with Tx(ctx.scope) as uow:
                    claimed = ctx.scheduler.admit_and_claim(
                        uow,
                        task_id=task["task_id"],
                        run_id=queued["run_id"],
                        worker_id=WORKER_ID,
                        now=_now(),
                        lease_seconds=LEASE_SECONDS,
                        expected_task_revision=task["revision"],
                        expected_run_revision=queued["revision"],
                    )
                    _audit(
                        ctx,
                        uow,
                        event_type="run_claimed",
                        actor_id=WORKER_ID,
                        actor_type="service",
                        idempotency_key=f"run_claimed:{queued['run_id']}",
                        task_id=task["task_id"],
                        run_id=queued["run_id"],
                    )
            except ContractError:
                # Cap reached / recovery lock: stays QUEUED; the queue
                # reason is derived by the projection from records.
                continue
            task, run = claimed["task"], claimed["run"]
            if task["kind"] == READ_KIND:
                await self._execute_read(ctx, task, run)
            elif task["kind"] == EVAL_KIND:
                await self._execute_evaluation(ctx, task, run)
            else:
                await self._suspend_for_approval(ctx, task, run)

    async def _execute_read(
        self,
        ctx: TenantContext,
        task: dict,
        run: dict,
    ) -> None:
        ticket_id = ctx.inputs[task["task_id"]]["ticket_id"]
        scenario = ctx.inputs[task["task_id"]].get(
            "scenario",
            "status_reconcile",
        )
        runner = (
            run_loss_agent if scenario == "lost_trace" else run_status_agent
        )
        events: list[dict] = []
        try:
            with TemporaryDirectory() as tmp:
                report = await asyncio.wait_for(
                    runner(
                        self._run_context(ctx, task, run),
                        ticket_id,
                        Path(tmp),
                        events.append,
                    ),
                    timeout=AGENT_TIMEOUT_SECONDS,
                )
        except Exception:
            # An agent failure/timeout is a definite failure, never success.
            await self._fail_run(ctx, task, run, reason="agent_failed")
            return
        verified = report["acceptance"] == "VERIFIED"

        def attach(new: dict) -> None:
            new["acceptance"] = ctx.acceptance.project(
                new,
                verified=verified,
                rule_version=ACCEPTANCE_RULE_VERSION,
            )

        # Repositories read committed state: each Run edge gets its own UoW.
        async with Tx(ctx.scope) as uow:
            run = ctx.runs.advance(
                uow,
                run["run_id"],
                "body_complete_verification_required",
                "VERIFYING",
                expected_revision=run["revision"],
                fencing_token=run["fencing_token"],
                mutate=lambda new: new.update(
                    report=report,
                    tool_events=events,
                ),
            )
        async with Tx(ctx.scope) as uow:
            trigger, to = (
                ("verification_passed", "SUCCEEDED")
                if verified
                else ("verification_failed", "FAILED")
            )
            ctx.runs.advance(
                uow,
                run["run_id"],
                trigger,
                to,
                expected_revision=run["revision"],
                fencing_token=run["fencing_token"],
                mutate=attach,
            )
            ctx.tasks.record_verification(
                uow,
                task["task_id"],
                accepted=verified,
                expected_revision=task["revision"],
            )
            _audit(
                ctx,
                uow,
                event_type="run_verified" if verified else "run_failed",
                actor_id=WORKER_ID,
                actor_type="service",
                idempotency_key=f"run_result:{run['run_id']}",
                task_id=task["task_id"],
                run_id=run["run_id"],
                decision="ALLOW" if verified else "DENY",
            )

    async def _execute_evaluation(
        self,
        ctx: TenantContext,
        task: dict,
        run: dict,
    ) -> None:
        info = ctx.inputs[task["task_id"]]
        holdout = info["ticket_id"]
        base = self._run_context(ctx, task, run)
        events: list[dict] = []
        reports: dict[str, dict] = {}
        try:
            with TemporaryDirectory() as tmp:
                for label, version in (
                    ("baseline", EXPERT_VERSION),
                    ("candidate", info["expert_version"]),
                ):
                    variant = replace(
                        base,
                        expert_version=version,
                        expert_digest=digest_for_version(version),
                    )
                    reports[label] = await asyncio.wait_for(
                        run_status_agent(
                            variant,
                            holdout,
                            Path(tmp) / label,
                            events.append,
                        ),
                        timeout=AGENT_TIMEOUT_SECONDS,
                    )
        except Exception:
            await self._fail_run(ctx, task, run, reason="agent_failed")
            return
        evaluation_id = f"eval-{task['task_id']}"
        evidence = {
            label: {
                "ref": f"obj://evaluations/{evaluation_id}/{label}",
                "digest": content_digest(report),
            }
            for label, report in reports.items()
        }
        baseline_team = (reports["baseline"]["advice"] or {}).get("to_team")
        candidate_team = (reports["candidate"]["advice"] or {}).get("to_team")
        checks = [
            Check(
                check_id=f"{label}_holdout",
                kind="structured_result",
                passed=reports[label]["acceptance"] == "VERIFIED",
                evidence_ref=evidence[label],
            )
            for label in ("baseline", "candidate")
        ]
        checks.append(
            Check(
                check_id="explainable_difference",
                kind="structured_result",
                passed=(
                    candidate_team != baseline_team
                    and reports["candidate"]["acceptance"] == "VERIFIED"
                ),
                evidence_ref=evidence["candidate"],
            ),
        )
        outcome = verify(
            ctx.scope,
            f"ver-{evaluation_id}",
            f"candidate://{info['candidate_id']}@{info['version']}",
            OracleSpec(
                oracle_type="DETERMINISTIC_RULE",
                checks=tuple(checks),
                holdout_set_ref={"ref": f"obj://holdout/{holdout}"},
            ),
        )
        evaluation = {
            "evaluation_id": evaluation_id,
            "task_id": task["task_id"],
            "run_id": run["run_id"],
            "candidate_id": info["candidate_id"],
            "version": info["version"],
            "holdout_ticket_id": holdout,
            "result": outcome.result,
            "verification_id": f"ver-{evaluation_id}",
            "baseline_advice": reports["baseline"]["advice"],
            "candidate_advice": reports["candidate"]["advice"],
        }
        async with Tx(ctx.scope) as uow:
            for label, report in reports.items():
                uow.stage(
                    partial(
                        ctx.store.put,
                        ctx.scope,
                        "EvaluationReport",
                        f"{evaluation_id}/{label}",
                        report,
                    ),
                )
            uow.stage(
                lambda: ctx.store.put(
                    ctx.scope,
                    "VerificationResult",
                    f"ver-{evaluation_id}",
                    outcome.record,
                ),
            )
            uow.stage(
                lambda: ctx.store.put(
                    ctx.scope,
                    "Evaluation",
                    evaluation_id,
                    evaluation,
                ),
            )
            run = ctx.runs.advance(
                uow,
                run["run_id"],
                "body_complete_verification_required",
                "VERIFYING",
                expected_revision=run["revision"],
                fencing_token=run["fencing_token"],
                mutate=lambda new: new.update(
                    report={"evaluation": evaluation},
                    tool_events=events,
                ),
            )
        verified = outcome.passed
        async with Tx(ctx.scope) as uow:
            ctx.runs.advance(
                uow,
                run["run_id"],
                "verification_passed" if verified else "verification_failed",
                "SUCCEEDED" if verified else "FAILED",
                expected_revision=run["revision"],
                fencing_token=run["fencing_token"],
            )
            ctx.tasks.record_verification(
                uow,
                task["task_id"],
                accepted=verified,
                expected_revision=task["revision"],
            )
            if verified:
                ctx.candidates.validation_passed(
                    uow,
                    info["candidate_id"],
                    info["version"],
                )
            else:
                ctx.candidates.validation_failed(
                    uow,
                    info["candidate_id"],
                    info["version"],
                    reviewer={
                        "actor_id": WORKER_ID,
                        "actor_type": "service",
                    },
                    reason=outcome.reason or "holdout_checks_failed",
                )
            _audit(
                ctx,
                uow,
                event_type="candidate_evaluated",
                actor_id=WORKER_ID,
                actor_type="service",
                idempotency_key=f"candidate_evaluated:{evaluation_id}",
                task_id=task["task_id"],
                run_id=run["run_id"],
                decision="ALLOW" if verified else "DENY",
                detail_ref=f"obj://evaluations/{evaluation_id}",
            )

    async def _fail_run(
        self,
        ctx: TenantContext,
        task: dict,
        run: dict,
        *,
        reason: str,
    ) -> None:
        def attach(new: dict) -> None:
            new["failure_reason"] = reason
            new["acceptance"] = ctx.acceptance.project(
                new,
                verified=False,
                rule_version=ACCEPTANCE_RULE_VERSION,
            )

        async with Tx(ctx.scope) as uow:
            ctx.runs.advance(
                uow,
                run["run_id"],
                "definite_failure",
                "FAILED",
                expected_revision=run["revision"],
                fencing_token=run["fencing_token"],
                mutate=attach,
            )
            ctx.tasks.record_verification(
                uow,
                task["task_id"],
                accepted=False,
                expected_revision=task["revision"],
            )
            _audit(
                ctx,
                uow,
                event_type="run_failed",
                actor_id=WORKER_ID,
                actor_type="service",
                idempotency_key=f"run_result:{run['run_id']}",
                task_id=task["task_id"],
                run_id=run["run_id"],
                decision="DENY",
            )

    async def _suspend_for_approval(
        self,
        ctx: TenantContext,
        task: dict,
        run: dict,
    ) -> None:
        intent = ctx.intents[task["task_id"]]
        action = must_exist(ctx.actions.get_action(intent["action_id"]))
        async with Tx(ctx.scope) as uow:
            approval = ctx.flow.request(
                uow,
                approval_id=intent["approval_id"],
                action_id=action["action_id"],
                bound_digest=intent["params_digest"],
                policy_revision=ctx.policy["revision"],
                requested_by=task["actor_id"],
                fencing_token=action["fencing_token"],
            )
            ctx.flow.suspend(
                uow,
                suspension_id=intent["suspension_id"],
                run_id=run["run_id"],
                reason="WAIT_APPROVAL",
                approval_refs=(approval["approval_id"],),
                fencing_token=run["fencing_token"],
            )
            ctx.scheduler.release_to_waiting(
                uow,
                run["run_id"],
                to="WAITING_APPROVAL",
                trigger="RunSuspendRequest(WAIT_APPROVAL)",
                expected_revision=run["revision"],
                fencing_token=run["fencing_token"],
            )
            _audit(
                ctx,
                uow,
                event_type="approval_requested",
                actor_id=task["actor_id"],
                actor_type=task["actor_type"],
                idempotency_key=(
                    f"approval_requested:{approval['approval_id']}"
                ),
                task_id=task["task_id"],
                run_id=run["run_id"],
                action_ref=action["action_id"],
                decision="REQUIRE_APPROVAL",
            )

    async def _resume_pending(self, ctx: TenantContext) -> None:
        for sus in ctx.suspensions.list_suspensions():
            if sus["state"] != "WAKE_PENDING":
                continue
            run = must_exist(ctx.runs.get_run(sus["run_id"]))
            task = must_exist(ctx.tasks.get_task(run["task_id"]))
            intent = ctx.intents[task["task_id"]]
            running = sum(
                1 for r in ctx.runs.list_runs() if r["state"] == "RUNNING"
            )
            if running >= ctx.scheduler.max_concurrent:
                continue  # stays WAKE_PENDING; slot reason stays visible
            try:
                async with Tx(ctx.scope) as uow:
                    resumed = ctx.flow.resume(
                        uow,
                        sus["suspension_id"],
                        approval_refs=sus["approval_refs"],
                        digest=intent["params_digest"],
                        policy_revision=ctx.policy["revision"],
                        scope=ctx.scope,
                        epoch=ctx.authority.current_epoch(ctx.scope),
                    )
                    if not resumed["resumed"]:
                        continue  # duplicate dequeue is a no-op
                    run = ctx.runs.advance(
                        uow,
                        run["run_id"],
                        "resume_ticket_validated",
                        "RUNNING",
                        expected_revision=run["revision"],
                        fencing_token=run["fencing_token"],
                        mutate=_lease_renewal(run, _later(LEASE_SECONDS)),
                    )
                    _audit(
                        ctx,
                        uow,
                        event_type="dispatch_resumed",
                        actor_id=WORKER_ID,
                        actor_type="service",
                        idempotency_key=f"dispatch_resumed:{run['run_id']}",
                        task_id=task["task_id"],
                        run_id=run["run_id"],
                        action_ref=intent["action_id"],
                    )
            except ContractError:
                # Revoked epoch / stale approval at resume: cancel, zero
                # writes; a new application is required.
                await self._cancel_write(
                    ctx,
                    task["task_id"],
                    run["run_id"],
                    sus["suspension_id"],
                    reason="approval_invalid_at_resume",
                )
                continue
            await self._dispatch(ctx, task, run, intent)

    async def _dispatch(
        self,
        ctx: TenantContext,
        task: dict,
        run: dict,
        intent: dict,
    ) -> None:
        action = must_exist(ctx.actions.get_action(intent["action_id"]))
        try:
            # The action was proposed before this worker held the lease, so
            # it is re-stamped onto the lease this worker holds — and only
            # while that lease is still the Run's current one.
            ctx.runs.assert_current_lease(
                run["run_id"],
                fencing_token=run["fencing_token"],
            )
            if action["fencing_token"] != run["fencing_token"]:
                async with Tx(ctx.scope) as uow:
                    action = ctx.actions.adopt_lease(
                        uow,
                        action["action_id"],
                        fencing_token=run["fencing_token"],
                    )
        except ContractError:
            await self._cancel_write(
                ctx,
                task["task_id"],
                run["run_id"],
                intent["suspension_id"],
                reason="dispatch_denied",
            )
            return
        grant = ctx.grants.issue(
            jti=f"jti-{run['run_id']}-{run['fencing_token']}",
            scope=ctx.scope,
            actor={
                "actor_id": task["actor_id"],
                "actor_type": task["actor_type"],
            },
            root_task_id=task["task_id"],
            run_id=run["run_id"],
            sandbox_id="sandbox://guided-local",
            sender_binding=WORKER_ID,
            allowed_tool_refs=[DISPATCH_TOOL_REF],
            allowed_binding_refs=[ctx.binding_id],
            backend_execution_profile_ref="profile://guided-local",
            budget={
                "quota_ref": "quota://guided-demo",
                "unit": "calls",
                "amount": 1,
            },
            expires_at=_later(GRANT_TTL_SECONDS),
            environment_generation=0,
            # The sender checks the grant against the action it dispatches,
            # so the grant carries that action's lease generation.
            fencing_token=action["fencing_token"],
            deployment_recovery_generation=ctx.recovery.current_generation(
                ctx.scope,
            ),
        )
        approval_valid = ctx.approvals.is_valid_for(
            intent["approval_id"],
            digest=intent["params_digest"],
            policy_revision=ctx.policy["revision"],
        )
        try:
            async with Tx(ctx.scope) as uow:
                ctx.sender.dispatch(
                    uow,
                    action["action_id"],
                    fencing_token=action["fencing_token"],
                    claim_id=intent["claim_id"],
                    attempt_id=intent["attempt_id"],
                    grant=grant,
                    sender_binding=WORKER_ID,
                    now=_now(),
                    generation=ctx.recovery.current_generation(ctx.scope),
                    binding_ref=ctx.binding_id,
                    environment_generation=0,
                    policy_decision=REQUIRE_APPROVAL,
                    epoch=ctx.authority.current_epoch(ctx.scope),
                    approval_valid=approval_valid,
                )
                _audit(
                    ctx,
                    uow,
                    event_type="dispatch_claimed",
                    actor_id=WORKER_ID,
                    actor_type="service",
                    idempotency_key=f"dispatch_claimed:{run['run_id']}",
                    task_id=task["task_id"],
                    run_id=run["run_id"],
                    action_ref=action["action_id"],
                )
        except ContractError:
            await self._cancel_write(
                ctx,
                task["task_id"],
                run["run_id"],
                intent["suspension_id"],
                reason="dispatch_denied",
            )
            return
        await self._apply_business(ctx, task, run, intent)

    async def _apply_business(
        self,
        ctx: TenantContext,
        task: dict,
        run: dict,
        intent: dict,
    ) -> None:
        action = must_exist(ctx.actions.get_action(intent["action_id"]))
        operation_id = intent["operation_id"]
        action_kind = intent.get("action", "correct_status")
        if action_kind == "open_claim":
            try:
                record = ctx.create_target.create_ticket(
                    operation_id,
                    domain=BUSINESS_DOMAIN,
                    ticket_id=intent["ticket_id"],
                    payload={
                        "ticket_id": intent["ticket_id"],
                        "owner_team": intent["to_team"],
                        "version": intent["expected_version"] + 1,
                    },
                    payload_digest=intent["params_digest"],
                    expected_version=intent["expected_version"],
                    approval_granted=True,
                )
            except VersionConflict:
                await self._fail_run(ctx, task, run, reason="version_conflict")
                return
            # create_ticket has no lose_response knob: the fault wrapper stays
            # honest by discarding an already-committed receipt, never faking.
            result = (
                {"state": "UNKNOWN", "operation_id": operation_id}
                if ctx.fault.get("lose_response")
                else record
            )
        else:
            result = ctx.dispatch_target.apply(
                operation_id,
                domain=BUSINESS_DOMAIN,
                ticket_id=intent["ticket_id"],
                to_team=intent["to_team"],
                payload_digest=intent["params_digest"],
                expected_version=intent["expected_version"],
                approval_granted=True,
                lose_response=bool(ctx.fault.get("lose_response")),
            )
        if result.get("state") == "UNKNOWN":
            async with Tx(ctx.scope) as uow:
                ctx.sender.uncertain(
                    uow,
                    action["action_id"],
                    intent["claim_id"],
                    fencing_token=action["fencing_token"],
                )
                uow.stage(
                    lambda: ctx.intents[task["task_id"]].__setitem__(
                        "receipt_valid_until",
                        _later(RECEIPT_WINDOW_SECONDS),
                    ),
                )
                ctx.runs.advance(
                    uow,
                    run["run_id"],
                    "unknown_side_effects|unrecoverable_environment",
                    "NEEDS_RECONCILIATION",
                    expected_revision=run["revision"],
                    fencing_token=run["fencing_token"],
                )
                _audit(
                    ctx,
                    uow,
                    event_type="dispatch_uncertain",
                    actor_id=WORKER_ID,
                    actor_type="service",
                    idempotency_key=f"dispatch_uncertain:{run['run_id']}",
                    task_id=task["task_id"],
                    run_id=run["run_id"],
                    action_ref=action["action_id"],
                )
            return
        # Independent recheck against the authoritative business double.
        observed = ctx.read_target.query(intent["ticket_id"])
        record = ctx.ledger.get(BUSINESS_DOMAIN, operation_id)
        receipt_ok = record is not None and (
            record["operation_id"] == operation_id
            if action_kind == "open_claim"
            else record["receipt"]["operation_id"] == operation_id
        )
        verified = (
            observed is not None
            and observed["owner_team"] == intent["to_team"]
            and observed["version"] == intent["expected_version"] + 1
            and receipt_ok
        )
        result_ref = f"obj://{BUSINESS_DOMAIN}/{operation_id}/result"
        receipt_ref = f"obj://{BUSINESS_DOMAIN}/{operation_id}/receipt"

        def attach(new: dict) -> None:
            new["acceptance"] = ctx.acceptance.project(
                new,
                verified=verified,
                artifact_ref=result_ref,
                receipt_ref=receipt_ref,
                rule_version=ACCEPTANCE_RULE_VERSION,
            )

        async with Tx(ctx.scope) as uow:
            ctx.sender.confirm(
                uow,
                action["action_id"],
                intent["claim_id"],
                fencing_token=action["fencing_token"],
                result_ref=result_ref,
                receipt_ref=receipt_ref,
            )
            run = ctx.runs.advance(
                uow,
                run["run_id"],
                "body_complete_verification_required",
                "VERIFYING",
                expected_revision=run["revision"],
                fencing_token=run["fencing_token"],
            )
        async with Tx(ctx.scope) as uow:
            trigger, to = (
                ("verification_passed", "SUCCEEDED")
                if verified
                else ("verification_failed", "FAILED")
            )
            ctx.runs.advance(
                uow,
                run["run_id"],
                trigger,
                to,
                expected_revision=run["revision"],
                fencing_token=run["fencing_token"],
                mutate=attach,
            )
            ctx.tasks.record_verification(
                uow,
                task["task_id"],
                accepted=verified,
                expected_revision=task["revision"],
            )
            ctx.flow.complete(uow, intent["suspension_id"])
            _audit(
                ctx,
                uow,
                event_type=(
                    "dispatch_confirmed" if verified else "dispatch_failed"
                ),
                actor_id=WORKER_ID,
                actor_type="service",
                idempotency_key=f"dispatch_result:{run['run_id']}",
                task_id=task["task_id"],
                run_id=run["run_id"],
                action_ref=action["action_id"],
                decision="ALLOW" if verified else "DENY",
            )

    async def _cancel_write(
        self,
        ctx: TenantContext,
        task_id: str,
        run_id: str,
        suspension_id: str,
        *,
        reason: str,
    ) -> None:
        task = must_exist(ctx.tasks.get_task(task_id))
        run = must_exist(ctx.runs.get_run(run_id))
        sus = must_exist(ctx.suspensions.get_suspension(suspension_id))
        intent = ctx.intents[task_id]
        action = must_exist(ctx.actions.get_action(intent["action_id"]))
        async with Tx(ctx.scope) as uow:
            if sus["state"] in ("WAITING", "WAKE_PENDING"):
                ctx.suspensions.cancel(uow, suspension_id)
            elif sus["state"] == "RESUMING":
                ctx.flow.complete(uow, suspension_id)
            if action["state"] == "PREPARED":
                ctx.actions.cancel_before_claim(
                    uow,
                    action["action_id"],
                    fencing_token=action["fencing_token"],
                )
            if run["state"] in ("QUEUED", "RUNNING", "WAITING_APPROVAL"):
                ctx.runs.advance(
                    uow,
                    run_id,
                    "root_cancel",
                    "CANCELLED",
                    expected_revision=run["revision"],
                    fencing_token=run["fencing_token"],
                    mutate=lambda new: new.update(cancel_reason=reason),
                )
            if task["state"] == "ACTIVE":
                ctx.tasks.cancel(
                    uow,
                    task_id,
                    expected_revision=task["revision"],
                )
            _audit(
                ctx,
                uow,
                event_type="run_cancelled",
                actor_id=WORKER_ID,
                actor_type="service",
                idempotency_key=f"run_cancelled:{run_id}",
                task_id=task_id,
                run_id=run_id,
                action_ref=action["action_id"],
                decision="DENY",
            )

    async def _sweep_expired(self, ctx: TenantContext) -> None:
        now = _now()
        for approval in ctx.approvals.list_approvals():
            if approval["state"] != "REQUESTED":
                continue
            if _age_seconds(approval["created_at"], now) <= (
                self._approval_ttl
            ):
                continue
            action = must_exist(
                ctx.actions.get_action(approval["action_ref"]),
            )
            run = must_exist(ctx.runs.get_run(action["run_id"]))
            task = must_exist(ctx.tasks.get_task(run["task_id"]))
            sus = next(
                (
                    s
                    for s in ctx.suspensions.list_suspensions()
                    if s["run_id"] == run["run_id"]
                    and s["state"] in ("WAITING", "WAKE_PENDING")
                ),
                None,
            )
            async with Tx(ctx.scope) as uow:
                ctx.flow.expire(uow, approval["approval_id"])
                ctx.actions.approval_rejected(
                    uow,
                    action["action_id"],
                    fencing_token=action["fencing_token"],
                )
                if sus is not None:
                    ctx.suspensions.cancel(uow, sus["suspension_id"])
                ctx.runs.advance(
                    uow,
                    run["run_id"],
                    "root_cancel",
                    "CANCELLED",
                    expected_revision=run["revision"],
                    fencing_token=run["fencing_token"],
                    mutate=lambda new: new.update(
                        cancel_reason="approval_expired",
                    ),
                )
                ctx.tasks.cancel(
                    uow,
                    task["task_id"],
                    expected_revision=task["revision"],
                )
                _audit(
                    ctx,
                    uow,
                    event_type="approval_expired",
                    actor_id=WORKER_ID,
                    actor_type="service",
                    idempotency_key=(
                        f"approval_expired:{approval['approval_id']}"
                    ),
                    task_id=task["task_id"],
                    run_id=run["run_id"],
                    action_ref=action["action_id"],
                    decision="DENY",
                )
