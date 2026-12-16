# -*- coding: utf-8 -*-
"""Static structural invariants for the 0004 revocation-epoch migration.

Assert the frozen security contract WITHOUT a database: workspace-scoped FORCE
RLS on revocation_epochs, deployment-wide FORCE RLS on recovery_generations,
fail-closed predicates and DML-only app grants. Mirrors the 0001-0003 guards.
"""

from __future__ import annotations

import re
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
SQL = (MIGRATIONS / "0004_revocation_epoch.sql").read_text(encoding="utf-8")


def _tables() -> list[str]:
    return re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SQL)


def test_epoch_tables_present():
    assert set(_tables()) == {"revocation_epochs", "recovery_generations"}


def test_every_table_rls_enabled_forced_and_policy():
    for table in _tables():
        assert re.search(
            rf"ALTER TABLE\s+{table}\s+ENABLE ROW LEVEL SECURITY",
            SQL,
        ), table
        assert re.search(
            rf"ALTER TABLE\s+{table}\s+FORCE ROW LEVEL SECURITY",
            SQL,
        ), table
        assert re.search(rf"CREATE POLICY\s+\w+\s+ON\s+{table}\b", SQL), table


def _policy(table: str) -> str:
    return re.search(
        rf"CREATE POLICY\s+\w+\s+ON\s+{table}\b.*?;",
        SQL,
        re.DOTALL,
    ).group(0)


def test_epoch_policy_filters_deployment_tenant_workspace():
    policy = _policy("revocation_epochs")
    for setting in ("app.deployment_id", "app.tenant_id", "app.workspace_id"):
        assert f"current_setting('{setting}'" in policy
    assert "WITH CHECK" in policy


def test_recovery_policy_is_deployment_wide():
    policy = _policy("recovery_generations")
    assert "current_setting('app.deployment_id'" in policy
    assert "WITH CHECK" in policy
    # Deployment-wide: NOT tenant/workspace scoped (shared across tenants).
    assert "app.tenant_id" not in policy
    assert "app.workspace_id" not in policy


def test_predicates_fail_closed_on_missing_setting():
    calls = re.findall(r"current_setting\('app\.\w+'(?:,\s*true)?\)", SQL)
    assert calls
    for call in calls:
        assert call.endswith(", true)"), call


def test_app_grants_are_dml_only():
    grants = re.findall(r"GRANT (.+?) TO agenticx_app", SQL, re.DOTALL)
    assert grants
    for grant in grants:
        assert "SELECT" in grant
        for forbidden in (
            "ALL PRIVILEGES",
            "CREATE",
            "TRUNCATE",
            "REFERENCES",
            "TRIGGER",
        ):
            assert forbidden not in grant


def test_epoch_and_generation_default_zero():
    assert re.search(r"epoch\s+integer NOT NULL DEFAULT 0", SQL)
    assert re.search(r"generation\s+integer NOT NULL DEFAULT 0", SQL)
    assert re.search(r"hard_deny\s+boolean NOT NULL DEFAULT false", SQL)
