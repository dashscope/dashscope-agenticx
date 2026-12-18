# -*- coding: utf-8 -*-
"""One-shot migration entrypoint (``python -m ...platform.db.migrate``).

Applies the reviewed Alembic revisions over the packaged or in-tree
``migrations`` tree. Fails closed: without ``ALEMBIC_DATABASE_URL`` it never
falls back to an ``alembic.ini`` development default, so a misconfigured
deployment cannot migrate the wrong database.

The DSN is the SQLAlchemy async form (``postgresql+asyncpg://``) and carries
the migration identity. The application pool is a different, low-privilege
identity on an asyncpg DSN (``postgresql://`` / ``postgres://``); the two are
never interchangeable. The URL itself is handed to Alembic by
``migrations/env.py`` — the single writer — because ConfigParser rejects a raw
``%`` (an encoded password) in :meth:`alembic.config.Config.set_main_option`.
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path

_PACKAGED = Path(__file__).resolve().parents[1] / "_resources" / "migrations"
_IN_TREE = Path(__file__).resolve().parents[3] / "migrations"
_MIGRATION_SCHEME = "postgresql+asyncpg://"


class MigrationConfigError(RuntimeError):
    """The migration entrypoint cannot resolve a usable configuration."""


def _accept(base: Path) -> Path:
    """Return ``base`` when it holds a runnable tree, else raise."""
    if not base.is_dir():
        raise MigrationConfigError(f"not a directory: {base}")
    if not (base / "env.py").is_file():
        raise MigrationConfigError(
            f"incomplete migrations tree at {base}: missing env.py",
        )
    revisions = base / "versions"
    if not revisions.is_dir() or not any(revisions.glob("*.py")):
        raise MigrationConfigError(
            f"incomplete migrations tree at {base}: no revisions in versions/",
        )
    return base


@lru_cache(maxsize=1)
def migrations_dir() -> Path:
    """The authoritative migrations directory for this process.

    Resolved once: the override is start-up configuration, so a run can never
    mix revisions from two trees.
    """
    override = os.environ.get("AGENTICX_MIGRATIONS_DIR")
    if override:
        return _accept(Path(override))
    for base in (_PACKAGED, _IN_TREE):
        if base.is_dir():
            return _accept(base)
    raise MigrationConfigError(
        "no migrations tree: neither the packaged _resources copy nor the "
        "in-tree checkout exists",
    )


def main() -> int:
    """Upgrade to head; return a process exit code."""
    url = os.environ.get("ALEMBIC_DATABASE_URL")
    if not url:
        print(
            "ALEMBIC_DATABASE_URL is required; refusing to fall back to an "
            "alembic.ini development default",
            file=sys.stderr,
        )
        return 2
    if not url.startswith(_MIGRATION_SCHEME):
        print(
            "ALEMBIC_DATABASE_URL must be the SQLAlchemy async URL "
            f"{_MIGRATION_SCHEME}… and carry the migration identity; the "
            "application pool takes an asyncpg DSN (postgresql:// or "
            "postgres://) with the low-privilege identity",
            file=sys.stderr,
        )
        return 2
    try:
        script_location = migrations_dir()
    except MigrationConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    from alembic import command
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(script_location))
    command.upgrade(config, "head")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
