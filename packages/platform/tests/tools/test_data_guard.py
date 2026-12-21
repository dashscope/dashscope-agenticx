# -*- coding: utf-8 -*-
"""SEC02/03/04 extended to all backends with no code/MCP bypass (M3-B)."""

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.gateway import (
    DataBoundaryViolation,
    EgressBlocked,
    ModelAdmissionDenied,
)

BACKENDS = [
    "http_openapi",
    "mcp",
    "controlled_code",
    "domain_operation_port",
]


def _admit(data_guard, backend, model_binding, envelope, **kw):
    base = {
        "purpose": "business",
        "reservation_committed": True,
        "producer_attributed": True,
        "capabilities_declared": ["tool_calling"],
    }
    base.update(kw)
    return data_guard.admit_model_input(
        backend,
        model_binding(),
        envelope(),
        **base,
    )


@pytest.mark.parametrize("backend", BACKENDS)
def test_model_input_admitted_for_every_backend(
    data_guard,
    backend,
    model_binding,
    envelope,
):
    assert _admit(data_guard, backend, model_binding, envelope) is True


@pytest.mark.parametrize("backend", BACKENDS)
def test_stale_epoch_denied_for_every_backend(
    data_guard,
    backend,
    model_binding,
    envelope,
    authority,
    scope,
):
    authority.revoke(scope)
    with pytest.raises(ModelAdmissionDenied):
        _admit(data_guard, backend, model_binding, envelope)


@pytest.mark.parametrize("backend", BACKENDS)
def test_restricted_classification_denied_for_every_backend(
    data_guard,
    backend,
    model_binding,
    envelope,
):
    with pytest.raises(ModelAdmissionDenied):
        data_guard.admit_model_input(
            backend,
            model_binding(),
            envelope(classification="restricted"),
            purpose="business",
            reservation_committed=True,
            producer_attributed=True,
            capabilities_declared=["tool_calling"],
        )


@pytest.mark.parametrize("backend", BACKENDS)
def test_direct_send_blocked_for_every_backend(
    data_guard,
    backend,
    egress_binding,
    envelope,
):
    with pytest.raises(EgressBlocked):
        data_guard.release_output(
            backend,
            egress_binding(),
            envelope(),
            destination_ref="dest-1",
            verified=True,
            direct_send=True,
        )


@pytest.mark.parametrize("backend", BACKENDS)
def test_unverified_output_blocked_for_every_backend(
    data_guard,
    backend,
    egress_binding,
    envelope,
):
    with pytest.raises(EgressBlocked):
        data_guard.release_output(
            backend,
            egress_binding(),
            envelope(),
            destination_ref="dest-1",
            verified=False,
        )


@pytest.mark.parametrize("backend", BACKENDS)
def test_verified_output_released_for_every_backend(
    data_guard,
    backend,
    egress_binding,
    envelope,
):
    assert (
        data_guard.release_output(
            backend,
            egress_binding(),
            envelope(),
            destination_ref="dest-1",
            verified=True,
        )
        is True
    )


@pytest.mark.parametrize("backend", BACKENDS)
def test_unknown_classification_denied_for_every_backend(
    data_guard,
    backend,
    envelope,
):
    with pytest.raises(DataBoundaryViolation):
        data_guard.check_processing(
            backend,
            envelope(classification="secret"),
            purpose="business",
            processing="egress",
        )


def test_unsupported_backend_rejected(data_guard, model_binding, envelope):
    with pytest.raises(ValueError):
        _admit(data_guard, "raw_socket", model_binding, envelope)
