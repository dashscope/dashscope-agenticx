# -*- coding: utf-8 -*-
"""Static structural invariants for the M2 migration SQL/RLS artifacts.

These tests assert the frozen security contract WITHOUT a database: the SQL is
authored, not executed (real-Postgres RLS proof is deferred to infra). They
guard the two-role model, RLS coverage, fail-closed predicates, workspace
boundaries, DML-only grants and the SKIP LOCKED queue authority.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
SQL_0001 = (MIGRATIONS / "0001_identity_tenancy.sql").read_text(
    encoding="utf-8",
)
SQL_0002 = (MIGRATIONS / "0002_run_queue.sql").read_text(encoding="utf-8")
ALL_SQL = SQL_0001 + "\n" + SQL_0002


def _tables(sql: str) -> list[str]:
    return re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sql)


def _app_role_line() -> str:
    lines = [
        ln for ln in SQL_0001.splitlines() if "CREATE ROLE agenticx_app" in ln
    ]
    assert lines, "agenticx_app role is not created"
    return lines[0]


def test_two_role_model_separate():
    assert "CREATE ROLE agenticx_migrator" in SQL_0001
    assert "CREATE ROLE agenticx_app" in SQL_0001


def test_app_role_non_superuser_no_bypass():
    line = _app_role_line()
    assert "NOSUPERUSER" in line
    assert "NOBYPASSRLS" in line
    assert "NOCREATEROLE" in line
    assert "NOCREATEDB" in line
    # No standalone SUPERUSER / BYPASSRLS privilege on the app role.
    assert re.search(r"\bSUPERUSER\b", line) is None
    assert re.search(r"\bBYPASSRLS\b", line) is None


def test_app_role_never_granted_bypass():
    assert (
        re.search(r"ALTER ROLE agenticx_app[^;]*\bBYPASSRLS\b", ALL_SQL)
        is None
    )
    assert (
        re.search(r"ALTER ROLE agenticx_app[^;]*\bSUPERUSER\b", ALL_SQL)
        is None
    )


def test_identity_tenancy_tables_present():
    assert set(_tables(SQL_0001)) == {
        "tenants",
        "workspaces",
        "identities",
        "memberships",
    }


@pytest.mark.parametrize("sql", [SQL_0001, SQL_0002], ids=["0001", "0002"])
def test_every_table_has_rls_enabled_forced_and_policy(sql):
    tables = _tables(sql)
    assert tables
    for table in tables:
        assert re.search(
            rf"ALTER TABLE\s+{table}\s+ENABLE ROW LEVEL SECURITY",
            sql,
        ), table
        assert re.search(
            rf"ALTER TABLE\s+{table}\s+FORCE ROW LEVEL SECURITY",
            sql,
        ), table
        assert re.search(rf"CREATE POLICY\s+\w+\s+ON\s+{table}\b", sql), table


def test_every_policy_filters_tenant_and_deployment():
    policies = re.findall(r"CREATE POLICY.*?;", ALL_SQL, re.DOTALL)
    assert policies
    for policy in policies:
        assert "current_setting('app.deployment_id'" in policy
        assert "current_setting('app.tenant_id'" in policy
        assert "WITH CHECK" in policy


@pytest.mark.parametrize("table", ["memberships", "task_runs"])
def test_workspace_scoped_policies(table):
    match = re.search(
        rf"CREATE POLICY\s+\w+\s+ON\s+{table}\b.*?;",
        ALL_SQL,
        re.DOTALL,
    )
    assert match, table
    assert "current_setting('app.workspace_id'" in match.group(0)


def test_predicates_fail_closed_on_missing_setting():
    calls = re.findall(r"current_setting\('app\.\w+'(?:,\s*true)?\)", ALL_SQL)
    assert calls
    for call in calls:
        assert call.endswith(", true)"), call


def test_queue_is_postgres_skip_locked():
    assert "FOR UPDATE SKIP LOCKED" in SQL_0002
    assert "claim_next_run" in SQL_0002
    assert "fencing_token = fencing_token + 1" in SQL_0002


def test_app_grants_are_dml_only():
    grants = re.findall(r"GRANT (.+?) TO agenticx_app", ALL_SQL, re.DOTALL)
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
            assert forbidden not in grant, grant
