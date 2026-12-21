# -*- coding: utf-8 -*-
"""R03 — packaging-metadata checks + SBOM/dependency-review prep (M10).

Read-only assertions over the frozen Core packaging contract: package-data
inclusion (bundled expert profiles, no legacy ``.agenticcli``), API surface
(canonical namespace, ``agenticx`` script, ``py.typed``, dynamic version
source), MANIFEST public-doc inclusion / internal-dir pruning, SBOM
descriptor generation with missing-pin flags, and the coverage ratchet
(never lowered). Real wheel build/install, cross-platform runs and the
supply-chain audit are infra-dependent and deferred — ``audit_executed``
is always False here.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from packaging.requirements import Requirement

from ..skills.definition import DefinitionValidation
from .build_matrix import ReleaseRejected, repo_root

REQUIRED_PACKAGE_DATA = (
    "py.typed",
    "bundled_apps/*/app.toml",
    "bundled_apps/*/.agenticx/*.md",
    "bundled_apps/*/eval.json",
    "bundled_apps/*/acceptance.toml",
)
REQUIRED_MANIFEST_INCLUDES = (
    "README.md",
    "README_zh.md",
    "logo.svg",
    "user-guide.md",
    "user-guide_zh.md",
    "migration-to-1.0.md",
    "CHANGELOG.md",
)
_CANONICAL_SCRIPTS = {"agenticx": "dashscope_agenticx.cli:main"}
_VERSION_ATTR = {"attr": "dashscope_agenticx._version.__version__"}
_LEGACY_NAMESPACES = ("agenticx", "agenticcli", "acli")


def _reject(reason: str, errors=()) -> DefinitionValidation:
    return DefinitionValidation("REJECTED", reason, tuple(errors))


def check_package_data(package_data: dict) -> DefinitionValidation:
    """Required bundled-profile patterns present; no legacy .agenticcli."""
    patterns = package_data.get("dashscope_agenticx", [])
    missing = [p for p in REQUIRED_PACKAGE_DATA if p not in patterns]
    if missing:
        return _reject("package_data_missing", missing)
    if any(".agenticcli" in p for p in patterns):
        return _reject("legacy_package_data")
    return DefinitionValidation("VALID")


def check_api_surface(pyproject: dict) -> DefinitionValidation:
    """Canonical namespace, scripts and dynamic version source unchanged."""
    project = pyproject.get("project", {})
    if project.get("name") != "dashscope-agenticx":
        return _reject("namespace_changed")
    if project.get("scripts") != _CANONICAL_SCRIPTS:
        return _reject("scripts_changed")
    setuptools = pyproject.get("tool", {}).get("setuptools", {})
    if setuptools.get("dynamic", {}).get("version") != _VERSION_ATTR:
        return _reject("version_source_changed")
    return DefinitionValidation("VALID")


def check_manifest(manifest_text: str) -> DefinitionValidation:
    """Public docs included; internal md/bench pruned; no legacy data."""
    lines = manifest_text.splitlines()
    missing = [
        name
        for name in REQUIRED_MANIFEST_INCLUDES
        if f"include {name}" not in lines
    ]
    if missing:
        return _reject("manifest_include_missing", missing)
    if "prune md" not in lines or "prune bench" not in lines:
        return _reject("internal_dirs_not_pruned")
    if any(
        line.startswith(("recursive-include md ", "recursive-include bench "))
        for line in lines
    ):
        return _reject("internal_dirs_not_pruned")
    if any(".agenticcli" in line for line in lines):
        return _reject("legacy_package_data")
    return DefinitionValidation("VALID")


def check_live_packaging(root: Path | None = None) -> DefinitionValidation:
    """Read-only packaging checks over the live repo (never mutates)."""
    base = root or repo_root()
    data = tomllib.loads(
        (base / "pyproject.toml").read_text(encoding="utf-8"),
    )
    validation = check_package_data(
        data.get("tool", {}).get("setuptools", {}).get("package-data", {}),
    )
    if not validation.valid:
        return validation
    validation = check_api_surface(data)
    if not validation.valid:
        return validation
    src = base / "src"
    if not (src / "dashscope_agenticx" / "py.typed").is_file():
        return _reject("py_typed_missing")
    for legacy in _LEGACY_NAMESPACES:
        if (src / legacy).exists():
            return _reject("legacy_namespace_present")
    return check_manifest(
        (base / "MANIFEST.in").read_text(encoding="utf-8"),
    )


def generate_sbom(dependencies: list[str]) -> list[dict]:
    """SBOM descriptors (name/specifier/pin) from requirement strings."""
    components = []
    for value in dependencies:
        req = Requirement(value)
        specifier = str(req.specifier)
        pinned = specifier.startswith("==") and len(req.specifier) == 1
        components.append(
            {
                "name": req.name.lower(),
                "specifier": specifier,
                "version": specifier[2:] if pinned else None,
                "pinned": pinned,
                "extras": sorted(req.extras),
                "marker": str(req.marker) if req.marker else None,
            },
        )
    return sorted(components, key=lambda c: c["name"])


def dependency_review(dependencies: list[str]) -> dict:
    """Dependency-review PREP: flag missing pins; real audit is deferred."""
    components = generate_sbom(dependencies)
    missing_pins = [c["name"] for c in components if not c["pinned"]]
    return {
        "components": components,
        "missing_pins": missing_pins,
        "review_required": bool(missing_pins),
        "audit_executed": False,
    }


def guard_coverage_gate(current: float, baseline: float) -> None:
    """The coverage gate is a ratchet: it may rise, never be lowered."""
    if current < baseline:
        raise ReleaseRejected("coverage_gate_lowered")
