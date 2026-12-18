# -*- coding: utf-8 -*-
"""``python -m ...platform.db.migrate``: fail-closed, real script location.

No database is touched. The fail-closed paths assert that Alembic is never
even imported; the upgrade wiring and ``migrations/env.py`` run in a child
process so importing Alembic here cannot leak a DB driver into the
process-wide module table that the Core independence guards assert on.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dashscope_agenticx_platform.db import migrate

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
DSN = "postgresql+asyncpg://agenticx_app:secret@db:5432/agenticx"
ENCODED_DSN = "postgresql+asyncpg://migrator:p%40ss%25word@db:5432/agenticx"
_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc")

_UPGRADE_PROBE = """
import json
import alembic.command
from dashscope_agenticx_platform.db import migrate

captured = {}


def _capture(config, revision):
    captured["revision"] = revision
    captured["script_location"] = config.get_main_option("script_location")
    captured["url"] = config.get_main_option("sqlalchemy.url")


alembic.command.upgrade = _capture
code = migrate.main()
print(json.dumps({"code": code, **captured}))
"""

# Runs migrations/env.py against a stubbed alembic context in offline mode:
# the URL handling is under test, not the revisions (they need a live
# connection).
_ENV_PROBE = """
import contextlib
import json
import os
import runpy

import alembic
from alembic.config import Config

captured = {}


class _Context:
    def __init__(self, config):
        self.config = config

    def is_offline_mode(self):
        return True

    def configure(self, **kwargs):
        captured["url"] = kwargs["url"]

    def begin_transaction(self):
        return contextlib.nullcontext()

    def run_migrations(self):
        captured["ran"] = True


config = Config()
config.set_main_option("script_location", os.environ["MIGRATIONS_DIR"])
alembic.context = _Context(config)
runpy.run_path(os.path.join(os.environ["MIGRATIONS_DIR"], "env.py"))
option = config.get_main_option("sqlalchemy.url")
print(json.dumps({"option": option, **captured}))
"""


@pytest.fixture(autouse=True)
def _fresh_resolution():
    """The tree is chosen once per process; every test starts undecided."""
    migrate.migrations_dir.cache_clear()
    yield
    migrate.migrations_dir.cache_clear()


def _run_probe(source: str, dsn: str, **extra: str) -> dict:
    env = dict(os.environ)
    env["ALEMBIC_DATABASE_URL"] = dsn
    env.pop("AGENTICX_MIGRATIONS_DIR", None)
    env.update(extra)
    result = subprocess.run(
        [sys.executable, "-c", source],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_missing_dsn_refuses_without_importing_alembic(monkeypatch, capsys):
    monkeypatch.delenv("ALEMBIC_DATABASE_URL", raising=False)

    class _Forbidden:
        def __getattr__(self, name):
            raise AssertionError("alembic must not be used without a DSN")

    monkeypatch.setitem(sys.modules, "alembic", _Forbidden())
    assert migrate.main() == 2
    assert "ALEMBIC_DATABASE_URL" in capsys.readouterr().err


def test_application_dsn_is_rejected(monkeypatch, capsys):
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", "postgresql://app@db/agenticx")
    assert migrate.main() == 2
    assert "postgresql+asyncpg://" in capsys.readouterr().err


def test_upgrade_targets_head_over_the_real_tree():
    captured = _run_probe(_UPGRADE_PROBE, DSN)
    assert captured["code"] == 0
    assert captured["revision"] == "head"
    # env.py is the single writer of the URL; the entrypoint must not hand
    # ConfigParser a second raw copy of it.
    assert captured["url"] is None
    location = Path(captured["script_location"])
    assert location == MIGRATIONS
    assert (location / "env.py").is_file()
    assert len(list(location.glob("*.sql"))) == 5
    assert len(list((location / "versions").glob("*.py"))) == 5


def test_encoded_password_does_not_break_the_entrypoint():
    captured = _run_probe(_UPGRADE_PROBE, ENCODED_DSN)
    assert captured["code"] == 0
    assert captured["revision"] == "head"


def test_env_py_writes_an_encoded_password_once():
    captured = _run_probe(
        _ENV_PROBE,
        ENCODED_DSN,
        MIGRATIONS_DIR=str(MIGRATIONS),
    )
    assert captured["ran"] is True
    assert captured["url"] == ENCODED_DSN
    assert captured["option"] == ENCODED_DSN


def test_env_override_that_is_missing_is_fatal(monkeypatch, tmp_path, capsys):
    absent = tmp_path / "absent"
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", DSN)
    monkeypatch.setenv("AGENTICX_MIGRATIONS_DIR", str(absent))
    assert migrate.main() == 2
    assert str(absent) in capsys.readouterr().err


def test_env_override_that_is_incomplete_is_fatal(
    monkeypatch,
    tmp_path,
    capsys,
):
    empty = tmp_path / "migrations"
    empty.mkdir()
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", DSN)
    monkeypatch.setenv("AGENTICX_MIGRATIONS_DIR", str(empty))
    assert migrate.main() == 2
    assert str(empty) in capsys.readouterr().err


def test_env_override_selects_the_tree(monkeypatch, tmp_path):
    target = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, target, ignore=_IGNORE)
    monkeypatch.setenv("AGENTICX_MIGRATIONS_DIR", str(target))
    assert migrate.migrations_dir() == target


def test_unresolvable_tree_is_fatal(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTICX_MIGRATIONS_DIR", raising=False)
    monkeypatch.setattr(migrate, "_PACKAGED", tmp_path / "packaged")
    monkeypatch.setattr(migrate, "_IN_TREE", tmp_path / "in-tree")
    with pytest.raises(migrate.MigrationConfigError):
        migrate.migrations_dir()


def test_the_choice_is_made_once_per_process(monkeypatch, tmp_path):
    target = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, target, ignore=_IGNORE)
    monkeypatch.delenv("AGENTICX_MIGRATIONS_DIR", raising=False)
    first = migrate.migrations_dir()
    monkeypatch.setenv("AGENTICX_MIGRATIONS_DIR", str(target))
    assert migrate.migrations_dir() is first
