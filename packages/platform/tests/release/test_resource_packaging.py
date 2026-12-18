# -*- coding: utf-8 -*-
"""Build-time resource copy: byte-identical trees inside the built package.

The copy itself is stdlib-only, so it is verified here without a build
backend. Whether a real wheel contains the trees is a build-environment
acceptance (CI), never claimed by these tests.
"""

from __future__ import annotations

import hashlib
import importlib.util
import tomllib
from pathlib import Path

import pytest

from dashscope_agenticx_platform.contracts import paths
from dashscope_agenticx_platform.contracts.paths import contracts_dir

PLATFORM = Path(__file__).resolve().parents[2]
RESOURCES = Path("dashscope_agenticx_platform") / "_resources"
ASSETS = (
    PLATFORM
    / "src"
    / "dashscope_agenticx_platform"
    / "web"
    / ("preview_assets")
)


@pytest.fixture(autouse=True)
def _fresh_resolution():
    contracts_dir.cache_clear()
    yield
    contracts_dir.cache_clear()


def _builder():
    spec = importlib.util.spec_from_file_location(
        "_resources_build",
        PLATFORM / "_resources_build.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tree(root: Path) -> dict:
    return {
        path.relative_to(root)
        .as_posix(): hashlib.sha256(
            path.read_bytes(),
        )
        .hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def test_copy_is_byte_identical(tmp_path):
    copied = _builder().copy_resources(tmp_path)
    assert [path.name for path in copied] == ["contracts", "migrations"]
    for name in ("contracts", "migrations"):
        assert _tree(tmp_path / RESOURCES / name) == _tree(PLATFORM / name)


def test_copied_layout_is_complete(tmp_path):
    _builder().copy_resources(tmp_path)
    root = tmp_path / RESOURCES
    assert (root / "contracts" / "schemas").is_dir()
    assert (root / "contracts" / "state_machines").is_dir()
    assert (root / "contracts" / "fixtures").is_dir()
    assert (root / "contracts" / "manifest.json").is_file()
    assert (root / "migrations" / "env.py").is_file()
    assert (root / "migrations" / "versions").is_dir()
    assert len(list((root / "migrations").glob("*.sql"))) == 5


def test_resolver_reads_a_copied_registry(monkeypatch, tmp_path):
    _builder().copy_resources(tmp_path)
    packaged = tmp_path / RESOURCES / "contracts"
    monkeypatch.delenv("AGENTICX_CONTRACTS_DIR", raising=False)
    monkeypatch.setattr(paths, "_PACKAGED", packaged)
    assert contracts_dir() == packaged
    assert (
        contracts_dir() / "schemas" / "M0-B" / "TaskKind.schema.json"
    ).is_file()


def test_copy_refuses_a_missing_source_tree(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(FileNotFoundError) as exc:
        _builder().copy_resources(tmp_path / "build", source_root=empty)
    assert "contracts" in str(exc.value)


def test_setup_py_wires_the_copy_into_build_py():
    text = (PLATFORM / "setup.py").read_text(encoding="utf-8")
    assert 'cmdclass={"build_py": build_py}' in text
    assert "copy_resources(self.build_lib)" in text


def test_manifest_includes_the_resource_trees():
    lines = (PLATFORM / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
    assert "recursive-include contracts *" in lines
    assert "recursive-include migrations *" in lines


def test_manifest_ships_what_setup_py_imports():
    """An sdist must rebuild the wheel: ``setup.py`` loads the helper by
    path, and setuptools only puts it in the sdist when MANIFEST.in says so."""
    lines = (PLATFORM / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
    assert "include _resources_build.py" in lines
    assert "include setup.py" in lines


def test_every_preview_asset_is_declared_as_package_data():
    """A web asset the wheel drops is a 404 in a clean install; the globs in
    pyproject must cover every file that is actually shipped."""
    pyproject = tomllib.loads(
        (PLATFORM / "pyproject.toml").read_text(encoding="utf-8"),
    )
    globs = pyproject["tool"]["setuptools"]["package-data"][
        "dashscope_agenticx_platform.web"
    ]
    uncovered = sorted(
        path.name
        for path in ASSETS.iterdir()
        if path.is_file() and not any(path.match(pattern) for pattern in globs)
    )
    assert uncovered == []
