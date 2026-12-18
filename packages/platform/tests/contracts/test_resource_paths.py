# -*- coding: utf-8 -*-
"""Single resolution point for the frozen contracts registry.

The registry stays outside the import package; these guards pin the resolution
order (override -> packaged copy -> in-tree), the completeness check, the
start-up-only choice and the fail-closed behaviour, and keep every other
module from re-deriving the path.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from dashscope_agenticx_platform.contracts import paths
from dashscope_agenticx_platform.contracts.paths import (
    ContractsResourceMissing,
    contracts_dir,
)

PLATFORM = Path(__file__).resolve().parents[2]
IN_TREE = PLATFORM / "contracts"
SRC = PLATFORM / "src" / "dashscope_agenticx_platform"


@pytest.fixture(autouse=True)
def _fresh_resolution():
    """The resolver decides once per process; every test starts undecided."""
    contracts_dir.cache_clear()
    yield
    contracts_dir.cache_clear()


def test_default_resolves_the_in_tree_registry(monkeypatch):
    monkeypatch.delenv("AGENTICX_CONTRACTS_DIR", raising=False)
    assert contracts_dir() == IN_TREE


def test_env_override_wins(monkeypatch, tmp_path):
    target = tmp_path / "contracts"
    shutil.copytree(IN_TREE, target)
    monkeypatch.setenv("AGENTICX_CONTRACTS_DIR", str(target))
    assert contracts_dir() == target


def test_env_override_that_is_missing_is_fatal(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTICX_CONTRACTS_DIR", str(tmp_path / "absent"))
    with pytest.raises(ContractsResourceMissing):
        contracts_dir()


def test_env_override_that_is_incomplete_never_falls_back(
    monkeypatch,
    tmp_path,
):
    empty = tmp_path / "contracts"
    empty.mkdir()
    monkeypatch.setenv("AGENTICX_CONTRACTS_DIR", str(empty))
    with pytest.raises(ContractsResourceMissing) as exc:
        contracts_dir()
    assert str(empty) in str(exc.value)
    assert "manifest.json" in str(exc.value)


def test_packaged_copy_is_preferred_over_the_checkout(monkeypatch, tmp_path):
    packaged = tmp_path / "packaged"
    shutil.copytree(IN_TREE, packaged)
    monkeypatch.delenv("AGENTICX_CONTRACTS_DIR", raising=False)
    monkeypatch.setattr(paths, "_PACKAGED", packaged)
    assert contracts_dir() == packaged


def test_incomplete_packaged_copy_is_fatal_not_a_fallback(
    monkeypatch,
    tmp_path,
):
    packaged = tmp_path / "packaged"
    packaged.mkdir()
    monkeypatch.delenv("AGENTICX_CONTRACTS_DIR", raising=False)
    monkeypatch.setattr(paths, "_PACKAGED", packaged)
    with pytest.raises(ContractsResourceMissing):
        contracts_dir()


def test_nothing_resolvable_is_fatal(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTICX_CONTRACTS_DIR", raising=False)
    monkeypatch.setattr(paths, "_PACKAGED", tmp_path / "packaged")
    monkeypatch.setattr(paths, "_IN_TREE", tmp_path / "in-tree")
    with pytest.raises(ContractsResourceMissing):
        contracts_dir()


def test_the_choice_is_made_once_per_process(monkeypatch, tmp_path):
    other = tmp_path / "contracts"
    shutil.copytree(IN_TREE, other)
    monkeypatch.delenv("AGENTICX_CONTRACTS_DIR", raising=False)
    first = contracts_dir()
    monkeypatch.setenv("AGENTICX_CONTRACTS_DIR", str(other))
    assert contracts_dir() is first


def test_only_the_resolver_derives_the_registry_path():
    offenders = sorted(
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if path.name != "paths.py"
        and any(
            "parents[3]" in line and "contracts" in line
            for line in path.read_text(encoding="utf-8").splitlines()
        )
    )
    assert offenders == []
