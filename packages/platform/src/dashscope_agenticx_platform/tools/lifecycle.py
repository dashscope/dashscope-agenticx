# -*- coding: utf-8 -*-
"""T07 plugin install/upgrade/health/enable-disable/rollback (M3-B).

Artifact content is immutable (pinned by digest via the M3-A PluginRegistry);
installation/enable/binding states are separate. INSTALLED/ENABLED require a
trust policy + platform review + validation report (independent of signature:
a signature proves provenance, never authorization or behavior safety).
contains_code requires an isolated build artifact; dependency installation
never executes in the control plane; credentials are refs only.

Upgrades pin the new digest and surface permission/network/dependency/schema
capability changes for re-review. In-flight Runs pin the old digest/binding
revision regardless of version_policy; a security revocation explicitly stops
old versions. DISABLED stops new tasks/actions; REVOKED additionally cancels
in-flight work and handles existing side effects (uninstall never pretends
external writes are revoked). Rollback re-enables a prior installed version.

In-memory lifecycle over the M3-A registry; real build/scan pipeline deferred.
"""

from __future__ import annotations

import re

from ..contracts.errors import ContractError
from ..repositories.base import _scope_key
from .registry import PluginRegistry

_PACKAGE_ROOT = re.compile(r"^(?!/)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]+$")
_TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"VALIDATING", "REVOKED"},
    "VALIDATING": {"REVIEW", "REVOKED"},
    "REVIEW": {"INSTALLED", "REVOKED"},
    "INSTALLED": {"ENABLED", "DISABLED", "REVOKED"},
    "ENABLED": {"DISABLED", "REVOKED"},
    "DISABLED": {"ENABLED", "REVOKED"},
    "REVOKED": set(),
}
_INSTALL_REFS = ("trust_policy_ref", "review_ref", "validation_report_ref")


class LifecycleRejected(ContractError):
    code = "lifecycle_rejected"


class CapabilityChangeRequiresReview(ContractError):
    code = "capability_change_requires_review"


class PluginLifecycle:
    """Authoritative plugin installation lifecycle over the registry."""

    def __init__(self, registry: PluginRegistry) -> None:
        self._registry = registry
        self._artifacts: dict[tuple, dict] = {}
        self._run_pins: dict[tuple, dict] = {}

    @staticmethod
    def validate_artifact(artifact: dict) -> None:
        root = artifact["package_root"]
        if not _PACKAGE_ROOT.match(root) or "\\" in root or ":" in root:
            raise LifecycleRejected(
                "package_root must be relative; no traversal/absolute/drive",
            )
        state = artifact["signature_state"]
        support = artifact["signature_support"]
        if state == "verified":
            if support != "supported":
                raise LifecycleRejected(
                    "verified signature must declare supported",
                )
        elif support != "unsupported":
            raise LifecycleRejected(
                "undefined/unsigned/unverified cannot claim supported",
            )
        if artifact["contains_code"] and not artifact.get(
            "build_artifact_ref",
        ):
            raise LifecycleRejected(
                "contains_code requires an isolated build artifact",
            )
        if "credential_value" in artifact or "secret" in artifact:
            raise LifecycleRejected("credentials are refs only, never values")
        if artifact.get("run_dependency_install"):
            raise LifecycleRejected(
                "dependency install never executes in the control plane",
            )

    def contribute(self, scope: dict, artifact: dict) -> dict:
        self.validate_artifact(artifact)
        self._registry.register(
            scope,
            artifact["artifact_id"],
            artifact["version"],
            content=artifact["content"],
            declared_digest=artifact["digest"],
        )
        key = (
            *_scope_key(scope),
            artifact["artifact_id"],
            artifact["version"],
        )
        record = dict(artifact)
        record["scope"] = dict(scope)
        record["installation_state"] = "DRAFT"
        record["requires_rereview"] = False
        self._artifacts[key] = record
        return dict(record)

    def _get(self, scope: dict, artifact_id: str, version: str) -> dict:
        key = (*_scope_key(scope), artifact_id, version)
        record = self._artifacts.get(key)
        if record is None:
            raise LifecycleRejected(f"{artifact_id}@{version} not contributed")
        return record

    def _advance(
        self,
        scope: dict,
        artifact_id: str,
        version: str,
        to: str,
    ) -> dict:
        record = self._get(scope, artifact_id, version)
        current = record["installation_state"]
        if to not in _TRANSITIONS[current]:
            raise LifecycleRejected(f"illegal {current} -> {to}")
        if to in ("INSTALLED", "ENABLED"):
            for ref in _INSTALL_REFS:
                if not record.get(ref):
                    raise LifecycleRejected(f"{to} requires {ref}")
        if to == "ENABLED" and record["requires_rereview"]:
            raise CapabilityChangeRequiresReview(
                "capability changes must be re-reviewed before enable",
            )
        record = dict(record)
        record["installation_state"] = to
        key = (*_scope_key(scope), artifact_id, version)
        self._artifacts[key] = record
        self._registry.advance(scope, artifact_id, version, to)
        return dict(record)

    def submit_validation(
        self,
        scope: dict,
        artifact_id: str,
        version: str,
    ) -> dict:
        return self._advance(scope, artifact_id, version, "VALIDATING")

    def submit_review(
        self,
        scope: dict,
        artifact_id: str,
        version: str,
    ) -> dict:
        return self._advance(scope, artifact_id, version, "REVIEW")

    def install(
        self,
        scope: dict,
        artifact_id: str,
        version: str,
        *,
        trust_policy_ref: str,
        review_ref: str,
        validation_report_ref: dict,
    ) -> dict:
        record = self._get(scope, artifact_id, version)
        record["trust_policy_ref"] = trust_policy_ref
        record["review_ref"] = review_ref
        record["validation_report_ref"] = validation_report_ref
        return self._advance(scope, artifact_id, version, "INSTALLED")

    def enable(self, scope: dict, artifact_id: str, version: str) -> dict:
        return self._advance(scope, artifact_id, version, "ENABLED")

    def disable(self, scope: dict, artifact_id: str, version: str) -> dict:
        return self._advance(scope, artifact_id, version, "DISABLED")

    def revoke(self, scope: dict, artifact_id: str, version: str) -> dict:
        record = self._advance(scope, artifact_id, version, "REVOKED")
        # REVOKED cancels in-flight work; external side effects are handled by
        # compensation, never pretended revoked by uninstalling code.
        record["in_flight_cancelled"] = True
        key = (*_scope_key(scope), artifact_id, version)
        self._artifacts[key] = record
        return dict(record)

    def upgrade(
        self,
        scope: dict,
        artifact_id: str,
        *,
        new_version: str,
        content: str,
        declared_digest: str,
        capability_changes: list[dict],
        base: dict,
    ) -> dict:
        artifact = dict(base)
        artifact["version"] = new_version
        artifact["content"] = content
        artifact["digest"] = declared_digest
        artifact["capability_changes"] = list(capability_changes)
        record = self.contribute(scope, artifact)
        if capability_changes:
            key = (*_scope_key(scope), artifact_id, new_version)
            record["requires_rereview"] = True
            self._artifacts[key] = record
        return dict(record)

    def review_capabilities(
        self,
        scope: dict,
        artifact_id: str,
        version: str,
        *,
        review_ref: str,
    ) -> dict:
        record = self._get(scope, artifact_id, version)
        record = dict(record)
        record["requires_rereview"] = False
        record["review_ref"] = review_ref
        key = (*_scope_key(scope), artifact_id, version)
        self._artifacts[key] = record
        return dict(record)

    def rollback(
        self,
        scope: dict,
        artifact_id: str,
        *,
        from_version: str,
        to_version: str,
    ) -> dict:
        target = self._get(scope, artifact_id, to_version)
        self.disable(scope, artifact_id, from_version)
        if target["installation_state"] == "ENABLED":
            return dict(target)
        return self.enable(scope, artifact_id, to_version)

    def pin_run_version(
        self,
        scope: dict,
        artifact_id: str,
        version: str,
        run_id: str,
    ) -> dict:
        record = self._get(scope, artifact_id, version)
        pin = {
            "run_id": run_id,
            "artifact_id": artifact_id,
            "version": version,
            "digest": record["digest"],
        }
        self._run_pins[(*_scope_key(scope), artifact_id, run_id)] = pin
        return dict(pin)

    def run_pin(self, scope: dict, artifact_id: str, run_id: str) -> dict:
        return dict(self._run_pins[(*_scope_key(scope), artifact_id, run_id)])

    def guard_new_action(
        self,
        scope: dict,
        artifact_id: str,
        version: str,
    ) -> bool:
        record = self._get(scope, artifact_id, version)
        state = record["installation_state"]
        if state in ("DISABLED", "REVOKED"):
            raise LifecycleRejected(f"{state} stops new tasks/actions")
        if state != "ENABLED":
            raise LifecycleRejected("only ENABLED artifacts admit new actions")
        return True

    def health(self, scope: dict, artifact_id: str, version: str) -> dict:
        record = self._get(scope, artifact_id, version)
        state = record["installation_state"]
        return {
            "artifact_id": artifact_id,
            "version": version,
            "installation_state": state,
            "healthy": state in ("INSTALLED", "ENABLED"),
            "requires_rereview": record["requires_rereview"],
        }
