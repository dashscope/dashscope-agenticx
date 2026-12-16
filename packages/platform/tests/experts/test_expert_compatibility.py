# -*- coding: utf-8 -*-
"""E06 compatibility matrix: old SDK experts run in legacy mode; new
capability packs require a minimum Runtime; unknown/older versions are not
assumed applicable."""

from __future__ import annotations

from dashscope_agenticx_platform.experts import (
    check_compatibility,
    minimum_runtime,
)

_COMPAT = {
    "runtime_version_range": ">=1.1.0,<2.0.0",
    "python_range": ">=3.10,<3.14",
}


def test_legacy_expert_without_range_still_runs():
    result = check_compatibility(None, "1.0.2", "3.13.3")
    assert result.compatible
    assert result.legacy


def test_new_pack_compatible_on_required_runtime():
    result = check_compatibility(_COMPAT, "1.1.0", "3.13.3")
    assert result.compatible
    assert not result.legacy


def test_new_pack_below_minimum_runtime_rejected():
    result = check_compatibility(_COMPAT, "1.0.2", "3.13.3")
    assert not result.compatible
    assert result.reason == "runtime_below_minimum"


def test_incompatible_python_rejected():
    result = check_compatibility(_COMPAT, "1.1.0", "3.9.0")
    assert not result.compatible
    assert result.reason == "python_incompatible"


def test_incomplete_compatibility_rejected():
    result = check_compatibility({"runtime_version_range": ">=1.1.0"}, "1.1.0")
    assert not result.compatible
    assert result.reason == "incomplete_compatibility"


def test_invalid_range_fail_closed():
    result = check_compatibility(
        {"runtime_version_range": "not-a-range", "python_range": ">=3.10"},
        "1.1.0",
        "3.13.3",
    )
    assert not result.compatible
    assert result.reason == "invalid_range"


def test_minimum_runtime_declared():
    assert minimum_runtime(_COMPAT) == ">=1.1.0,<2.0.0"
    assert minimum_runtime(None) is None
