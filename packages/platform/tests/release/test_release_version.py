# -*- coding: utf-8 -*-
"""R05 version-coordination PREP tests (M10, read-only, NO mutation)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.release.build_matrix import (
    ReleaseRejected,
    repo_root,
)
from dashscope_agenticx_platform.release.version import (
    EXPECTED_CORE_VERSION,
    EXPECTED_PLATFORM_VERSION,
    check_build_versions,
    draft_release_notes,
    guard_build_version_consistency,
    guard_premature_bump,
    read_pyproject_versions,
    read_versions,
    version_consistency_report,
)

_VERSION_SOURCES = (
    "src/dashscope_agenticx/_version.py",
    "src/dashscope_agenticx/__init__.py",
    "pyproject.toml",
    "packages/platform/pyproject.toml",
    "packages/platform/src/dashscope_agenticx_platform/__init__.py",
    "scripts/release_check.py",
)


@pytest.fixture
def frozen_sources() -> dict:
    return {
        name: (repo_root() / name).read_bytes() for name in _VERSION_SOURCES
    }


def test_read_versions_live_values():
    versions = read_versions()
    assert versions == {"core": "1.0.2", "platform": "1.1.0.dev0"}
    assert EXPECTED_CORE_VERSION == "1.0.2"
    assert EXPECTED_PLATFORM_VERSION == "1.1.0.dev0"


def test_read_pyproject_versions():
    declared = read_pyproject_versions()
    assert declared["core_dynamic"] is True
    assert (
        declared["core_version_attr"]
        == "dashscope_agenticx._version.__version__"
    )
    assert declared["platform"] == "1.1.0.dev0"


def test_version_consistency_report_live_is_consistent():
    report = version_consistency_report()
    assert report["consistent"]
    assert not report["drift"]
    assert report["core"] == "1.0.2"
    assert report["platform"] == "1.1.0.dev0"
    assert report["release_authorized"] is False
    assert report["mutated"] is False


def test_version_consistency_report_detects_drift():
    report = version_consistency_report(
        core_version="1.1.0",
        platform_version="1.1.0",
    )
    assert not report["consistent"]
    assert "core_version_drift" in report["drift"]
    assert "platform_version_drift" in report["drift"]
    assert "platform_pyproject_drift" in report["drift"]


def test_report_and_reads_never_mutate_sources(frozen_sources):
    read_versions()
    read_pyproject_versions()
    version_consistency_report()
    version_consistency_report(core_version="9.9.9")
    draft_release_notes(["note"])
    with pytest.raises(ReleaseRejected):
        guard_premature_bump({"core": "1.1.0"}, release_authorized=False)
    for name, before in frozen_sources.items():
        assert (repo_root() / name).read_bytes() == before


def test_guard_premature_bump_rejects_unauthorized_freeze():
    with pytest.raises(ReleaseRejected) as exc:
        guard_premature_bump(
            {"core": "1.0.2", "platform": "1.1.0"},
            release_authorized=False,
        )
    assert exc.value.reason == "premature_version_bump"


def test_guard_premature_bump_rejects_core_bump():
    with pytest.raises(ReleaseRejected) as exc:
        guard_premature_bump({"core": "1.1.0"}, release_authorized=False)
    assert exc.value.reason == "premature_version_bump"


def test_guard_no_bump_is_allowed_without_authorization():
    guard_premature_bump(
        {"core": "1.0.2", "platform": "1.1.0.dev0"},
        release_authorized=False,
    )
    guard_premature_bump({}, release_authorized=False)


def test_guard_authorized_bump_validates_only():
    guard_premature_bump(
        {"core": "1.0.2", "platform": "1.1.0"},
        release_authorized=True,
    )
    assert read_versions()["platform"] == "1.1.0.dev0"


def test_guard_premature_bump_rejects_invalid_version():
    with pytest.raises(ReleaseRejected) as exc:
        guard_premature_bump(
            {"platform": "not-a-version"},
            release_authorized=True,
        )
    assert exc.value.reason == "invalid_version"


def test_draft_release_notes_descriptors_are_not_frozen():
    notes = draft_release_notes(["compat harness added"])
    for key in ("changelog", "migration_notes", "deploy_notes"):
        assert notes[key]["status"] == "DRAFT"
        assert notes[key]["frozen"] is False
    assert notes["changelog"]["version"] == "1.1.0.dev0"
    assert notes["changelog"]["core_version"] == "1.0.2"
    assert notes["deploy_notes"]["mode"] == "MAINTENANCE_WINDOW"
    assert notes["release_authorized"] is False
    assert not notes["sensitive_findings"]


def test_draft_release_notes_redacts_sensitive_entries():
    secret = "api_key=sk-" + "a" * 24
    notes = draft_release_notes([f"rotate {secret} before release"])
    assert notes["sensitive_findings"] == ["api_key"]
    assert "sk-" not in notes["changelog"]["entries"][0]
    assert "[REDACTED]" in notes["changelog"]["entries"][0]


def test_build_version_consistency_guard():
    components = {"core": "1.0.2", "platform": "1.1.0.dev0"}
    expected = {"core": "1.0.2", "platform": "1.1.0.dev0"}
    guard_build_version_consistency(components, expected)
    assert check_build_versions(components, expected).valid
    with pytest.raises(ReleaseRejected) as exc:
        guard_build_version_consistency(
            {"core": "1.0.2", "platform": "1.0.9"},
            expected,
        )
    assert exc.value.reason == "build_version_mismatch"
    validation = check_build_versions(
        {"core": "1.0.2", "platform": "1.0.9"},
        expected,
    )
    assert not validation.valid
    assert validation.errors == ("platform",)
