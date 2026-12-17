# -*- coding: utf-8 -*-
"""Guided-demo BFF routes: authorize + idempotency front + persona gates.

Every request is evaluated against the pinned guided catalog's frozen
AuthorizationMatrix before any write; business state is projected from the
authoritative records only. The submit ledger and Task+Run share ONE UoW;
a rolled-back submit releases its in-flight key. Denials are uniform and
non-sensitive: a foreign task and a missing task read identically (404).
Approval decide re-checks duty separation, the bound facts and the CURRENT
policy from the records — an approval never expands the ACL.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ...contracts.errors import ContractError
from ..authorization import (
    ActionContext,
    Approval,
    authorize,
    denial_error,
)
from ..dto import ErrorModel, content_digest
from ..navigation import navigation_for_session
from ..session import Session
from .accounts import guided_accounts
from .catalog import guided_interfaces
from .composition import (
    DISPATCH_TOOL_REF,
    GuidedState,
    TenantContext,
    Tx,
)
from .projection import (
    READ_KIND,
    WRITE_KIND,
    audit_timeline,
    queue_reason,
    task_view,
)
from .ticket_agent import seed_execution_ref
from .worker import APPROVAL_TTL_SECONDS, _audit, _now

DISCLOSURE = (
    "本地企业引导试用：真实 Runtime + 可运行的参考治理 + 合成宿主。"
    "内存记录重启即失；离线 Provider；参考环境非强沙箱；无云 Token/费用。"
)
_INTERFACES = {i["name"]: i for i in guided_interfaces()}
_TICKET_FIELDS = ("ticket_id", "to_team", "expected_version")
_SIDE_EFFECTS = ("ticket_ownership_change",)


def _expires(created_at: str) -> str:
    moment = datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ")
    return (moment + timedelta(seconds=APPROVAL_TTL_SECONDS)).strftime(
        "%Y-%m-%dT%H:%M:%SZ",
    )


def _error(
    status: int,
    code: str,
    message: str,
    correlation_id: str,
) -> JSONResponse:
    model = ErrorModel(
        code=code,
        http_status=status,
        message=message,
        retryable=False,
        correlation_id=correlation_id,
    )
    return JSONResponse(model.to_dict(), status_code=status)


def _submit_response(outcome, correlation_id: str) -> JSONResponse:
    if outcome.status in ("COMMITTED", "REPLAYED"):
        return JSONResponse(
            outcome.response,
            status_code=outcome.http_status,
        )
    return _error(
        outcome.http_status,
        outcome.reason or "idempotency_conflict",
        "The idempotency key cannot admit this payload.",
        correlation_id,
    )


def _cancel_denied(ctx: TenantContext, uow, action: dict, sus: dict) -> None:
    """Denial unwind: run/task/suspension CANCELLED, zero business writes."""
    run = ctx.runs.get_run(action["run_id"])
    task = ctx.tasks.get_task(action["task_id"])
    ctx.suspensions.cancel(uow, sus["suspension_id"])
    ctx.runs.advance(
        uow,
        run["run_id"],
        "root_cancel",
        "CANCELLED",
        expected_revision=run["revision"],
        fencing_token=run["fencing_token"],
        mutate=lambda new: new.update(cancel_reason="approval_denied"),
    )
    ctx.tasks.cancel(
        uow,
        task["task_id"],
        expected_revision=task["revision"],
    )


class ReadTaskSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: Literal["ownership_check"]
    ticket_id: str = Field(max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=128)


class DispatchParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_team: str = Field(min_length=1, max_length=64)


class DispatchApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    params: DispatchParams


class Decide(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool


class ConcurrencyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_concurrent: int = Field(ge=1, le=8)
    idempotency_key: str = Field(min_length=1, max_length=128)


class GuidedBff:
    """Tenant-scoped BFF surface over the authoritative guided state."""

    def __init__(
        self,
        state: GuidedState,
        authenticate: Callable[[Request], Session],
    ) -> None:
        self._state = state
        self._authenticate = authenticate
        self._accounts = guided_accounts()

    def _ctx(self, session: Session) -> TenantContext:
        return self._state.tenants[session.scope["tenant_id"]]

    def _persona(self, session: Session) -> str | None:
        account = self._accounts.get(session.actor["actor_id"])
        return account.persona if account is not None else None

    def _guard(
        self,
        session: Session,
        name: str,
        context: ActionContext,
        correlation_id: str,
    ) -> JSONResponse | None:
        decision = authorize(session.principal, _INTERFACES[name], context)
        if decision.denied:
            return JSONResponse(
                denial_error(decision, correlation_id).to_dict(),
                status_code=decision.http_status,
            )
        return None

    def _view(
        self,
        ctx: TenantContext,
        task: dict,
        run: dict,
        runs: list[dict],
        session: Session,
    ) -> dict:
        intent = ctx.intents.get(task["task_id"])
        action = (
            ctx.actions.get_action(intent["action_id"])
            if intent is not None
            else None
        )
        claim = (
            ctx.claims.get_claim(action["dispatch_claim_ref"])
            if action is not None and action["dispatch_claim_ref"]
            else None
        )
        return task_view(
            task,
            run,
            advice=(run.get("report") or {}).get("advice"),
            acceptance=run.get("acceptance"),
            action=action,
            claim=claim,
            queue=queue_reason(
                run,
                runs,
                max_concurrent=ctx.scheduler.max_concurrent,
            ),
            capabilities=session.capabilities,
        )

    def _own_task(
        self,
        ctx: TenantContext,
        session: Session,
        task_id: str,
    ) -> dict:
        task = ctx.tasks.get_task(task_id)
        if task is None or task["actor_id"] != session.actor["actor_id"]:
            raise HTTPException(404, "task_not_found")
        return task

    def _dispatch_precheck(
        self,
        ctx: TenantContext,
        task: dict,
        body: DispatchApply,
        cid: str,
    ):
        run = next(
            r for r in ctx.runs.list_runs() if r["task_id"] == task["task_id"]
        )
        advice = (run.get("report") or {}).get("advice")
        if (
            task["kind"] != READ_KIND
            or run["state"] != "SUCCEEDED"
            or task["state"] != "VERIFIED"
            or advice is None
        ):
            return _error(
                409,
                "task_not_ready",
                "The task has no verified advice to dispatch.",
                cid,
            )
        if advice["recommendation"] != "dispatch":
            return _error(
                409,
                "manual_only",
                "Conflicting evidence is manual-only; never dispatched.",
                cid,
            )
        ticket_id = ctx.inputs[task["task_id"]]["ticket_id"]
        preview = ctx.dispatch_target.preview(
            ticket_id,
            to_team=body.params.to_team,
            expected_version=body.expected_version,
        )
        if preview is None:
            raise HTTPException(404, "ticket_not_found")
        if not preview["version_matches"]:
            return _error(
                409,
                "version_conflict",
                "The object changed; a new application is required.",
                cid,
            )
        return run, preview

    async def me(self, request: Request):
        session = self._authenticate(request)
        cid = uuid4().hex
        denied = self._guard(
            session,
            "guided_me",
            ActionContext(
                resource="session",
                action="read",
                purpose="business",
                scope=session.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        assert self._state.snapshot is not None  # pinned in the app lifespan
        return {
            "session": session.browser_view(),
            "persona": self._persona(session),
            "navigation": [
                item.to_dict()
                for item in navigation_for_session(
                    session,
                    self._state.snapshot,
                )
            ],
            "disclosure": DISCLOSURE,
        }

    async def create_task(self, request: Request, body: ReadTaskSubmit):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_create_task",
            ActionContext(
                resource="task",
                action="create",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if body.ticket_id not in ctx.tickets:
            raise HTTPException(404, "ticket_not_found")
        actor = session.actor["actor_id"]
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest(
            {"scenario": body.scenario, "ticket_id": body.ticket_id},
        )
        task_id = f"task-{uuid4().hex}"
        run_id = f"run-{uuid4().hex}"
        ledger = ctx.submit_ledgers["guided_create_task"]
        try:
            async with Tx(ctx.scope) as uow:
                outcome = ledger.submit(
                    uow,
                    key,
                    digest,
                    response={"task_id": task_id, "run_id": run_id},
                )
                if outcome.status == "COMMITTED":
                    ctx.tasks.submit(
                        uow,
                        task_id=task_id,
                        run_id=run_id,
                        idempotency_key=key,
                        expert_ref=seed_execution_ref(ctx.scope),
                        authenticated_principal={
                            "actor_id": actor,
                            "actor_type": "human",
                        },
                        request={"kind": READ_KIND},
                    )
                    uow.stage(
                        lambda: ctx.inputs.__setitem__(
                            task_id,
                            {
                                "ticket_id": body.ticket_id,
                                "scenario": body.scenario,
                            },
                        ),
                    )
                    _audit(
                        ctx,
                        uow,
                        event_type="task_submitted",
                        actor_id=actor,
                        actor_type="human",
                        idempotency_key=f"task_submitted:{task_id}",
                        task_id=task_id,
                        run_id=run_id,
                    )
        except ContractError:
            ledger.release(key)
            return _error(
                409,
                "expert_rejected",
                "The expert reference was rejected.",
                cid,
            )
        return _submit_response(outcome, cid)

    async def list_tasks(self, request: Request):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_list_tasks",
            ActionContext(
                resource="task",
                action="read",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        runs = ctx.runs.list_runs()
        by_task = {r["task_id"]: r for r in runs}
        tasks = sorted(
            (
                t
                for t in ctx.tasks.list_tasks()
                if t["actor_id"] == session.actor["actor_id"]
            ),
            key=lambda t: t["created_at"],
            reverse=True,
        )
        return {
            "items": [
                self._view(ctx, t, by_task[t["task_id"]], runs, session)
                for t in tasks
            ],
        }

    async def task_detail(self, request: Request, task_id: str):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        task = self._own_task(ctx, session, task_id)
        denied = self._guard(
            session,
            "guided_task_detail",
            ActionContext(
                resource="task",
                action="read",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        runs = ctx.runs.list_runs()
        run = next(r for r in runs if r["task_id"] == task_id)
        return self._view(ctx, task, run, runs, session)

    async def dispatch_apply(
        self,
        request: Request,
        task_id: str,
        body: DispatchApply,
    ):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        task = self._own_task(ctx, session, task_id)
        denied = self._guard(
            session,
            "guided_dispatch_apply",
            ActionContext(
                resource="dispatch",
                action="create",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        checked = self._dispatch_precheck(ctx, task, body, cid)
        if isinstance(checked, JSONResponse):
            return checked
        run, _preview = checked
        actor = session.actor["actor_id"]
        ticket_id = ctx.inputs[task_id]["ticket_id"]
        params = {
            "ticket_id": ticket_id,
            "to_team": body.params.to_team,
            "expected_version": body.expected_version,
        }
        digest = content_digest(params)
        operation_id = f"{actor}:{body.idempotency_key}"
        write_task_id = f"task-{uuid4().hex}"
        write_run_id = f"run-{uuid4().hex}"
        intent = {
            **params,
            "params_digest": digest,
            "operation_id": operation_id,
            "action_id": f"act-{write_task_id}",
            "approval_id": f"ap-{write_task_id}",
            "suspension_id": f"sus-{write_run_id}",
            "claim_id": f"claim-{write_task_id}",
            "attempt_id": f"att-{write_task_id}",
            "origin_task_id": task_id,
            "origin_run_id": run["run_id"],
            "object_ref": f"obj://tickets/{ticket_id}",
        }
        ledger = ctx.submit_ledgers["guided_dispatch_apply"]
        try:
            async with Tx(ctx.scope) as uow:
                outcome = ledger.submit(
                    uow,
                    operation_id,
                    digest,
                    response={
                        "task_id": write_task_id,
                        "run_id": write_run_id,
                        "approval_id": intent["approval_id"],
                        "action_id": intent["action_id"],
                    },
                )
                if outcome.status == "COMMITTED":
                    ctx.tasks.submit(
                        uow,
                        task_id=write_task_id,
                        run_id=write_run_id,
                        idempotency_key=operation_id,
                        expert_ref=seed_execution_ref(ctx.scope),
                        authenticated_principal={
                            "actor_id": actor,
                            "actor_type": "human",
                        },
                        request={"kind": WRITE_KIND},
                    )
                    ctx.actions.propose(
                        uow,
                        action_id=intent["action_id"],
                        task_id=write_task_id,
                        run_id=write_run_id,
                        tool_ref=DISPATCH_TOOL_REF,
                        effect="write",
                        arguments_digest=digest,
                        idempotency_key=operation_id,
                    )
                    uow.stage(
                        lambda: ctx.intents.__setitem__(
                            write_task_id,
                            intent,
                        ),
                    )
                    _audit(
                        ctx,
                        uow,
                        event_type="dispatch_requested",
                        actor_id=actor,
                        actor_type="human",
                        idempotency_key=(
                            f"dispatch_requested:{write_task_id}"
                        ),
                        task_id=write_task_id,
                        run_id=write_run_id,
                        action_ref=intent["action_id"],
                        decision="REQUIRE_APPROVAL",
                    )
        except ContractError:
            ledger.release(operation_id)
            return _error(
                409,
                "expert_rejected",
                "The expert reference was rejected.",
                cid,
            )
        return _submit_response(outcome, cid)

    async def list_approvals(self, request: Request):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_list_approvals",
            ActionContext(
                resource="approval",
                action="read",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        items = []
        approvals = sorted(
            ctx.approvals.list_approvals(),
            key=lambda a: a["created_at"],
            reverse=True,
        )
        for approval in approvals:
            action = ctx.actions.get_action(approval["action_ref"])
            intent = ctx.intents.get(action["task_id"])
            items.append(
                {
                    "approval_id": approval["approval_id"],
                    "state": approval["state"],
                    "action_ref": approval["action_ref"],
                    "task_id": action["task_id"],
                    "run_id": action["run_id"],
                    "requested_by": approval["requested_by"],
                    "decided_by": approval["decided_by"],
                    "bound_digest": approval["bound_digest"],
                    "policy_revision": approval["policy_revision"],
                    "created_at": approval["created_at"],
                    "expires_at": _expires(approval["created_at"]),
                    "object_ref": (
                        intent["object_ref"] if intent is not None else None
                    ),
                    "params": (
                        {k: intent[k] for k in _TICKET_FIELDS}
                        if intent is not None
                        else None
                    ),
                },
            )
        return {"items": items}

    async def decide(self, request: Request, approval_id: str, body: Decide):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        approval = ctx.approvals.get_approval(approval_id)
        if approval is None:
            raise HTTPException(404, "approval_not_found")
        action = ctx.actions.get_action(approval["action_ref"])
        intent = ctx.intents[action["task_id"]]
        if approval["state"] != "REQUESTED":
            return _error(
                409,
                "conflict",
                "The approval is already decided.",
                cid,
            )
        facts = Approval(
            approval_id=approval_id,
            approver_id=session.actor["actor_id"],
            requester_id=approval["requested_by"],
            payload_digest=approval["bound_digest"],
            object_ref=intent["object_ref"],
            object_version=intent["expected_version"],
            side_effects=_SIDE_EFFECTS,
            policy_ref=ctx.policy["policy_ref"],
            policy_revision=approval["policy_revision"],
            expires_at=_expires(approval["created_at"]),
        )
        denied = self._guard(
            session,
            "guided_decide_approval",
            ActionContext(
                resource="approval",
                action="approve",
                purpose="business",
                scope=ctx.scope,
                payload_digest=intent["params_digest"],
                object_ref=intent["object_ref"],
                object_version=intent["expected_version"],
                side_effects=_SIDE_EFFECTS,
                policy_ref=ctx.policy["policy_ref"],
                policy_revision=ctx.policy["revision"],
                approval=facts,
                requester_id=approval["requested_by"],
                now=_now(),
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "approver":
            return _error(403, "denied", "Not available in this scope.", cid)
        if not ctx.policy["dispatch_enabled"]:
            return _error(
                403,
                "approval_policy_mismatch",
                "The approval binds another policy.",
                cid,
            )
        suspension = next(
            s
            for s in ctx.suspensions.list_suspensions()
            if s["run_id"] == action["run_id"]
        )
        actor = session.actor["actor_id"]
        try:
            async with Tx(ctx.scope) as uow:
                ctx.flow.decide(
                    uow,
                    approval_id,
                    approve=body.approve,
                    decided_by=actor,
                    action_id=action["action_id"],
                    fencing_token=action["fencing_token"],
                    suspension_id=(
                        suspension["suspension_id"] if body.approve else None
                    ),
                )
                if not body.approve:
                    _cancel_denied(ctx, uow, action, suspension)
                _audit(
                    ctx,
                    uow,
                    event_type="approval_decided",
                    actor_id=actor,
                    actor_type="human",
                    idempotency_key=f"approval_decided:{approval_id}",
                    task_id=action["task_id"],
                    run_id=action["run_id"],
                    action_ref=action["action_id"],
                    decision="ALLOW" if body.approve else "DENY",
                )
        except ContractError:
            return _error(
                409,
                "conflict",
                "The approval cannot be decided again.",
                cid,
            )
        return {
            "approval_id": approval_id,
            "state": "APPROVED" if body.approve else "DENIED",
        }

    async def audit(self, request: Request, task_id: str | None = None):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_audit_timeline",
            ActionContext(
                resource="audit",
                action="read",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        return {
            "items": audit_timeline(
                ctx.audit.list_audits(),
                task_id=task_id,
            ),
        }

    async def set_concurrency(
        self,
        request: Request,
        body: ConcurrencyUpdate,
    ):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_admin_concurrency",
            ActionContext(
                resource="governance",
                action="update",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        actor = session.actor["actor_id"]
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest({"max_concurrent": body.max_concurrent})
        ledger = ctx.submit_ledgers["guided_admin_concurrency"]
        async with Tx(ctx.scope) as uow:
            outcome = ledger.submit(
                uow,
                key,
                digest,
                response={"max_concurrent": body.max_concurrent},
            )
            if outcome.status == "COMMITTED":
                uow.stage(
                    lambda: ctx.scheduler.set_max_concurrent(
                        body.max_concurrent,
                    ),
                )
                _audit(
                    ctx,
                    uow,
                    event_type="concurrency_changed",
                    actor_id=actor,
                    actor_type="human",
                    idempotency_key=f"concurrency_changed:{key}",
                    detail_ref=f"admin://concurrency/{body.max_concurrent}",
                )
        return _submit_response(outcome, cid)


def create_guided_router(
    state: GuidedState,
    authenticate: Callable[[Request], Session],
) -> APIRouter:
    """Mount the guided BFF on the preview app (loopback only)."""
    bff = GuidedBff(state, authenticate)
    router = APIRouter(prefix="/api/guided")
    router.add_api_route("/me", bff.me, methods=["GET"])
    router.add_api_route(
        "/tasks",
        bff.create_task,
        methods=["POST"],
        status_code=201,
    )
    router.add_api_route("/tasks", bff.list_tasks, methods=["GET"])
    router.add_api_route(
        "/tasks/{task_id}",
        bff.task_detail,
        methods=["GET"],
    )
    router.add_api_route(
        "/tasks/{task_id}/dispatch-apply",
        bff.dispatch_apply,
        methods=["POST"],
        status_code=201,
    )
    router.add_api_route(
        "/approvals",
        bff.list_approvals,
        methods=["GET"],
    )
    router.add_api_route(
        "/approvals/{approval_id}/decide",
        bff.decide,
        methods=["POST"],
    )
    router.add_api_route("/audit", bff.audit, methods=["GET"])
    router.add_api_route(
        "/admin/concurrency",
        bff.set_concurrency,
        methods=["POST"],
    )
    return router
