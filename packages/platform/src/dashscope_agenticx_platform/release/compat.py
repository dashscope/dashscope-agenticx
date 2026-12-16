# -*- coding: utf-8 -*-
"""R02 — three-repo compatibility harness (M10 prep, infra-independent).

Old SDK configs/files keep running (legacy compat mode via the frozen
E06 compatibility rules); a new capability pack below its declared minimum
Runtime is rejected, and a downgrade to a config that requires a higher
Runtime than installed is refused. The frozen SDK/CLI golden surface is
READ-ONLY: its canonical digest is computed and compared against the
release manifest's expected digest — never rewritten. Platform infra
dependencies must not leak into the Core base install.

Real three-repo E2E checkouts are infra-dependent and deferred; this module
is the pure compatibility logic + read-only repo assertions.
"""

from __future__ import annotations

import json
import tomllib

from packaging.requirements import Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet

from ..experts.compatibility import (
    CompatibilityResult,
    check_compatibility,
    minimum_runtime,
)
from ..web.dto import content_digest
from .build_matrix import ReleaseRejected, is_pinned_digest, repo_root

GOLDEN_FILES = ("sdk_surface.json", "cli_commands.json")
# Heavy platform infra deps that must NEVER enter the Core base install.
# httpx/packaging are legitimately shared and are not infra leakage.
PLATFORM_INFRA_DEPS = frozenset(
    {
        "fastapi",
        "uvicorn",
        "sqlalchemy",
        "asyncpg",
        "alembic",
        "authlib",
        "pydantic",
        "pydantic-settings",
        "python-multipart",
        "greenlet",
        "cryptography",
    },
)


def check_old_config(
    compatibility: dict | None,
    runtime_version: str,
    python_version: str | None = None,
) -> CompatibilityResult:
    """Old config/file upgrade compatibility (frozen E06 semantics).

    ``None`` => legacy old expert, still runnable; incomplete/invalid
    ranges fail closed; a pack below its minimum => runtime_below_minimum.
    """
    return check_compatibility(compatibility, runtime_version, python_version)


def expert_minimum_runtime(compatibility: dict | None) -> str | None:
    """The explicit minimum Runtime a pack declares (None for legacy)."""
    return minimum_runtime(compatibility)


def guard_downgrade(config: dict, installed_runtime: str) -> None:
    """A downgrade target config must run on the INSTALLED runtime.

    A legacy config without a declared range stays runnable; a config
    requiring a higher runtime than installed is rejected.
    """
    declared = config.get("runtime_version_range")
    if not declared:
        return
    try:
        specifier = SpecifierSet(declared)
    except InvalidSpecifier as exc:
        raise ReleaseRejected("invalid_range") from exc
    if not specifier.contains(installed_runtime):
        raise ReleaseRejected("runtime_below_minimum")


def golden_surface_digests() -> dict:
    """Canonical digests of the FROZEN golden surface files (read-only)."""
    digests: dict[str, str] = {}
    for name in GOLDEN_FILES:
        path = repo_root() / "tests" / "golden" / name
        if not path.is_file():
            raise ReleaseRejected("sdk_golden_missing")
        payload = json.loads(path.read_text(encoding="utf-8"))
        digests[name] = content_digest(payload)
    return digests


def guard_sdk_golden(expected: dict) -> None:
    """The release manifest's expected golden digests must match the live
    frozen surface; a mismatch is drift, never a reason to rewrite golden."""
    actual = golden_surface_digests()
    for name in GOLDEN_FILES:
        pinned = expected.get(name)
        if not is_pinned_digest(pinned):
            raise ReleaseRejected("golden_digest_not_pinned")
        if pinned != actual[name]:
            raise ReleaseRejected("sdk_golden_drift")


def dependency_isolation_report(
    core_base: list[str],
    platform_deps: list[str],
) -> dict:
    """Report platform infra deps leaked into the Core base install."""
    core_names = {Requirement(d).name.lower() for d in core_base}
    platform_names = {Requirement(d).name.lower() for d in platform_deps}
    leaked = sorted(core_names & PLATFORM_INFRA_DEPS)
    return {
        "leaked": leaked,
        "isolated": not leaked,
        "core_base": sorted(core_names),
        "platform_infra_declared": sorted(
            platform_names & PLATFORM_INFRA_DEPS,
        ),
    }


def guard_dependency_isolation(
    core_base: list[str],
    platform_deps: list[str],
) -> None:
    """Reject any platform infra dependency present in the Core base."""
    report = dependency_isolation_report(core_base, platform_deps)
    if not report["isolated"]:
        raise ReleaseRejected("platform_dep_in_core_base")


def check_live_dependency_isolation() -> dict:
    """Read-only isolation check over the live root/platform pyprojects."""
    root = repo_root()
    core = tomllib.loads(
        (root / "pyproject.toml").read_text(encoding="utf-8"),
    )
    platform = tomllib.loads(
        (root / "packages" / "platform" / "pyproject.toml").read_text(
            encoding="utf-8",
        ),
    )
    return dependency_isolation_report(
        core["project"]["dependencies"],
        platform["project"]["dependencies"],
    )
