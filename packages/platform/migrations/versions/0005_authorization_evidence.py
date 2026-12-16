# -*- coding: utf-8 -*-
"""0005 authorization-evidence Store (I09 freshness profile).

Executes the reviewed migrations/0005_authorization_evidence.sql batch
(authorization_evidence: subject_ref/source_revision/observed_at/valid_until/
status, workspace FORCE RLS, DML-only). Depends on 0001 (agenticx_app +
workspaces FK target).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16
"""

from __future__ import annotations

import re
from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (
        Path(__file__).resolve().parents[1] / "0005_authorization_evidence.sql"
    ).read_text(encoding="utf-8")
    sql = re.sub(r"^\s*BEGIN;\s*", "", sql)
    sql = re.sub(r"\s*COMMIT;\s*$", "", sql)
    driver = op.get_bind().connection.driver_connection
    await_only(driver.execute(sql))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS authorization_evidence CASCADE")
