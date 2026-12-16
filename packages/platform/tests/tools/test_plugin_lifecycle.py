# -*- coding: utf-8 -*-
"""T07 plugin install/upgrade/health/enable-disable/rollback tests (M3-B)."""

from __future__ import annotations

import hashlib

import pytest
from dashscope_agenticx_platform.tools import (
    CapabilityChangeRequiresReview,
    LifecycleRejected,
    code_example,
    http_example,
)

REPORT = {"ref": "obj://validation", "digest": "sha256:" + "11" * 32}
NEW_CONTENT = "new-content"
NEW_DIGEST = "sha256:" + hashlib.sha256(NEW_CONTENT.encode()).hexdigest()


def _artifact(scope):
    return http_example(scope)["artifact"]


def _install(lifecycle, scope, artifact):
    lifecycle.contribute(scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    lifecycle.submit_validation(scope, aid, ver)
    lifecycle.submit_review(scope, aid, ver)
    return lifecycle.install(
        scope,
        aid,
        ver,
        trust_policy_ref="trust://p",
        review_ref="review://r",
        validation_report_ref=REPORT,
    )


def test_contribute_starts_draft(lifecycle, scope):
    record = lifecycle.contribute(scope, _artifact(scope))
    assert record["installation_state"] == "DRAFT"


@pytest.mark.parametrize(
    "root",
    ["/abs/path", "plugins/../escape", "plugins//double", "C:/drive"],
)
def test_invalid_package_root_rejected(lifecycle, scope, root):
    artifact = _artifact(scope)
    artifact["package_root"] = root
    with pytest.raises(LifecycleRejected):
        lifecycle.contribute(scope, artifact)


def test_signature_support_consistency(lifecycle, scope):
    artifact = _artifact(scope)
    artifact["signature_state"] = "unverified"
    artifact["signature_support"] = "supported"
    with pytest.raises(LifecycleRejected):
        lifecycle.contribute(scope, artifact)
    artifact["signature_support"] = "unsupported"
    assert lifecycle.contribute(scope, artifact)["signature_support"] == (
        "unsupported"
    )


def test_contains_code_requires_build_artifact(lifecycle, scope):
    artifact = code_example(scope)["artifact"]
    artifact["build_artifact_ref"] = None
    with pytest.raises(LifecycleRejected):
        lifecycle.contribute(scope, artifact)


def test_credentials_and_dependency_install_rejected(lifecycle, scope):
    artifact = _artifact(scope)
    artifact["credential_value"] = "secret"
    with pytest.raises(LifecycleRejected):
        lifecycle.contribute(scope, artifact)
    artifact = _artifact(scope)
    artifact["run_dependency_install"] = True
    with pytest.raises(LifecycleRejected):
        lifecycle.contribute(scope, artifact)


def test_install_requires_trust_review_validation(lifecycle, scope):
    artifact = _artifact(scope)
    lifecycle.contribute(scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    lifecycle.submit_validation(scope, aid, ver)
    lifecycle.submit_review(scope, aid, ver)
    with pytest.raises(LifecycleRejected):
        lifecycle.install(
            scope,
            aid,
            ver,
            trust_policy_ref="trust://p",
            review_ref="",
            validation_report_ref=REPORT,
        )


def test_full_lifecycle_to_enabled(lifecycle, scope):
    artifact = _artifact(scope)
    _install(lifecycle, scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    enabled = lifecycle.enable(scope, aid, ver)
    assert enabled["installation_state"] == "ENABLED"
    assert lifecycle.guard_new_action(scope, aid, ver) is True


def test_illegal_transition_rejected(lifecycle, scope):
    artifact = _artifact(scope)
    lifecycle.contribute(scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    with pytest.raises(LifecycleRejected):
        lifecycle.enable(scope, aid, ver)


def test_disable_stops_new_actions_then_reenable(lifecycle, scope):
    artifact = _artifact(scope)
    _install(lifecycle, scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    lifecycle.enable(scope, aid, ver)
    lifecycle.disable(scope, aid, ver)
    with pytest.raises(LifecycleRejected):
        lifecycle.guard_new_action(scope, aid, ver)
    lifecycle.enable(scope, aid, ver)
    assert lifecycle.guard_new_action(scope, aid, ver) is True


def test_revoke_cancels_in_flight_and_blocks(lifecycle, scope):
    artifact = _artifact(scope)
    _install(lifecycle, scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    lifecycle.enable(scope, aid, ver)
    revoked = lifecycle.revoke(scope, aid, ver)
    assert revoked["installation_state"] == "REVOKED"
    assert revoked["in_flight_cancelled"] is True
    with pytest.raises(LifecycleRejected):
        lifecycle.guard_new_action(scope, aid, ver)


def test_upgrade_capability_change_requires_rereview(lifecycle, scope):
    artifact = _artifact(scope)
    _install(lifecycle, scope, artifact)
    aid = artifact["artifact_id"]
    lifecycle.enable(scope, aid, "1.0.0")
    upgraded = lifecycle.upgrade(
        scope,
        aid,
        new_version="2.0.0",
        content=NEW_CONTENT,
        declared_digest=NEW_DIGEST,
        capability_changes=[{"capability": "crm.write", "change": "added"}],
        base=artifact,
    )
    assert upgraded["requires_rereview"] is True
    lifecycle.submit_validation(scope, aid, "2.0.0")
    lifecycle.submit_review(scope, aid, "2.0.0")
    lifecycle.install(
        scope,
        aid,
        "2.0.0",
        trust_policy_ref="trust://p",
        review_ref="review://r",
        validation_report_ref=REPORT,
    )
    with pytest.raises(CapabilityChangeRequiresReview):
        lifecycle.enable(scope, aid, "2.0.0")
    lifecycle.review_capabilities(scope, aid, "2.0.0", review_ref="review://2")
    assert lifecycle.enable(scope, aid, "2.0.0")["installation_state"] == (
        "ENABLED"
    )


def test_in_flight_run_pins_old_version_across_upgrade(lifecycle, scope):
    artifact = _artifact(scope)
    _install(lifecycle, scope, artifact)
    aid = artifact["artifact_id"]
    lifecycle.enable(scope, aid, "1.0.0")
    pin = lifecycle.pin_run_version(scope, aid, "1.0.0", "run-1")
    lifecycle.upgrade(
        scope,
        aid,
        new_version="2.0.0",
        content=NEW_CONTENT,
        declared_digest=NEW_DIGEST,
        capability_changes=[],
        base=artifact,
    )
    assert lifecycle.run_pin(scope, aid, "run-1")["digest"] == pin["digest"]
    assert lifecycle.run_pin(scope, aid, "run-1")["version"] == "1.0.0"


def test_rollback_reenables_prior_version(lifecycle, scope):
    artifact = _artifact(scope)
    _install(lifecycle, scope, artifact)
    aid = artifact["artifact_id"]
    lifecycle.enable(scope, aid, "1.0.0")
    lifecycle.upgrade(
        scope,
        aid,
        new_version="2.0.0",
        content=NEW_CONTENT,
        declared_digest=NEW_DIGEST,
        capability_changes=[],
        base=artifact,
    )
    lifecycle.submit_validation(scope, aid, "2.0.0")
    lifecycle.submit_review(scope, aid, "2.0.0")
    lifecycle.install(
        scope,
        aid,
        "2.0.0",
        trust_policy_ref="trust://p",
        review_ref="review://r",
        validation_report_ref=REPORT,
    )
    lifecycle.enable(scope, aid, "2.0.0")
    rolled = lifecycle.rollback(
        scope,
        aid,
        from_version="2.0.0",
        to_version="1.0.0",
    )
    assert rolled["installation_state"] == "ENABLED"
    assert rolled["version"] == "1.0.0"


def test_health_reflects_state(lifecycle, scope):
    artifact = _artifact(scope)
    _install(lifecycle, scope, artifact)
    aid, ver = artifact["artifact_id"], artifact["version"]
    assert lifecycle.health(scope, aid, ver)["healthy"] is True
    lifecycle.disable(scope, aid, ver)
    assert lifecycle.health(scope, aid, ver)["healthy"] is False
