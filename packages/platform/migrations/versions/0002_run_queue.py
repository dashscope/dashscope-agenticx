# -*- coding: utf-8 -*-
"""0002 authoritative run queue (FOR UPDATE SKIP LOCKED).

Executes the reviewed migrations/0002_run_queue.sql batch (task_runs metadata +
queue, partial QUEUED index, FORCE RLS workspace policy, claim_next_run() with
SKIP LOCKED + fencing bump). Depends on 0001 (agenticx_app role).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-16
"""

from __future__ import annotations

import re
from pathlib import Path

from alembic import op
from sqlalchemy.util import await_only

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (
        Path(__file__).resolve().parents[1] / "0002_run_queue.sql"
    ).read_text(encoding="utf-8")
    sql = re.sub(r"^\s*BEGIN;\s*", "", sql)
    sql = re.sub(r"\s*COMMIT;\s*$", "", sql)
    driver = op.get_bind().connection.driver_connection
    await_only(driver.execute(sql))


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS claim_next_run()")
    op.execute("DROP TABLE IF EXISTS task_runs CASCADE")
