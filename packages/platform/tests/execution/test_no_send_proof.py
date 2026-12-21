# -*- coding: utf-8 -*-
"""T06 NoSendProof + pre-send pause/takeover/revoke tests (M3-B)."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.execution import (
    NoSendProofAuthority,
    NoSendProofRejected,
    PreSendGuard,
)

OBSERVED = "2026-12-16T00:00:00Z"
ISSUED = "2026-12-16T00:01:00Z"
EVIDENCE = {"ref": "obj://attest", "digest": "sha256:" + "ab" * 32}
DIGEST = "sha256:" + "ab" * 32


@pytest.fixture
def proofs() -> NoSendProofAuthority:
    return NoSendProofAuthority(
        sender_identity="svc://trusted-sender",
        sender_binding="worker-1",
        freshness_window_seconds=300,
    )


@pytest.fixture
def guard(claims, proofs) -> PreSendGuard:
    return PreSendGuard(claims, proofs)


def _issue(proofs, scope, **kw):
    base = {
        "proof_id": "p-1",
        "attempt_id": "at-1",
        "action_id": "a-1",
        "claim_ref": "c-1",
        "run_id": "run-1",
        "scope": scope,
        "proof_basis": "pre_send_cas_rejected",
        "fencing_token": 1,
        "generation": 0,
        "observed_at": OBSERVED,
        "issued_at": ISSUED,
        "evidence_ref": EVIDENCE,
        "evidence_digest": DIGEST,
    }
    base.update(kw)
    return proofs.issue(**base)


async def _claim(claims, tx, claim_id="c-1", attempt_id="at-1"):
    async with tx() as uow:
        claims.create_claim(
            uow,
            claim_id=claim_id,
            action_id="a-1",
            attempt_id=attempt_id,
            run_id="run-1",
            fencing_token=1,
        )


def test_proof_fixed_scope_and_negation(proofs, scope):
    proof = _issue(proofs, scope)
    assert proof["scope_of_proof"] == "this_attempt_only"
    assert proof["negates_other_claims"] is False
    assert proof["proves_internal_business_absent"] is False
    assert proof["issued_by"] == "svc://trusted-sender"


@pytest.mark.parametrize(
    "basis",
    ["missing_logs", "expired_lease", "no_http_record", "bogus"],
)
def test_invalid_basis_rejected(proofs, scope, basis):
    with pytest.raises(NoSendProofRejected):
        _issue(proofs, scope, proof_basis=basis)


def test_observed_after_issued_rejected(proofs, scope):
    with pytest.raises(NoSendProofRejected):
        _issue(proofs, scope, observed_at=ISSUED, issued_at=OBSERVED)


def test_outside_freshness_window_rejected(proofs, scope):
    with pytest.raises(NoSendProofRejected):
        _issue(
            proofs,
            scope,
            observed_at="2026-12-15T00:00:00Z",
            issued_at=ISSUED,
        )


def test_untrusted_issuer_rejected(proofs, scope):
    with pytest.raises(NoSendProofRejected):
        _issue(proofs, scope, issuer="svc://evil")


def test_signed_attestation_requires_evidence(proofs, scope):
    with pytest.raises(NoSendProofRejected):
        _issue(
            proofs,
            scope,
            proof_basis="trusted_sender_signed_attestation",
            evidence_ref={"ref": "obj://attest"},
        )


async def test_clear_attempt_proves_no_send(claims, guard, tx, scope):
    await _claim(claims, tx)
    async with tx() as uow:
        result = guard.clear_attempt(
            uow,
            claim_id="c-1",
            attempt_id="at-1",
            action_id="a-1",
            run_id="run-1",
            scope=scope,
            proof_basis="sender_never_attempted_send",
            fencing_token=1,
            generation=0,
            observed_at=OBSERVED,
            issued_at=ISSUED,
            evidence_ref=EVIDENCE,
            evidence_digest=DIGEST,
            proof_id="p-1",
        )
    assert result["claim"]["state"] == "NO_SEND_PROVEN"
    assert result["claim"]["proof_ref"] == "p-1"
    assert result["proof"]["negates_other_claims"] is False


async def test_clear_non_claimed_rejected(claims, guard, tx, scope):
    await _claim(claims, tx)
    async with tx() as uow:
        claims.confirm_send(uow, "c-1", fencing_token=1)
    with pytest.raises(NoSendProofRejected):
        async with tx() as uow:
            guard.clear_attempt(
                uow,
                claim_id="c-1",
                attempt_id="at-1",
                action_id="a-1",
                run_id="run-1",
                scope=scope,
                proof_basis="pre_send_cas_rejected",
                fencing_token=1,
                generation=0,
                observed_at=OBSERVED,
                issued_at=ISSUED,
                evidence_ref=EVIDENCE,
                evidence_digest=DIGEST,
                proof_id="p-1",
            )


async def test_clearing_one_attempt_leaves_other_claimed(
    claims,
    guard,
    tx,
    scope,
):
    await _claim(claims, tx, claim_id="c-1", attempt_id="at-1")
    await _claim(claims, tx, claim_id="c-2", attempt_id="at-2")
    async with tx() as uow:
        guard.clear_attempt(
            uow,
            claim_id="c-1",
            attempt_id="at-1",
            action_id="a-1",
            run_id="run-1",
            scope=scope,
            proof_basis="connection_never_established",
            fencing_token=1,
            generation=0,
            observed_at=OBSERVED,
            issued_at=ISSUED,
            evidence_ref=EVIDENCE,
            evidence_digest=DIGEST,
            proof_id="p-1",
        )
    assert claims.get_claim("c-1")["state"] == "NO_SEND_PROVEN"
    assert claims.get_claim("c-2")["state"] == "CLAIMED"
