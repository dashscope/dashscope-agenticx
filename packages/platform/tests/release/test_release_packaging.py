# -*- coding: utf-8 -*-
"""R03 packaging-metadata / SBOM / coverage-gate tests (M10 prep)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import tomllib

import pytest

from dashscope_agenticx_platform.release.build_matrix import (
    ReleaseRejected,
    repo_root,
)
from dashscope_agenticx_platform.release.packaging import (
    REQUIRED_MANIFEST_INCLUDES,
    REQUIRED_PACKAGE_DATA,
    check_api_surface,
    check_live_packaging,
    check_manifest,
    check_package_data,
    dependency_review,
    generate_sbom,
    guard_coverage_gate,
)


@pytest.fixture
def core_pyproject() -> dict:
    return tomllib.loads(
        (repo_root() / "pyproject.toml").read_text(encoding="utf-8"),
    )


def test_live_package_data_patterns(core_pyproject):
    data = core_pyproject["tool"]["setuptools"]["package-data"]
    assert check_package_data(data).valid
    for pattern in REQUIRED_PACKAGE_DATA:
        assert pattern in data["dashscope_agenticx"]


def test_package_data_missing_pattern_rejected(core_pyproject):
    data = core_pyproject["tool"]["setuptools"]["package-data"]
    broken = {
        "dashscope_agenticx": [
            p
            for p in data["dashscope_agenticx"]
            if p != "bundled_apps/*/.agenticx/*.md"
        ],
    }
    validation = check_package_data(broken)
    assert not validation.valid
    assert validation.reason == "package_data_missing"
    assert "bundled_apps/*/.agenticx/*.md" in validation.errors


def test_package_data_legacy_agenticcli_rejected():
    validation = check_package_data(
        {"dashscope_agenticx": list(REQUIRED_PACKAGE_DATA) + ["*.agenticcli"]},
    )
    assert not validation.valid
    assert validation.reason == "legacy_package_data"


def test_live_api_surface_unchanged(core_pyproject):
    assert check_api_surface(core_pyproject).valid


def test_api_surface_scripts_changed_rejected(core_pyproject):
    broken = dict(core_pyproject)
    broken["project"] = dict(core_pyproject["project"])
    broken["project"]["scripts"] = {"agenticx": "other.cli:main"}
    validation = check_api_surface(broken)
    assert not validation.valid
    assert validation.reason == "scripts_changed"


def test_api_surface_namespace_changed_rejected(core_pyproject):
    broken = dict(core_pyproject)
    broken["project"] = dict(core_pyproject["project"])
    broken["project"]["name"] = "agenticcli"
    validation = check_api_surface(broken)
    assert validation.reason == "namespace_changed"


def test_api_surface_version_source_changed_rejected(core_pyproject):
    broken = dict(core_pyproject)
    broken["tool"] = {"setuptools": {"dynamic": {"version": {"attr": "x"}}}}
    validation = check_api_surface(broken)
    assert validation.reason == "version_source_changed"


def test_live_manifest_directives():
    text = (repo_root() / "MANIFEST.in").read_text(encoding="utf-8")
    assert check_manifest(text).valid
    for name in REQUIRED_MANIFEST_INCLUDES:
        assert f"include {name}" in text.splitlines()


def test_manifest_missing_include_rejected():
    text = "include README.md\nprune md\nprune bench\n"
    validation = check_manifest(text)
    assert not validation.valid
    assert validation.reason == "manifest_include_missing"


def test_manifest_internal_dirs_not_pruned_rejected():
    lines = [f"include {name}" for name in REQUIRED_MANIFEST_INCLUDES]
    validation = check_manifest("\n".join(lines))
    assert validation.reason == "internal_dirs_not_pruned"
    lines.append("prune md")
    lines.append("recursive-include bench *.py")
    validation = check_manifest("\n".join(lines))
    assert validation.reason == "internal_dirs_not_pruned"


def test_live_packaging_all_green():
    assert check_live_packaging().valid


def _fake_repo(tmp_path):
    for name in ("pyproject.toml", "MANIFEST.in"):
        (tmp_path / name).write_text(
            (repo_root() / name).read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    pkg = tmp_path / "src" / "dashscope_agenticx"
    pkg.mkdir(parents=True)
    return pkg


def test_live_packaging_py_typed_missing_rejected(tmp_path):
    _fake_repo(tmp_path)
    validation = check_live_packaging(root=tmp_path)
    assert not validation.valid
    assert validation.reason == "py_typed_missing"


def test_live_packaging_legacy_namespace_rejected(tmp_path):
    pkg = _fake_repo(tmp_path)
    (pkg / "py.typed").write_text("", encoding="utf-8")
    (tmp_path / "src" / "agenticcli").mkdir()
    validation = check_live_packaging(root=tmp_path)
    assert validation.reason == "legacy_namespace_present"


def test_sbom_descriptors_parse_requirements():
    sbom = generate_sbom(
        ["sqlalchemy[asyncio]>=2.0.30,<2.1", "httpx>=0.27", "acme==1.2.3"],
    )
    by_name = {c["name"]: c for c in sbom}
    assert by_name["acme"]["pinned"]
    assert by_name["acme"]["version"] == "1.2.3"
    assert not by_name["httpx"]["pinned"]
    assert by_name["httpx"]["version"] is None
    assert by_name["sqlalchemy"]["extras"] == ["asyncio"]
    assert [c["name"] for c in sbom] == sorted(by_name)


def test_sbom_marker_preserved():
    sbom = generate_sbom(["tomli>=2.0; python_version < '3.11'"])
    assert sbom[0]["marker"] is not None
    assert "python_version" in sbom[0]["marker"]


def test_dependency_review_flags_missing_pins():
    review = dependency_review(["httpx>=0.27", "acme==1.2.3"])
    assert review["missing_pins"] == ["httpx"]
    assert review["review_required"]
    assert review["audit_executed"] is False


def test_dependency_review_all_pinned():
    review = dependency_review(["acme==1.2.3", "other==2.0.0"])
    assert not review["missing_pins"]
    assert not review["review_required"]


def test_coverage_gate_equal_or_higher_allowed():
    guard_coverage_gate(80.0, 80)
    guard_coverage_gate(85.5, 80)


def test_coverage_gate_lowered_rejected():
    with pytest.raises(ReleaseRejected) as exc:
        guard_coverage_gate(79.9, 80)
    assert exc.value.reason == "coverage_gate_lowered"
