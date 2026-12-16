# -*- coding: utf-8 -*-
"""Golden compatibility tests for the 1.0.2 SDK/CLI surface (M0-A/B02).

Fixtures under tests/golden/ freeze the public signatures, event names,
CLI command registry and config-priority semantics. Any intentional change
must update the fixture in the same commit and record the compatibility
impact; accidental drift fails here.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
from pathlib import Path

import pytest

import dashscope_agenticx.sdk as sdk
from dashscope_agenticx import config as config_mod
from dashscope_agenticx.cli import constants as cli_constants
from dashscope_agenticx.config import Config
from dashscope_agenticx.events import AgentEventEnvelope, AgentEventType
from dashscope_agenticx.ui import embedded

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "golden"


def _golden(name: str):
    return json.loads((GOLDEN_DIR / name).read_text(encoding="utf-8"))


def _sig(fn):
    return [
        {
            "name": p.name,
            "kind": str(p.kind),
            "default": (
                repr(p.default)
                if p.default is not inspect.Parameter.empty
                else None
            ),
            "annotation": (
                str(p.annotation)
                if p.annotation is not inspect.Parameter.empty
                else None
            ),
        }
        for p in inspect.signature(fn).parameters.values()
    ]


class TestSdkSurfaceGolden:
    def test_sdk_all(self):
        assert sdk.__all__ == _golden("sdk_surface.json")["sdk_all"]

    @pytest.mark.parametrize(
        "name",
        [
            "load_config",
            "create_agent",
            "run_events",
            "run_stream",
            "run_once",
            "run_once_sync",
            "run_interactive",
        ],
    )
    def test_sdk_signatures(self, name):
        expected = _golden("sdk_surface.json")["sdk_signatures"][name]
        assert _sig(getattr(sdk, name)) == expected

    def test_embedded_run_signature(self):
        expected = _golden("sdk_surface.json")["embedded_run_signature"]
        assert _sig(embedded.run) == expected

    def test_event_types(self):
        expected = _golden("sdk_surface.json")["event_types"]
        assert {e.name: e.value for e in AgentEventType} == expected

    def test_envelope_fields_and_schema_version(self):
        golden = _golden("sdk_surface.json")
        fields = [f.name for f in dataclasses.fields(AgentEventEnvelope)]
        assert fields == golden["envelope_fields"]
        env = AgentEventEnvelope(type=AgentEventType.RUN_STARTED)
        assert env.schema_version == golden["envelope_schema_version"]

    def test_default_model(self):
        assert (
            config_mod.DEFAULT_MODEL
            == _golden("sdk_surface.json")["default_model"]
        )


class TestCliCommandsGolden:
    def test_top_level_commands(self):
        golden = _golden("cli_commands.json")
        assert (
            cli_constants._TOP_LEVEL_COMMANDS == golden["top_level_commands"]
        )

    def test_expert_commands(self):
        golden = _golden("cli_commands.json")
        assert list(cli_constants.EXPERT_COMMANDS) == golden["expert_commands"]

    def test_subcommands(self):
        golden = _golden("cli_commands.json")
        assert cli_constants._SUBCOMMANDS == golden["subcommands"]


# ---------------------------------------------------------------------------
# Config priority golden semantics (behavioral)
# ---------------------------------------------------------------------------

_ENV_KEYS = (
    "DASHSCOPE_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "AGENTICX_HOME",
    "AGENTICX_WORKSPACE",
    "AGENTICX_REGION",
    "AGENTICX_MAAS_API_KEY",
    "AGENTICX_MODEL",
    "AGENTICX_PROVIDER",
    "AGENTICX_MCP_SERVERS",
    "AGENTICX_MEMORY_USER_ID",
    "AGENTICX_MEMORY_LIBRARY_ID",
    "AGENTICX_MEMORY_DISABLED",
    "AGENTICX_AUTO_APPROVE",
)


@pytest.fixture
def isolated_config(tmp_path, monkeypatch):
    """Point all config module constants at tmp dirs and clear env overrides."""
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AGENTICX_DISABLE_MIGRATION", "1")
    global_dir = tmp_path / "global"
    workspace_dir = tmp_path / "ws" / ".agenticx"
    global_dir.mkdir(parents=True)
    workspace_dir.mkdir(parents=True)
    monkeypatch.setattr(config_mod, "CONFIG_DIR", global_dir)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", global_dir / "config.toml")
    monkeypatch.setattr(config_mod, "WORKSPACE_DIR", workspace_dir)
    monkeypatch.setattr(
        config_mod,
        "WORKSPACE_CONFIG_FILE",
        workspace_dir / "config.toml",
    )
    return {"global": global_dir, "workspace": workspace_dir}


def _write_global(isolated, text):
    (isolated["global"] / "config.toml").write_text(text, encoding="utf-8")


def _write_workspace(isolated, text):
    (isolated["workspace"] / "config.toml").write_text(text, encoding="utf-8")


class TestConfigPriorityGolden:
    def test_saved_key_beats_env_fill(self, isolated_config, monkeypatch):
        _write_global(isolated_config, 'tongyi_api_key = "saved-key"\n')
        monkeypatch.setenv("DASHSCOPE_API_KEY", "env-key")
        config = Config.load()
        assert config.tongyi_api_key == "saved-key"

    def test_env_fills_missing_key(self, isolated_config, monkeypatch):
        monkeypatch.setenv("DASHSCOPE_API_KEY", "env-key")
        config = Config.load()
        assert config.tongyi_api_key == "env-key"

    def test_explicit_env_model_provider_override_workspace(
        self,
        isolated_config,
        monkeypatch,
    ):
        _write_workspace(
            isolated_config,
            'provider = "tongyi"\nmodel = "qwen3.8-flash"\n',
        )
        monkeypatch.setenv("AGENTICX_MODEL", "qwen3.7-max")
        config = Config.load()
        assert config.model == "qwen3.7-max"

    def test_first_run_provider_autoselect_anthropic(
        self,
        isolated_config,
        monkeypatch,
    ):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key")
        config = Config.load()
        assert config.provider == "anthropic"
        assert config.model == "claude-sonnet-4-20250514"

    def test_first_run_dashscope_wins_over_anthropic(
        self,
        isolated_config,
        monkeypatch,
    ):
        monkeypatch.setenv("DASHSCOPE_API_KEY", "k1")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "k2")
        config = Config.load()
        assert config.provider == "tongyi"

    def test_saved_workspace_provider_wins_over_autoselect(
        self,
        isolated_config,
        monkeypatch,
    ):
        _write_workspace(
            isolated_config,
            'provider = "tongyi"\nmodel = "qwen3.8-flash"\n',
        )
        monkeypatch.setenv("ANTHROPIC_API_KEY", "k2")
        config = Config.load()
        assert config.provider == "tongyi"

    def test_dashscope_provider_normalizes_to_tongyi(
        self,
        isolated_config,
        monkeypatch,
    ):
        monkeypatch.setenv("AGENTICX_PROVIDER", "dashscope")
        config = Config.load()
        assert config.provider == "tongyi"

    def test_sdk_load_config_explicit_key_fills_missing(
        self,
        isolated_config,
    ):
        config = sdk.load_config(api_key="explicit-key")
        assert config.api_key == "explicit-key"

    def test_sdk_load_config_saved_key_wins_over_explicit(
        self,
        isolated_config,
    ):
        _write_global(isolated_config, 'tongyi_api_key = "saved-key"\n')
        config = sdk.load_config(api_key="explicit-key")
        assert config.api_key == "saved-key"

    def test_sdk_load_config_args_are_defaults_not_overrides(
        self,
        isolated_config,
    ):
        _write_workspace(
            isolated_config,
            'provider = "tongyi"\nmodel = "qwen3.7-max"\n',
        )
        config = sdk.load_config(provider="openai", model="gpt-4o")
        assert config.provider == "tongyi"
        assert config.model == "qwen3.7-max"


class TestLegacyLayoutGolden:
    def test_legacy_session_json_migrates(self, isolated_config):
        ws = isolated_config["workspace"]
        (ws / "session.json").write_text('{"legacy": true}', encoding="utf-8")
        Config.load()
        dest = ws / "session" / "default" / "history.json"
        assert dest.read_text(encoding="utf-8") == '{"legacy": true}'
        assert not (ws / "session.json").exists()

    def test_migration_never_clobbers_existing(self, isolated_config):
        ws = isolated_config["workspace"]
        (ws / "session.json").write_text("old", encoding="utf-8")
        dest = ws / "session" / "default" / "history.json"
        dest.parent.mkdir(parents=True)
        dest.write_text("current", encoding="utf-8")
        Config.load()
        assert dest.read_text(encoding="utf-8") == "current"
        assert (ws / "session.json").read_text(encoding="utf-8") == "old"
