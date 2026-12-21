# -*- coding: utf-8 -*-
"""S02 dependency composition: missing/conflict/cycle/max-depth/digest fail
clearly; resolution is dependencies-first and read-only (#4)."""

# pylint: disable=redefined-outer-name
from __future__ import annotations

import pytest

from dashscope_agenticx_platform.skills import (
    CompositionError,
    resolve_dependencies,
)


def test_linear_closure_dependencies_first(make_skill):
    a = make_skill("a", deps=(("b", "1.0.0"),))
    b = make_skill("b", deps=(("c", "1.0.0"),))
    c = make_skill("c")
    catalog = {("a", "1.0.0"): a, ("b", "1.0.0"): b, ("c", "1.0.0"): c}
    pinned = resolve_dependencies(a, lambda i, v: catalog.get((i, v)))
    assert [p.skill_id for p in pinned] == ["c", "b", "a"]


def test_missing_dependency_rejected(make_skill):
    a = make_skill("a", deps=(("missing", "1.0.0"),))
    with pytest.raises(CompositionError) as exc:
        resolve_dependencies(a, lambda i, v: None)
    assert exc.value.reason == "missing_dependency"


def test_version_conflict_rejected(make_skill):
    # root needs b@1.0.0; b needs c@1.0.0; root also needs c@2.0.0 -> conflict.
    a = make_skill("a", deps=(("b", "1.0.0"), ("c", "2.0.0")))
    b = make_skill("b", deps=(("c", "1.0.0"),))
    c1 = make_skill("c", "1.0.0")
    c2 = make_skill("c", "2.0.0")
    catalog = {
        ("a", "1.0.0"): a,
        ("b", "1.0.0"): b,
        ("c", "1.0.0"): c1,
        ("c", "2.0.0"): c2,
    }
    with pytest.raises(CompositionError) as exc:
        resolve_dependencies(a, lambda i, v: catalog.get((i, v)))
    assert exc.value.reason == "version_conflict"


def test_cycle_rejected(make_skill):
    a = make_skill("a", deps=(("b", "1.0.0"),))
    b = make_skill("b", deps=(("a", "1.0.0"),))
    catalog = {("a", "1.0.0"): a, ("b", "1.0.0"): b}
    with pytest.raises(CompositionError) as exc:
        resolve_dependencies(a, lambda i, v: catalog.get((i, v)))
    assert exc.value.reason == "dependency_cycle"


def test_max_depth_rejected(make_skill):
    a = make_skill("a", deps=(("b", "1.0.0"),))
    b = make_skill("b", deps=(("c", "1.0.0"),))
    c = make_skill("c")
    catalog = {("a", "1.0.0"): a, ("b", "1.0.0"): b, ("c", "1.0.0"): c}
    with pytest.raises(CompositionError) as exc:
        resolve_dependencies(a, lambda i, v: catalog.get((i, v)), max_depth=1)
    assert exc.value.reason == "max_depth_exceeded"


def test_digest_mismatch_rejected(make_skill):
    a = make_skill("a", deps=(("b", "1.0.0"),))
    b = make_skill(
        "b",
        "2.0.0",
    )  # catalog has b@2.0.0, dep pins b@1.0.0 digest
    catalog = {("a", "1.0.0"): a, ("b", "1.0.0"): b}
    with pytest.raises(CompositionError) as exc:
        resolve_dependencies(a, lambda i, v: catalog.get((i, v)))
    assert exc.value.reason == "digest_mismatch"


def test_diamond_dedup(make_skill):
    a = make_skill("a", deps=(("b", "1.0.0"), ("c", "1.0.0")))
    b = make_skill("b", deps=(("d", "1.0.0"),))
    c = make_skill("c", deps=(("d", "1.0.0"),))
    d = make_skill("d")
    catalog = {
        ("a", "1.0.0"): a,
        ("b", "1.0.0"): b,
        ("c", "1.0.0"): c,
        ("d", "1.0.0"): d,
    }
    pinned = resolve_dependencies(a, lambda i, v: catalog.get((i, v)))
    ids = [p.skill_id for p in pinned]
    assert ids.count("d") == 1
    assert ids[-1] == "a"
