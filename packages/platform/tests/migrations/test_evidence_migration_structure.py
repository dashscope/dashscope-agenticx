# -*- coding: utf-8 -*-
"""Static structural invariants for the 0005 authorization-evidence migration.

Assert the frozen security contract WITHOUT a database: workspace-scoped FORCE
RLS, fail-closed predicates, DML-only app grant, the freshness columns
(observed_at/valid_until/source_revision) and the ACTIVE/REVOKED status
transition. Mirrors the 0001-0004 guards.
"""

from __future__ import annotations

import re
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
SQL = (MIGRATIONS / "0005_authorization_evidence.sql").read_text(
    encoding="utf-8",
)


def test_evidence_table_present():
    assert re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SQL) == [
        "authorization_evidence",
    ]


def test_rls_enabled_forced_and_policy():
    assert re.search(
        r"ALTER TABLE\s+authorization_evidence\s+ENABLE ROW LEVEL SECURITY",
        SQL,
    )
    assert re.search(
        r"ALTER TABLE\s+authorization_evidence\s+FORCE ROW LEVEL SECURITY",
        SQL,
    )
    assert re.search(
        r"CREATE POLICY\s+\w+\s+ON\s+authorization_evidence\b",
        SQL,
    )


def test_policy_filters_deployment_tenant_workspace_with_check():
    policy = re.search(r"CREATE POLICY.*?;", SQL, re.DOTALL).group(0)
    for setting in ("app.deployment_id", "app.tenant_id", "app.workspace_id"):
        assert f"current_setting('{setting}'" in policy
    assert "WITH CHECK" in policy


def test_predicates_fail_closed_on_missing_setting():
    calls = re.findall(r"current_setting\('app\.\w+'(?:,\s*true)?\)", SQL)
    assert calls
    for call in calls:
        assert call.endswith(", true)"), call


def test_app_grant_is_dml_only():
    grant = re.search(r"GRANT (.+?) TO agenticx_app", SQL, re.DOTALL).group(1)
    assert "SELECT" in grant
    for forbidden in (
        "ALL PRIVILEGES",
        "CREATE",
        "TRUNCATE",
        "REFERENCES",
        "TRIGGER",
    ):
        assert forbidden not in grant


def test_freshness_columns_present():
    for column in (
        "subject_ref",
        "source_revision",
        "observed_at",
        "valid_until",
    ):
        assert re.search(rf"\b{column}\b", SQL), column
    assert "observed_at    timestamptz NOT NULL" in SQL
    assert "valid_until    timestamptz NOT NULL" in SQL


def test_status_is_active_revoked_transition():
    assert "CHECK (status IN ('ACTIVE', 'REVOKED'))" in SQL
