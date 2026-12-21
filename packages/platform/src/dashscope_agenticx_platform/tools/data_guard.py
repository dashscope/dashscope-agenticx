# -*- coding: utf-8 -*-
"""SEC02/03/04 extension to every supported backend (M3-B).

DataEnvelope/DataBoundaryGuard, ModelGateway and EgressGuard are extended to
all backends this stage supports (http_openapi / mcp / controlled_code /
domain_operation_port) with NO code/MCP bypass: the backend_type is recorded
for audit only and never selects a skip path. Restricted data is checked
BEFORE it enters a model and output is verified BEFORE release, reading the
current revocation epoch; a failed security audit fails closed.

In-memory composition of the M3-A control points; real connector ACL / network
DLP deferred to infra provisioning.
"""

from __future__ import annotations

from typing import Callable

from ..gateway import (
    DataBoundaryGuard,
    EgressGuard,
    ModelGateway,
    RevocationAuthority,
)

_BACKENDS = (
    "http_openapi",
    "mcp",
    "controlled_code",
    "domain_operation_port",
)


class BackendDataGuard:
    """Uniform data/model/egress enforcement across all backend types."""

    def __init__(self, authority: RevocationAuthority) -> None:
        self._boundary = DataBoundaryGuard(authority)
        self._model = ModelGateway(authority, self._boundary)
        self._egress = EgressGuard(authority)

    @staticmethod
    def _check_backend(backend_type: str) -> None:
        if backend_type not in _BACKENDS:
            raise ValueError(f"unsupported backend_type {backend_type}")

    def admit_model_input(
        self,
        backend_type: str,
        binding: dict,
        envelope: dict,
        *,
        purpose: str,
        reservation_committed: bool,
        producer_attributed: bool,
        capabilities_declared: list[str],
        audit_sink: Callable[[dict], bool] | None = None,
    ) -> bool:
        self._check_backend(backend_type)
        return self._model.admit(
            binding,
            envelope,
            purpose=purpose,
            reservation_committed=reservation_committed,
            producer_attributed=producer_attributed,
            capabilities_declared=capabilities_declared,
            audit_sink=audit_sink,
        )

    def check_processing(
        self,
        backend_type: str,
        envelope: dict,
        *,
        purpose: str,
        processing: str,
        evidence_fresh: bool = True,
        audit_sink: Callable[[dict], bool] | None = None,
    ) -> bool:
        self._check_backend(backend_type)
        return self._boundary.check(
            envelope,
            purpose=purpose,
            processing=processing,
            evidence_fresh=evidence_fresh,
            audit_sink=audit_sink,
        )

    def release_output(
        self,
        backend_type: str,
        binding: dict,
        envelope: dict,
        *,
        destination_ref: str,
        verified: bool,
        direct_send: bool = False,
        audit_sink: Callable[[dict], bool] | None = None,
    ) -> bool:
        self._check_backend(backend_type)
        return self._egress.release(
            binding,
            envelope,
            destination_ref=destination_ref,
            verified=verified,
            direct_send=direct_send,
            audit_sink=audit_sink,
        )
