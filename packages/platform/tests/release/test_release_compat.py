# -*- coding: utf-8 -*-
"""R02 compatibility harness tests (M10, infra-independent)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import hashlib
import json

import pytest

from dashscope_agenticx_platform.release.build_matrix import (
    ReleaseRejected,
    repo_root,
)
from dashscope_agenticx_platform.release.compat import (
    GOLDEN_FILES,
    check_live_dependency_isolation,
    check_old_config,
    dependency_isolation_report,
    expert_minimum_runtime,
    golden_surface_digests,
    guard_dependency_isolation,
    guard_downgrade,
    guard_sdk_golden,
)

_NEW_PACK = {
    "runtime_version_range": ">=1.1,<2",
    "python_range": ">=3.11",
}


def digest_for(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


def test_legacy_old_config_still_runnable():
    result = check_old_config(None, "1.0.2", "3.14.0")
    assert result.compatible
    assert result.legacy
    assert expert_minimum_runtime(None) is None


def test_new_pack_compatible_above_minimum():
    result = check_old_config(_NEW_PACK, "1.1.0", "3.14.0")
    assert result.compatible
    assert not result.legacy
    assert expert_minimum_runtime(_NEW_PACK) == ">=1.1,<2"


def test_new_pack_below_minimum_rejected():
    result = check_old_config(_NEW_PACK, "1.0.2", "3.14.0")
    assert not result.compatible
    assert result.reason == "runtime_below_minimum"


def test_incomplete_compatibility_fails_closed():
    result = check_old_config(
        {"runtime_version_range": ">=1.1,<2"},
        "1.1.0",
        "3.14.0",
    )
    assert not result.compatible
    assert result.reason == "incomplete_compatibility"


def test_invalid_range_fails_closed():
    result = check_old_config(
        {"runtime_version_range": "not-a-range", "python_range": ">=3.11"},
        "1.1.0",
        "3.14.0",
    )
    assert not result.compatible
    assert result.reason == "invalid_range"


def test_python_incompatible_rejected():
    result = check_old_config(_NEW_PACK, "1.1.0", "3.10.0")
    assert not result.compatible
    assert result.reason == "python_incompatible"


def test_downgrade_guard_rejects_higher_requirement():
    config = {"runtime_version_range": ">=1.2,<2"}
    with pytest.raises(ReleaseRejected) as exc:
        guard_downgrade(config, "1.1.0")
    assert exc.value.reason == "runtime_below_minimum"


def test_downgrade_guard_accepts_satisfied_range():
    guard_downgrade({"runtime_version_range": ">=1.0,<2"}, "1.0.2")


def test_downgrade_guard_legacy_config_runnable():
    guard_downgrade({}, "1.0.2")


def test_downgrade_guard_invalid_range_rejected():
    with pytest.raises(ReleaseRejected) as exc:
        guard_downgrade({"runtime_version_range": "???"}, "1.0.2")
    assert exc.value.reason == "invalid_range"


def test_golden_surface_digests_present_and_pinned():
    digests = golden_surface_digests()
    assert set(digests) == set(GOLDEN_FILES)
    for value in digests.values():
        assert value.startswith("sha256:")
        assert len(value) == len("sha256:") + 64


def test_golden_digests_are_canonical_and_read_only():
    before = {
        name: (repo_root() / "tests" / "golden" / name).read_bytes()
        for name in GOLDEN_FILES
    }
    first = golden_surface_digests()
    second = golden_surface_digests()
    assert first == second
    for name in GOLDEN_FILES:
        path = repo_root() / "tests" / "golden" / name
        assert path.read_bytes() == before[name]
        payload = json.loads(path.read_text(encoding="utf-8"))
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        expected = "sha256:" + hashlib.sha256(raw.encode()).hexdigest()
        assert first[name] == expected


def test_guard_sdk_golden_accepts_matching_digests():
    guard_sdk_golden(golden_surface_digests())


def test_guard_sdk_golden_rejects_drift():
    expected = golden_surface_digests()
    expected["sdk_surface.json"] = digest_for("tampered")
    with pytest.raises(ReleaseRejected) as exc:
        guard_sdk_golden(expected)
    assert exc.value.reason == "sdk_golden_drift"


def test_guard_sdk_golden_rejects_unpinned_expected():
    with pytest.raises(ReleaseRejected) as exc:
        guard_sdk_golden({"sdk_surface.json": "latest"})
    assert exc.value.reason == "golden_digest_not_pinned"


def test_guard_sdk_golden_requires_every_golden_file():
    expected = golden_surface_digests()
    del expected["cli_commands.json"]
    with pytest.raises(ReleaseRejected) as exc:
        guard_sdk_golden(expected)
    assert exc.value.reason == "golden_digest_not_pinned"


def test_dependency_isolation_live_core_base_is_clean():
    report = check_live_dependency_isolation()
    assert report["isolated"]
    assert not report["leaked"]
    assert "fastapi" in report["platform_infra_declared"]
    assert "httpx" in report["core_base"]


def test_dependency_isolation_detects_leak():
    core = ["httpx>=0.27", "fastapi>=0.115,<1"]
    platform = ["fastapi>=0.115,<1", "sqlalchemy[asyncio]>=2.0.30,<2.1"]
    report = dependency_isolation_report(core, platform)
    assert report["leaked"] == ["fastapi"]
    assert not report["isolated"]
    with pytest.raises(ReleaseRejected) as exc:
        guard_dependency_isolation(core, platform)
    assert exc.value.reason == "platform_dep_in_core_base"


def test_dependency_isolation_shared_httpx_is_not_leakage():
    core = ["httpx>=0.27", "packaging>=23.0"]
    platform = ["httpx>=0.27", "uvicorn[standard]>=0.30,<1"]
    report = dependency_isolation_report(core, platform)
    assert report["isolated"]
    guard_dependency_isolation(core, platform)
