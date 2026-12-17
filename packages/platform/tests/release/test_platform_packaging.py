# -*- coding: utf-8 -*-
"""F1 platform packaging-metadata drift guards (infra-free).

Locks in the two safe metadata corrections: runtime contract-validation deps
(jsonschema/referencing) live in ``dependencies`` (not dev-only), and the web
image runs the preview app that serves /healthz on the exposed port instead of
``http.server``. Real wheel build/install/startup stays gated (gap-report).
"""

from __future__ import annotations

import tomllib

from dashscope_agenticx_platform.release.build_matrix import repo_root

_PLATFORM = repo_root() / "packages" / "platform"


def _platform_pyproject() -> dict:
    return tomllib.loads(
        (_PLATFORM / "pyproject.toml").read_text(encoding="utf-8"),
    )


def _dep_names(dependencies: list[str]) -> set[str]:
    names = set()
    for req in dependencies:
        head = req.split("[")[0]
        for sep in (">=", "<=", "==", ">", "<", "~=", "!="):
            head = head.split(sep)[0]
        names.add(head.strip())
    return names


def test_runtime_contract_deps_promoted_from_dev():
    project = _platform_pyproject()["project"]
    runtime = _dep_names(project["dependencies"])
    dev = _dep_names(project["optional-dependencies"]["dev"])
    # assets/deploy/execution/experts/web import these at runtime.
    for name in ("jsonschema", "referencing"):
        assert name in runtime
        assert name not in dev


def test_web_image_runs_preview_app_not_http_server():
    text = (_PLATFORM / "deploy" / "compose" / "Dockerfile.web").read_text(
        encoding="utf-8",
    )
    cmd = next(ln for ln in text.splitlines() if ln.startswith("CMD"))
    assert "http.server" not in cmd
    assert "dashscope_agenticx_platform.web.preview" in cmd
    assert '"3000"' in cmd
