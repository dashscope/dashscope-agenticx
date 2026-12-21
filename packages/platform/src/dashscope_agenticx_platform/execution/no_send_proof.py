# -*- coding: utf-8 -*-
"""T06 NoSendProof + pre-send pause/takeover/revoke (M3-B).

A NoSendProof is per-attempt positive evidence signed out by the TrustedSender
that THIS attempt did not send/call. It is bound to one attempt_id + action_id
+ claim_ref and lets a DispatchClaim move to NO_SEND_PROVEN for that attempt
ONLY. scope_of_proof is fixed this_attempt_only and negates_other_claims is
fixed false: other already-claimed requests remain potentially in-flight and
enter UNKNOWN/reconciliation. proves_internal_business_absent is fixed false:
a missing HTTP record does NOT prove an internal DomainOperationPort business
call did not happen.

proof_basis must be POSITIVE trusted-sender evidence (pre-send CAS rejection,
sender never attempted send, connection never established, or a signed sender
attestation). Missing logs / an expired lease / "no HTTP record" are NOT valid
bases. observed_at <= issued_at and the attestation freshness window are
enforced here by the sender. The pre-send guard clears a claimed attempt that
was paused / taken over / revoked BEFORE the actual send.

In-memory proof authority over the M4-A DispatchClaim records; real mTLS
workload identity / signed attestation storage deferred to infra.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..contracts.errors import ContractError
from ..repositories.actions import DispatchClaimRepository

_BASES = (
    "pre_send_cas_rejected",
    "sender_never_attempted_send",
    "connection_never_established",
    "trusted_sender_signed_attestation",
)
_INVALID_BASES = ("missing_logs", "expired_lease", "no_http_record")


class NoSendProofRejected(ContractError):
    code = "no_send_proof_rejected"


def _parse(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc,
    )


class NoSendProofAuthority:
    """The TrustedSender that signs out per-attempt no-send proofs."""

    def __init__(
        self,
        *,
        sender_identity: str,
        sender_binding: str,
        freshness_window_seconds: int = 300,
    ) -> None:
        self._identity = sender_identity
        self._binding = sender_binding
        self._window = freshness_window_seconds
        self._proofs: dict[str, dict] = {}

    def issue(
        self,
        *,
        proof_id: str,
        attempt_id: str,
        action_id: str,
        claim_ref: str,
        run_id: str,
        scope: dict,
        proof_basis: str,
        fencing_token: int,
        generation: int,
        observed_at: str,
        issued_at: str,
        evidence_ref: dict,
        evidence_digest: str,
        issuer: str | None = None,
    ) -> dict:
        if proof_basis in _INVALID_BASES or proof_basis not in _BASES:
            raise NoSendProofRejected(
                "proof_basis must be positive trusted-sender evidence",
            )
        if issuer is not None and issuer != self._identity:
            raise NoSendProofRejected(
                "untrusted code cannot issue a no-send proof",
            )
        if _parse(observed_at) > _parse(issued_at):
            raise NoSendProofRejected("observed_at must be <= issued_at")
        age = (_parse(issued_at) - _parse(observed_at)).total_seconds()
        if age > self._window:
            raise NoSendProofRejected("attestation outside freshness window")
        if proof_basis == "trusted_sender_signed_attestation":
            if not evidence_ref.get("ref") or not evidence_ref.get("digest"):
                raise NoSendProofRejected(
                    "signed attestation needs an evidence ref + digest",
                )
        proof = {
            "schema_version": 1,
            "contract_id": "NoSendProof",
            "scope": dict(scope),
            "proof_id": proof_id,
            "attempt_id": attempt_id,
            "action_id": action_id,
            "claim_ref": claim_ref,
            "run_id": run_id,
            "proof_basis": proof_basis,
            "scope_of_proof": "this_attempt_only",
            "negates_other_claims": False,
            "proves_internal_business_absent": False,
            "issued_by": self._identity,
            "sender_binding": self._binding,
            "fencing_token": fencing_token,
            "deployment_recovery_generation": generation,
            "observed_at": observed_at,
            "evidence_ref": dict(evidence_ref),
            "evidence_digest": evidence_digest,
            "issued_at": issued_at,
        }
        self._proofs[proof_id] = proof
        return dict(proof)

    def get(self, proof_id: str) -> dict | None:
        proof = self._proofs.get(proof_id)
        return dict(proof) if proof is not None else None


class PreSendGuard:
    """Clears a claimed attempt paused/taken over/revoked before send."""

    def __init__(
        self,
        claims: DispatchClaimRepository,
        proofs: NoSendProofAuthority,
    ) -> None:
        self._claims = claims
        self._proofs = proofs

    def clear_attempt(
        self,
        uow,
        *,
        claim_id: str,
        attempt_id: str,
        action_id: str,
        run_id: str,
        scope: dict,
        proof_basis: str,
        fencing_token: int,
        generation: int,
        observed_at: str,
        issued_at: str,
        evidence_ref: dict,
        evidence_digest: str,
        proof_id: str,
    ) -> dict:
        claim = self._claims.get_claim(claim_id)
        if claim is None:
            raise KeyError(f"DispatchClaim {claim_id} not found in scope")
        if claim["state"] != "CLAIMED":
            raise NoSendProofRejected(
                "no-send proof only clears a CLAIMED attempt before send",
            )
        proof = self._proofs.issue(
            proof_id=proof_id,
            attempt_id=attempt_id,
            action_id=action_id,
            claim_ref=claim_id,
            run_id=run_id,
            scope=scope,
            proof_basis=proof_basis,
            fencing_token=fencing_token,
            generation=generation,
            observed_at=observed_at,
            issued_at=issued_at,
            evidence_ref=evidence_ref,
            evidence_digest=evidence_digest,
        )
        cleared = self._claims.prove_no_send(
            uow,
            claim_id,
            fencing_token=fencing_token,
            proof_ref=proof_id,
        )
        return {"claim": cleared, "proof": proof}
