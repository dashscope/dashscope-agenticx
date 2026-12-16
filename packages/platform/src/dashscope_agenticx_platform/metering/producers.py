# -*- coding: utf-8 -*-
"""M5-B ProducerManifest + mandatory model dispatch factory (infra-free).

Every platform model producer is registered in ONE version-managed manifest
(frozen M0-D ProducerManifest contract): trusted TaskKind/purpose, code/test
entry, identity source, ModelBinding, data policy, UsageAdapter/Reservation and
evidence refs. A producer is ``unverified`` until its actual path passes the
parameterized contract test; unimplemented entries can never be marked verified
and a verification coverage claim can never cover them. M6/M7 bump this same
manifest per new producer — they do not inherit M5-B coverage.

The ModelDispatchFactory is the ONLY model construction/dispatch path. It
composes the M3-A ModelGateway + M5-A UsageLedger/Reservation and rejects any
call without trusted identity, producer attribution, a matching Binding or a
committed reservation. There is deliberately NO fallback to a default local
client: a missing prerequisite raises, never silently degrades. Purpose/kind
come from the trusted manifest, never from client-supplied input.

In-memory doubles over the frozen contracts; real provider dispatch, network
egress and the CI native-provider bypass check are deferred to infra.
"""

from __future__ import annotations

from typing import Callable

from ..contracts.errors import ContractError
from ..contracts.uow import InMemoryUnitOfWork
from ..gateway import ModelGateway
from .reservation import ReservationRepository
from .usage import UsageLedger

_COVERAGE_CLAIMS = (
    "framework_only",
    "existing_producers_verified",
    "all_stage_producers_verified",
)
_VERIFIED_CLAIMS = (
    "existing_producers_verified",
    "all_stage_producers_verified",
)
_PRODUCER_FIELDS = (
    "producer_id",
    "kind",
    "purpose",
    "code_entry_ref",
    "test_entry_ref",
    "identity_source_ref",
    "model_binding_ref",
    "data_policy_ref",
    "usage_adapter_ref",
    "budget",
    "evidence_refs",
    "verification_status",
)
_METERING_POLICY = {
    "duplicate_attempt_full_metering": True,
    "late_delta_double_charge": False,
    "late_delta_rule": "replace_provisional_by_call_action_revision_delta",
    "missing_usage_as_zero": False,
    "dedup_key": "(call_id, attempt_id, revision)",
}
_RESEND_POLICIES = {
    "model_before_send": "no_send_proof_required_before_resend",
    "model_after_send_before_response": "unknown_reconcile_never_blind_retry",
    "model_after_response_before_ledger": (
        "ledger_replay_from_persisted_response"
    ),
}


class ProducerManifestRejected(ContractError):
    code = "producer_manifest_rejected"


class ProducerUnverified(ContractError):
    code = "producer_unverified"


class ModelDispatchRejected(ContractError):
    code = "model_dispatch_rejected"


def _failure_window(resend_policy: str) -> dict:
    return {
        "persisted_facts": "obj://facts",
        "recovery_actor": "svc://trusted-recoverer",
        "resend_policy": resend_policy,
        "metering_rule": "duplicate_full_metering_late_delta_no_double_charge",
        "alert_exit": "manual://security-operator",
        "fixture_ref": "tests/metering/test_producers.py",
    }


class ProducerManifest:
    """Version-managed registry of every platform model producer."""

    def __init__(
        self,
        manifest_id: str,
        *,
        outbox_ordering: str = "per_scope_fifo",
        stream_scope: str = "tenant/workspace",
    ) -> None:
        if outbox_ordering not in ("per_stream_fifo", "per_scope_fifo"):
            raise ProducerManifestRejected("unknown outbox ordering guarantee")
        self._manifest_id = manifest_id
        self._revision = 0
        self._coverage_claim = "framework_only"
        self._outbox_ordering = outbox_ordering
        self._stream_scope = stream_scope
        self._producers: dict[str, dict] = {}

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def coverage_claim(self) -> str:
        return self._coverage_claim

    def register_producer(self, producer: dict) -> dict:
        missing = [f for f in _PRODUCER_FIELDS if f not in producer]
        if missing:
            raise ProducerManifestRejected(f"producer missing {missing}")
        pid = producer["producer_id"]
        if pid in self._producers:
            raise ProducerManifestRejected(f"{pid} already registered")
        if producer["verification_status"] != "unverified":
            raise ProducerManifestRejected(
                "a new producer can never self-claim verified",
            )
        if producer["evidence_refs"]:
            raise ProducerManifestRejected(
                "unverified producer must carry no acceptance evidence",
            )
        if not producer["budget"].get("quota_ref"):
            raise ProducerManifestRejected("producer needs a budget quota_ref")
        record = {f: producer[f] for f in _PRODUCER_FIELDS}
        self._producers[pid] = record
        self._revision += 1
        return dict(record)

    def verify_producer(
        self,
        producer_id: str,
        *,
        evidence_refs: list,
    ) -> dict:
        record = self._require(producer_id)
        if not evidence_refs:
            raise ProducerManifestRejected(
                "verification requires per-producer acceptance evidence",
            )
        record = dict(record)
        record["verification_status"] = "verified"
        record["evidence_refs"] = list(evidence_refs)
        self._producers[producer_id] = record
        self._revision += 1
        return dict(record)

    def set_coverage_claim(self, claim: str) -> str:
        if claim not in _COVERAGE_CLAIMS:
            raise ProducerManifestRejected(f"unknown coverage claim {claim}")
        if claim in _VERIFIED_CLAIMS:
            unverified = [
                pid
                for pid, p in self._producers.items()
                if p["verification_status"] != "verified"
            ]
            if unverified:
                raise ProducerManifestRejected(
                    f"coverage claim cannot cover unverified {unverified}",
                )
        self._coverage_claim = claim
        return claim

    def _require(self, producer_id: str) -> dict:
        record = self._producers.get(producer_id)
        if record is None:
            raise ProducerManifestRejected(f"{producer_id} not registered")
        return record

    def get(self, producer_id: str) -> dict:
        return dict(self._require(producer_id))

    def producers(self) -> list[dict]:
        return [dict(p) for p in self._producers.values()]

    def snapshot(self) -> dict:
        return {
            "schema_version": 1,
            "contract_id": "ProducerManifest",
            "manifest_id": self._manifest_id,
            "revision": self._revision,
            "coverage_claim": self._coverage_claim,
            "outbox_ordering": self._outbox_ordering,
            "producers": self.producers(),
            "failure_windows": {
                name: _failure_window(policy)
                for name, policy in _RESEND_POLICIES.items()
            },
            "metering_policy": dict(_METERING_POLICY),
            "outbox": {
                "event_id_unique": True,
                "stream_scope": self._stream_scope,
                "global_total_order_promised": False,
                "consumer_dedup_by_event_id": True,
                "cursor": {
                    "protocol": "snapshot_plus_cursor",
                    "expired_cursor_behavior": "error_plus_fresh_snapshot",
                    "reconnect_reauthorizes": True,
                    "replay_revoked_bodies": False,
                    "skip_unprocessed_events": False,
                    "late_events": "correlate_not_drop",
                },
            },
        }


class ModelDispatchFactory:
    """The only model dispatch path; fail-closed, no local-client fallback."""

    def __init__(
        self,
        manifest: ProducerManifest,
        gateway: ModelGateway,
        ledger: UsageLedger,
        reservations: ReservationRepository,
    ) -> None:
        self._manifest = manifest
        self._gateway = gateway
        self._ledger = ledger
        self._reservations = reservations

    def dispatch(
        self,
        uow: InMemoryUnitOfWork,
        *,
        producer_id: str,
        call_id: str,
        attempt_id: str,
        task_id: str,
        run_id: str,
        envelope: dict,
        binding: dict,
        reservation_id: str,
        identity: str,
        actor_id: str,
        actor_type: str,
        capabilities_declared: list[str],
        provider: str,
        unit: str,
        quantity: float,
        client_purpose: str | None = None,
        audit_sink: Callable[[dict], bool] | None = None,
        revision: int = 0,
    ) -> dict:
        producer = self._manifest.get(producer_id)
        if producer["verification_status"] != "verified":
            raise ProducerUnverified(
                f"{producer_id} has not passed its contract test",
            )
        if not identity:
            raise ModelDispatchRejected("call without trusted identity")
        if not actor_id or actor_type not in ("human", "service"):
            raise ModelDispatchRejected("call without producer attribution")
        # Purpose/kind are trusted manifest facts; a client cannot forge them.
        purpose = producer["purpose"]
        if client_purpose is not None and client_purpose != purpose:
            raise ModelDispatchRejected("client-supplied purpose is rejected")
        if binding["binding_id"] != producer["model_binding_ref"]:
            raise ModelDispatchRejected("binding does not match producer")
        reservation = self._reservations.get_reservation(reservation_id)
        if reservation is None or reservation["state"] != "COMMITTED":
            raise ModelDispatchRejected("call without committed reservation")
        if (
            reservation["budget"]["quota_ref"]
            != producer["budget"]["quota_ref"]
        ):
            raise ModelDispatchRejected("reservation quota mismatch")
        self._gateway.admit(
            binding,
            envelope,
            purpose=purpose,
            reservation_committed=True,
            producer_attributed=True,
            capabilities_declared=capabilities_declared,
            audit_sink=audit_sink,
        )
        usage = self._ledger.record_usage(
            uow,
            usage_id=f"{call_id}-{attempt_id}",
            idempotency_key=f"{call_id}:{attempt_id}:{revision}",
            task_id=task_id,
            run_id=run_id,
            actor_id=actor_id,
            actor_type=actor_type,
            purpose=purpose,
            provider=provider,
            unit=unit,
            quantity=quantity,
            call_id=call_id,
            attempt_id=attempt_id,
            model_ref=binding["binding_id"],
        )
        return {
            "call_id": call_id,
            "attempt_id": attempt_id,
            "producer_id": producer_id,
            "purpose": purpose,
            "kind": producer["kind"],
            "usage_id": usage["usage_id"],
            "reservation_id": reservation_id,
        }

    def resend_before_send(
        self,
        uow: InMemoryUnitOfWork,
        *,
        call_id: str,
        attempt_id: str,
        no_send_proof_ref: str | None,
        **dispatch_kw,
    ) -> dict:
        # model_before_send: not-sent must be PROVEN by a trusted NoSendProof;
        # missing logs / expired lease never prove not-sent. Same logical key.
        if not no_send_proof_ref:
            raise ModelDispatchRejected(
                "resend before send requires a NoSendProof for the attempt",
            )
        return self.dispatch(
            uow,
            call_id=call_id,
            attempt_id=attempt_id,
            **dispatch_kw,
        )

    def mark_after_send_unknown(
        self,
        uow: InMemoryUnitOfWork,
        *,
        usage_id: str,
        idempotency_key: str,
    ) -> dict:
        # model_after_send_before_response: UNKNOWN, never blind retry.
        return self._ledger.mark_unknown(
            uow,
            usage_id,
            idempotency_key=idempotency_key,
        )

    def replay_after_response(
        self,
        uow: InMemoryUnitOfWork,
        *,
        usage_id: str,
        quantity: float,
        idempotency_key: str,
    ) -> dict:
        # model_after_response_before_ledger: replay the persisted response
        # into the ledger; never re-invoke the model to recover the row.
        return self._ledger.settle_actual(
            uow,
            usage_id,
            quantity=quantity,
            idempotency_key=idempotency_key,
        )
