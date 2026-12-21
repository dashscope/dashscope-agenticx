# -*- coding: utf-8 -*-
"""E06 — public Catalog compatibility matrix (M6, infra-independent).

Old SDK experts keep running (legacy compat mode); a new capability pack
declares the minimum Runtime it requires and is NOT assumed applicable on an
unknown or older version (plan §14 E06, Skills spec §3). Ranges are evaluated
with the same specifier semantics as the M2/E00a seed resolver. No execution,
no network.
"""

from __future__ import annotations

import platform as _platform
from dataclasses import dataclass


@dataclass(frozen=True)
class CompatibilityResult:
    compatible: bool
    reason: str | None = None
    legacy: bool = False


def check_compatibility(
    compatibility: dict | None,
    runtime_version: str,
    python_version: str | None = None,
) -> CompatibilityResult:
    """Evaluate declared runtime/python ranges; fail-closed on unknowns."""
    py = python_version or _platform.python_version()
    if not compatibility:
        # Old SDK expert without a declared range: legacy compat mode, still
        # runnable, but never treated as a verified new-capability pack.
        return CompatibilityResult(True, legacy=True)
    runtime_range = compatibility.get("runtime_version_range")
    python_range = compatibility.get("python_range")
    if not runtime_range or not python_range:
        return CompatibilityResult(False, "incomplete_compatibility")
    from packaging.specifiers import InvalidSpecifier, SpecifierSet

    try:
        runtime_ok = SpecifierSet(runtime_range).contains(runtime_version)
        python_ok = SpecifierSet(python_range).contains(py)
    except InvalidSpecifier:
        return CompatibilityResult(False, "invalid_range")
    if not runtime_ok:
        return CompatibilityResult(False, "runtime_below_minimum")
    if not python_ok:
        return CompatibilityResult(False, "python_incompatible")
    return CompatibilityResult(True)


def minimum_runtime(compatibility: dict | None) -> str | None:
    """The declared minimum Runtime for a capability pack (None for legacy)."""
    if not compatibility:
        return None
    return compatibility.get("runtime_version_range")
