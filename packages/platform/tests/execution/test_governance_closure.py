# -*- coding: utf-8 -*-
"""M3-B governance closure: contribute -> bind -> call -> approval/audit/roll.

Exercises the real M3-A/M3-B/M4 wiring over in-memory doubles: a developer
contributes a plugin, an admin installs/enables it and binds a connection
(credential refs only), an expert calls a write tool through the monotonic
gateway + unique sender after approval, the acceptance projection audits the
verified result, and rollback is a NEW compensation operation plus a revocation
that immediately blocks new actions. No bypass path is introduced.
"""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import hashlib

import pytest
from dashscope_agenticx_platform.contracts.errors import ApprovalRequired
from dashscope_agenticx_platform.gateway import ALLOW
from dashscope_agenticx_platform.tools import (
    ConnectionRegistry,
    LifecycleRejected,
    PluginLifecycle,
    PluginRegistry,
)

NOW = "2026-12-16T00:00:00Z"
DIGEST = "sha256:" + "ab" * 32
REPORT = {"ref": "obj://validation", "digest": "sha256:" + "11" * 32}


def _artifact(scope):
    content = "write-plugin: create-ticket\n"
    digest = "sha256:" + hashlib.sha256(content.encode()).hexdigest()
    return {
        "artifact_id": "ticket-write",
        "version": "1.0.0",
        "publisher": "pub://internal",
        "package_root": "plugins/ticket-write",
        "content": content,
        "digest": digest,
        "signature_state": "verified",
        "signature_support": "supported",
        "dependency_lock_ref": {"ref": "obj://lock", "digest": DIGEST},
        "contains_code": False,
        "build_artifact_ref": None,
        "runtime_compat": ">=1.1.0,<2",
        "requested_capabilities": ["crm.write"],
        "capability_changes": [],
        "tool_refs": ["tool://crm/create_ticket"],
        "connector_refs": ["connector://ticket-write"],
        "owner": "owner://platform",
        "visibility": "private",
        "scope": dict(scope),
    }


def _enable(lifecycle, scope, artifact):
    lifecycle.contribute(scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    lifecycle.submit_validation(scope, aid, ver)
    lifecycle.submit_review(scope, aid, ver)
    lifecycle.install(
        scope,
        aid,
        ver,
        trust_policy_ref="trust://p",
        review_ref="review://r",
        validation_report_ref=REPORT,
    )
    return lifecycle.enable(scope, aid, ver)


async def test_full_governance_closure(
    actions,
    claims,
    sender,
    approval_flow,
    acceptance,
    ledger,
    tx,
    scope,
    grant,
):
    registry = PluginRegistry()
    lifecycle = PluginLifecycle(registry)
    connections = ConnectionRegistry()
    artifact = _artifact(scope)
    _enable(lifecycle, scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    assert lifecycle.guard_new_action(scope, aid, ver) is True

    binding = connections.bind(
        {
            "scope": dict(scope),
            "binding_id": "bind-1",
            "tool_ref": "tool://crm/create_ticket",
            "credential_ref": "cred://bind-1",
            "endpoint_ref": "endpoint://crm",
        },
    )
    assert "credential_value" not in binding

    async with tx() as uow:
        actions.propose(
            uow,
            action_id="a-1",
            task_id="task-1",
            run_id="run-1",
            tool_ref="tool://crm/create_ticket",
            effect="write",
            arguments_digest=DIGEST,
            idempotency_key="op-1",
            fencing_token=1,
        )
    async with tx() as uow:
        approval_flow.request(
            uow,
            approval_id="ap-1",
            action_id="a-1",
            bound_digest=DIGEST,
            policy_revision=1,
            requested_by="user-1",
            fencing_token=1,
        )
    assert actions.get_action("a-1")["state"] == "WAITING_APPROVAL"

    async with tx() as uow:
        approval_flow.decide(
            uow,
            "ap-1",
            approve=True,
            decided_by="approver-1",
            action_id="a-1",
            fencing_token=1,
        )
    assert actions.get_action("a-1")["state"] == "PREPARED"

    async with tx() as uow:
        sender.dispatch(
            uow,
            "a-1",
            fencing_token=1,
            claim_id="c-1",
            attempt_id="at-1",
            grant=grant(allowed_tool_refs=["tool://crm/create_ticket"]),
            sender_binding="worker-1",
            now=NOW,
            generation=0,
            binding_ref="binding-1",
            environment_generation=0,
            epoch=0,
            approval_valid=True,
        )
    async with tx() as uow:
        sender.confirm(
            uow,
            "a-1",
            "c-1",
            fencing_token=1,
            result_ref="obj://r",
            receipt_ref="obj://rc",
        )
    assert actions.get_action("a-1")["state"] == "SUCCEEDED"
    assert claims.get_claim("c-1")["state"] == "SEND_CONFIRMED"

    run = {"run_id": "run-1", "task_id": "task-1", "state": "SUCCEEDED"}
    projection = acceptance.project(
        run,
        verified=True,
        artifact_ref="obj://final",
        receipt_ref="obj://rc",
        rule_version="acceptance-v1",
    )
    assert projection["acceptance_state"] == "ACCEPTED"

    ledger.apply(
        domain="tickets",
        operation_id="op-1",
        payload_digest=DIGEST,
        effect=lambda: {"ticket_id": "t-1", "version": 1},
    )
    compensation = ledger.compensate(
        domain="tickets",
        new_operation_id="op-2",
        original_operation_id="op-1",
        payload_digest=DIGEST,
        after_versions={"t-1": "1"},
        current_versions={"t-1": "1"},
        effect=lambda: {"ticket_id": "t-1", "compensated": True},
    )
    assert compensation["original_operation_id"] == "op-1"

    lifecycle.revoke(scope, aid, ver)
    connections.set_status(scope, "bind-1", "revoked")
    with pytest.raises(LifecycleRejected):
        lifecycle.guard_new_action(scope, aid, ver)
    assert connections.get(scope, "bind-1")["status"] == "revoked"


async def test_installed_but_not_enabled_cannot_call(scope):
    registry = PluginRegistry()
    lifecycle = PluginLifecycle(registry)
    artifact = _artifact(scope)
    lifecycle.contribute(scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    lifecycle.submit_validation(scope, aid, ver)
    lifecycle.submit_review(scope, aid, ver)
    lifecycle.install(
        scope,
        aid,
        ver,
        trust_policy_ref="trust://p",
        review_ref="review://r",
        validation_report_ref=REPORT,
    )
    with pytest.raises(LifecycleRejected):
        lifecycle.guard_new_action(scope, aid, ver)


async def test_write_without_approval_holds_at_gateway(
    actions,
    sender,
    tx,
    grant,
):
    async with tx() as uow:
        actions.propose(
            uow,
            action_id="a-1",
            task_id="task-1",
            run_id="run-1",
            tool_ref="tool://crm/create_ticket",
            effect="write",
            arguments_digest=DIGEST,
            idempotency_key="op-1",
            fencing_token=1,
        )
    async with tx() as uow:
        actions.admit(uow, "a-1", fencing_token=1)
    with pytest.raises(ApprovalRequired):
        async with tx() as uow:
            sender.dispatch(
                uow,
                "a-1",
                fencing_token=1,
                claim_id="c-1",
                attempt_id="at-1",
                grant=grant(allowed_tool_refs=["tool://crm/create_ticket"]),
                sender_binding="worker-1",
                now=NOW,
                generation=0,
                binding_ref="binding-1",
                environment_generation=0,
                policy_decision="REQUIRE_APPROVAL",
                epoch=0,
                approval_valid=False,
            )
    assert actions.get_action("a-1")["state"] == "PREPARED"


def test_gateway_allow_is_not_a_deny_bypass(gateway, scope):
    from dashscope_agenticx_platform.gateway import DENY
    from dashscope_agenticx_platform.gateway.errors import ToolGatewayDenied

    with pytest.raises(ToolGatewayDenied):
        gateway.admit(
            policy_decision=DENY,
            effect="read",
            scope=scope,
            epoch=0,
            auto_approve=True,
        )
    assert (
        gateway.admit(
            policy_decision=ALLOW,
            effect="read",
            scope=scope,
            epoch=0,
        )
        == ALLOW
    )
