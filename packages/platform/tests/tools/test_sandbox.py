# -*- coding: utf-8 -*-
"""T05 SandboxBackend / BackendExecutionProfile / StepManifest tests (M3-B)."""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.contracts.errors import ControlUnsupported
from dashscope_agenticx_platform.tools import (
    BackendExecutionProfile,
    IsolationUnverified,
    SandboxBackend,
    SandboxCapabilityDenied,
    StepIdentityMismatch,
    StepManifest,
)

DIGEST = "sha256:" + "cd" * 32


def _profile(scope, **kw):
    base = {
        "profile_id": "prof-1",
        "scope": scope,
        "execution_mode": "isolated_sandbox",
        "isolation_verified": True,
        "gateway_grant_required": True,
    }
    base.update(kw)
    return BackendExecutionProfile.build(**base)


def _manifest():
    return StepManifest(
        manifest_id="man-1",
        parent_action_id="act-1",
        steps=[
            {
                "step_key": "step-1",
                "invocation_id": "inv-1",
                "operation_ref": "op://read",
                "arguments_digest": DIGEST,
            },
            {
                "step_key": "step-2",
                "invocation_id": "inv-2",
                "operation_ref": "op://read2",
                "arguments_digest": DIGEST,
            },
        ],
    )


def _identity(**kw):
    base = {
        "parent_action_id": "act-1",
        "step_key": "step-1",
        "invocation_id": "inv-1",
        "arguments_digest": DIGEST,
        "target_ref": "op://read",
    }
    base.update(kw)
    return base


def _backend(scope, profile=None, **kw):
    base = {
        "profile": profile or _profile(scope),
        "resource_root": "ws/run-1",
        "registered_programs": {"summarize": lambda a: {"n": len(a["rows"])}},
        "scope": scope,
    }
    base.update(kw)
    return SandboxBackend(**base)


def test_isolated_sandbox_requires_verified_isolation(scope):
    with pytest.raises(IsolationUnverified):
        _profile(scope, isolation_verified=False)


def test_isolated_sandbox_requires_gateway_grant(scope):
    with pytest.raises(SandboxCapabilityDenied):
        _profile(scope, gateway_grant_required=False)


def test_bounded_steps_require_manifest_and_review(scope):
    with pytest.raises(SandboxCapabilityDenied):
        _profile(scope, generated_code_gateway="bounded_preauthorized_steps")
    profile = _profile(
        scope,
        generated_code_gateway="bounded_preauthorized_steps",
        step_manifest_ref="manifest://m",
        step_review_ref="review://r",
    )
    assert profile["generated_code_gateway"] == "bounded_preauthorized_steps"


def test_recovery_capability_requires_verification(scope):
    with pytest.raises(SandboxCapabilityDenied):
        _profile(scope, workspace_restore_supported=True)
    profile = _profile(
        scope,
        step_replay_supported=True,
        recovery_verification_ref="verify://v",
    )
    assert profile["step_replay_supported"] is True


def test_dynamic_inner_approval_policy_fixed(scope):
    profile = _profile(scope)
    assert profile["dynamic_inner_approval_policy"] == "CONTROL_UNSUPPORTED"
    assert profile["confirmed_step_result_reuse"] is True


def test_step_manifest_admits_correct_identity():
    step = _manifest().admit_inner_call(**_identity())
    assert step["step_key"] == "step-1"


@pytest.mark.parametrize(
    "override",
    [
        {"parent_action_id": "act-2"},
        {"step_key": "step-x"},
        {"invocation_id": "inv-random"},
        {"arguments_digest": "sha256:" + "ee" * 32},
        {"target_ref": "op://evil"},
    ],
)
def test_step_manifest_rejects_identity_mismatch(override):
    with pytest.raises(StepIdentityMismatch):
        _manifest().admit_inner_call(**_identity(**override))


def test_step_manifest_rejects_out_of_order():
    manifest = _manifest()
    with pytest.raises(StepIdentityMismatch):
        manifest.admit_inner_call(
            **_identity(
                step_key="step-2",
                invocation_id="inv-2",
                target_ref="op://read2",
            ),
        )


def test_step_recovery_reuses_confirmed_never_reexecutes():
    manifest = _manifest()
    manifest.admit_inner_call(**_identity())
    manifest.record_step_result("step-1", "result://1")
    recovery = manifest.recover(run_id="run-2")
    assert recovery["confirmed_results"] == {"step-1": "result://1"}
    assert recovery["pending_steps"] == ["step-2"]
    assert recovery["reexecutes_confirmed"] is False
    assert manifest.confirmed_result("step-1") == "result://1"


def test_backend_runs_only_fixed_programs(scope):
    backend = _backend(scope)
    result = backend.run(program_name="summarize", arguments={"rows": [1, 2]})
    assert result["result"] == {"n": 2}
    with pytest.raises(SandboxCapabilityDenied):
        backend.run(program_name="arbitrary", arguments={})


def test_backend_confines_resource_root(scope):
    backend = _backend(scope)
    assert backend.read_resource("ws/run-1/data.json") == (
        "resource:ws/run-1/data.json"
    )
    for bad in (
        "/etc/passwd",
        "ws/run-1/../secret",
        "ws/run-1//x",
        "other/run-2/data.json",
        "http://169.254.169.254/latest",
    ):
        with pytest.raises(SandboxCapabilityDenied):
            backend.read_resource(bad)


def test_backend_inner_approval_unsupported_before_dispatch(scope):
    backend = _backend(scope)
    backend.run(program_name="summarize", arguments={"rows": [1]})
    with pytest.raises(ControlUnsupported):
        backend.request_inner_approval(step_key="step-2")
    cleanup = backend.cleanup()
    assert cleanup["denials"][0]["code"] == "CONTROL_UNSUPPORTED"
    assert cleanup["denials"][0]["inner_dispatched"] is False
    assert cleanup["success_facts"]


def test_backend_read_only_gateway_blocks_inner_write(scope):
    backend = _backend(scope)
    with pytest.raises(SandboxCapabilityDenied):
        backend.inner_call(_manifest(), **_identity())


def test_backend_bounded_gateway_admits_inner_call(scope):
    profile = _profile(
        scope,
        generated_code_gateway="bounded_preauthorized_steps",
        step_manifest_ref="manifest://m",
        step_review_ref="review://r",
    )
    backend = _backend(scope, profile=profile)
    step = backend.inner_call(_manifest(), **_identity())
    assert step["step_key"] == "step-1"


def test_backend_cancel_stops_new_runs(scope):
    backend = _backend(scope)
    backend.cancel()
    assert backend.cancelled is True
    with pytest.raises(SandboxCapabilityDenied):
        backend.run(program_name="summarize", arguments={"rows": []})


def test_backend_refuses_unverified_isolation_no_host_downgrade(scope):
    profile = _profile(scope)
    profile["isolation_verified"] = False
    with pytest.raises(IsolationUnverified):
        _backend(scope, profile=profile)


def test_backend_cross_tenant_denied(scope, other_scope):
    backend = _backend(scope)
    assert backend.cross_tenant_denied(other_scope) is True
    assert backend.cross_tenant_denied(scope) is False
