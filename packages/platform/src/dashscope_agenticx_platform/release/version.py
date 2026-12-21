# -*- coding: utf-8 -*-
"""R05 version coordination, read/report only (M10, NO mutation).

Reads the live Core/platform versions and reports consistency/drift without
changing anything. The in-tree freeze to 1.1.0 (with the coordinated update
of ``scripts/release_check.py`` and the hardcoded version assertions) has
been applied under owner authorization; tagging, publication and the release
candidate remain unauthorized. ``guard_premature_bump`` still rejects any
further version change without that authorization. Changelog/migration/deploy
notes are drafted as DESCRIPTORS (structure, never the frozen artifact), with
sensitive content redacted. This module never writes a version anywhere.
"""

from __future__ import annotations

import tomllib

from packaging.version import InvalidVersion, Version

from ..assets.contribution import redact, scan_sensitive
from ..skills.definition import DefinitionValidation
from .build_matrix import ReleaseRejected, repo_root

EXPECTED_CORE_VERSION = "1.1.0"
EXPECTED_PLATFORM_VERSION = "1.1.0"
_CORE_VERSION_ATTR = "dashscope_agenticx._version.__version__"


def read_versions() -> dict:
    """The live Core/platform versions (read-only, from the modules)."""
    import dashscope_agenticx
    import dashscope_agenticx_platform

    return {
        "core": dashscope_agenticx.__version__,
        "platform": dashscope_agenticx_platform.__version__,
    }


def read_pyproject_versions() -> dict:
    """Version declarations from the live pyprojects (read-only)."""
    root = repo_root()
    core = tomllib.loads(
        (root / "pyproject.toml").read_text(encoding="utf-8"),
    )
    platform = tomllib.loads(
        (root / "packages" / "platform" / "pyproject.toml").read_text(
            encoding="utf-8",
        ),
    )
    return {
        "core_dynamic": "version" in core["project"].get("dynamic", []),
        "core_version_attr": (
            core["tool"]["setuptools"]["dynamic"]["version"]["attr"]
        ),
        "platform": platform["project"]["version"],
    }


def version_consistency_report(
    core_version: str | None = None,
    platform_version: str | None = None,
) -> dict:
    """Report version consistency/drift; NEVER mutates a version source.

    Optional overrides exist for drift simulation in tests; the default
    report reads the live modules and pyprojects.
    """
    live = read_versions()
    core = core_version if core_version is not None else live["core"]
    platform = (
        platform_version if platform_version is not None else live["platform"]
    )
    declared = read_pyproject_versions()
    drift: list[str] = []
    if core != EXPECTED_CORE_VERSION:
        drift.append("core_version_drift")
    if platform != EXPECTED_PLATFORM_VERSION:
        drift.append("platform_version_drift")
    if declared["platform"] != platform:
        drift.append("platform_pyproject_drift")
    if not declared["core_dynamic"] or (
        declared["core_version_attr"] != _CORE_VERSION_ATTR
    ):
        drift.append("core_version_source_drift")
    return {
        "core": core,
        "platform": platform,
        "expected": {
            "core": EXPECTED_CORE_VERSION,
            "platform": EXPECTED_PLATFORM_VERSION,
        },
        "drift": drift,
        "consistent": not drift,
        "release_authorized": False,
        "freeze_stage": "FROZEN_IN_TREE",
        "mutated": False,
    }


def guard_premature_bump(proposed: dict, release_authorized: bool) -> None:
    """Reject a version bump before the formal release authorization.

    Even when authorized this guard only VALIDATES the proposal — the
    actual freeze/write is a release-stage action, never performed here.
    """
    current = read_versions()
    for key in ("core", "platform"):
        value = proposed.get(key, current[key])
        try:
            Version(value)
        except InvalidVersion as exc:
            raise ReleaseRejected("invalid_version") from exc
        if not release_authorized and value != current[key]:
            raise ReleaseRejected("premature_version_bump")


def draft_release_notes(
    changes: list[str],
    core_version: str | None = None,
    platform_version: str | None = None,
) -> dict:
    """Draft changelog/migration/deploy-note DESCRIPTORS (never frozen).

    Entries are redacted and sensitive findings reported as codes only, so
    a draft cannot leak credentials or internal addresses.
    """
    live = read_versions()
    core = core_version if core_version is not None else live["core"]
    platform = (
        platform_version if platform_version is not None else live["platform"]
    )
    entries = [redact(change) for change in changes]
    findings = scan_sensitive("\n".join(changes))
    return {
        "changelog": {
            "version": platform,
            "core_version": core,
            "status": "DRAFT",
            "frozen": False,
            "entries": entries,
        },
        "migration_notes": {
            "from_core": core,
            "to_platform": platform,
            "status": "DRAFT",
            "frozen": False,
            "sections": [
                "old_config_compat",
                "expert_minimum_runtime",
                "rollback_preserves_new_data",
            ],
            "entries": entries,
        },
        "deploy_notes": {
            "status": "DRAFT",
            "frozen": False,
            "mode": "MAINTENANCE_WINDOW",
            "sections": [
                "bounded_window",
                "rpo_rto",
                "human_responsibility",
            ],
            "entries": entries,
        },
        "sensitive_findings": findings,
        "release_authorized": False,
    }


def guard_build_version_consistency(components: dict, expected: dict) -> None:
    """Every built component version must equal the coordinated expectation."""
    for name, version in expected.items():
        if components.get(name) != version:
            raise ReleaseRejected("build_version_mismatch")


def check_build_versions(
    components: dict,
    expected: dict,
) -> DefinitionValidation:
    """Non-raising variant of the build-version consistency check."""
    mismatched = [
        name
        for name, version in expected.items()
        if components.get(name) != version
    ]
    if mismatched:
        return DefinitionValidation(
            "REJECTED",
            "build_version_mismatch",
            tuple(mismatched),
        )
    return DefinitionValidation("VALID")
