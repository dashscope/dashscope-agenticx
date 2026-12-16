# -*- coding: utf-8 -*-
"""Installable HTTP/MCP/code examples pass lifecycle + gateway (M3-B)."""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.gateway import ALLOW
from dashscope_agenticx_platform.tools import (
    RemoteVersionPolicy,
    code_example,
    http_example,
    mcp_example,
)

REPORT = {"ref": "obj://validation", "digest": "sha256:" + "11" * 32}


def _install_enable(lifecycle, scope, artifact):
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


@pytest.mark.parametrize(
    "factory",
    [http_example, mcp_example, code_example],
)
def test_example_installs_and_enables(lifecycle, scope, factory):
    bundle = factory(scope)
    enabled = _install_enable(lifecycle, scope, bundle["artifact"])
    assert enabled["installation_state"] == "ENABLED"
    aid = bundle["artifact"]["artifact_id"]
    ver = bundle["artifact"]["version"]
    assert lifecycle.guard_new_action(scope, aid, ver) is True


@pytest.mark.parametrize(
    "factory",
    [http_example, mcp_example, code_example],
)
def test_example_tool_admitted_by_gateway(gateway, scope, factory):
    tool = factory(scope)["tool"]
    decision = gateway.admit(
        policy_decision=ALLOW,
        effect=tool["effect"],
        scope=scope,
        epoch=0,
    )
    assert decision == ALLOW


def test_http_binding_mutable_contract_valid(scope):
    binding = http_example(scope)["binding"]
    profile = RemoteVersionPolicy.resolve(
        binding["remote_version_policy"],
        verified_deployment_ref=binding["verified_deployment_ref"],
    )
    assert profile["remote_behavior_fixed"] is False


def test_mcp_binding_pinned_deployment_valid(scope):
    binding = mcp_example(scope)["binding"]
    profile = RemoteVersionPolicy.resolve(
        binding["remote_version_policy"],
        verified_deployment_ref=binding["verified_deployment_ref"],
    )
    assert profile["remote_behavior_fixed"] is True


def test_code_example_declares_execution_profile_and_steps(scope):
    tool = code_example(scope)["tool"]
    assert tool["backend_type"] == "controlled_code"
    assert tool["execution_profile_ref"]
    assert tool["step_manifest_ref"]
    assert code_example(scope)["artifact"]["contains_code"] is True
