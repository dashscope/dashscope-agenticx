# -*- coding: utf-8 -*-
"""Guided demo interface declarations, validated against the FROZEN schema.

The guided command/query/list interfaces are host-authored (the frozen M0-D
catalog has no approval-decide interface), validated with the frozen
``Interface`` $def and pinned as the demo catalog ``guided-preview-demo``.
The wave label is schema-required, NOT a contract sign-out. Frozen
create_task/list_tasks are reused as-is as the canonical production-shaped
reference (their /api/v1 paths stay customer-pilot gated).
"""

from __future__ import annotations

from ...contracts.uow import InMemoryUnitOfWork
from ..dto import WebRejected
from ..snapshot import (
    ContractSnapshot,
    SnapshotRegistry,
    contract_def_errors,
    fixture_interface,
    validate_catalog,
)

CATALOG_ID = "guided-preview-demo"
_ERROR_MODEL_REF = "urn:agenticx:contract:common:core:1#/$defs/ErrorModel"
_KEY_SCHEMA_REF = "urn:agenticx:contract:common:core:1#/$defs/IdempotencyKey"


def _matrix(
    resource: str,
    action: str,
    *,
    purposes: tuple[str, ...] = ("business",),
    capabilities: tuple[str, ...] = (),
) -> dict:
    return {
        "allowed_subject_types": ["human"],
        "service_identity_ref": None,
        "tenant_workspace_enforced": True,
        "resource": resource,
        "action": action,
        "purposes": list(purposes),
        "approval_separation": {
            "approver_cannot_be_requester": True,
            "approval_binds_payload_digest": True,
            "approval_expands_acl": False,
        },
        "independent_capabilities": list(capabilities),
        "denial_policy": {
            "non_sensitive_message": True,
            "cross_tenant_details": False,
            "body_content_in_message": False,
            "details_ref_separately_authorized": True,
            "existence_oracle": "uniform_denial",
        },
    }


def _errors(*pairs: tuple[str, int]) -> list[dict]:
    return [
        {
            "code": code,
            "http_status": status,
            "retryable": False,
            "retry_condition": None,
        }
        for code, status in pairs
    ]


def _idempotency(domain: str) -> dict:
    return {
        "key_schema_ref": _KEY_SCHEMA_REF,
        "generated_by": "caller",
        "domain": domain,
        "ttl_seconds": 86400,
        "expired_key_behavior": "reject",
        "same_key_different_payload": "conflict",
        "concurrent_same_key": "single_winner_replay",
    }


def _pagination() -> dict:
    return {
        "cursor_based": True,
        "max_page_size": 100,
        "sort": [{"field": "created_at", "direction": "desc"}],
        "filters": [{"field": "state", "operators": ["eq", "in"]}],
    }


def _interface(
    name: str,
    *,
    description: str,
    path: str,
    method: str,
    kind: str,
    resource: str,
    action: str,
    purposes: tuple[str, ...] = ("business",),
    capabilities: tuple[str, ...] = (),
    domain: str | None = None,
    errors: list[dict] | None = None,
) -> dict:
    return {
        "name": name,
        "description": description,
        "wave": "API-A",
        "path": path,
        "method": method,
        "interface_kind": kind,
        "request_schema_ref": (
            f"openapi://guided/{name}-request:1"
            if method in {"POST", "PUT", "PATCH"}
            else None
        ),
        "response_schema_ref": f"openapi://guided/{name}-response:1",
        "error_model_ref": _ERROR_MODEL_REF,
        "errors": errors or _errors(("denied", 403)),
        "authorization": _matrix(
            resource,
            action,
            purposes=purposes,
            capabilities=capabilities,
        ),
        "pagination": _pagination() if kind == "list" else None,
        "event_cursor": None,
        "attachment_flow": None,
        "idempotency": _idempotency(domain) if domain else None,
        "retry": None,
        "returns_safe_refs_only": False,
    }


def guided_interfaces() -> list[dict]:
    """Host-authored guided declarations (frozen-schema validated)."""
    return [
        _interface(
            "guided_me",
            description="会话 + 角色导航（服务端派生，浏览器不供身份）。",
            path="/api/guided/me",
            method="GET",
            kind="query",
            resource="session",
            action="read",
        ),
        _interface(
            "guided_create_task",
            description="提交只读排查任务（幂等前置，Task+Run 同一 UoW）。",
            path="/api/guided/tasks",
            method="POST",
            kind="command",
            resource="task",
            action="create",
            domain="guided-task-create",
            errors=_errors(
                ("denied", 403),
                ("idempotency_conflict", 409),
                ("expert_rejected", 409),
            ),
        ),
        _interface(
            "guided_list_tasks",
            description="本人任务列表（同租户他人任务不可见）。",
            path="/api/guided/tasks",
            method="GET",
            kind="list",
            resource="task",
            action="read",
        ),
        _interface(
            "guided_task_detail",
            description="任务详情：业务状态/证据/验收均由权威记录派生。",
            path="/api/guided/tasks/{task_id}",
            method="GET",
            kind="query",
            resource="task",
            action="read",
        ),
        _interface(
            "guided_dispatch_apply",
            description="申请执行处置：预览重读 + 版本 CAS + 审批绑定。",
            path="/api/guided/tasks/{task_id}/dispatch-apply",
            method="POST",
            kind="command",
            resource="dispatch",
            action="create",
            domain="guided-dispatch-apply",
            errors=_errors(
                ("denied", 403),
                ("not_found", 404),
                ("manual_only", 409),
                ("version_conflict", 409),
                ("idempotency_conflict", 409),
            ),
        ),
        _interface(
            "guided_list_approvals",
            description="审批收件箱（需 body_read 独立能力）。",
            path="/api/guided/approvals",
            method="GET",
            kind="list",
            resource="approval",
            action="read",
            capabilities=("body_read",),
        ),
        _interface(
            "guided_decide_approval",
            description="审批决定：职责分离 + 绑定校验 + 现行政策复核。",
            path="/api/guided/approvals/{approval_id}/decide",
            method="POST",
            kind="command",
            resource="approval",
            action="approve",
            capabilities=("body_read",),
            domain="guided-approval-decide",
            errors=_errors(("denied", 403), ("conflict", 409)),
        ),
        _interface(
            "guided_audit_timeline",
            description="脱敏审计时间线（需 reconciliation_read）。",
            path="/api/guided/audit",
            method="GET",
            kind="list",
            resource="audit",
            action="read",
            purposes=("business", "diagnostic"),
            capabilities=("reconciliation_read",),
        ),
        _interface(
            "guided_admin_concurrency",
            description="并发上限调整（需 policy_change；强制点仍在准入）。",
            path="/api/guided/admin/concurrency",
            method="POST",
            kind="command",
            resource="governance",
            action="update",
            capabilities=("policy_change",),
            domain="guided-admin-concurrency",
            errors=_errors(
                ("denied", 403),
                ("idempotency_conflict", 409),
            ),
        ),
        _interface(
            "guided_admin_fault",
            description="演示故障注入：丢回包开关（仅演示，审计留痕）。",
            path="/api/guided/admin/fault",
            method="POST",
            kind="command",
            resource="governance",
            action="update",
            capabilities=("policy_change",),
            domain="guided-admin-fault",
            errors=_errors(
                ("denied", 403),
                ("idempotency_conflict", 409),
            ),
        ),
        _interface(
            "guided_reconcile_task",
            description="对账：只按原 operation_id 查回执，永不重放。",
            path="/api/guided/tasks/{task_id}/reconcile",
            method="POST",
            kind="command",
            resource="task",
            action="reconcile_read",
            domain="guided-task-reconcile",
            errors=_errors(
                ("denied", 403),
                ("not_found", 404),
                ("conflict", 409),
                ("receipt_expired", 409),
                ("operation_unknown", 409),
                ("idempotency_conflict", 409),
            ),
        ),
        _interface(
            "guided_build_candidate",
            description="提交候选（content≠基准、权限差异在授权内）。",
            path="/api/guided/candidates",
            method="POST",
            kind="command",
            resource="candidate",
            action="create",
            capabilities=("investigation",),
            domain="guided-candidate-build",
            errors=_errors(
                ("denied", 403),
                ("candidate_rejected", 409),
                ("idempotency_conflict", 409),
            ),
        ),
        _interface(
            "guided_evaluate_candidate",
            description="holdout 评测任务（真实 Core loop 跑基准与候选）。",
            path="/api/guided/candidates/{candidate_id}/evaluate",
            method="POST",
            kind="command",
            resource="candidate",
            action="validate",
            capabilities=("investigation",),
            domain="guided-candidate-evaluate",
            errors=_errors(
                ("denied", 403),
                ("conflict", 409),
                ("idempotency_conflict", 409),
            ),
        ),
        _interface(
            "guided_candidate_detail",
            description="候选详情（生命周期状态/评测引用，仅引用不含正文）。",
            path="/api/guided/candidates/{candidate_id}",
            method="GET",
            kind="query",
            resource="candidate",
            action="read",
            capabilities=("investigation",),
        ),
        _interface(
            "guided_list_candidates",
            description="候选收件箱（需 body_read；OWNER 复核用）。",
            path="/api/guided/candidates",
            method="GET",
            kind="list",
            resource="candidate",
            action="read",
            capabilities=("body_read",),
        ),
        _interface(
            "guided_review_candidate",
            description="OWNER 人工复核（不可自审；评测 PASS 前置）。",
            path="/api/guided/candidates/{candidate_id}/review",
            method="POST",
            kind="command",
            resource="candidate",
            action="approve",
            capabilities=("body_read",),
            domain="guided-candidate-review",
            errors=_errors(("denied", 403), ("conflict", 409)),
        ),
        _interface(
            "guided_publish_candidate",
            description="发布：PublishFacts 全真 + 新版本灰度绑定。",
            path="/api/guided/candidates/{candidate_id}/publish",
            method="POST",
            kind="command",
            resource="candidate",
            action="publish",
            capabilities=("body_read",),
            domain="guided-candidate-publish",
            errors=_errors(
                ("denied", 403),
                ("conflict", 409),
                ("publish_rejected", 409),
            ),
        ),
        _interface(
            "guided_rollback_candidate",
            description="回退：只改新绑定，在途 Run 版本原样保留。",
            path="/api/guided/candidates/rollback",
            method="POST",
            kind="command",
            resource="candidate",
            action="rollback",
            capabilities=("body_read",),
            domain="guided-candidate-rollback",
            errors=_errors(("denied", 403), ("conflict", 409)),
        ),
        _interface(
            "guided_environment_program",
            description="固定程序参考环境：只跑已声明程序，拒绝能力先于派发。",
            path="/api/guided/environment/program",
            method="POST",
            kind="command",
            resource="environment",
            action="execute",
            capabilities=("investigation",),
            domain="guided-environment-program",
            errors=_errors(
                ("denied", 403),
                ("not_found", 404),
                ("capability_denied", 409),
                ("control_unsupported", 409),
                ("active_operations", 409),
                ("idempotency_conflict", 409),
            ),
        ),
        _interface(
            "guided_egress_precheck",
            description="出口预检：进程内守卫 fail-closed，零外呼。",
            path="/api/guided/boundary/egress-precheck",
            method="POST",
            kind="command",
            resource="boundary",
            action="validate",
            capabilities=("investigation",),
            domain="guided-egress-precheck",
            errors=_errors(
                ("denied", 403),
                ("idempotency_conflict", 409),
            ),
        ),
        _interface(
            "guided_boundary_panel",
            description="治理面板事实（B1–B4，记录派生，脱敏）。",
            path="/api/guided/boundary",
            method="GET",
            kind="query",
            resource="boundary",
            action="read",
        ),
    ]


def guided_catalog(*, revision: int = 1) -> dict:
    interfaces = [
        fixture_interface("API-A", "create_task"),
        fixture_interface("API-A", "list_tasks"),
        *guided_interfaces(),
    ]
    return {
        "schema_version": 1,
        "contract_id": "PlatformAPIContract",
        "catalog_id": CATALOG_ID,
        "revision": revision,
        "delivery_wave": "API-A",
        "interfaces": interfaces,
    }


def interface_errors(interface: dict) -> list[str]:
    """Frozen-schema violations of one guided interface declaration."""
    return contract_def_errors("Interface", interface)


def pin_guided_snapshot(
    uow: InMemoryUnitOfWork,
    registry: SnapshotRegistry,
    *,
    revision: int = 1,
) -> ContractSnapshot:
    """Validate + pin the demo catalog (drift-guarded, not a sign-out)."""
    catalog = guided_catalog(revision=revision)
    for interface in catalog["interfaces"]:
        errors = interface_errors(interface)
        if errors:
            raise WebRejected("guided_interface_schema_invalid")
    validation = validate_catalog(catalog)
    if not validation.valid:
        raise WebRejected(validation.reason or "invalid_catalog")
    return registry.pin(uow, catalog)


__all__ = [
    "CATALOG_ID",
    "ContractSnapshot",
    "guided_catalog",
    "guided_interfaces",
    "interface_errors",
    "pin_guided_snapshot",
]
