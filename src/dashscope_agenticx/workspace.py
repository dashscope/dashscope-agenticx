# -*- coding: utf-8 -*-
"""Explicit workspace and execution-environment injection (M1 / C01-C04).

The 1.0 core froze several directories at import time (``config.WORKSPACE_DIR``
is ``Path.cwd() / ".agenticx"``) and resolved file/shell tool roots against the
process cwd. That makes two explicit run contexts in one process share state.

``WorkspacePaths`` is the single injectable value object for those locations.
When a context is bound via :func:`bind_workspace_paths`, the directory sources
(skills, local memory, audit, checkpoints, hooks) and the file/shell tool root
consult it; when nothing is bound every source falls back to the exact 1.0
default, so legacy callers and the public SDK are unchanged.

This module is import-light (stdlib only) and imports ``config`` lazily inside
the default factory to avoid import cycles.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


@dataclass(frozen=True)
class WorkspacePaths:
    """Immutable directory/execution layout owned by one run context."""

    root: Path
    skills_dir: Path
    memory_dir: Path
    audit_file: Path
    hooks_file: Path
    checkpoint_dir: Path
    tool_root: Path
    temp_dir: Path

    @classmethod
    def from_root(
        cls,
        root: Path | str,
        *,
        tool_root: Path | str | None = None,
    ) -> "WorkspacePaths":
        root = Path(root)
        return cls(
            root=root,
            skills_dir=root / "skills",
            memory_dir=root / "memory",
            audit_file=root / "audit.log",
            hooks_file=root / "hooks.toml",
            checkpoint_dir=root / "checkpoints",
            tool_root=Path(tool_root) if tool_root is not None else Path.cwd(),
            temp_dir=root / "tmp",
        )


_workspace_context: ContextVar[WorkspacePaths | None] = ContextVar(
    "agenticx_workspace_paths",
    default=None,
)


def default_workspace_paths() -> WorkspacePaths:
    """The 1.0 default layout derived from the imported workspace dir."""
    from dashscope_agenticx.config import WORKSPACE_DIR

    return WorkspacePaths.from_root(WORKSPACE_DIR)


def bound_workspace_paths() -> WorkspacePaths | None:
    """Return the explicitly bound paths, or ``None`` for legacy default."""
    return _workspace_context.get()


def current_workspace_paths() -> WorkspacePaths:
    """Bound paths if present, otherwise the legacy default layout."""
    bound = _workspace_context.get()
    return bound if bound is not None else default_workspace_paths()


def effective_tool_root() -> Path:
    """Execution root for file/shell tools: bound tool_root or process cwd."""
    bound = _workspace_context.get()
    if bound is not None:
        return bound.tool_root
    return Path(os.getcwd())


@contextmanager
def bind_workspace_paths(paths: WorkspacePaths) -> Iterator[WorkspacePaths]:
    """Scope an explicit workspace layout to the current context."""
    token = _workspace_context.set(paths)
    try:
        yield paths
    finally:
        _workspace_context.reset(token)
