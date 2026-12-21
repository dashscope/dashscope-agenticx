# -*- coding: utf-8 -*-
"""Build wiring for the platform distribution (metadata stays in pyproject).

Only the ``build_py`` command is customized: after setuptools has populated the
build tree, the frozen ``contracts/`` and ``migrations/`` trees are copied into
``dashscope_agenticx_platform/_resources/`` so an installed wheel resolves them
without a source checkout. See :mod:`_resources_build`.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py as _build_py

_SPEC = importlib.util.spec_from_file_location(
    "_resources_build",
    Path(__file__).resolve().with_name("_resources_build.py"),
)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError("cannot load _resources_build next to setup.py")
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)


class build_py(_build_py):
    """``build_py`` plus the frozen resource trees."""

    def run(self) -> None:
        super().run()
        _MODULE.copy_resources(self.build_lib)


setup(cmdclass={"build_py": build_py})
