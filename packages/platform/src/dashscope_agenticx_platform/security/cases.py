# -*- coding: utf-8 -*-
"""SEC07 SecurityEventCase disposition (M5-B, infra-independent).

The independent SecuritySupervisor raises and disposes security cases over the
frozen M0-D SecurityEventCase state machine: OPEN -> TRIAGED -> CONTAINED ->
RESOLVED, TRIAGED -> ACTION_FAILED, OPEN -> DISMISSED. Capabilities are
separated (investigation / disposition / approval); admin_default_full_access,
inspector_is_authorization and auto_release_allowed are fixed false. An
inspector_agent conclusion is inference, never fact or authorization.

CONTAINED requires an authorized deterministic rule or authorized manual action
with executed=true and a containment_ref, and the disposition actor must differ
from the investigator. A failed containment is ACTION_FAILED with reason +
responsible actor, never falsely CONTAINED. RESOLVED/DISMISSED need a
non-sensitive reason; DISMISSED additionally needs dismissal authorization.
Isolation release is manual-reviewed only — never automatic. Evidence is
referenced (ObjectRef), never inline bodies/secrets; late events correlate.

In-memory over the frozen state machine; real SecurityContainment execution,
cross-tenant evidence authorization and persistence are deferred to infra.
"""

from __future__ import annotations

from typing import Callable

from ..contracts.errors import ContractError, FencingConflict
from ..contracts.uow import InMemoryUnitOfWork
from ..repositories.base import ScopedRepository, _now, new_record

_DETECTORS = ("deterministic_rule", "inspector_agent", "human_report")
_CLASSIFICATIONS = ("fact", "inference", "mixed")
_SEVERITIES = ("low", "medium", "high", "critical")
_CONTAINMENT_TRIGGERS = ("approved_deterministic_rule", "manual_authorized")


class SecurityCaseRejected(ContractError):
    code = "security_case_rejected"


class SecurityEventCaseRepository(ScopedRepository):
    """Authoritative security case lifecycle over the frozen state machine."""

    entity = "SecurityEventCase"

    def raise_case(
        self,
        uow: InMemoryUnitOfWork,
        *,
        case_id: str,
        source_event_ids: list[str],
        source_cursor: str,
        detector: str,
        rule_or_model_ref: str,
        rule_or_model_version: str,
        severity: str,
        classification: str,
        evidence_refs: list[dict],
        investigation_capability: str,
        disposition_capability: str,
        approval_capability: str,
        assigned_to: str | None = None,
        cross_tenant_evidence_authorized: bool = False,
        body_investigation_authorized: bool = False,
        fencing_token: int = 0,
    ) -> dict:
        if detector not in _DETECTORS:
            raise SecurityCaseRejected(f"unknown detector {detector}")
        if classification not in _CLASSIFICATIONS:
            raise SecurityCaseRejected(
                f"unknown classification {classification}",
            )
        if severity not in _SEVERITIES:
            raise SecurityCaseRejected(f"unknown severity {severity}")
        if detector == "inspector_agent" and classification == "fact":
            raise SecurityCaseRejected(
                "inspector conclusion is inference, never fact",
            )
        if not source_event_ids:
            raise SecurityCaseRejected("case needs source event ids")
        self._check_evidence(evidence_refs)
        record = new_record(
            self.entity,
            self._scope,
            "OPEN",
            case_id=case_id,
            source_event_ids=list(source_event_ids),
            source_cursor=source_cursor,
            detector=detector,
            rule_or_model_ref=rule_or_model_ref,
            rule_or_model_version=rule_or_model_version,
            severity=severity,
            classification=classification,
            evidence_refs=list(evidence_refs),
            assigned_to=assigned_to,
            investigation_capability=investigation_capability,
            disposition_capability=disposition_capability,
            approval_capability=approval_capability,
            disposition_actor_ref=None,
            admin_default_full_access=False,
            cross_tenant_evidence_authorized=cross_tenant_evidence_authorized,
            body_investigation_authorized=body_investigation_authorized,
            inspector_is_authorization=False,
            auto_release_allowed=False,
            containment={
                "containment_ref": None,
                "trigger": "none",
                "executed": False,
                "release_authorized": False,
            },
            resolution_reason=None,
            dismissal_authorized_by=None,
            action_failed_reason=None,
            failed_responsible_actor=None,
            revision=0,
            fencing_token=fencing_token,
        )
        return self._insert(uow, case_id, record)

    @staticmethod
    def _check_evidence(evidence_refs: list[dict]) -> None:
        if not evidence_refs:
            raise SecurityCaseRejected("case needs authorized evidence refs")
        for ev in evidence_refs:
            if not isinstance(ev, dict) or not ev.get("ref"):
                raise SecurityCaseRejected("evidence must be an ObjectRef")
            if {"body", "content", "secret"} & set(ev):
                raise SecurityCaseRejected(
                    "evidence is referenced, never inline body/secret",
                )

    def _require(self, case_id: str) -> dict:
        record = self._get(case_id)
        if record is None:
            raise KeyError(f"SecurityEventCase {case_id} not found in scope")
        return record

    def _mutate(
        self,
        uow: InMemoryUnitOfWork,
        case_id: str,
        *,
        expected_revision: int,
        fencing_token: int,
        mutate: Callable[[dict], None],
    ) -> dict:
        record = self._require(case_id)
        if fencing_token != record["fencing_token"]:
            raise FencingConflict(f"{case_id}: stale fencing token")
        if expected_revision != record["revision"]:
            raise FencingConflict(f"{case_id}: revision CAS mismatch")
        new = dict(record)
        new["updated_at"] = _now()
        new["revision"] = record["revision"] + 1
        mutate(new)
        uow.stage(
            lambda: self._store.put(self._scope, self.entity, case_id, new),
        )
        return new

    def triage(
        self,
        uow: InMemoryUnitOfWork,
        case_id: str,
        *,
        assigned_to: str,
        classification: str,
        severity: str,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        record = self._require(case_id)
        if (
            record["detector"] == "inspector_agent"
            and classification == "fact"
        ):
            raise SecurityCaseRejected(
                "inspector conclusion is inference, never fact",
            )

        def mutate(new: dict) -> None:
            new["assigned_to"] = assigned_to
            new["classification"] = classification
            new["severity"] = severity

        return self._transition(
            uow,
            case_id,
            "triage",
            "TRIAGED",
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def contain(
        self,
        uow: InMemoryUnitOfWork,
        case_id: str,
        *,
        containment_ref: str,
        trigger: str,
        disposition_actor_ref: str,
        investigator_ref: str,
        expected_revision: int,
        fencing_token: int,
        record_audit: Callable[[InMemoryUnitOfWork], None] | None = None,
    ) -> dict:
        record = self._require(case_id)
        if trigger not in _CONTAINMENT_TRIGGERS:
            raise SecurityCaseRejected(
                "containment only by approved rule or authorized manual act",
            )
        if not containment_ref:
            raise SecurityCaseRejected("CONTAINED needs a containment_ref")
        if disposition_actor_ref == investigator_ref:
            raise SecurityCaseRejected(
                "disposition actor must differ from investigator",
            )
        if not record["disposition_capability"]:
            raise SecurityCaseRejected("disposition capability required")

        def mutate(new: dict) -> None:
            new["disposition_actor_ref"] = disposition_actor_ref
            new["containment"] = {
                "containment_ref": containment_ref,
                "trigger": trigger,
                "executed": True,
                "release_authorized": False,
            }

        result = self._transition(
            uow,
            case_id,
            "containment_executed",
            "CONTAINED",
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )
        # Audit commits in the SAME UoW; a failed audit rolls back containment.
        if record_audit is not None:
            record_audit(uow)
        return result

    def containment_failed(
        self,
        uow: InMemoryUnitOfWork,
        case_id: str,
        *,
        reason: str,
        responsible_actor: str,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        if not reason or not responsible_actor:
            raise SecurityCaseRejected(
                "ACTION_FAILED needs reason + responsible actor",
            )

        def mutate(new: dict) -> None:
            new["action_failed_reason"] = reason
            new["failed_responsible_actor"] = responsible_actor
            new["containment"] = dict(new["containment"])
            new["containment"]["executed"] = False

        return self._transition(
            uow,
            case_id,
            "containment_failed",
            "ACTION_FAILED",
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def resolve(
        self,
        uow: InMemoryUnitOfWork,
        case_id: str,
        *,
        resolution_reason: str,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        record = self._require(case_id)
        if not resolution_reason:
            raise SecurityCaseRejected("RESOLVED needs a resolution reason")
        if not record["evidence_refs"]:
            raise SecurityCaseRejected("RESOLVED needs evidence refs")

        def mutate(new: dict) -> None:
            new["resolution_reason"] = resolution_reason

        return self._transition(
            uow,
            case_id,
            "resolution",
            "RESOLVED",
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def dismiss(
        self,
        uow: InMemoryUnitOfWork,
        case_id: str,
        *,
        resolution_reason: str,
        dismissal_authorized_by: str,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        if not resolution_reason:
            raise SecurityCaseRejected("DISMISSED needs a resolution reason")
        if not dismissal_authorized_by:
            raise SecurityCaseRejected(
                "false-positive dismissal needs authorization",
            )

        def mutate(new: dict) -> None:
            new["resolution_reason"] = resolution_reason
            new["dismissal_authorized_by"] = dismissal_authorized_by

        return self._transition(
            uow,
            case_id,
            "dismiss",
            "DISMISSED",
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def authorize_release(
        self,
        uow: InMemoryUnitOfWork,
        case_id: str,
        *,
        authorized_by: str,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        # auto_release_allowed is fixed false: release is manual-reviewed only.
        if not authorized_by:
            raise SecurityCaseRejected(
                "isolation release needs manual review; auto release barred",
            )
        record = self._require(case_id)
        if record["state"] != "CONTAINED":
            raise SecurityCaseRejected("release applies to a contained case")

        def mutate(new: dict) -> None:
            new["containment"] = dict(new["containment"])
            new["containment"]["release_authorized"] = True

        return self._mutate(
            uow,
            case_id,
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def correlate_late_event(
        self,
        uow: InMemoryUnitOfWork,
        case_id: str,
        *,
        event_id: str,
        source_cursor: str,
        expected_revision: int,
        fencing_token: int,
    ) -> dict:
        # Late events correlate to the existing case, never dropped.
        def mutate(new: dict) -> None:
            if event_id not in new["source_event_ids"]:
                new["source_event_ids"] = [*new["source_event_ids"], event_id]
            new["source_cursor"] = source_cursor

        return self._mutate(
            uow,
            case_id,
            expected_revision=expected_revision,
            fencing_token=fencing_token,
            mutate=mutate,
        )

    def get_case(self, case_id: str) -> dict | None:
        return self._get(case_id)

    def list_cases(self) -> list[dict]:
        return self._list()
