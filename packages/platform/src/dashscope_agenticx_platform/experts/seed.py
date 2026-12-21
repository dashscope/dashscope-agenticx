# -*- coding: utf-8 -*-
"""E00a — read-only controlled seed resolution (M2, infra-independent).

Resolves a minimal ``ExpertExecutionRef`` against a host-authorizable
controlled seed catalog. The seed payload is fixed by the catalog and is
NOT overridable from the workspace. Resolution is read-only: it never
publishes, never bypasses M6 release authority, and never calls a
model/gateway/business connection.

Rejection is fail-closed: an unknown seed, a digest/artifact mismatch, an
incompatible runtime/python range, or any non-seed / already-rejected ref
yields status REJECTED with a reason code. A resolved seed is still only a
*build* input — "build passes" is not "execution success" (M4-B verifies).
"""

from __future__ import annotations

import json
import platform as _platform
from dataclasses import dataclass, field
from typing import Any

from ..contracts.paths import contracts_dir

_validator_cache: Any = None


def _validator():
    global _validator_cache
    if _validator_cache is None:
        from jsonschema import Draft202012Validator
        from referencing import Registry, Resource

        base = contracts_dir()
        schema = json.loads(
            (
                base / "schemas" / "M0-B" / "ExpertExecutionRef.schema.json"
            ).read_text(encoding="utf-8"),
        )
        common = json.loads(
            (base / "schemas" / "common" / "core.schema.json").read_text(
                encoding="utf-8",
            ),
        )
        registry = Registry().with_resources(
            [
                (schema["$id"], Resource.from_contents(schema)),
                (common["$id"], Resource.from_contents(common)),
            ],
        )
        _validator_cache = Draft202012Validator(schema, registry=registry)
    return _validator_cache


@dataclass(frozen=True)
class SeedDefinition:
    """A fixed, host-authorizable seed. Content is never workspace-supplied."""

    expert_id: str
    expert_version: str
    expert_digest: str
    artifact_ref: dict
    compatibility: dict
    build_ref: str
    system_prompt: str
    allowed_tools: tuple[str, ...] = ()


class ControlledSeedCatalog:
    """The only authority for seed content. Hosts author seeds; workspaces
    cannot add or override them."""

    def __init__(self) -> None:
        self._seeds: dict[tuple[str, str], SeedDefinition] = {}

    def author(self, seed: SeedDefinition) -> None:
        self._seeds[(seed.expert_id, seed.expert_version)] = seed

    def get(
        self,
        expert_id: str,
        expert_version: str,
    ) -> SeedDefinition | None:
        return self._seeds.get((expert_id, expert_version))


def default_reference_catalog() -> ControlledSeedCatalog:
    """The signed-out dev reference seed (matches the M0-B valid fixture)."""
    catalog = ControlledSeedCatalog()
    digest = (
        "sha256:fedcba9876543210fedcba9876543210"
        "fedcba9876543210fedcba9876543210"
    )
    catalog.author(
        SeedDefinition(
            expert_id="expert-seed-crm",
            expert_version="0.1.0",
            expert_digest=digest,
            artifact_ref={
                "ref": "obj://artifacts/expert-seed-crm-0.1.0",
                "digest": digest,
            },
            compatibility={
                "runtime_version_range": ">=1.1.0,<2.0.0",
                "python_range": ">=3.10,<3.14",
            },
            build_ref="build://plans/bp-0001",
            system_prompt="You are the AgenticX seeded CRM reference expert.",
            allowed_tools=("read_note",),
        ),
    )
    return catalog


def execution_ref_errors(ref: dict) -> list[str]:
    """Frozen M0-B schema violations of one ExpertExecutionRef."""
    return [e.message for e in _validator().iter_errors(ref)]


@dataclass(frozen=True)
class ResolutionResult:
    status: str  # RESOLVED | REJECTED
    ref: dict
    reason: str | None = None
    seed: SeedDefinition | None = None
    errors: tuple[str, ...] = field(default_factory=tuple)

    @property
    def resolved(self) -> bool:
        return self.status == "RESOLVED"


def _compatible(
    compatibility: dict,
    runtime_version: str,
    python_version: str,
) -> bool:
    from packaging.specifiers import SpecifierSet

    runtime_ok = SpecifierSet(compatibility["runtime_version_range"]).contains(
        runtime_version,
    )
    python_ok = SpecifierSet(compatibility["python_range"]).contains(
        python_version,
    )
    return runtime_ok and python_ok


class SeedResolver:
    """Read-only controlled seed resolver. No execution, no publication."""

    def __init__(
        self,
        catalog: ControlledSeedCatalog,
        *,
        runtime_version: str = "1.1.0",
        python_version: str | None = None,
    ) -> None:
        self._catalog = catalog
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
        if ref.get("seed") is not True:
            return self._reject(ref, "not_a_controlled_seed")
        if ref.get("status") == "REJECTED":
            return self._reject(ref, "already_rejected")

        seed = self._catalog.get(ref["expert_id"], ref["expert_version"])
        if seed is None:
            return self._reject(ref, "unknown_seed")
        if ref["expert_digest"] != seed.expert_digest:
            return self._reject(ref, "digest_mismatch")
        artifact = ref["artifact_ref"]
        if artifact.get("ref") != seed.artifact_ref.get("ref") or artifact.get(
            "digest",
        ) != seed.artifact_ref.get("digest"):
            return self._reject(ref, "artifact_mismatch")
        if not _compatible(
            seed.compatibility,
            self._runtime_version,
            self._python_version,
        ):
            return self._reject(ref, "incompatible")

        canonical = {
            **ref,
            "expert_digest": seed.expert_digest,
            "artifact_ref": dict(seed.artifact_ref),
            "build_ref": seed.build_ref,
            "status": "RESOLVED",
        }
        return ResolutionResult(status="RESOLVED", ref=canonical, seed=seed)
