# -*- coding: utf-8 -*-
"""Server-side business state/evidence projection from authoritative records.

No second state machine: every badge is derived from Task/Run/ToolAction/
DispatchClaim/acceptance facts. UNVERIFIED is never success; advice detail
is withheld without body_read; reconciliation refs need reconciliation_read.
Pure functions — no HTTP, no store writes.
"""

from __future__ import annotations

from ..dto import PublicState
from ..session import redact_for_browser
from ..states import record_state

READ_KIND = "business"
WRITE_KIND = "dispatch_write"
EVAL_KIND = "expert_evaluation"

# code -> (label, written). "written" is a business-effect fact, never a guess.
_LABELS: dict[str, tuple[str, bool]] = {
    "queued": ("排队中", False),
    "executing": ("执行中", False),
    "dispatching": ("派发中", False),
    "awaiting_approval": ("待审批", False),
    "unknown": ("结果未知（待对账）", False),
    "failed": ("执行失败", False),
    "cancelled": ("已取消（未写入）", False),
    "advice_dispatch": ("建议（未写入）", False),
    "advice_manual": ("建议转人工（未写入）", False),
    "accepted": ("已验收（已写入）", True),
    "executed_unverified": ("已执行（未验收）", False),
    "evaluated": ("评测完成（未写入）", False),
}


def business_state(  # pylint: disable=too-many-return-statements
    task: dict,
    run: dict,
    *,
    advice: dict | None = None,
    acceptance: dict | None = None,
) -> str:
    """Derive the business badge from records only (never stored)."""
    state = run["state"]
    if state == "QUEUED":
        return "queued"
    if state in {"RUNNING", "VERIFYING"}:
        if task["kind"] == WRITE_KIND:
            return "dispatching"
        return "executing"
    if state == "WAITING_APPROVAL":
        return "awaiting_approval"
    if state == "NEEDS_RECONCILIATION":
        return "unknown"
    if state == "FAILED":
        return "failed"
    if state == "CANCELLED":
        return "cancelled"
    if state == "SUCCEEDED":
        if task["kind"] == EVAL_KIND:
            return "evaluated"
        if task["kind"] == READ_KIND:
            if advice is not None and advice["recommendation"] == "manual":
                return "advice_manual"
            return "advice_dispatch"
        if acceptance is not None and acceptance["acceptance_state"] == (
            "ACCEPTED"
        ):
            return "accepted"
        return "executed_unverified"
    raise ValueError(f"unknown run state {state!r}")


def queue_reason(
    run: dict,
    runs: list[dict],
    *,
    max_concurrent: int,
) -> dict | None:
    """Queue reason derived from records: cap, RUNNING count, position."""
    if run["state"] != "QUEUED":
        return None
    running = sum(1 for r in runs if r["state"] == "RUNNING")
    queued = sorted(
        (r for r in runs if r["state"] == "QUEUED"),
        key=lambda r: (r["created_at"], r["run_id"]),
    )
    position = next(
        index
        for index, r in enumerate(queued, start=1)
        if r["run_id"] == run["run_id"]
    )
    return {
        "code": (
            "concurrency_cap" if running >= max_concurrent else "fair_queue"
        ),
        "running": running,
        "max_concurrent": max_concurrent,
        "position": position,
    }


def evidence_refs(
    task: dict,
    run: dict,
    *,
    action: dict | None = None,
    claim: dict | None = None,
) -> dict:
    """Folded evidence: references only, never business body content."""
    evidence = {
        "task_id": task["task_id"],
        "run_id": run["run_id"],
        "expert_id": task["expert_id"],
        "expert_version": task["expert_version"],
        "expert_digest": task["expert_digest"],
        "fencing_token": run["fencing_token"],
        "execution_identity": run.get("lease_owner"),
        "action_ref": None,
        "attempt_id": None,
        "claim_ref": None,
        "arguments_digest": None,
        "approval_ref": None,
        "receipt_ref": None,
    }
    if action is not None:
        evidence.update(
            action_ref=action["action_id"],
            attempt_id=action["current_attempt_id"],
            claim_ref=action["dispatch_claim_ref"],
            arguments_digest=action["arguments_digest"],
            approval_ref=action.get("approval_ref"),
            receipt_ref=action["receipt_ref"],
        )
    if claim is not None:
        evidence["claim_state"] = claim["state"]
    return evidence


def execution_summary(
    task: dict,
    run: dict,
    *,
    acceptance: dict | None = None,
    action: dict | None = None,
    capabilities: frozenset[str] = frozenset(),
) -> dict:
    """PublicState/record_state reuse: UNVERIFIED can never be success."""
    state = run["state"]
    if state in {"QUEUED", "RUNNING", "VERIFYING", "WAITING_APPROVAL"}:
        execution, usage = "EXECUTING", "pending"
    elif state == "SUCCEEDED":
        accepted = (
            acceptance is not None
            and acceptance["acceptance_state"] == "ACCEPTED"
        )
        execution = "ACCEPTED" if accepted else "EXECUTED"
        usage = "known"
    elif state == "FAILED":
        execution, usage = "FAILED", "known"
    elif state == "CANCELLED":
        execution, usage = "BLOCKED_BY_AUTH", "known"
    else:  # NEEDS_RECONCILIATION: executed, outcome unknown
        execution, usage = "EXECUTED", "unknown"
    verification = {
        "VERIFIED": "PASS",
        "VERIFICATION_FAILED": "FAIL",
    }.get(task["state"], "UNVERIFIED")
    reconciliation_ref = None
    if action is not None and (
        state == "NEEDS_RECONCILIATION" or action["state"] == "UNKNOWN"
    ):
        reconciliation_ref = f"reconcile://{action['action_id']}"
    public = PublicState(
        record_id=task["task_id"],
        execution_state=execution,
        verification=verification,
        usage_state=usage,
        reconciliation_ref=reconciliation_ref,
    )
    return record_state(public, capabilities).to_dict()


def task_view(
    task: dict,
    run: dict,
    *,
    advice: dict | None = None,
    acceptance: dict | None = None,
    action: dict | None = None,
    claim: dict | None = None,
    queue: dict | None = None,
    capabilities: frozenset[str] = frozenset(),
) -> dict:
    """One task's browser view: badge + evidence + gated body, all derived."""
    code = business_state(task, run, advice=advice, acceptance=acceptance)
    label, written = _LABELS[code]
    if code == "cancelled" and task["kind"] == WRITE_KIND:
        label = "已拒绝、已取消（未写入）"
    view: dict = {
        "task_id": task["task_id"],
        "run_id": run["run_id"],
        "kind": task["kind"],
        "task_state": task["state"],
        "run_state": run["state"],
        "business_state": code,
        "label": label,
        "written": written,
        "created_at": task["created_at"],
        "actor_id": task["actor_id"],
        "queue": queue,
        "acceptance": acceptance,
        "evidence": evidence_refs(task, run, action=action, claim=claim),
        "summary": execution_summary(
            task,
            run,
            acceptance=acceptance,
            action=action,
            capabilities=capabilities,
        ),
        "withheld": [],
    }
    if advice is not None:
        view["advice"] = {
            "recommendation": advice["recommendation"],
            "to_team": advice["to_team"],
        }
        if "body_read" in capabilities:
            view["advice_detail"] = dict(advice)
        else:
            view["withheld"].append("advice_detail")
    if task["kind"] == EVAL_KIND:
        view["evaluation"] = (run.get("report") or {}).get("evaluation")
    return view


def audit_timeline(
    audits: list[dict],
    *,
    task_id: str | None = None,
) -> list[dict]:
    """Auditor view: task-filtered, credential-redacted audit records."""
    return [
        redact_for_browser(entry)
        for entry in audits
        if task_id is None or entry.get("task_id") == task_id
    ]
