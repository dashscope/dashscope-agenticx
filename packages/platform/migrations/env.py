# -*- coding: utf-8 -*-
"""Alembic async environment for the platform migrations (asyncpg).

The database URL is whatever the caller already put on the Config, otherwise
ALEMBIC_DATABASE_URL — written here once, ``%``-escaped for ConfigParser.
Migrations execute the reviewed raw SQL batches (0001/0002) which carry the
frozen two-role / RLS / SKIP LOCKED contract.
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Single writer for the URL. A caller that already set ``sqlalchemy.url`` on
# the Config wins; otherwise ALEMBIC_DATABASE_URL is written once, with ``%``
# escaped — ConfigParser raises ValueError on a raw ``%`` (an encoded
# password), so the value must never reach it unescaped.
_configured = config.get_main_option("sqlalchemy.url")
_url = _configured or os.environ.get("ALEMBIC_DATABASE_URL")
if not _url:
    raise RuntimeError(
        "no database URL: set ALEMBIC_DATABASE_URL (or sqlalchemy.url)",
    )
if not _configured:
    config.set_main_option("sqlalchemy.url", _url.replace("%", "%%"))

target_metadata = None


def run_migrations_offline() -> None:
    context.configure(
        url=_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
