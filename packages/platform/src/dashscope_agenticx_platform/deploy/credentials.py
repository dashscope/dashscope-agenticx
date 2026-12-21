# -*- coding: utf-8 -*-
"""A03 — RAM/STS/KMS/RRSA credential adapter contract guards (M9).

Aliyun credential policy over plain dicts (plan §17 A03, security spec):

* NO long-term full-permission key — a static long-lived AK with a full
  policy is rejected; short-lived scoped STS/RRSA credentials with an expiry
  and a minimal policy are the reference mode;
* secrets never live in images or logs — inline material is rejected and any
  artifact/log copy is redacted before it can be written;
* tenant authorization mapping — a credential is bound to its scope and
  cross-tenant use is denied;
* independent recovery authority — trust material rotates per generation and
  an old generation can never revive.

Pure contract logic; no real RAM/STS/KMS call is made (infra-deferred).
"""

from __future__ import annotations

import json

from ..assets.contribution import redact, scan_sensitive
from ..identity.stores import ScopeViolation
from ..repositories.base import _now
from .manifest import DeployRejected

_MODES = ("ram", "sts", "kms", "rrsa")
_SECRET_CODES = ("api_key", "aliyun_ak", "aws_ak", "private_key", "password")


def _scope_key(scope: dict) -> tuple:
    return (
        scope.get("deployment_id"),
        scope.get("tenant_id"),
        scope.get("workspace_id"),
    )


def _full_permission(policy: dict) -> bool:
    if policy.get("full_permission"):
        return True
    return "*" in policy.get("actions", []) and "*" in policy.get(
        "resources",
        [],
    )


def guard_credential(
    credential: dict,
    *,
    acting_scope: dict | None = None,
    now: str | None = None,
) -> None:
    """Raise :class:`DeployRejected` on the first failing credential gate.

    ``now`` (RFC3339 UTC) makes expiry checks deterministic in tests; the
    default is the current UTC time. Cross-scope use raises ScopeViolation.
    """
    mode = credential.get("mode")
    if mode not in _MODES:
        raise DeployRejected("unsupported_credential_mode")
    if credential.get("inline_material"):
        raise DeployRejected("secret_in_artifact")
    findings = scan_sensitive(
        json.dumps(credential, sort_keys=True, default=str),
    )
    if any(code in findings for code in _SECRET_CODES):
        raise DeployRejected("secret_in_artifact")

    policy = credential.get("policy") or {}
    if _full_permission(policy):
        if credential.get("long_term"):
            raise DeployRejected("long_term_full_permission_key")
        raise DeployRejected("policy_not_minimal")

    if mode in ("sts", "rrsa"):
        expires_at = credential.get("expires_at")
        if not expires_at:
            raise DeployRejected("short_lived_credential_requires_expiry")
        # RFC3339 UTC strings compare lexicographically.
        if expires_at <= (now or _now()):
            raise DeployRejected("credential_expired")
    if mode == "kms" and not str(credential.get("secret_ref", "")).startswith(
        "kms://",
    ):
        raise DeployRejected("kms_secret_ref_required")

    scope = credential.get("scope")
    if not scope or not scope.get("tenant_id"):
        raise DeployRejected("credential_scope_required")
    if acting_scope is not None and _scope_key(scope) != _scope_key(
        acting_scope,
    ):
        raise ScopeViolation("credential scope does not match acting scope")


def redact_credential(credential: dict) -> dict:
    """A log-safe copy: detected secrets/internal addresses are redacted and
    the input is never mutated. Never log the raw credential."""
    return json.loads(
        redact(json.dumps(credential, sort_keys=True, default=str)),
    )


def guard_credential_generation(
    credential: dict,
    active_generation: int,
) -> None:
    """A credential is usable only under the ACTIVE independent recovery
    generation; a stale (rolled-back) generation can never revive."""
    generation = credential.get("deployment_recovery_generation")
    if generation is None or generation != active_generation:
        raise DeployRejected("stale_credential_generation")


def guard_trust_rotation(
    previous_generation: int | None,
    new_generation: int,
    *,
    rotation_record_ref: str | None,
    signature_ref: str | None,
) -> None:
    """Trust material rotates per generation: strictly increasing generation
    plus a rotation record and a rotated signature reference (never the key
    itself). ``previous_generation`` is None for first activation."""
    if (
        previous_generation is not None
        and new_generation <= previous_generation
    ):
        raise DeployRejected("generation_not_increasing")
    if not rotation_record_ref:
        raise DeployRejected("rotation_record_required")
    if not signature_ref:
        raise DeployRejected("signature_ref_required")
