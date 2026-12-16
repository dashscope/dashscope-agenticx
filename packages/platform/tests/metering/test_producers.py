# -*- coding: utf-8 -*-
"""M5-B ProducerManifest + mandatory model dispatch factory tests.

Covers the version-managed manifest (verification coverage can never claim
unimplemented producers), the ONLY model dispatch path (no identity /
attribution / Binding / reservation => rejected, no default-local fallback,
purpose not client-forgeable), the frozen failure-window resend policies, and a
parameterized per-producer contract test over the business main/sub Run paths
delivered so far — NOT the undelivered M6/M7 producers.
"""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from dashscope_agenticx_platform.gateway import ModelAdmissionDenied
from dashscope_agenticx_platform.metering import (
    ModelDispatchRejected,
    OverBudget,
    ProducerManifestRejected,
    ProducerUnverified,
)

BUDGET = {"quota_ref": "q-1", "reservation_ref": None}
EXPIRES = "2026-12-16T01:00:00Z"


async def _commit_reservation(rr, budget, tx, rid="res-1", amount=200):
    budget.set_cap("q-1", "tokens", 1000)
    async with tx() as uow:
        rr.request(
            uow,
            reservation_id=rid,
            budget=BUDGET,
            purpose="business",
            task_id="t-1",
            run_id="r-1",
            reserved_amount=amount,
            unit="tokens",
            expires_at=EXPIRES,
        )
    async with tx() as uow:
        rr.grant(
            uow,
            rid,
            action_ref="a-1",
            authority=budget,
            expected_revision=0,
            fencing_token=0,
        )
    async with tx() as uow:
        rr.commit(
            uow,
            rid,
            claim_ref="c-1",
            expected_revision=1,
            fencing_token=0,
        )


def _verify(manifest, producer):
    manifest.register_producer(producer)
    manifest.verify_producer(
        producer["producer_id"],
        evidence_refs=["obj://acceptance"],
    )


async def _dispatch(factory, tx, env_factory, bind_factory, **kw):
    base = {
        "producer_id": "business_main_run",
        "call_id": "call-1",
        "attempt_id": "at-1",
        "task_id": "t-1",
        "run_id": "r-1",
        "envelope": env_factory(),
        "binding": bind_factory(),
        "reservation_id": "res-1",
        "identity": "svc://trusted-identity",
        "actor_id": "user-1",
        "actor_type": "human",
        "capabilities_declared": ["tool_calling"],
        "provider": "dashscope",
        "unit": "tokens",
        "quantity": 100,
    }
    base.update(kw)
    async with tx() as uow:
        return factory.dispatch(uow, **base)


def test_register_producer_unverified(manifest, producer):
    record = manifest.register_producer(producer())
    assert record["verification_status"] == "unverified"
    assert manifest.revision == 1


def test_register_missing_fields_rejected(manifest, producer):
    bad = producer()
    del bad["purpose"]
    with pytest.raises(ProducerManifestRejected):
        manifest.register_producer(bad)


def test_register_cannot_self_claim_verified(manifest, producer):
    with pytest.raises(ProducerManifestRejected):
        manifest.register_producer(producer(verification_status="verified"))


def test_unverified_cannot_carry_evidence(manifest, producer):
    with pytest.raises(ProducerManifestRejected):
        manifest.register_producer(producer(evidence_refs=["obj://x"]))


def test_verify_requires_evidence(manifest, producer):
    manifest.register_producer(producer())
    with pytest.raises(ProducerManifestRejected):
        manifest.verify_producer("business_main_run", evidence_refs=[])


def test_verify_producer_marks_verified(manifest, producer):
    _verify(manifest, producer())
    assert (
        manifest.get("business_main_run")["verification_status"] == "verified"
    )


def test_coverage_claim_verified_requires_all_verified(manifest, producer):
    _verify(manifest, producer())
    manifest.register_producer(
        producer(producer_id="business_sub_run", kind="business_child"),
    )
    with pytest.raises(ProducerManifestRejected):
        manifest.set_coverage_claim("existing_producers_verified")
    manifest.verify_producer("business_sub_run", evidence_refs=["obj://sub"])
    assert (
        manifest.set_coverage_claim("existing_producers_verified")
        == "existing_producers_verified"
    )


def test_future_producer_cannot_be_claimed_covered(manifest, producer):
    _verify(manifest, producer())
    # An undelivered M6/M7 producer stays unverified and blocks the claim.
    manifest.register_producer(
        producer(producer_id="security_analysis", purpose="security_analysis"),
    )
    with pytest.raises(ProducerManifestRejected):
        manifest.set_coverage_claim("existing_producers_verified")
    assert manifest.get("security_analysis")["verification_status"] == (
        "unverified"
    )


def test_framework_only_allows_unverified(manifest, producer):
    manifest.register_producer(producer())
    assert manifest.set_coverage_claim("framework_only") == "framework_only"


def test_snapshot_frozen_metering_policy(manifest):
    policy = manifest.snapshot()["metering_policy"]
    assert policy["duplicate_attempt_full_metering"] is True
    assert policy["late_delta_double_charge"] is False
    assert policy["missing_usage_as_zero"] is False
    assert policy["dedup_key"] == "(call_id, attempt_id, revision)"


def test_snapshot_failure_window_resend_policies(manifest):
    windows = manifest.snapshot()["failure_windows"]
    assert windows["model_before_send"]["resend_policy"] == (
        "no_send_proof_required_before_resend"
    )
    assert windows["model_after_send_before_response"]["resend_policy"] == (
        "unknown_reconcile_never_blind_retry"
    )
    assert windows["model_after_response_before_ledger"]["resend_policy"] == (
        "ledger_replay_from_persisted_response"
    )


def test_snapshot_outbox_no_global_total_order(manifest):
    outbox = manifest.snapshot()["outbox"]
    assert outbox["global_total_order_promised"] is False
    assert outbox["consumer_dedup_by_event_id"] is True
    assert outbox["cursor"]["skip_unprocessed_events"] is False
    assert outbox["cursor"]["replay_revoked_bodies"] is False


async def test_dispatch_requires_verified_producer(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    tx,
    envelope,
    model_binding,
):
    manifest.register_producer(producer())
    await _commit_reservation(reservations, budget, tx)
    with pytest.raises(ProducerUnverified):
        await _dispatch(factory, tx, envelope, model_binding)


async def test_dispatch_requires_identity(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    with pytest.raises(ModelDispatchRejected):
        await _dispatch(factory, tx, envelope, model_binding, identity="")


async def test_dispatch_requires_attribution(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    with pytest.raises(ModelDispatchRejected):
        await _dispatch(factory, tx, envelope, model_binding, actor_id="")


async def test_dispatch_rejects_client_forged_purpose(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    with pytest.raises(ModelDispatchRejected):
        await _dispatch(
            factory,
            tx,
            envelope,
            model_binding,
            client_purpose="evil",
        )


async def test_dispatch_requires_matching_binding(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    with pytest.raises(ModelDispatchRejected):
        await _dispatch(
            factory,
            tx,
            envelope,
            model_binding,
            binding=model_binding(binding_id="other-model"),
        )


async def test_dispatch_requires_committed_reservation(
    factory,
    manifest,
    producer,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    # No reservation at all => rejected, never a default-local fallback.
    with pytest.raises(ModelDispatchRejected):
        await _dispatch(factory, tx, envelope, model_binding)


async def test_dispatch_rejects_held_not_committed(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    budget.set_cap("q-1", "tokens", 1000)
    async with tx() as uow:
        reservations.request(
            uow,
            reservation_id="res-1",
            budget=BUDGET,
            purpose="business",
            task_id="t-1",
            run_id="r-1",
            reserved_amount=200,
            unit="tokens",
            expires_at=EXPIRES,
        )
    async with tx() as uow:
        reservations.grant(
            uow,
            "res-1",
            action_ref="a-1",
            authority=budget,
            expected_revision=0,
            fencing_token=0,
        )
    with pytest.raises(ModelDispatchRejected):
        await _dispatch(factory, tx, envelope, model_binding)


async def test_dispatch_success_records_usage(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    ledger,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    receipt = await _dispatch(factory, tx, envelope, model_binding)
    assert receipt["purpose"] == "business"
    assert receipt["kind"] == "business"
    assert ledger.total_quantity(task_id="t-1") == 100


async def test_dispatch_idempotent_same_attempt(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    ledger,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    await _dispatch(factory, tx, envelope, model_binding)
    await _dispatch(factory, tx, envelope, model_binding)
    # Same (call_id, attempt_id, revision) never double-bills.
    assert ledger.total_quantity(task_id="t-1") == 100


async def test_duplicate_attempt_fully_metered(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    ledger,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    await _dispatch(factory, tx, envelope, model_binding, attempt_id="at-1")
    await _dispatch(factory, tx, envelope, model_binding, attempt_id="at-2")
    # A duplicate/retry attempt is separately and fully metered.
    assert ledger.total_quantity(task_id="t-1") == 200


async def test_restricted_content_denied_before_model(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    with pytest.raises(ModelAdmissionDenied):
        await _dispatch(
            factory,
            tx,
            envelope,
            model_binding,
            envelope=envelope(classification="restricted"),
        )


async def test_stale_epoch_denied(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    authority,
    scope,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    authority.revoke(scope)
    with pytest.raises(ModelAdmissionDenied):
        await _dispatch(factory, tx, envelope, model_binding)


async def test_audit_failure_fail_closed(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    with pytest.raises(ModelAdmissionDenied):
        await _dispatch(
            factory,
            tx,
            envelope,
            model_binding,
            audit_sink=lambda _b: False,
        )


async def test_resend_before_send_requires_no_send_proof(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    with pytest.raises(ModelDispatchRejected):
        async with tx() as uow:
            factory.resend_before_send(
                uow,
                call_id="call-1",
                attempt_id="at-1",
                no_send_proof_ref=None,
                producer_id="business_main_run",
                task_id="t-1",
                run_id="r-1",
                envelope=envelope(),
                binding=model_binding(),
                reservation_id="res-1",
                identity="svc://id",
                actor_id="user-1",
                actor_type="human",
                capabilities_declared=["tool_calling"],
                provider="dashscope",
                unit="tokens",
                quantity=100,
            )


async def test_after_send_unknown_then_replay_actual(
    factory,
    manifest,
    producer,
    reservations,
    budget,
    ledger,
    tx,
    envelope,
    model_binding,
):
    _verify(manifest, producer())
    await _commit_reservation(reservations, budget, tx)
    receipt = await _dispatch(factory, tx, envelope, model_binding)
    async with tx() as uow:
        unknown = factory.mark_after_send_unknown(
            uow,
            usage_id=receipt["usage_id"],
            idempotency_key="unk-1",
        )
    assert unknown["settlement_state"] == "UNKNOWN"
    async with tx() as uow:
        actual = factory.replay_after_response(
            uow,
            usage_id=unknown["usage_id"],
            quantity=120,
            idempotency_key="act-1",
        )
    assert actual["settlement_state"] == "ACTUAL"
    # Late actual supersedes by revision delta; head counted once.
    assert ledger.total_quantity(task_id="t-1") == 120


async def test_budget_blocks_over_budget_reservation(
    reservations,
    budget,
    tx,
):
    budget.set_cap("q-1", "tokens", 100)
    async with tx() as uow:
        reservations.request(
            uow,
            reservation_id="res-1",
            budget=BUDGET,
            purpose="business",
            task_id="t-1",
            run_id="r-1",
            reserved_amount=200,
            unit="tokens",
            expires_at=EXPIRES,
        )
    with pytest.raises(OverBudget):
        async with tx() as uow:
            reservations.grant(
                uow,
                "res-1",
                action_ref="a-1",
                authority=budget,
                expected_revision=0,
                fencing_token=0,
            )


@pytest.mark.parametrize(
    "producer_id,kind",
    [
        ("business_main_run", "business"),
        ("business_sub_run", "business_child"),
    ],
)
async def test_per_producer_contract(
    producer_id,
    kind,
    factory,
    manifest,
    producer,
    reservations,
    budget,
    ledger,
    tx,
    envelope,
    model_binding,
):
    """Parameterized contract test run for EACH delivered business producer."""
    _verify(manifest, producer(producer_id=producer_id, kind=kind))
    await _commit_reservation(reservations, budget, tx)
    # Trusted purpose dispatch succeeds and meters the real attempt.
    receipt = await _dispatch(
        factory,
        tx,
        envelope,
        model_binding,
        producer_id=producer_id,
    )
    assert receipt["purpose"] == "business"
    assert ledger.total_quantity(task_id="t-1") == 100
    # Purpose cannot be forged by the client.
    with pytest.raises(ModelDispatchRejected):
        await _dispatch(
            factory,
            tx,
            envelope,
            model_binding,
            producer_id=producer_id,
            call_id="call-2",
            client_purpose="forged",
        )
    # Restricted content cannot enter the model.
    with pytest.raises(ModelAdmissionDenied):
        await _dispatch(
            factory,
            tx,
            envelope,
            model_binding,
            producer_id=producer_id,
            call_id="call-3",
            envelope=envelope(classification="restricted"),
        )
    # Missing usage after send goes UNKNOWN, never zero.
    async with tx() as uow:
        unknown = factory.mark_after_send_unknown(
            uow,
            usage_id=receipt["usage_id"],
            idempotency_key=f"{producer_id}-u",
        )
    assert unknown["settlement_state"] == "UNKNOWN"
