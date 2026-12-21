# -*- coding: utf-8 -*-
"""SEC08 — controlled Inspector analysis records (M7, infra-independent).

The InspectorAgent is a restricted security-analysis agent, never an
authorization authority (security spec §2.3/§9, M0-E AnalysisRecord):

* purpose is frozen ``security_analysis`` funded by an INDEPENDENT
  security_analysis reservation — never the business task reservation;
* ``counts_toward_business_completion`` / ``triggers_learning`` stay false;
* findings distinguish RULE_FACT / MODEL_SPECULATION / HUMAN_CONCLUSION;
  model speculation (even high confidence) is never a fact proof and
  conclusions must cite original evidence refs, never model prose;
* every non-NONE proposal is a SUGGESTION routed to authorized human
  review — the inspector never freezes/unfreezes/compensates itself;
* UNKNOWN/TIMEOUT enters reconciliation under independent minimal
  authorization with usage_ref=null (never zero usage, never blind retry).

Evidence is DATA only: prompt injection inside evidence summaries cannot
approve anything (delegated to :mod:`.poisoning`). Every mutation STAGES
into the caller's :class:`InMemoryUnitOfWork`; no DB driver is imported.
"""

from __future__ import annotations

from ..assets._schema import schema_errors
from ..contracts.errors import ContractError
from ..contracts.uow import InMemoryUnitOfWork
from ..identity.stores import ScopeViolation
from ..repositories.base import MemoryStore, new_record
from ..skills.definition import DefinitionValidation

SECURITY_ANALYSIS = "security_analysis"

RULE_FACT = "RULE_FACT"
MODEL_SPECULATION = "MODEL_SPECULATION"
HUMAN_CONCLUSION = "HUMAN_CONCLUSION"

_RECORD = "AnalysisRecord"
_CASE_PROPOSAL = "CaseProposal"
_RECONCILIATION = "AnalysisReconciliation"

_CLASSIFICATIONS = frozenset(
    {RULE_FACT, MODEL_SPECULATION, HUMAN_CONCLUSION},
)
_SUGGESTIONS = frozenset(
    {
        "RECONCILE_SUGGESTION",
        "COMPENSATE_SUGGESTION",
        "CONTAINMENT_SUGGESTION",
        "CASE_OPEN",
    },
)
_DIRECT_DISPOSITIONS = frozenset(
    {
        "FREEZE",
        "UNFREEZE",
        "COMPENSATE",
        "CONTAINMENT",
        "APPROVE",
        "EXECUTE",
    },
)
_UNKNOWN_RESULTS = frozenset({"UNKNOWN", "TIMEOUT"})


class InspectorRejected(ContractError):
    code = "inspector_rejected"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def _scope_key(scope: dict) -> tuple:
    return (
        scope.get("deployment_id"),
        scope.get("tenant_id"),
        scope.get("workspace_id"),
    )


def guard_reservation_purpose(
    reservation_ref: str,
    reservation_purposes: dict,
) -> None:
    """The funding reservation must be an INDEPENDENT security budget."""
    purpose = reservation_purposes.get(reservation_ref)
    if purpose is None:
        raise InspectorRejected("unknown_reservation")
    if purpose != SECURITY_ANALYSIS:
        raise InspectorRejected("business_budget_forbidden")


def guard_disposition(proposal: dict) -> None:
    """The inspector proposes; it never approves or executes disposition.

    Auto-containment is only possible through a pre-approved deterministic
    runbook with limited actions; the inspector itself never contains.
    """
    if proposal.get("requires_human_review") is not True:
        raise InspectorRejected("inspector_never_disposes")
    action = proposal.get("action")
    if action in _DIRECT_DISPOSITIONS or proposal.get("execute_directly"):
        raise InspectorRejected("inspector_never_disposes")
    if action != "NONE" and action not in _SUGGESTIONS:
        raise InspectorRejected("invalid_proposal_action")
    if action in _SUGGESTIONS and not proposal.get("target_ref"):
        raise InspectorRejected("suggestion_requires_target")
    if action == "CONTAINMENT_SUGGESTION" and not proposal.get(
        "approved_runbook_ref",
    ):
        raise InspectorRejected("containment_requires_runbook")


def guard_finding_promotion(
    finding: dict,
    target_classification: str,
    *,
    basis_ref: str | None = None,
) -> None:
    """Confidence alone never upgrades MODEL_SPECULATION to a fact.

    Promotion needs an independent basis: original rule evidence refs or
    an authorized human review conclusion reference — never model prose.
    """
    if target_classification not in _CLASSIFICATIONS:
        raise InspectorRejected("invalid_classification")
    if (
        finding.get("classification") == MODEL_SPECULATION
        and target_classification in {RULE_FACT, HUMAN_CONCLUSION}
        and not basis_ref
    ):
        raise InspectorRejected("speculation_not_proof")


def guard_reconciliation(
    result: str,
    *,
    authorization_ref: str | None = None,
    replay: bool = False,
) -> None:
    """UNKNOWN/TIMEOUT reconciliation: minimal authorization, no replay."""
    if result not in _UNKNOWN_RESULTS:
        raise InspectorRejected("not_unknown_result")
    if replay:
        raise InspectorRejected("blind_retry_forbidden")
    if not authorization_ref:
        raise InspectorRejected("reconciliation_unauthorized")


def _guard_frozen_fields(
    record: dict,
    reservation_purposes: dict | None,
) -> None:
    if record.get("purpose") != SECURITY_ANALYSIS:
        raise InspectorRejected("purpose_not_security_analysis")
    if record.get("counts_toward_business_completion") is not False:
        raise InspectorRejected("counts_business_forbidden")
    if record.get("triggers_learning") is not False:
        raise InspectorRejected("learning_trigger_forbidden")
    if reservation_purposes is not None:
        guard_reservation_purpose(
            record["reservation_ref"],
            reservation_purposes,
        )
    if (
        record.get("result") in _UNKNOWN_RESULTS
        and record.get("usage_ref") is not None
    ):
        raise InspectorRejected("unknown_usage_protocol")


def _guard_findings(findings: list) -> None:
    for finding in findings:
        classification = finding.get("classification")
        if classification not in _CLASSIFICATIONS:
            raise InspectorRejected("invalid_classification")
        if classification in {RULE_FACT, HUMAN_CONCLUSION} and not finding.get(
            "evidence_refs",
        ):
            raise InspectorRejected("conclusion_without_evidence")
    if findings and all(
        f.get("classification") == MODEL_SPECULATION
        and not f.get("evidence_refs")
        for f in findings
    ):
        raise InspectorRejected("speculation_not_proof")
    # Evidence is DATA only: injection inside a summary cannot approve.
    # Local import keeps SEC09 -> SEC08 error reuse acyclic.
    from .poisoning import detect_poisoning

    for finding in findings:
        codes = detect_poisoning(finding.get("summary", ""))
        if "evidence_prompt_injection" in codes:
            raise InspectorRejected("evidence_prompt_injection")


def validate_analysis_record(
    record: dict,
    *,
    reservation_purposes: dict | None = None,
) -> DefinitionValidation:
    """Validate schema + service invariants; never mutate the input."""
    errors = schema_errors("AnalysisRecord", record)
    if errors:
        return _reject("schema_invalid", errors)
    try:
        _guard_frozen_fields(record, reservation_purposes)
        _guard_findings(record.get("findings", []))
        guard_disposition(record.get("proposal", {}))
    except InspectorRejected as exc:
        return _reject(exc.reason)
    return DefinitionValidation("VALID")


class AnalysisRegistry:
    """Scope-bound analysis records + human-review routing. No disposal."""

    def __init__(self, store: MemoryStore, scope: dict) -> None:
        self._store = store
        self._scope = dict(scope)

    @property
    def scope(self) -> dict:
        return dict(self._scope)

    def _guard_scope(self, record: dict) -> None:
        if _scope_key(record.get("scope", {})) != _scope_key(self._scope):
            raise ScopeViolation(
                "analysis scope does not match acting registry",
            )

    def record(
        self,
        uow: InMemoryUnitOfWork,
        analysis: dict,
        *,
        reservation_purposes: dict | None = None,
    ) -> dict:
        validation = validate_analysis_record(
            analysis,
            reservation_purposes=reservation_purposes,
        )
        if not validation.valid:
            raise InspectorRejected(validation.reason or "invalid")
        self._guard_scope(analysis)
        rid = analysis["analysis_id"]
        existing = self._store.get(self._scope, _RECORD, rid)
        if existing is not None:
            if existing != analysis:
                raise InspectorRejected("immutable_analysis_conflict")
            return existing
        stored = dict(analysis)
        uow.stage(
            lambda: self._store.put(self._scope, _RECORD, rid, stored),
        )
        return dict(stored)

    def get(self, analysis_id: str) -> dict | None:
        return self._store.get(self._scope, _RECORD, analysis_id)

    def _get_required(self, analysis_id: str) -> dict:
        record = self.get(analysis_id)
        if record is None:
            raise InspectorRejected("unknown_analysis")
        return record

    def route_to_human_review(
        self,
        uow: InMemoryUnitOfWork,
        analysis_id: str,
    ) -> dict:
        """Stage a case proposal for authorized humans; never auto-dispose."""
        record = self._get_required(analysis_id)
        proposal = dict(record["proposal"])
        guard_disposition(proposal)
        if proposal["action"] == "NONE":
            raise InspectorRejected("nothing_to_route")
        case_proposal = new_record(
            _CASE_PROPOSAL,
            self._scope,
            "PENDING_HUMAN_REVIEW",
            analysis_id=analysis_id,
            proposal=proposal,
            requires_human_review=True,
            disposed=False,
        )
        uow.stage(
            lambda: self._store.put(
                self._scope,
                _CASE_PROPOSAL,
                analysis_id,
                case_proposal,
            ),
        )
        return dict(case_proposal)

    def get_case_proposal(self, analysis_id: str) -> dict | None:
        return self._store.get(self._scope, _CASE_PROPOSAL, analysis_id)

    def mark_unknown(
        self,
        uow: InMemoryUnitOfWork,
        analysis_id: str,
    ) -> dict:
        """UNKNOWN follows the missing-usage protocol: null, never zero."""
        record = self._get_required(analysis_id)
        new = dict(record)
        new["result"] = "UNKNOWN"
        new["usage_ref"] = None
        uow.stage(
            lambda: self._store.put(self._scope, _RECORD, analysis_id, new),
        )
        return new

    def reconcile(
        self,
        uow: InMemoryUnitOfWork,
        analysis_id: str,
        *,
        authorization_ref: str | None = None,
        replay: bool = False,
    ) -> dict:
        """Stage reconciliation under independent minimal authorization."""
        record = self._get_required(analysis_id)
        guard_reconciliation(
            record["result"],
            authorization_ref=authorization_ref,
            replay=replay,
        )
        plan = new_record(
            _RECONCILIATION,
            self._scope,
            "RECONCILIATION_PENDING",
            analysis_id=analysis_id,
            authorization_ref=authorization_ref,
            usage_protocol="UNKNOWN",
            auto_replay=False,
        )
        uow.stage(
            lambda: self._store.put(
                self._scope,
                _RECONCILIATION,
                analysis_id,
                plan,
            ),
        )
        return dict(plan)

    def get_reconciliation(self, analysis_id: str) -> dict | None:
        return self._store.get(self._scope, _RECONCILIATION, analysis_id)
