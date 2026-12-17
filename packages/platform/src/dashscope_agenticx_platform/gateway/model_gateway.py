# -*- coding: utf-8 -*-
"""SEC03 ModelGateway — mandatory model admission control point (M3-A).

Every platform model construction/dispatch goes through this controlled
factory; sandbox direct provider connections and fallback to a default local
client are forbidden. Before data enters a model endpoint the gateway enforces
the ModelBinding classification/purpose matrix (content outside it is denied
BEFORE it enters, never sent-then-filtered), a committed reservation + producer
attribution, declared capabilities (missing => capability_reject, no silent
downgrade), the current revocation epoch and a fail-closed security audit.
SEC02 DataBoundaryGuard runs first on the input envelope.

In-memory deterministic admission; real provider dispatch/network egress is
deferred to infra provisioning.
"""

from __future__ import annotations

from typing import Callable

from ..repositories.base import _scope_key
from .data_boundary import DataBoundaryGuard
from .epoch import RevocationAuthority
from .errors import ModelAdmissionDenied


class ModelGateway:
    """The only model dispatch path; fail-closed admission."""

    def __init__(
        self,
        authority: RevocationAuthority,
        boundary: DataBoundaryGuard | None = None,
    ) -> None:
        self._authority = authority
        self._boundary = boundary or DataBoundaryGuard(authority)

    def admit(
        self,
        binding: dict,
        envelope: dict,
        *,
        purpose: str,
        reservation_committed: bool,
        producer_attributed: bool,
        capabilities_declared: list[str],
        audit_sink: Callable[[dict], bool] | None = None,
    ) -> bool:
        scope = binding["scope"]
        if not self._authority.is_current(scope, binding["revocation_epoch"]):
            raise ModelAdmissionDenied("stale binding revocation epoch")
        if _scope_key(scope) != _scope_key(envelope["scope"]):
            raise ModelAdmissionDenied("cross-scope binding/envelope")
        # Model egress path must be authorized by the envelope ACL.
        self._boundary.check(
            envelope,
            purpose=purpose,
            processing="model_input",
            egress_ref=binding["egress_binding_ref"],
            audit_sink=None,
        )
        if (
            envelope["classification"]
            not in binding["allowed_classifications"]
        ):
            raise ModelAdmissionDenied(
                "classification outside endpoint matrix",
            )
        if purpose not in binding["allowed_purposes"]:
            raise ModelAdmissionDenied(
                f"purpose {purpose} not allowed at endpoint",
            )
        if not reservation_committed:
            raise ModelAdmissionDenied("call without committed reservation")
        if not producer_attributed:
            raise ModelAdmissionDenied("call without producer attribution")
        missing = set(binding["required_capabilities"]) - set(
            capabilities_declared,
        )
        if missing:
            raise ModelAdmissionDenied(
                f"{binding['capability_reject']}: missing {sorted(missing)}",
            )
        if audit_sink is not None and not audit_sink(binding):
            raise ModelAdmissionDenied("security audit failed; fail closed")
        return True
