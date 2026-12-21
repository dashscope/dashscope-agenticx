# -*- coding: utf-8 -*-
"""S05 — LearningPolicy validation (M7, infra-independent).

Validates a LearningPolicy against the frozen M0-E schema plus the service
rules JSON Schema cannot express (plan §4.7, skills spec §5.2/§6.2):

* the learning budget is a purpose-specific BudgetRef, NEVER the business task
  quota;
* continuous auto-learning always runs LOW (NORMAL is an authorized manual
  batch only — the schema already forces LOW for enabled ROOT_BUSINESS_ONLY);
* learning_scope / publication_scope are never wider than the authorization;
* export_policy AUTHORIZED_ONLY requires an explicit authorization record;
* created_at <= updated_at and revision is monotonic (CAS-verified by caller).

Reuses the frozen :class:`DefinitionValidation` result shape. No model, gateway
or database driver is touched.
"""

from __future__ import annotations

from ..assets._schema import schema_errors
from ..skills.definition import DefinitionValidation
from .admission import LearningRejected

_WIDTH = {"PRIVATE": 0, "WORKSPACE": 1, "TENANT": 2}


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def validate_learning_policy(
    policy: dict,
    *,
    authorization_scope: str | None = None,
    export_authorization_ref: str | None = None,
    business_quota_ref: str | None = None,
) -> DefinitionValidation:
    """Validate schema + semantic invariants; never mutate the input.

    ``authorization_scope`` is the widest publication scope the caller is
    authorized for; ``export_authorization_ref`` cites the export grant;
    ``business_quota_ref`` lets the service reject a learning budget that
    points at the business task quota.
    """
    errors = schema_errors("LearningPolicy", policy)
    if errors:
        return _reject("schema_invalid", errors)

    if policy["created_at"] > policy["updated_at"]:
        return _reject("created_after_updated")

    budget = policy["budget"]
    if business_quota_ref and budget["quota_ref"] == business_quota_ref:
        return _reject("learning_budget_is_business_quota")

    # Continuous auto-learning is always LOW; NORMAL is a manual batch only.
    if policy["enabled"] and policy["priority"] == "NORMAL":
        if policy["source_origin_policy"] == "ROOT_BUSINESS_ONLY":
            return _reject("auto_learning_must_be_low")

    learning_scope = policy["learning_scope"]
    if isinstance(learning_scope, dict):
        if (
            learning_scope["deployment_id"] != policy["scope"]["deployment_id"]
            or learning_scope["tenant_id"] != policy["scope"]["tenant_id"]
        ):
            return _reject("learning_scope_wider_than_scope")

    if authorization_scope is not None:
        if _WIDTH[policy["publication_scope"]] > _WIDTH[authorization_scope]:
            return _reject("publication_scope_exceeds_authorization")

    if policy["export_policy"] == "AUTHORIZED_ONLY":
        if not export_authorization_ref:
            return _reject("export_requires_authorization")

    return DefinitionValidation("VALID")


def require_model_allowed(policy: dict, model_id: str) -> None:
    """An empty allowed_models list means NO model may generate candidates."""
    if (
        not policy["allowed_models"]
        or model_id not in policy["allowed_models"]
    ):
        raise LearningRejected("model_not_allowed")
