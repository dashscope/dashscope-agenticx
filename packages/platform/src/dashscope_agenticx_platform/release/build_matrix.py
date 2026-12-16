# -*- coding: utf-8 -*-
"""R01 — Core/Platform/Web/Experts build & interface matrix (M10 prep).

Release candidates install from BUILT artifacts, never from an editable
checkout (plan §18 R01): every component pins an artifact ref + a sha256
ContentDigest, and ``install_source`` must be ``built_artifact``. The
interface matrix detects breaking drift the same way the M8 contract
snapshot guard does: same interface id+version with a changed signature
digest => ``interface_drift``; a removed/renamed public interface is
breaking. Pure logic over manifests; no real build/install is executed
(infra-dependent, deferred).
"""

from __future__ import annotations

import re
from pathlib import Path

from ..contracts.errors import ContractError

# release/ -> dashscope_agenticx_platform -> src -> platform -> packages
# -> repo root.
_REPO_ROOT = Path(__file__).resolve().parents[5]
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

REQUIRED_COMPONENTS = ("core", "platform", "web", "experts")
INSTALL_SOURCES = ("built_artifact", "editable")


class ReleaseRejected(ContractError):
    """A release-readiness gate failed (fail-closed, non-sensitive reason)."""

    code = "release_rejected"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def repo_root() -> Path:
    """The monorepo root, resolved from this module's location."""
    return _REPO_ROOT


def is_pinned_digest(value: object) -> bool:
    """True only for a pinned sha256 ContentDigest (sha256: + 64 hex)."""
    return isinstance(value, str) and bool(_DIGEST_RE.match(value))


def guard_install_from_artifact(component: dict) -> None:
    """A release candidate installs from a pinned built artifact only."""
    source = component.get("install_source")
    if source == "editable":
        raise ReleaseRejected("editable_install_forbidden")
    if source not in INSTALL_SOURCES:
        raise ReleaseRejected("unknown_install_source")
    if not component.get("artifact_ref"):
        raise ReleaseRejected("artifact_ref_missing")
    if not is_pinned_digest(component.get("artifact_digest")):
        raise ReleaseRejected("artifact_digest_not_pinned")


def build_matrix(components: list[dict]) -> dict:
    """Build the R01 component matrix; report issues without mutating.

    Every required component (Core/Platform/Web/Experts) must appear once
    and pass the install-from-artifact guard. ``ready`` is True only when
    the matrix is complete and every artifact is pinned + built.
    """
    entries: dict[str, dict] = {}
    issues: list[dict] = []
    for component in components:
        name = component.get("component")
        if name not in REQUIRED_COMPONENTS:
            issues.append(
                {"component": name, "code": "unknown_component"},
            )
            continue
        if name in entries:
            issues.append({"component": name, "code": "duplicate_component"})
            continue
        entries[name] = {
            "version": component.get("version"),
            "artifact_ref": component.get("artifact_ref"),
            "artifact_digest": component.get("artifact_digest"),
            "install_source": component.get("install_source"),
        }
        try:
            guard_install_from_artifact(component)
        except ReleaseRejected as exc:
            issues.append({"component": name, "code": exc.reason})
    for name in REQUIRED_COMPONENTS:
        if name not in entries:
            issues.append({"component": name, "code": "component_missing"})
    return {
        "components": entries,
        "issues": issues,
        "ready": not issues,
    }


def _interface_key(interface: dict) -> tuple:
    return (interface.get("id"), interface.get("version"))


def interface_matrix(baseline: list[dict], candidate: list[dict]) -> dict:
    """Detect breaking interface drift between two frozen surfaces.

    Same id+version with a changed signature digest => ``interface_drift``;
    a baseline interface absent from the candidate (removed or renamed) =>
    ``interface_removed``. New interfaces are additive, never breaking.
    """
    findings: list[dict] = []
    base_map: dict[tuple, dict] = {}
    for interface in baseline:
        key = _interface_key(interface)
        if key in base_map:
            findings.append(
                {
                    "code": "duplicate_interface",
                    "interface": key[0],
                    "version": key[1],
                    "breaking": True,
                },
            )
            continue
        base_map[key] = interface
    cand_map: dict[tuple, dict] = {}
    for interface in candidate:
        key = _interface_key(interface)
        if key in cand_map:
            findings.append(
                {
                    "code": "duplicate_interface",
                    "interface": key[0],
                    "version": key[1],
                    "breaking": True,
                },
            )
            continue
        cand_map[key] = interface
    for key, interface in base_map.items():
        digest = interface.get("signature_digest")
        if not is_pinned_digest(digest):
            findings.append(
                {
                    "code": "interface_digest_not_pinned",
                    "interface": key[0],
                    "version": key[1],
                    "breaking": True,
                },
            )
            continue
        other = cand_map.get(key)
        if other is None:
            findings.append(
                {
                    "code": "interface_removed",
                    "interface": key[0],
                    "version": key[1],
                    "breaking": True,
                },
            )
        elif other.get("signature_digest") != digest:
            findings.append(
                {
                    "code": "interface_drift",
                    "interface": key[0],
                    "version": key[1],
                    "breaking": True,
                },
            )
    added = [
        {"interface": key[0], "version": key[1]}
        for key in cand_map
        if key not in base_map
    ]
    return {
        "findings": findings,
        "added": added,
        "compatible": not any(f["breaking"] for f in findings),
    }


def guard_interface_matrix(
    baseline: list[dict],
    candidate: list[dict],
) -> None:
    """Raise on the first breaking interface finding (fail-closed)."""
    report = interface_matrix(baseline, candidate)
    for finding in report["findings"]:
        if finding["breaking"]:
            raise ReleaseRejected(finding["code"])
