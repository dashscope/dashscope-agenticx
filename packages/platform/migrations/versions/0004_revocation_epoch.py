# -*- coding: utf-8 -*-
"""0004 distributed revocation epoch + recovery generation (SEC02).

Executes the reviewed migrations/0004_revocation_epoch.sql batch
(revocation_epochs workspace-scoped, recovery_generations deployment-wide,
FORCE RLS, DML-only grant). Depends on 0001 (agenticx_app role + workspaces).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16
"""

from __future__ import annotations

import re
from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (
        Path(__file__).resolve().parents[1] / "0004_revocation_epoch.sql"
    ).read_text(encoding="utf-8")
    sql = re.sub(r"^\s*BEGIN;\s*", "", sql)
    sql = re.sub(r"\s*COMMIT;\s*$", "", sql)
    driver = op.get_bind().connection.driver_connection
    await_only(driver.execute(sql))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS recovery_generations CASCADE")
    op.execute("DROP TABLE IF EXISTS revocation_epochs CASCADE")
