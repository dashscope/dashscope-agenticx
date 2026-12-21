# -*- coding: utf-8 -*-
"""M1 / §9 exit gate: two explicit run contexts in one process must not share
registry/session/config/memory/tool-root/credentials, and the unbound legacy
default must be unchanged (C03/C04/C05)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dashscope_agenticx import workspace
from dashscope_agenticx.audit import (
    AuditLogger,
    bind_audit_logger,
    get_audit_logger,
)
from dashscope_agenticx.platforms.local.memory import _workspace_memory_dir
from dashscope_agenticx.skills.manager import (
    SkillManager,
    bind_skill_manager,
    get_skill_manager,
)
from dashscope_agenticx.skills.store import get_skills_dir
from dashscope_agenticx.tools.checkpoint import _checkpoint_dir
from dashscope_agenticx.tools.filesystem import (
    delete_directory,
    delete_file,
    move_file,
)
from dashscope_agenticx.utils.paths import (
    validate_mutation_path,
    validate_write_path,
)
from dashscope_agenticx.utils.secret_store import _backend, bind_secret_backend


class _RecordingBackend:
    def __init__(self, tag: str):
        self.tag = tag
        self.store: dict[tuple[str, str], str] = {}

    def set_password(self, service, account, secret):
        self.store[(service, account)] = secret

    def get_password(self, service, account):
        return self.store.get((service, account))

    def delete_password(self, service, account):
        self.store.pop((service, account), None)


def test_unbound_default_matches_legacy():
    from dashscope_agenticx import config
    from dashscope_agenticx.skills import store

    assert workspace.bound_workspace_paths() is None
    assert get_skills_dir() == store.WORKSPACE_DIR / "skills"
    assert _workspace_memory_dir() == config.WORKSPACE_DIR / "memory"
    assert _checkpoint_dir() == config.WORKSPACE_DIR / "checkpoints"
    assert workspace.effective_tool_root() == Path.cwd()


def test_two_contexts_do_not_share_directories(tmp_path):
    a = workspace.WorkspacePaths.from_root(
        tmp_path / "a",
        tool_root=tmp_path / "a",
    )
    b = workspace.WorkspacePaths.from_root(
        tmp_path / "b",
        tool_root=tmp_path / "b",
    )
    with workspace.bind_workspace_paths(a):
        assert get_skills_dir() == a.skills_dir
        assert _workspace_memory_dir() == a.memory_dir
        assert _checkpoint_dir() == a.checkpoint_dir
        assert workspace.effective_tool_root() == a.tool_root
        with workspace.bind_workspace_paths(b):
            assert get_skills_dir() == b.skills_dir
            assert _workspace_memory_dir() == b.memory_dir
            assert _checkpoint_dir() == b.checkpoint_dir
            assert workspace.effective_tool_root() == b.tool_root
        assert get_skills_dir() == a.skills_dir
    assert workspace.bound_workspace_paths() is None


def test_write_confinement_follows_bound_tool_root(tmp_path):
    # Both workspaces live under the shared system temp dir; a bound context
    # must still refuse the other one's paths.
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    a = workspace.WorkspacePaths.from_root(root_a, tool_root=root_a)
    b = workspace.WorkspacePaths.from_root(root_b, tool_root=root_b)
    with workspace.bind_workspace_paths(a):
        assert validate_write_path(str(root_a / "ok.txt"))
        with pytest.raises(ValueError):
            validate_write_path(str(root_b / "leak.txt"))
    with workspace.bind_workspace_paths(b):
        assert validate_write_path(str(root_b / "ok.txt"))
        with pytest.raises(ValueError):
            validate_write_path(str(root_a / "leak.txt"))


def test_bound_context_refuses_the_shared_system_temp_dir(tmp_path):
    import tempfile

    root = tmp_path / "root"
    root.mkdir()
    paths = workspace.WorkspacePaths.from_root(root, tool_root=root)
    with workspace.bind_workspace_paths(paths):
        assert validate_write_path(str(paths.temp_dir / "scratch.txt"))
        with pytest.raises(ValueError):
            validate_write_path(
                str(Path(tempfile.gettempdir()) / "leak.txt"),
            )


def test_mutation_confinement_follows_bound_tool_root(tmp_path):
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    a = workspace.WorkspacePaths.from_root(root_a, tool_root=root_a)
    b = workspace.WorkspacePaths.from_root(root_b, tool_root=root_b)
    with workspace.bind_workspace_paths(a):
        assert validate_mutation_path(str(root_a / "ok.txt"))
        with pytest.raises(ValueError):
            validate_mutation_path(str(root_b / "leak.txt"))
    with workspace.bind_workspace_paths(b):
        assert validate_mutation_path(str(root_b / "ok.txt"))
        with pytest.raises(ValueError):
            validate_mutation_path(str(root_a / "leak.txt"))
    # Unbound keeps the prompt-behind behaviour: no confinement, only the
    # sensitive-name guard.
    assert validate_mutation_path(str(root_b / "leak.txt"))


def test_bound_context_refuses_mutating_the_shared_system_temp_dir(tmp_path):
    import tempfile

    root = tmp_path / "root"
    root.mkdir()
    paths = workspace.WorkspacePaths.from_root(root, tool_root=root)
    with workspace.bind_workspace_paths(paths):
        assert validate_mutation_path(str(paths.temp_dir / "scratch.txt"))
        with pytest.raises(ValueError):
            validate_mutation_path(
                str(Path(tempfile.gettempdir()) / "leak.txt"),
            )


def test_bound_tools_refuse_to_delete_or_move_across_workspaces(tmp_path):
    """A bound context may not delete or relocate another context's files."""
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    a = workspace.WorkspacePaths.from_root(root_a, tool_root=root_a)
    victim_file = root_b / "leak.txt"
    victim_file.write_text("other context")
    victim_dir = root_b / "tree"
    victim_dir.mkdir()
    (victim_dir / "keep.txt").write_text("other context")

    with workspace.bind_workspace_paths(a):
        assert delete_file(str(victim_file)).startswith("Error:")
        assert delete_directory(str(victim_dir)).startswith("Error:")
        assert move_file(
            str(victim_file),
            str(root_a / "stolen.txt"),
        ).startswith("Error:")
        own = root_a / "own.txt"
        own.write_text("mine")
        assert delete_file(str(own)).startswith("Deleted")

    assert victim_file.read_text() == "other context"
    assert (victim_dir / "keep.txt").read_text() == "other context"
    assert not (root_a / "stolen.txt").exists()
    assert not own.exists()


def test_relative_paths_resolve_against_bound_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    paths = workspace.WorkspacePaths.from_root(root, tool_root=root)
    from dashscope_agenticx.utils.paths import validate_path

    with workspace.bind_workspace_paths(paths):
        resolved = validate_path("note.txt")
        assert Path(resolved) == (root / "note.txt").resolve()
    # Unbound: legacy behavior returns the expanded path as given.
    assert validate_path("note.txt") == "note.txt"


def test_audit_logger_isolation(tmp_path):
    la = AuditLogger(path=tmp_path / "a.log")
    lb = AuditLogger(path=tmp_path / "b.log")
    with bind_audit_logger(la):
        assert get_audit_logger() is la
        with bind_audit_logger(lb):
            assert get_audit_logger() is lb
        assert get_audit_logger() is la


def test_secret_backend_isolation():
    ba = _RecordingBackend("a")
    bb = _RecordingBackend("b")
    with bind_secret_backend(ba):
        assert _backend() is ba
        with bind_secret_backend(bb):
            assert _backend() is bb
        assert _backend() is ba


def test_skill_manager_isolation():
    ma = SkillManager()
    mb = SkillManager()
    with bind_skill_manager(ma):
        assert get_skill_manager() is ma
        with bind_skill_manager(mb):
            assert get_skill_manager() is mb
        assert get_skill_manager() is ma


def test_runtime_context_uses_explicit_workspace(tmp_path):
    from dashscope_agenticx.config import Config
    from dashscope_agenticx.runtime import RuntimeContext

    paths = workspace.WorkspacePaths.from_root(tmp_path / "ws")
    ctx = RuntimeContext.create(Config(), workspace_paths=paths)
    assert ctx.workspace_paths is paths
    assert ctx.session_manager.workspace_dir == paths.root
    assert ctx.audit_logger is not None
    assert ctx.audit_logger._path == paths.audit_file


def test_runtime_context_legacy_default_unchanged():
    from dashscope_agenticx.config import Config
    from dashscope_agenticx.runtime import RuntimeContext

    ctx = RuntimeContext.create(Config())
    assert ctx.workspace_paths is None
    assert ctx.audit_logger is None
