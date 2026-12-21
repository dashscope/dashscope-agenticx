# -*- coding: utf-8 -*-
"""SEC02 DataBoundaryGuard tests (M3-A, infra-free)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.gateway import (
    DataBoundaryGuard,
    DataBoundaryViolation,
)


def test_valid_envelope_passes(authority, envelope):
    guard = DataBoundaryGuard(authority)
    assert guard.check(
        envelope(),
        purpose="business",
        processing="model_input",
    )


def test_unknown_classification_rejected(authority, envelope):
    guard = DataBoundaryGuard(authority)
    with pytest.raises(DataBoundaryViolation):
        guard.check(
            envelope(classification="top_secret"),
            purpose="business",
            processing="model_input",
        )


def test_stale_epoch_rejected(authority, envelope, scope):
    guard = DataBoundaryGuard(authority)
    env = envelope()
    authority.revoke(scope)
    with pytest.raises(DataBoundaryViolation):
        guard.check(env, purpose="business", processing="model_input")


def test_stale_evidence_rejected(authority, envelope):
    guard = DataBoundaryGuard(authority)
    with pytest.raises(DataBoundaryViolation):
        guard.check(
            envelope(),
            purpose="business",
            processing="model_input",
            evidence_fresh=False,
        )


def test_purpose_not_allowed_rejected(authority, envelope):
    guard = DataBoundaryGuard(authority)
    with pytest.raises(DataBoundaryViolation):
        guard.check(envelope(), purpose="marketing", processing="model_input")


def test_processing_not_allowed_rejected(authority, envelope):
    guard = DataBoundaryGuard(authority)
    with pytest.raises(DataBoundaryViolation):
        guard.check(envelope(), purpose="business", processing="training")


def test_derived_lost_provenance_rejected(authority, envelope):
    guard = DataBoundaryGuard(authority)
    env = envelope(origin="model_derived", derived_from_envelope_refs=[])
    with pytest.raises(DataBoundaryViolation):
        guard.check(env, purpose="business", processing="model_input")


def test_egress_not_allowed_rejected(authority, envelope):
    guard = DataBoundaryGuard(authority)
    with pytest.raises(DataBoundaryViolation):
        guard.check(
            envelope(),
            purpose="business",
            processing="egress",
            egress_ref="egress-evil",
        )


def test_audit_fail_closed(authority, envelope):
    guard = DataBoundaryGuard(authority)
    with pytest.raises(DataBoundaryViolation):
        guard.check(
            envelope(),
            purpose="business",
            processing="model_input",
            audit_sink=lambda _: False,
        )


def test_derive_inherits_strictest_label(envelope):
    public = envelope(envelope_id="env-pub", classification="public")
    restricted = envelope(
        envelope_id="env-res",
        classification="restricted",
        allowed_purposes=["business", "audit"],
        allowed_processing=["model_input"],
        allowed_egress_binding_refs=["egress-1", "egress-2"],
        revocation_epoch=3,
    )
    derived = DataBoundaryGuard.derive(
        [public, restricted],
        envelope_id="env-derived",
    )
    assert derived["classification"] == "restricted"
    assert derived["origin"] == "model_derived"
    assert derived["allowed_purposes"] == ["business"]
    assert derived["allowed_processing"] == ["model_input"]
    assert derived["allowed_egress_binding_refs"] == ["egress-1"]
    assert derived["revocation_epoch"] == 3
    assert derived["derived_from_envelope_refs"] == ["env-pub", "env-res"]


def test_derive_needs_source():
    with pytest.raises(DataBoundaryViolation):
        DataBoundaryGuard.derive([], envelope_id="env-x")


def test_derive_disjoint_egress_authorizes_nothing(authority, envelope):
    guard = DataBoundaryGuard(authority)
    a = envelope(envelope_id="env-a", allowed_egress_binding_refs=["egress-1"])
    b = envelope(envelope_id="env-b", allowed_egress_binding_refs=["egress-2"])
    derived = DataBoundaryGuard.derive([a, b], envelope_id="env-d")
    assert derived["allowed_egress_binding_refs"] == []
    with pytest.raises(DataBoundaryViolation):
        guard.check(
            derived,
            purpose="business",
            processing="egress",
            egress_ref="egress-1",
        )


def test_derive_cross_scope_rejected(envelope):
    other = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-1",
    }
    a = envelope(envelope_id="env-a")
    b = envelope(envelope_id="env-b", scope=other)
    with pytest.raises(DataBoundaryViolation):
        DataBoundaryGuard.derive([a, b], envelope_id="env-d")
