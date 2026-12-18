# -*- coding: utf-8 -*-
"""Build-time copy of the frozen resource trees into the import package.

``contracts/`` and ``migrations/`` are signed-out data trees that live OUTSIDE
``src/dashscope_agenticx_platform/``; a wheel built from ``packages.find
where=["src"]`` therefore does not contain them, and the runtime resolver
(:mod:`dashscope_agenticx_platform.contracts.paths`) would fail in an installed
environment. ``setup.py`` wires :func:`copy_resources` into ``build_py`` so the
wheel carries a byte-identical copy under ``_resources/``.

Deliberately stdlib-only (no setuptools import) so the copy itself is
unit-testable without a build backend; the trees are copied, never moved or
renamed.
"""

from __future__ import annotations

import shutil
from pathlib import Path

RESOURCE_TREES = ("contracts", "migrations")
PACKAGE_DIR = "dashscope_agenticx_platform"
RESOURCES_DIR = "_resources"
_IGNORED = shutil.ignore_patterns("__pycache__", "*.pyc")


def platform_root() -> Path:
    """The ``packages/platform`` directory holding the resource trees."""
    return Path(__file__).resolve().parent


def copy_resources(
    build_lib: Path | str,
    *,
    source_root: Path | None = None,
) -> list[Path]:
    """Copy every resource tree into ``<build_lib>/<package>/_resources/``.

    Returns the copied target directories, in ``RESOURCE_TREES`` order.
    """
    root = source_root if source_root is not None else platform_root()
    target_root = Path(build_lib) / PACKAGE_DIR / RESOURCES_DIR
    copied: list[Path] = []
    for name in RESOURCE_TREES:
        source = root / name
        if not source.is_dir():
            raise FileNotFoundError(f"missing resource tree: {source}")
        target = target_root / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target, ignore=_IGNORED)
        copied.append(target)
    return copied
