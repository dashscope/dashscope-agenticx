# -*- coding: utf-8 -*-
"""E00a build factory: construction-only isolated runtimes per scope.

Proves dual-tenant isolation via the M1 IO-free adapter, rejection of
non-resolved seeds, and the M3-A injection seam that constructs without
executing or calling a model.
"""

# pylint: disable=redefined-outer-name,unused-argument,protected-access
# pylint: disable=use-implicit-booleaness-not-comparison
from __future__ import annotations

import pytest
from dashscope_agenticx_platform.experts import (
    BuildRejected,
    SeedBuildFactory,
    SeedResolver,
    build_plan,
    default_reference_catalog,
)

from dashscope_agenticx.config import Config

DIGEST = (
    "sha256:fedcba9876543210fedcba9876543210"
    "fedcba9876543210fedcba9876543210"
)


def _seed_ref(tenant="t-1", workspace="ws-1", **overrides) -> dict:
    ref = {
        "schema_version": 1,
        "contract_id": "ExpertExecutionRef",
        "scope": {
            "deployment_id": "dep-1",
            "tenant_id": tenant,
            "workspace_id": workspace,
        },
        "expert_id": "expert-seed-crm",
        "expert_version": "0.1.0",
        "expert_digest": DIGEST,
        "artifact_ref": {
            "ref": "obj://artifacts/expert-seed-crm-0.1.0",
            "digest": DIGEST,
        },
        "compatibility": {
            "runtime_version_range": ">=1.1.0,<2.0.0",
            "python_range": ">=3.10,<3.14",
        },
        "build_ref": "build://plans/bp-0001",
        "seed": True,
        "status": "SEEDED",
    }
    ref.update(overrides)
    return ref


class RecordingProvider:
    def __init__(self):
        self.calls = []

    async def chat_stream(self, messages, tools=None, response_format=None):
        self.calls.append(messages)
        yield  # pragma: no cover - never driven in a construction-only test

    async def chat(self, messages, tools=None, response_format=None):
        self.calls.append(messages)
        raise AssertionError("build must not call the model")


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-fake")
    monkeypatch.setenv("AGENTICX_DISABLE_MIGRATION", "1")
    monkeypatch.setenv("AGENTICX_ACCEPTANCE", "0")
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def resolver() -> SeedResolver:
    return SeedResolver(
        default_reference_catalog(),
        runtime_version="1.1.0",
        python_version="3.13.3",
    )


def test_build_plan_from_resolved(resolver):
    plan = build_plan(resolver.resolve(_seed_ref()))
    assert plan.expert_id == "expert-seed-crm"
    assert plan.build_ref == "build://plans/bp-0001"
    assert plan.scope["tenant_id"] == "t-1"
    assert plan.system_prompt.startswith("You are the AgenticX seeded")


def test_build_plan_rejects_non_resolved(resolver):
    rejected = resolver.resolve(_seed_ref(expert_digest="sha256:" + "ab" * 32))
    with pytest.raises(BuildRejected):
        build_plan(rejected)
    with pytest.raises(BuildRejected):
        SeedBuildFactory().build(rejected, workspace_root="unused")


@pytest.mark.asyncio
async def test_dual_scope_build_isolation(tmp_path, resolver):
    factory = SeedBuildFactory()
    ra = resolver.resolve(_seed_ref(tenant="t-a", workspace="ws-a"))
    rb = resolver.resolve(_seed_ref(tenant="t-b", workspace="ws-b"))
    assert ra.resolved and rb.resolved
    ba = factory.build(
        ra,
        workspace_root=tmp_path / "a",
        config=Config(user_name="a", memory_enabled=True),
        tool_root=tmp_path / "a",
    )
    bb = factory.build(
        rb,
        workspace_root=tmp_path / "b",
        config=Config(user_name="b", memory_enabled=True),
        tool_root=tmp_path / "b",
    )
    try:
        assert ba.plan.scope["tenant_id"] == "t-a"
        assert bb.plan.scope["tenant_id"] == "t-b"
        assert ba.isolated.workspace_paths is not bb.isolated.workspace_paths
        ctx_a = ba.isolated.runtime.context
        ctx_b = bb.isolated.runtime.context
        assert ctx_a.tool_registry is not ctx_b.tool_registry
        assert ctx_a.skill_manager is not ctx_b.skill_manager
        assert ctx_a.session_manager is not ctx_b.session_manager
        assert ctx_a.session_manager.workspace_dir == tmp_path / "a"
        assert ctx_b.session_manager.workspace_dir == tmp_path / "b"
        assert (
            ba.isolated.runtime.memory._dir
            == ba.isolated.workspace_paths.memory_dir
        )
        assert (
            bb.isolated.runtime.memory._dir
            == bb.isolated.workspace_paths.memory_dir
        )
    finally:
        await ba.aclose()
        await bb.aclose()


@pytest.mark.asyncio
async def test_build_and_factory_seam_do_not_execute(tmp_path, resolver):
    result = resolver.resolve(_seed_ref())
    build = SeedBuildFactory().build(
        result,
        workspace_root=tmp_path / "x",
        config=Config(memory_enabled=True),
        tool_root=tmp_path / "x",
    )
    try:
        assert build.build_passed is True
        fake = RecordingProvider()
        agent_factory = build.agent_factory(fake)
        assert callable(agent_factory)
        # Constructing the factory seam called no model and ran no agent.
        assert fake.calls == []
    finally:
        await build.aclose()
