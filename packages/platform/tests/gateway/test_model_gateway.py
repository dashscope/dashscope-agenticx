# -*- coding: utf-8 -*-
"""SEC03 ModelGateway admission tests (M3-A, infra-free)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.gateway import (
    DataBoundaryViolation,
    ModelAdmissionDenied,
    ModelGateway,
)


def _admit(gw, binding, env, **kw):
    args = {
        "purpose": "business",
        "reservation_committed": True,
        "producer_attributed": True,
        "capabilities_declared": ["tool_calling"],
    }
    args.update(kw)
    return gw.admit(binding, env, **args)


def test_admit_positive(authority, model_binding, envelope):
    gw = ModelGateway(authority)
    assert _admit(gw, model_binding(), envelope())


def test_stale_binding_epoch_rejected(
    authority,
    model_binding,
    envelope,
    scope,
):
    gw = ModelGateway(authority)
    binding = model_binding()
    authority.revoke(scope)
    with pytest.raises(ModelAdmissionDenied):
        _admit(gw, binding, envelope())


def test_classification_outside_matrix_rejected(
    authority,
    model_binding,
    envelope,
):
    gw = ModelGateway(authority)
    env = envelope(classification="restricted")
    with pytest.raises(ModelAdmissionDenied):
        _admit(gw, model_binding(), env)


def test_purpose_not_allowed_at_endpoint(authority, model_binding, envelope):
    gw = ModelGateway(authority)
    binding = model_binding(allowed_purposes=["audit"])
    env = envelope(allowed_purposes=["business", "audit"])
    with pytest.raises(ModelAdmissionDenied):
        _admit(gw, binding, env)


def test_uncommitted_reservation_rejected(authority, model_binding, envelope):
    gw = ModelGateway(authority)
    with pytest.raises(ModelAdmissionDenied):
        _admit(gw, model_binding(), envelope(), reservation_committed=False)


def test_missing_producer_attribution_rejected(
    authority,
    model_binding,
    envelope,
):
    gw = ModelGateway(authority)
    with pytest.raises(ModelAdmissionDenied):
        _admit(gw, model_binding(), envelope(), producer_attributed=False)


def test_missing_capability_rejected(authority, model_binding, envelope):
    gw = ModelGateway(authority)
    with pytest.raises(ModelAdmissionDenied) as exc:
        _admit(gw, model_binding(), envelope(), capabilities_declared=[])
    assert "capability_reject" in str(exc.value)


def test_audit_fail_closed(authority, model_binding, envelope):
    gw = ModelGateway(authority)
    with pytest.raises(ModelAdmissionDenied):
        _admit(gw, model_binding(), envelope(), audit_sink=lambda _: False)


def test_boundary_runs_first_on_input(authority, model_binding, envelope):
    gw = ModelGateway(authority)
    env = envelope(allowed_purposes=["audit"])
    with pytest.raises(DataBoundaryViolation):
        _admit(gw, model_binding(), env)


def test_cross_scope_binding_envelope_denied(
    authority,
    model_binding,
    envelope,
):
    gw = ModelGateway(authority)
    other = {
        "deployment_id": "dep-1",
        "tenant_id": "t-2",
        "workspace_id": "ws-1",
    }
    with pytest.raises(ModelAdmissionDenied):
        _admit(gw, model_binding(), envelope(scope=other))


def test_egress_path_not_in_envelope_acl_denied(
    authority,
    model_binding,
    envelope,
):
    gw = ModelGateway(authority)
    binding = model_binding(egress_binding_ref="egress-evil")
    with pytest.raises(DataBoundaryViolation):
        _admit(gw, binding, envelope())
