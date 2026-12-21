# -*- coding: utf-8 -*-
"""0003 credential vault (envelope-encrypted, RLS-scoped).

Executes the reviewed migrations/0003_credential_vault.sql batch (credentials
table with sealed bytea fields, FORCE RLS workspace policy, DML-only grant).
Depends on 0001 (agenticx_app role + workspaces FK target).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-16
"""

from __future__ import annotations

import re
from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (
        Path(__file__).resolve().parents[1] / "0003_credential_vault.sql"
    ).read_text(encoding="utf-8")
    sql = re.sub(r"^\s*BEGIN;\s*", "", sql)
    sql = re.sub(r"\s*COMMIT;\s*$", "", sql)
    driver = op.get_bind().connection.driver_connection
    await_only(driver.execute(sql))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS credentials CASCADE")
