# -*- coding: utf-8 -*-
"""0001 identity tenancy + row-level security.

Executes the reviewed migrations/0001_identity_tenancy.sql batch (two roles,
tenants/workspaces/identities/memberships, FORCE RLS, fail-closed policies,
DML-only grants). The SQL content is unchanged; only the outer BEGIN/COMMIT is
stripped because Alembic wraps the revision in its own transaction.

Revision ID: 0001
Revises:
Create Date: 2026-12-16
"""

from __future__ import annotations

import re
from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (
        Path(__file__).resolve().parents[1] / "0001_identity_tenancy.sql"
    ).read_text(encoding="utf-8")
    sql = re.sub(r"^\s*BEGIN;\s*", "", sql)
    sql = re.sub(r"\s*COMMIT;\s*$", "", sql)
    driver = op.get_bind().connection.driver_connection
    await_only(driver.execute(sql))


def downgrade() -> None:
    op.execute(
        "DROP TABLE IF EXISTS memberships, identities, workspaces, "
        "tenants CASCADE",
    )
    op.execute("DROP OWNED BY agenticx_app, agenticx_migrator CASCADE")
    op.execute("DROP ROLE IF EXISTS agenticx_app")
    op.execute("DROP ROLE IF EXISTS agenticx_migrator")
