# -*- coding: utf-8 -*-
"""SEC02 DataBoundaryGuard — data classification/minimization gate (M3-A).

Runs BEFORE restricted content enters a model or any processing path. The
envelope is issued by a trusted Connector/storage, never self-reported by the
model: unknown classification is rejected (never default-public), the purpose
and processing path must be in the envelope's allowlists, the source ACL
evidence must be fresh, and the pinned revocation_epoch must equal the CURRENT
authority epoch. Model-derived content conservatively inherits the strictest
source restrictions — rewriting/summarization never lowers the label. A failed
security audit rejects the action (fail-closed), including sensitive reads.

In-memory deterministic logic; real Connector ACL enforcement and the
distributed epoch authority are deferred to infra provisioning.
"""

from __future__ import annotations

from typing import Callable

from ..repositories.base import _scope_key
from .epoch import RevocationAuthority
from .errors import DataBoundaryViolation

_CLASSIFICATIONS = ("public", "internal", "restricted")
_RANK = {"public": 0, "internal": 1, "restricted": 2}


class DataBoundaryGuard:
    """Fail-closed classification/purpose/epoch gate for data processing."""

    def __init__(self, authority: RevocationAuthority) -> None:
        self._authority = authority

    def check(
        self,
        envelope: dict,
        *,
        purpose: str,
        processing: str,
        egress_ref: str | None = None,
        evidence_fresh: bool = True,
        audit_sink: Callable[[dict], bool] | None = None,
    ) -> bool:
        scope = envelope["scope"]
        classification = envelope.get("classification")
        if classification not in _CLASSIFICATIONS:
            raise DataBoundaryViolation("unknown classification is rejected")
        if not self._authority.is_current(scope, envelope["revocation_epoch"]):
            raise DataBoundaryViolation("stale revocation epoch; fail closed")
        if not evidence_fresh:
            raise DataBoundaryViolation("source ACL evidence is stale")
        if purpose not in envelope["allowed_purposes"]:
            raise DataBoundaryViolation(f"purpose {purpose} not allowed")
        if processing not in envelope["allowed_processing"]:
            raise DataBoundaryViolation(f"processing {processing} not allowed")
        if envelope["origin"] == "model_derived" and not envelope.get(
            "derived_from_envelope_refs",
        ):
            raise DataBoundaryViolation("derived content lost provenance")
        if egress_ref is not None and egress_ref not in envelope.get(
            "allowed_egress_binding_refs",
            [],
        ):
            raise DataBoundaryViolation("egress destination not allowed")
        if audit_sink is not None and not audit_sink(envelope):
            raise DataBoundaryViolation("security audit failed; fail closed")
        return True

    @staticmethod
    def derive(parents: list[dict], *, envelope_id: str) -> dict:
        """Conservatively inherit the strictest restrictions of all parents.

        Parents must share one scope; purposes/processing/egress ACLs are
        intersected (an empty intersection authorizes nothing) and the
        revocation_epoch is the maximum, so derivation never widens access.
        """
        if not parents:
            raise DataBoundaryViolation("derived content needs a source")
        scope_key = _scope_key(parents[0]["scope"])
        if any(_scope_key(p["scope"]) != scope_key for p in parents[1:]):
            raise DataBoundaryViolation("cross-scope derivation")
        classification = max(
            (p["classification"] for p in parents),
            key=lambda c: _RANK[c],
        )
        purposes = set(parents[0]["allowed_purposes"])
        processing = set(parents[0]["allowed_processing"])
        egress = set(parents[0].get("allowed_egress_binding_refs", []))
        for parent in parents[1:]:
            purposes &= set(parent["allowed_purposes"])
            processing &= set(parent["allowed_processing"])
            egress &= set(parent.get("allowed_egress_binding_refs", []))
        derived = dict(parents[0])
        derived.update(
            envelope_id=envelope_id,
            origin="model_derived",
            classification=classification,
            allowed_purposes=sorted(purposes),
            allowed_processing=sorted(processing),
            allowed_egress_binding_refs=sorted(egress),
            revocation_epoch=max(p["revocation_epoch"] for p in parents),
            derived_from_envelope_refs=[p["envelope_id"] for p in parents],
            transform_basis="none",
        )
        return derived
