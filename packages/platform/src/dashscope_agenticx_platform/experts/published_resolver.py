# -*- coding: utf-8 -*-
"""E03 — published-asset resolution for the submit entry (M6, infra-free).

One resolver seam for TaskRepository.submit: controlled seeds delegate to
the read-only SeedResolver; non-seed refs resolve ONLY against a PUBLISHED
ExpertDefinition in the acting scope. A revoked, unpublished or unknown
version, a digest/artifact mismatch or an incompatible runtime is REJECTED
fail-closed — never silently substituted. Resolution pins the version at
submit time; an in-flight Run's pins are never swapped here.
"""

from __future__ import annotations

import platform as _platform

from packaging.specifiers import SpecifierSet

from .registry import ExpertRegistry
from .seed import (
    ResolutionResult,
    SeedResolver,
    execution_ref_errors,
)


class PublishedAssetResolver:
    """Seed delegation + published-definition resolution. No execution."""

    def __init__(
        self,
        registry: ExpertRegistry,
        seeds: SeedResolver,
        *,
        runtime_version: str = "1.1.0",
        python_version: str | None = None,
    ) -> None:
        self._registry = registry
        self._seeds = seeds
        self._runtime_version = runtime_version
        self._python_version = python_version or _platform.python_version()

    def _reject(self, ref: dict, reason: str, errors=()) -> ResolutionResult:
        return ResolutionResult(
            status="REJECTED",
            ref={**ref, "status": "REJECTED"},
            reason=reason,
            errors=tuple(errors),
        )

    def resolve(self, ref: dict) -> ResolutionResult:
        errors = execution_ref_errors(ref)
        if errors:
            return self._reject(ref, "schema_invalid", errors)
        if ref.get("seed") is True:
            return self._seeds.resolve(ref)
        if ref.get("status") == "REJECTED":
            return self._reject(ref, "already_rejected")
        definition = self._registry.get(
            ref["expert_id"],
            ref["expert_version"],
        )
        if definition is None:
            return self._reject(ref, "unknown_expert")
        if definition["status"] != "PUBLISHED":
            return self._reject(ref, "expert_not_published")
        if ref["expert_digest"] != definition["expert_digest"]:
            return self._reject(ref, "digest_mismatch")
        artifact = ref["artifact_ref"]
        pinned = definition["execution_ref"]["artifact_ref"]
        if artifact.get("ref") != pinned.get("ref") or artifact.get(
            "digest",
        ) != pinned.get("digest"):
            return self._reject(ref, "artifact_mismatch")
        compatibility = definition["compatibility"]
        if not SpecifierSet(compatibility["runtime_version_range"]).contains(
            self._runtime_version,
        ) or not SpecifierSet(compatibility["python_range"]).contains(
            self._python_version,
        ):
            return self._reject(ref, "incompatible")
        canonical = {
            **ref,
            "expert_digest": definition["expert_digest"],
            "artifact_ref": dict(pinned),
            "build_ref": definition["build_ref"],
            "status": "RESOLVED",
        }
        return ResolutionResult(status="RESOLVED", ref=canonical)
