# -*- coding: utf-8 -*-
"""A01/F6 — DeliveryManifest validation + immutable artifact binding (M9).

Validates the frozen M0-B DeliveryManifest and the service rules the schema
cannot express (plan §2.3/§3.1, §17 A01):

* an SDK-only ``local_sdk_compat`` install must express enterprise gaps via
  ``capability_denials`` — it never advertises full enterprise mode without a
  reliable task/auth/audit/recovery backend;
* ``reference_full`` delivers the SAME components/services fully — never a
  second Agent Loop or a second source of truth;
* host-replaceable ports are reused only after same-contract verification;
* calling an optional vendor dependency under authorization does NOT mean
  model data leaves the customer domain;
* F6: a deployment starts from immutable pre-release artifacts — image,
  package, schema and config digests are bound and pinned (sha256), and any
  install/upgrade/recovery verifies against them.

Pure logic over frozen JSON; no cloud resource, container or DB driver.
"""

from __future__ import annotations

import re

from ..contracts.errors import ContractError
from ..skills.definition import DefinitionValidation
from ._schema import deploy_schema_errors

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ENTERPRISE_SERVICES = ("task", "auth", "audit", "recovery")
_ARTIFACT_KINDS = ("image", "package", "schema", "config")


class DeployRejected(ContractError):
    """A deployment/delivery/recovery/credential/capacity gate failed."""

    code = "deploy_rejected"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def validate_delivery_manifest(manifest: dict) -> DefinitionValidation:
    """Schema + service-rule validation; never mutates the input."""
    errors = deploy_schema_errors("DeliveryManifest", manifest, "M0-B")
    if errors:
        return _reject("schema_invalid", errors)

    profile = manifest["profile"]
    denied = {d["capability"] for d in manifest["capability_denials"]}
    if profile == "local_sdk_compat":
        # Enterprise claims need a reliable backend; without one the gap must
        # be denied explicitly instead of advertising full mode.
        for service in _ENTERPRISE_SERVICES:
            if (
                service in manifest["required_services"]
                and f"enterprise_{service}" not in denied
            ):
                return _reject("enterprise_claim_without_backend")
    if profile == "reference_full":
        missing = set(_ENTERPRISE_SERVICES) - set(
            manifest["required_services"],
        )
        if missing:
            return _reject("reference_full_missing_service")

    refs = [c["component_ref"] for c in manifest["required_components"]]
    if len(refs) != len(set(refs)):
        return _reject("duplicate_component")
    if len([r for r in refs if "agent-loop" in r]) > 1:
        return _reject("second_agent_loop")

    if not manifest["artifact_digests"]:
        return _reject("artifact_digests_required")
    return DefinitionValidation("VALID")


def guard_host_replaceable_ports(manifest: dict, verifications: dict) -> None:
    """A host port (SSO/audit/storage/domain API) is reused only after it
    passed verification under the SAME contract (verified flag + ref)."""
    for port in manifest.get("host_replaceable_ports", []):
        record = verifications.get(port) or {}
        if not record.get("verified") or not record.get("contract_ref"):
            raise DeployRejected("host_port_not_verified")


def guard_vendor_call(
    manifest: dict,
    vendor: str,
    *,
    authorized: bool,
    model_data_leaves_customer_domain: bool = False,
) -> None:
    """Calling an optional vendor under authorization is permitted, but it
    never implies model data leaving the customer domain."""
    if vendor not in manifest.get("optional_vendor_dependencies", []):
        raise DeployRejected("vendor_not_declared")
    if not authorized:
        raise DeployRejected("vendor_call_unauthorized")
    if model_data_leaves_customer_domain:
        raise DeployRejected("model_data_left_customer_domain")


def bind_artifacts(manifest: dict, digests: dict) -> dict:
    """F6: bind immutable image/package/schema/config digests onto a copy of
    the manifest. Every digest must be a pinned sha256 ContentDigest."""
    if set(_ARTIFACT_KINDS) - set(digests):
        raise DeployRejected("artifact_digest_missing")
    for digest in digests.values():
        if not isinstance(digest, str) or not _DIGEST_RE.match(digest):
            raise DeployRejected("artifact_digest_not_pinned")
    bound = dict(manifest)
    bound["artifact_digests"] = dict(digests)
    if deploy_schema_errors("DeliveryManifest", bound, "M0-B"):
        raise DeployRejected("schema_invalid")
    return bound


def verify_artifact_digest(expected: str, actual: str) -> bool:
    """Install/upgrade/recovery verification: a mismatch is rejected, never
    silently accepted; unpinned inputs are rejected as well."""
    if not _DIGEST_RE.match(expected) or not _DIGEST_RE.match(actual):
        raise DeployRejected("artifact_digest_not_pinned")
    if expected != actual:
        raise DeployRejected("artifact_digest_mismatch")
    return True
