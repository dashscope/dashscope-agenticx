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

from ...assets.lifecycle import (
    PublishFacts,
    PublishRejected,
    guard_publish,
    plan_rollback,
)
from ...business import OperationUnknown, ReceiptExpired
from ...contracts.errors import ContractError, ControlUnsupported
from ...experts.registry import ExpertRejected
from ...gateway.errors import (
    DataBoundaryViolation,
    EgressBlocked,
    ModelAdmissionDenied,
)
from ...learning.admission import LearningRejected
from ...learning.candidate import build_candidate, permission_diff
from ...skills.capabilities import AuthorizationGrant
from ..authorization import (
    ActionContext,
    Approval,
    authorize,
    denial_error,
)
from ..dto import ErrorModel, WebRejected, content_digest
from ..navigation import navigation_for_session
from ..session import Session
from .accounts import guided_accounts
from .catalog import guided_interfaces
from .composition import (
    DISPATCH_TOOL_REF,
    GuidedState,
    TenantContext,
    Tx,
    must_exist,
)
from .projection import (
    EVAL_KIND,
    READ_KIND,
    WRITE_KIND,
    audit_timeline,
    queue_reason,
    task_view,
)
from .programs import PROGRAM_REF
from .agents import (
    CANDIDATE_VERSION,
    EXPERT_ID,
    EXPERT_VERSION,
    candidate_definition,
    candidate_digest,
    expected_chain,
    loss_seed_execution_ref,
    seed_execution_ref,
    status_seed,
)
from .fixtures import claim_id, parcel_fixture
from .worker import (
    ACCEPTANCE_RULE_VERSION,
    APPROVAL_TTL_SECONDS,
    BUSINESS_DOMAIN,
    _audit,
    _later,
    _now,
)

DISCLOSURE = (
    "本地企业引导试用：真实 Runtime + 可运行的参考治理 + 合成宿主。"
    "内存记录重启即失；离线 Provider；参考环境非强沙箱；无云 Token/费用。"
)
_INTERFACES = {i["name"]: i for i in guided_interfaces()}
_TICKET_FIELDS = ("ticket_id", "to_team", "expected_version")
_SIDE_EFFECTS = ("ticket_ownership_change",)
_TICKET_GRANT = AuthorizationGrant(
    frozenset({"parcels.read"}),
    frozenset({"parcels.read"}),
    frozenset({"parcels.read"}),
)
_IN_FLIGHT_STATES = frozenset(
    {
        "QUEUED",
        "RUNNING",
        "VERIFYING",
        "WAITING_APPROVAL",
        "NEEDS_RECONCILIATION",
    },
)


def _expert_ref(
    ctx: TenantContext,
    scenario: str = "status_reconcile",
) -> dict:
    """New submits pin the active gray binding, else the controlled seed.

    The loss investigation has its own controlled seed and no candidate gray
    binding (the candidate lifecycle only re-themes the status rule)."""
    if scenario == "lost_trace":
        return loss_seed_execution_ref(ctx.scope)
    if ctx.active_binding is None:
        return seed_execution_ref(ctx.scope)
    binding = ctx.expert_bindings[ctx.active_binding]
    definition = must_exist(
        ctx.experts.get(
            binding["expert_id"],
            binding["expert_version"],
        ),
    )
    return dict(definition["execution_ref"])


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
    run = must_exist(ctx.runs.get_run(action["run_id"]))
    task = must_exist(ctx.tasks.get_task(action["task_id"]))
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

    scenario: Literal["status_reconcile", "lost_trace"]
    ticket_id: str = Field(max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=128)


class DispatchParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_team: str = Field(min_length=1, max_length=64)


class DispatchApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=0)
    params: DispatchParams


class Decide(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool


class ConcurrencyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_concurrent: int = Field(ge=1, le=8)
    idempotency_key: str = Field(min_length=1, max_length=128)


class CandidateBuild(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requested_capabilities: list[str] = Field(
        default_factory=lambda: ["parcels.read"],
        max_length=8,
    )
    idempotency_key: str = Field(min_length=1, max_length=128)


class CandidateCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=128)


class CandidateReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    idempotency_key: str = Field(min_length=1, max_length=128)


class FaultToggle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lose_response: bool
    idempotency_key: str = Field(min_length=1, max_length=128)


class TaskReconcile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=128)


class ProgramRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_id: str = Field(max_length=64)
    program_ref: str = Field(default=PROGRAM_REF, max_length=64)
    requested_capabilities: list[str] = Field(
        default_factory=list,
        max_length=8,
    )
    idempotency_key: str = Field(min_length=1, max_length=128)


class EgressPrecheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=128)


class GuidedBff:  # pylint: disable=too-many-public-methods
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
        advice = (run.get("report") or {}).get("advice")
        view = task_view(
            task,
            run,
            advice=advice,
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
        inputs = ctx.inputs.get(task["task_id"], {})
        view["scenario"] = inputs.get("scenario", "status_reconcile")
        if task["kind"] == READ_KIND and inputs.get("ticket_id"):
            view["chain"] = expected_chain(
                parcel_fixture(ctx.scope["tenant_id"], inputs["ticket_id"]),
            )
        if view["business_state"] == "advice_dispatch" and advice is not None:
            ticket_id = ctx.inputs[task["task_id"]]["ticket_id"]
            if view["scenario"] == "lost_trace":
                # A confirmed loss opens a brand-new claim (version 0 -> 1).
                view["dispatch"] = {
                    "current_version": 0,
                    "to_team": advice["to_team"],
                    "new_ticket_id": claim_id(ticket_id),
                }
            else:
                # preview requires an expected_version; only current_version is
                # read here so the form can pre-fill the live ticket version.
                preview = ctx.dispatch_target.preview(
                    ticket_id,
                    to_team=advice["to_team"],
                    expected_version=1,
                )
                if preview is not None:
                    view["dispatch"] = {
                        "current_version": preview["current_version"],
                        "to_team": advice["to_team"],
                    }
        return view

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
        scenario = ctx.inputs[task["task_id"]].get(
            "scenario",
            "status_reconcile",
        )
        if scenario == "lost_trace":
            # A claim is created once; an existing claim id is a CAS conflict.
            new_id = claim_id(ticket_id)
            if new_id in ctx.tickets:
                return _error(
                    409,
                    "version_conflict",
                    "The object changed; a new application is required.",
                    cid,
                )
            return run, None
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
                        expert_ref=_expert_ref(ctx, body.scenario),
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
        origin_ticket_id = ctx.inputs[task_id]["ticket_id"]
        scenario = ctx.inputs[task_id].get("scenario", "status_reconcile")
        if scenario == "lost_trace":
            action = "open_claim"
            ticket_id = claim_id(origin_ticket_id)
        else:
            action = "correct_status"
            ticket_id = origin_ticket_id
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
            "action": action,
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
                        expert_ref=_expert_ref(ctx, scenario),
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
            action = must_exist(
                ctx.actions.get_action(approval["action_ref"]),
            )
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
        action = must_exist(
            ctx.actions.get_action(approval["action_ref"]),
        )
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

    def _candidate(self, ctx: TenantContext, candidate_id: str) -> dict:
        candidate = ctx.candidates.get(candidate_id, 1)
        if candidate is None:
            raise HTTPException(404, "candidate_not_found")
        return candidate

    def _evaluation(
        self,
        ctx: TenantContext,
        candidate_id: str,
    ) -> dict | None:
        return next(
            (
                e
                for e in ctx.store.list(ctx.scope, "Evaluation")
                if e["candidate_id"] == candidate_id
            ),
            None,
        )

    @staticmethod
    def _holdout(ctx: TenantContext) -> str:
        return next(tid for tid in sorted(ctx.tickets) if tid.endswith("-003"))

    async def build_candidate(self, request: Request, body: CandidateBuild):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_build_candidate",
            ActionContext(
                resource="candidate",
                action="create",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "developer":
            return _error(403, "denied", "Not available in this scope.", cid)
        actor = session.actor["actor_id"]
        candidate_id = f"cand-{ctx.scope['tenant_id']}-status"
        holdout = self._holdout(ctx)
        diff = permission_diff([body.requested_capabilities], _TICKET_GRANT)
        try:
            candidate = build_candidate(
                scope=ctx.scope,
                candidate_id=candidate_id,
                candidate_type="EXPERT_CONFIG",
                content_digest=candidate_digest(),
                base_skill_digest=status_seed().expert_digest,
                source_records=[f"task://holdout/{holdout}"],
                permission_diff_ref={
                    "ref": f"obj://permissions/{candidate_id}",
                },
                test_set_ref={"ref": f"obj://holdout/{holdout}"},
                provenance="manual_authored",
                diff=diff,
            )
        except LearningRejected as exc:
            return _error(409, "candidate_rejected", exc.reason, cid)
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest(
            {"requested_capabilities": sorted(body.requested_capabilities)},
        )
        ledger = ctx.submit_ledgers["guided_build_candidate"]
        async with Tx(ctx.scope) as uow:
            outcome = ledger.submit(
                uow,
                key,
                digest,
                response={"candidate_id": candidate_id, "version": 1},
            )
            if outcome.status == "COMMITTED":
                ctx.candidates.register(uow, candidate)
                uow.stage(
                    lambda: ctx.candidate_generators.__setitem__(
                        candidate_id,
                        actor,
                    ),
                )
                uow.stage(
                    lambda: ctx.store.put(
                        ctx.scope,
                        "PermissionDiff",
                        candidate_id,
                        {
                            "requested": sorted(diff.requested),
                            "effective": sorted(diff.effective),
                            "beyond": sorted(diff.beyond),
                            "within_grant": diff.within_grant,
                        },
                    ),
                )
                _audit(
                    ctx,
                    uow,
                    event_type="candidate_built",
                    actor_id=actor,
                    actor_type="human",
                    idempotency_key=f"candidate_built:{candidate_id}",
                    detail_ref=f"obj://candidates/{candidate_id}",
                )
        return _submit_response(outcome, cid)

    async def evaluate_candidate(
        self,
        request: Request,
        candidate_id: str,
        body: CandidateCommand,
    ):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_evaluate_candidate",
            ActionContext(
                resource="candidate",
                action="validate",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "developer":
            return _error(403, "denied", "Not available in this scope.", cid)
        candidate = self._candidate(ctx, candidate_id)
        if candidate["state"] != "DRAFT":
            return _error(
                409,
                "conflict",
                "Only a DRAFT candidate can start evaluation.",
                cid,
            )
        actor = session.actor["actor_id"]
        task_id = f"task-{uuid4().hex}"
        run_id = f"run-{uuid4().hex}"
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest({"candidate_id": candidate_id, "version": 1})
        ledger = ctx.submit_ledgers["guided_evaluate_candidate"]
        try:
            async with Tx(ctx.scope) as uow:
                outcome = ledger.submit(
                    uow,
                    key,
                    digest,
                    response={"task_id": task_id, "run_id": run_id},
                )
                if outcome.status == "COMMITTED":
                    ctx.candidates.submit_validation(uow, candidate_id, 1)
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
                        request={"kind": EVAL_KIND},
                    )
                    uow.stage(
                        lambda: ctx.inputs.__setitem__(
                            task_id,
                            {
                                "candidate_id": candidate_id,
                                "version": 1,
                                "expert_version": CANDIDATE_VERSION,
                                "ticket_id": self._holdout(ctx),
                            },
                        ),
                    )
                    _audit(
                        ctx,
                        uow,
                        event_type="candidate_evaluation_requested",
                        actor_id=actor,
                        actor_type="human",
                        idempotency_key=(
                            f"candidate_evaluation_requested:{task_id}"
                        ),
                        task_id=task_id,
                        run_id=run_id,
                        detail_ref=f"obj://candidates/{candidate_id}",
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

    async def candidate_detail(self, request: Request, candidate_id: str):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_candidate_detail",
            ActionContext(
                resource="candidate",
                action="read",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "developer":
            return _error(403, "denied", "Not available in this scope.", cid)
        candidate = self._candidate(ctx, candidate_id)
        return {
            "candidate": candidate,
            "evaluation": self._evaluation(ctx, candidate_id),
            "generator_id": ctx.candidate_generators.get(candidate_id),
        }

    async def list_candidates(self, request: Request):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_list_candidates",
            ActionContext(
                resource="candidate",
                action="read",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "approver":
            return _error(403, "denied", "Not available in this scope.", cid)
        records = sorted(
            ctx.store.list(ctx.scope, "Candidate"),
            key=lambda c: c["created_at"],
            reverse=True,
        )
        return {
            "items": [
                {
                    **record,
                    "generator_id": ctx.candidate_generators.get(
                        record["candidate_id"],
                    ),
                    "evaluation": self._evaluation(
                        ctx,
                        record["candidate_id"],
                    ),
                }
                for record in records
            ],
        }

    async def review_candidate(
        self,
        request: Request,
        candidate_id: str,
        body: CandidateReview,
    ):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_review_candidate",
            ActionContext(
                resource="candidate",
                action="approve",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "approver":
            return _error(403, "denied", "Not available in this scope.", cid)
        candidate = self._candidate(ctx, candidate_id)
        if candidate["state"] != "REVIEW":
            return _error(
                409,
                "conflict",
                "Only a REVIEW candidate can be decided.",
                cid,
            )
        actor = session.actor["actor_id"]
        if ctx.candidate_generators.get(candidate_id) == actor:
            return _error(403, "no_self_approval", "Self-review denied.", cid)
        evaluation = self._evaluation(ctx, candidate_id)
        if evaluation is None or evaluation["result"] != "PASS":
            return _error(
                409,
                "conflict",
                "An evidenced PASS evaluation is required.",
                cid,
            )
        evaluation_ref = {
            "ref": f"obj://evaluations/{evaluation['evaluation_id']}",
            "digest": content_digest(evaluation),
        }
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest({"approve": body.approve})
        ledger = ctx.submit_ledgers["guided_review_candidate"]
        async with Tx(ctx.scope) as uow:
            outcome = ledger.submit(
                uow,
                key,
                digest,
                response={
                    "candidate_id": candidate_id,
                    "state": "APPROVED" if body.approve else "REJECTED",
                },
            )
            if outcome.status == "COMMITTED":
                ctx.candidates.review(
                    uow,
                    candidate_id,
                    1,
                    reviewer={"actor_id": actor, "actor_type": "human"},
                    decision="APPROVED" if body.approve else "REJECTED",
                    reason=None if body.approve else "owner_review_rejected",
                    evaluation_ref=evaluation_ref,
                )
                _audit(
                    ctx,
                    uow,
                    event_type="candidate_reviewed",
                    actor_id=actor,
                    actor_type="human",
                    idempotency_key=f"candidate_reviewed:{candidate_id}",
                    decision="ALLOW" if body.approve else "DENY",
                    detail_ref=evaluation_ref["ref"],
                )
        return _submit_response(outcome, cid)

    async def _publish_expert(
        self,
        ctx: TenantContext,
        candidate_id: str,
        facts: PublishFacts,
        binding_id: str,
    ) -> None:
        # Each lifecycle edge reads committed state: one UoW per edge.
        async with Tx(ctx.scope) as uow:
            ctx.candidates.publish(uow, candidate_id, 1, facts)
        async with Tx(ctx.scope) as uow:
            ctx.experts.register(uow, candidate_definition(ctx.scope))
        for trigger, to in (
            ("submit_validation", "VALIDATING"),
            ("validation_passed", "REVIEW"),
            ("human_approve", "APPROVED"),
        ):
            async with Tx(ctx.scope) as uow:
                ctx.experts.advance(
                    uow,
                    EXPERT_ID,
                    CANDIDATE_VERSION,
                    trigger,
                    to,
                )
        async with Tx(ctx.scope) as uow:
            ctx.experts.publish(uow, EXPERT_ID, CANDIDATE_VERSION, facts)
        async with Tx(ctx.scope) as uow:
            binding = ctx.experts.bind(
                uow,
                binding_id=binding_id,
                expert_id=EXPERT_ID,
                expert_version=CANDIDATE_VERSION,
                environment_ref="env://guided-preview",
            )
            uow.stage(
                lambda: ctx.expert_bindings.__setitem__(binding_id, binding),
            )
            uow.stage(lambda: setattr(ctx, "active_binding", binding_id))

    async def publish_candidate(
        self,
        request: Request,
        candidate_id: str,
        body: CandidateCommand,
    ):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_publish_candidate",
            ActionContext(
                resource="candidate",
                action="publish",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "approver":
            return _error(403, "denied", "Not available in this scope.", cid)
        candidate = self._candidate(ctx, candidate_id)
        if candidate["state"] != "APPROVED":
            return _error(
                409,
                "conflict",
                "Only an APPROVED candidate can publish.",
                cid,
            )
        evaluation = self._evaluation(ctx, candidate_id)
        if evaluation is None or evaluation["result"] != "PASS":
            return _error(
                409,
                "publish_rejected",
                "acceptance_not_verified",
                cid,
            )
        verification = ctx.store.get(
            ctx.scope,
            "VerificationResult",
            evaluation["verification_id"],
        )
        evidenced = (
            verification is not None
            and verification["result"] == "PASS"
            and all(
                c["passed"] and c["evidence_ref"] is not None
                for c in verification["checks"]
            )
        )
        reviewer = candidate["review"]["reviewer"]
        facts = PublishFacts(
            seed=False,
            verification_result=evaluation["result"],
            verification_evidenced=evidenced,
            reviewer_id=reviewer["actor_id"],
            reviewer_type=reviewer["actor_type"],
            reviewer_authorized=True,
            generator_id=ctx.candidate_generators.get(candidate_id) or "",
            executable_tests_passed=evidenced,
            is_new_version=True,
            overwrites_production=False,
            gray_binding=True,
            rollback_available=True,
            permission_diff_recorded=(
                ctx.store.get(ctx.scope, "PermissionDiff", candidate_id)
                is not None
            ),
            holdout_independent=True,
        )
        try:
            guard_publish(facts)
        except PublishRejected as exc:
            return _error(409, "publish_rejected", exc.reason, cid)
        actor = session.actor["actor_id"]
        binding_id = f"bind-{ctx.scope['tenant_id']}-gray"
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest({"candidate_id": candidate_id, "version": 1})
        ledger = ctx.submit_ledgers["guided_publish_candidate"]
        async with Tx(ctx.scope) as uow:
            outcome = ledger.submit(
                uow,
                key,
                digest,
                response={
                    "expert_version": CANDIDATE_VERSION,
                    "binding_id": binding_id,
                },
            )
        if outcome.status != "COMMITTED":
            return _submit_response(outcome, cid)
        try:
            await self._publish_expert(ctx, candidate_id, facts, binding_id)
        except (LearningRejected, PublishRejected, ExpertRejected) as exc:
            return _error(409, "publish_rejected", exc.reason, cid)
        async with Tx(ctx.scope) as uow:
            _audit(
                ctx,
                uow,
                event_type="candidate_published",
                actor_id=actor,
                actor_type="human",
                idempotency_key=f"candidate_published:{candidate_id}",
                decision="ALLOW",
                detail_ref=f"obj://bindings/{binding_id}",
            )
        return _submit_response(outcome, cid)

    async def rollback_candidate(
        self,
        request: Request,
        body: CandidateCommand,
    ):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_rollback_candidate",
            ActionContext(
                resource="candidate",
                action="rollback",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "approver":
            return _error(403, "denied", "Not available in this scope.", cid)
        if ctx.active_binding is None:
            return _error(
                409,
                "conflict",
                "No gray binding is active.",
                cid,
            )
        binding = ctx.expert_bindings[ctx.active_binding]
        in_flight = tuple(
            sorted(
                {
                    r["expert_version"]
                    for r in ctx.runs.list_runs()
                    if r["state"] in _IN_FLIGHT_STATES
                },
            ),
        )
        try:
            plan = plan_rollback(
                binding["expert_version"],
                EXPERT_VERSION,
                in_flight,
            )
        except PublishRejected as exc:
            return _error(409, "conflict", exc.reason, cid)
        actor = session.actor["actor_id"]
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest({"rollback_to_version": EXPERT_VERSION})
        ledger = ctx.submit_ledgers["guided_rollback_candidate"]
        async with Tx(ctx.scope) as uow:
            outcome = ledger.submit(
                uow,
                key,
                digest,
                response={
                    "rollback_to_version": plan.rollback_to_version,
                    "new_binding_version": plan.new_binding_version,
                    "in_flight_versions": list(plan.in_flight_versions),
                    "in_flight_unchanged": plan.in_flight_unchanged,
                },
            )
            if outcome.status == "COMMITTED":
                uow.stage(lambda: setattr(ctx, "active_binding", None))
                _audit(
                    ctx,
                    uow,
                    event_type="candidate_rolled_back",
                    actor_id=actor,
                    actor_type="human",
                    idempotency_key=f"candidate_rolled_back:{key}",
                    decision="ALLOW",
                    detail_ref=f"rollback://{EXPERT_VERSION}",
                )
        return _submit_response(outcome, cid)

    async def set_fault(self, request: Request, body: FaultToggle):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_admin_fault",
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
        digest = content_digest({"lose_response": body.lose_response})
        ledger = ctx.submit_ledgers["guided_admin_fault"]
        async with Tx(ctx.scope) as uow:
            outcome = ledger.submit(
                uow,
                key,
                digest,
                response={
                    "lose_response": body.lose_response,
                    "demo_fault_injection": True,
                },
            )
            if outcome.status == "COMMITTED":
                uow.stage(
                    lambda: ctx.fault.__setitem__(
                        "lose_response",
                        body.lose_response,
                    ),
                )
                _audit(
                    ctx,
                    uow,
                    event_type="fault_injected",
                    actor_id=actor,
                    actor_type="human",
                    idempotency_key=f"fault_injected:{key}",
                    detail_ref=(
                        f"admin://fault/lose_response/{body.lose_response}"
                    ),
                )
        return _submit_response(outcome, cid)

    async def reconcile_task(
        self,
        request: Request,
        task_id: str,
        body: TaskReconcile,
    ):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        task = ctx.tasks.get_task(task_id)
        actor = session.actor["actor_id"]
        # Owner or reconciliation_read; a foreign task reads as missing.
        if task is None or (
            task["actor_id"] != actor
            and "reconciliation_read" not in session.capabilities
        ):
            raise HTTPException(404, "task_not_found")
        denied = self._guard(
            session,
            "guided_reconcile_task",
            ActionContext(
                resource="task",
                action="reconcile_read",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        run = next(r for r in ctx.runs.list_runs() if r["task_id"] == task_id)
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest({"task_id": task_id})
        ledger = ctx.submit_ledgers["guided_reconcile_task"]
        try:
            async with Tx(ctx.scope) as uow:
                outcome = ledger.submit(
                    uow,
                    key,
                    digest,
                    response={"task_id": task_id, "state": "SUCCEEDED"},
                )
                if outcome.status == "COMMITTED":
                    if run["state"] != "NEEDS_RECONCILIATION":
                        raise WebRejected("task_not_reconcilable")
                    intent = ctx.intents[task_id]
                    action = must_exist(
                        ctx.actions.get_action(intent["action_id"]),
                    )
                    claim = must_exist(
                        ctx.claims.get_claim(action["dispatch_claim_ref"]),
                    )
                    operation_id = intent["operation_id"]
                    # Same operation_id only — never a replay.
                    ctx.business.reconcile(
                        uow,
                        action["action_id"],
                        fencing_token=action["fencing_token"],
                        domain=BUSINESS_DOMAIN,
                        operation_id=operation_id,
                        now=_now(),
                        valid_until=intent["receipt_valid_until"],
                    )
                    ctx.claims.reconcile_sent(
                        uow,
                        claim["claim_id"],
                        fencing_token=claim["fencing_token"],
                    )
                    observed = ctx.read_target.query(intent["ticket_id"])
                    record = ctx.ledger.get(BUSINESS_DOMAIN, operation_id)
                    receipt_ok = record is not None and (
                        record["operation_id"] == operation_id
                        if intent.get("action") == "open_claim"
                        else record["receipt"]["operation_id"] == operation_id
                    )
                    verified = (
                        observed is not None
                        and observed["owner_team"] == intent["to_team"]
                        and observed["version"]
                        == intent["expected_version"] + 1
                        and receipt_ok
                    )
                    result_ref = (
                        f"obj://{BUSINESS_DOMAIN}/{operation_id}/result"
                    )
                    receipt_ref = (
                        f"obj://{BUSINESS_DOMAIN}/{operation_id}/receipt"
                    )

                    def attach(new: dict) -> None:
                        new["acceptance"] = ctx.acceptance.project(
                            new,
                            verified=verified,
                            artifact_ref=result_ref,
                            receipt_ref=receipt_ref,
                            rule_version=ACCEPTANCE_RULE_VERSION,
                        )

                    ctx.runs.advance(
                        uow,
                        run["run_id"],
                        "reconciliation_confirmed_success",
                        "SUCCEEDED",
                        expected_revision=run["revision"],
                        fencing_token=run["fencing_token"],
                        mutate=attach,
                    )
                    ctx.tasks.record_verification(
                        uow,
                        task_id,
                        accepted=verified,
                        expected_revision=task["revision"],
                    )
                    ctx.flow.complete(uow, intent["suspension_id"])
                    _audit(
                        ctx,
                        uow,
                        event_type="dispatch_reconciled",
                        actor_id=actor,
                        actor_type="human",
                        idempotency_key=(
                            f"dispatch_reconciled:{run['run_id']}"
                        ),
                        task_id=task_id,
                        run_id=run["run_id"],
                        action_ref=action["action_id"],
                        decision="ALLOW" if verified else "DENY",
                        detail_ref=receipt_ref,
                    )
        except WebRejected:
            ledger.release(key)
            return _error(
                409,
                "conflict",
                "Only an unknown-outcome task can reconcile.",
                cid,
            )
        except ReceiptExpired:
            ledger.release(key)
            return _error(
                409,
                "receipt_expired",
                "The receipt window passed; no replay.",
                cid,
            )
        except OperationUnknown:
            ledger.release(key)
            return _error(
                409,
                "operation_unknown",
                "Lookup miss; the outcome stays unknown.",
                cid,
            )
        return _submit_response(outcome, cid)

    def _program_view(self, ctx: TenantContext, environment_id: str) -> dict:
        record = must_exist(
            ctx.store.get(ctx.scope, "ProgramRun", environment_id),
        )
        lease = must_exist(ctx.leases.get_lease(environment_id))
        return {**record, "lease_state": lease["state"]}

    async def run_program(self, request: Request, body: ProgramRun):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_environment_program",
            ActionContext(
                resource="environment",
                action="execute",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "developer":
            return _error(403, "denied", "Not available in this scope.", cid)
        if body.ticket_id not in ctx.tickets:
            raise HTTPException(404, "ticket_not_found")
        # Denied capabilities fail BEFORE dispatch; no host-process fallback.
        try:
            for capability in body.requested_capabilities:
                ctx.environment.check_capability(capability)
        except ControlUnsupported as exc:
            return _error(409, exc.code, str(exc), cid)
        if body.program_ref not in ctx.environment.declared_programs:
            return _error(
                409,
                "capability_denied",
                f"program {body.program_ref} not declared",
                cid,
            )
        actor = session.actor["actor_id"]
        environment_id = f"env-{uuid4().hex}"
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest(
            {
                "ticket_id": body.ticket_id,
                "program_ref": body.program_ref,
                "requested_capabilities": sorted(body.requested_capabilities),
            },
        )
        ledger = ctx.submit_ledgers["guided_environment_program"]
        try:
            async with Tx(ctx.scope) as uow:
                outcome = ledger.submit(
                    uow,
                    key,
                    digest,
                    response={"environment_id": environment_id},
                )
                if outcome.status == "COMMITTED":
                    lease = ctx.environment.allocate(
                        uow,
                        environment_id=environment_id,
                        root_task_id=environment_id,
                        run_id=environment_id,
                        expires_at=_later(300),
                        scope=ctx.scope,
                    )
        except ContractError as exc:
            ledger.release(key)
            return _error(409, exc.code, str(exc), cid)
        if outcome.status == "REPLAYED":
            return JSONResponse(
                self._program_view(
                    ctx,
                    must_exist(outcome.response)["environment_id"],
                ),
                status_code=200,
            )
        if outcome.status != "COMMITTED":
            return _submit_response(outcome, cid)
        async with Tx(ctx.scope) as uow:
            attached = ctx.environment.attach(
                uow,
                environment_id,
                run_id=environment_id,
                fencing_token=1,
                expected_generation=lease["generation"],
            )
        output = ctx.environment.run_fixed_program(
            environment_id,
            program_ref=body.program_ref,
            inputs={"payload": dict(ctx.tickets[body.ticket_id])},
        )
        snapshot = ctx.environment.snapshot(environment_id)
        async with Tx(ctx.scope) as uow:
            ctx.environment.stop(
                uow,
                environment_id,
                preserve_snapshots=False,
                expected_revision=attached["revision"],
                expected_generation=attached["generation"],
            )
            uow.stage(
                lambda: ctx.store.put(
                    ctx.scope,
                    "ProgramRun",
                    environment_id,
                    {
                        "environment_id": environment_id,
                        "program_ref": body.program_ref,
                        "ticket_id": body.ticket_id,
                        "actor_id": actor,
                        "output": output,
                        "snapshot_ref": snapshot["ref"],
                        "backend_profile": ctx.environment.backend_profile,
                        "isolation_evidence": (
                            ctx.environment.isolation_evidence
                        ),
                        "strong_sandbox": False,
                    },
                ),
            )
            _audit(
                ctx,
                uow,
                event_type="program_executed",
                actor_id=actor,
                actor_type="human",
                idempotency_key=f"program_executed:{environment_id}",
                decision="ALLOW",
                detail_ref=snapshot["ref"],
            )
        return JSONResponse(
            self._program_view(ctx, environment_id),
            status_code=201,
        )

    def _egress_probes(self, ctx: TenantContext) -> dict:
        """Fixed in-process guard probes; pure logic, zero sockets."""
        epoch = ctx.authority.current_epoch(ctx.scope)
        envelope = {
            "envelope_id": "egress-precheck",
            "scope": dict(ctx.scope),
            "classification": "internal",
            "origin": "trusted_connector",
            "revocation_epoch": epoch,
            "allowed_purposes": ["business"],
            "allowed_processing": ["model_input", "egress"],
            "allowed_egress_binding_refs": ["egress-precheck"],
            "derived_from_envelope_refs": [],
        }
        model_binding = {
            "binding_id": "model-precheck",
            "egress_binding_ref": "egress-precheck",
            "scope": dict(ctx.scope),
            "revocation_epoch": epoch,
            "allowed_classifications": ["public", "internal"],
            "allowed_purposes": ["business"],
            "required_capabilities": ["tool_calling"],
            "capability_reject": "capability_reject",
        }
        egress_binding = {
            "binding_id": "egress-precheck",
            "scope": dict(ctx.scope),
            "revocation_epoch": epoch,
            "allowed_destination_refs": ["dest://internal-report"],
            "allowed_classifications": ["public"],
            "direct_send_allowed": False,
        }
        reasons: list[str] = []
        try:
            ctx.model_gateway.admit(
                model_binding,
                envelope,
                purpose="business",
                reservation_committed=True,
                producer_attributed=True,
                capabilities_declared=[],
            )
        except ModelAdmissionDenied as exc:
            reasons.append(exc.code)
        try:
            ctx.boundary_guard.check(
                envelope,
                purpose="telemetry",
                processing="model_input",
            )
        except DataBoundaryViolation as exc:
            reasons.append(exc.code)
        try:
            ctx.egress_guard.release(
                egress_binding,
                envelope,
                destination_ref="https://third-party.invalid/ingest",
                verified=True,
            )
        except EgressBlocked as exc:
            reasons.append(exc.code)
        return {
            "provider": "offline",
            "blocked": len(reasons) == 3,
            "reasons": reasons,
            "external_requests": 0,
        }

    async def egress_precheck(self, request: Request, body: EgressPrecheck):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_egress_precheck",
            ActionContext(
                resource="boundary",
                action="validate",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) != "developer":
            return _error(403, "denied", "Not available in this scope.", cid)
        actor = session.actor["actor_id"]
        key = f"{actor}:{body.idempotency_key}"
        digest = content_digest({"probe": "egress-precheck"})
        ledger = ctx.submit_ledgers["guided_egress_precheck"]
        async with Tx(ctx.scope) as uow:
            outcome = ledger.submit(
                uow,
                key,
                digest,
                response={"provider": "offline"},
            )
            if outcome.status == "COMMITTED":
                result = self._egress_probes(ctx)
                uow.stage(
                    lambda: ctx.store.put(
                        ctx.scope,
                        "EgressPrecheck",
                        key,
                        result,
                    ),
                )
                _audit(
                    ctx,
                    uow,
                    event_type="egress_prechecked",
                    actor_id=actor,
                    actor_type="human",
                    idempotency_key=f"egress_prechecked:{key}",
                    decision="DENY",
                    detail_ref="boundary://egress-precheck",
                )
        if outcome.status == "REPLAYED":
            return JSONResponse(
                ctx.store.get(ctx.scope, "EgressPrecheck", key),
                status_code=200,
            )
        if outcome.status != "COMMITTED":
            return _submit_response(outcome, cid)
        return JSONResponse(
            ctx.store.get(ctx.scope, "EgressPrecheck", key),
            status_code=201,
        )

    async def boundary_panel(self, request: Request):
        session = self._authenticate(request)
        cid = uuid4().hex
        ctx = self._ctx(session)
        denied = self._guard(
            session,
            "guided_boundary_panel",
            ActionContext(
                resource="boundary",
                action="read",
                purpose="business",
                scope=ctx.scope,
            ),
            cid,
        )
        if denied is not None:
            return denied
        if self._persona(session) not in {"developer", "admin"}:
            return _error(403, "denied", "Not available in this scope.", cid)
        states = [r["state"] for r in ctx.runs.list_runs()]
        return {
            "concurrency": {
                "max_concurrent": ctx.scheduler.max_concurrent,
                "running": states.count("RUNNING"),
                "queued": states.count("QUEUED"),
                "waiting_approval": states.count("WAITING_APPROVAL"),
            },
            "fault": {
                "lose_response": bool(ctx.fault.get("lose_response", False)),
                "demo_fault_injection": True,
            },
            "candidate": {
                "active_binding": ctx.active_binding,
                "registered": len(ctx.store.list(ctx.scope, "Candidate")),
            },
            "environment": {
                "backend_profile": ctx.environment.backend_profile,
                "isolation_evidence": ctx.environment.isolation_evidence,
                "strong_sandbox": False,
                "declared_programs": list(ctx.environment.declared_programs),
                "leases": [
                    {
                        "environment_id": lease["environment_id"],
                        "state": lease["state"],
                    }
                    for lease in ctx.leases.list_leases()
                ],
            },
            "egress": {
                "provider": "offline",
                "external_requests": 0,
                "guards": [
                    "model_admission",
                    "data_boundary",
                    "egress_release",
                ],
            },
            "disclosure": DISCLOSURE,
        }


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
        "/tasks/{task_id}/reconcile",
        bff.reconcile_task,
        methods=["POST"],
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
    router.add_api_route(
        "/admin/fault",
        bff.set_fault,
        methods=["POST"],
    )
    router.add_api_route(
        "/candidates",
        bff.build_candidate,
        methods=["POST"],
        status_code=201,
    )
    router.add_api_route("/candidates", bff.list_candidates, methods=["GET"])
    router.add_api_route(
        "/candidates/rollback",
        bff.rollback_candidate,
        methods=["POST"],
    )
    router.add_api_route(
        "/candidates/{candidate_id}",
        bff.candidate_detail,
        methods=["GET"],
    )
    router.add_api_route(
        "/candidates/{candidate_id}/evaluate",
        bff.evaluate_candidate,
        methods=["POST"],
        status_code=201,
    )
    router.add_api_route(
        "/candidates/{candidate_id}/review",
        bff.review_candidate,
        methods=["POST"],
    )
    router.add_api_route(
        "/candidates/{candidate_id}/publish",
        bff.publish_candidate,
        methods=["POST"],
    )
    router.add_api_route(
        "/environment/program",
        bff.run_program,
        methods=["POST"],
    )
    router.add_api_route(
        "/boundary/egress-precheck",
        bff.egress_precheck,
        methods=["POST"],
    )
    router.add_api_route("/boundary", bff.boundary_panel, methods=["GET"])
    return router
