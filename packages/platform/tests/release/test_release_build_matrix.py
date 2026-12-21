# -*- coding: utf-8 -*-
"""R01 build/interface matrix tests (M10, infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib
import tomllib

import pytest

from dashscope_agenticx_platform.release.build_matrix import (
    REQUIRED_COMPONENTS,
    ReleaseRejected,
    build_matrix,
    guard_install_from_artifact,
    guard_interface_matrix,
    interface_matrix,
    is_pinned_digest,
    repo_root,
)


def digest_for(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


def test_repo_root_path_index_is_correct():
    root = repo_root()
    data = tomllib.loads(
        (root / "pyproject.toml").read_text(encoding="utf-8"),
    )
    assert data["project"]["name"] == "dashscope-agenticx"
    assert (root / "packages" / "platform" / "pyproject.toml").is_file()


def test_pinned_digest_shape():
    assert is_pinned_digest(digest_for("x"))
    assert not is_pinned_digest("sha256:abc")
    assert not is_pinned_digest("sha256:" + "A" * 64)
    assert not is_pinned_digest("md5:" + "0" * 64)
    assert not is_pinned_digest(None)
    assert not is_pinned_digest(123)


def test_build_matrix_ready(make_build_manifest):
    report = build_matrix(make_build_manifest())
    assert report["ready"]
    assert not report["issues"]
    assert set(report["components"]) == set(REQUIRED_COMPONENTS)
    assert report["components"]["core"]["version"] == "1.1.0"


def test_build_matrix_missing_component(make_build_manifest):
    components = [c for c in make_build_manifest() if c["component"] != "web"]
    report = build_matrix(components)
    assert not report["ready"]
    assert {
        "component": "web",
        "code": "component_missing",
    } in report["issues"]


def test_build_matrix_editable_install_issue(make_build_manifest):
    components = make_build_manifest(
        platform={"install_source": "editable"},
    )
    report = build_matrix(components)
    assert not report["ready"]
    assert {
        "component": "platform",
        "code": "editable_install_forbidden",
    } in report["issues"]


def test_build_matrix_unpinned_digest_issue(make_build_manifest):
    components = make_build_manifest(core={"artifact_digest": "sha256:abc"})
    report = build_matrix(components)
    assert not report["ready"]
    assert {
        "component": "core",
        "code": "artifact_digest_not_pinned",
    } in report["issues"]


def test_build_matrix_unknown_and_duplicate_component(make_build_manifest):
    components = make_build_manifest()
    components.append({"component": "rogue"})
    components.append(dict(components[0]))
    report = build_matrix(components)
    codes = {i["code"] for i in report["issues"]}
    assert "unknown_component" in codes
    assert "duplicate_component" in codes
    assert not report["ready"]


def test_guard_install_from_artifact_accepts_built(make_build_manifest):
    for component in make_build_manifest():
        guard_install_from_artifact(component)


def test_guard_install_rejects_editable(make_build_manifest):
    component = make_build_manifest()[0]
    component["install_source"] = "editable"
    with pytest.raises(ReleaseRejected) as exc:
        guard_install_from_artifact(component)
    assert exc.value.reason == "editable_install_forbidden"
    assert exc.value.code == "release_rejected"


def test_guard_install_rejects_unknown_source(make_build_manifest):
    component = make_build_manifest()[0]
    component["install_source"] = "git_checkout"
    with pytest.raises(ReleaseRejected) as exc:
        guard_install_from_artifact(component)
    assert exc.value.reason == "unknown_install_source"


def test_guard_install_requires_artifact_ref(make_build_manifest):
    component = make_build_manifest()[0]
    component["artifact_ref"] = ""
    with pytest.raises(ReleaseRejected) as exc:
        guard_install_from_artifact(component)
    assert exc.value.reason == "artifact_ref_missing"


def test_guard_install_requires_pinned_digest(make_build_manifest):
    component = make_build_manifest()[0]
    component["artifact_digest"] = None
    with pytest.raises(ReleaseRejected) as exc:
        guard_install_from_artifact(component)
    assert exc.value.reason == "artifact_digest_not_pinned"


def test_interface_matrix_identical_is_compatible(make_interfaces):
    baseline = make_interfaces()
    report = interface_matrix(baseline, make_interfaces())
    assert report["compatible"]
    assert not report["findings"]
    assert not report["added"]


def test_interface_matrix_detects_signature_drift(make_interfaces):
    baseline = make_interfaces()
    candidate = make_interfaces()
    candidate[0]["signature_digest"] = digest_for("changed")
    report = interface_matrix(baseline, candidate)
    assert not report["compatible"]
    assert report["findings"][0]["code"] == "interface_drift"
    assert report["findings"][0]["interface"] == "sdk.run_once"


def test_interface_matrix_removed_interface_is_breaking(make_interfaces):
    baseline = make_interfaces()
    report = interface_matrix(baseline, baseline[:1])
    assert not report["compatible"]
    assert report["findings"][0]["code"] == "interface_removed"


def test_interface_matrix_rename_is_breaking(make_interfaces):
    baseline = make_interfaces()
    candidate = make_interfaces()
    candidate[0]["id"] = "sdk.run_once_v2"
    report = interface_matrix(baseline, candidate)
    codes = {f["code"] for f in report["findings"]}
    assert codes == {"interface_removed"}
    assert report["added"] == [
        {"interface": "sdk.run_once_v2", "version": "1.0.2"},
    ]


def test_interface_matrix_additive_is_compatible(make_interfaces):
    baseline = make_interfaces()
    candidate = make_interfaces() + make_interfaces("sdk.new_api")
    report = interface_matrix(baseline, candidate)
    assert report["compatible"]
    assert len(report["added"]) == 1


def test_interface_matrix_version_bump_is_not_drift(make_interfaces):
    baseline = make_interfaces()
    candidate = make_interfaces()
    candidate[0]["version"] = "1.1.0"
    candidate[0]["signature_digest"] = digest_for("new-version")
    report = interface_matrix(baseline, candidate)
    codes = {f["code"] for f in report["findings"]}
    assert codes == {"interface_removed"}


def test_interface_matrix_unpinned_signature_is_breaking(make_interfaces):
    baseline = make_interfaces()
    baseline[0]["signature_digest"] = "latest"
    report = interface_matrix(baseline, baseline)
    assert not report["compatible"]
    assert report["findings"][0]["code"] == "interface_digest_not_pinned"


def test_interface_matrix_duplicate_is_breaking(make_interfaces):
    baseline = make_interfaces()
    report = interface_matrix(baseline + baseline, baseline)
    assert not report["compatible"]
    assert report["findings"][0]["code"] == "duplicate_interface"


def test_guard_interface_matrix_raises_on_drift(make_interfaces):
    baseline = make_interfaces()
    candidate = make_interfaces()
    candidate[1]["signature_digest"] = digest_for("drifted")
    with pytest.raises(ReleaseRejected) as exc:
        guard_interface_matrix(baseline, candidate)
    assert exc.value.reason == "interface_drift"


def test_guard_interface_matrix_passes_clean_surface(make_interfaces):
    guard_interface_matrix(make_interfaces(), make_interfaces())
