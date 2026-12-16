# -*- coding: utf-8 -*-
"""Static structural invariants for the 0003 credential-vault migration.

Assert the frozen security contract WITHOUT a database: workspace-scoped FORCE
RLS, fail-closed predicates, DML-only app grant, and that only sealed bytea
fields are persisted (no plaintext-secret column). Mirrors the 0001/0002
structural guards for the new vault table.
"""

from __future__ import annotations

import re
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"
SQL = (MIGRATIONS / "0003_credential_vault.sql").read_text(encoding="utf-8")


def test_credentials_table_present():
    assert re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SQL) == [
        "credentials",
    ]


def test_rls_enabled_forced_and_policy():
    assert re.search(
        r"ALTER TABLE\s+credentials\s+ENABLE ROW LEVEL SECURITY",
        SQL,
    )
    assert re.search(
        r"ALTER TABLE\s+credentials\s+FORCE ROW LEVEL SECURITY",
        SQL,
    )
    assert re.search(r"CREATE POLICY\s+\w+\s+ON\s+credentials\b", SQL)


def test_policy_filters_deployment_tenant_workspace_with_check():
    policy = re.search(r"CREATE POLICY.*?;", SQL, re.DOTALL).group(0)
    for setting in (
        "app.deployment_id",
        "app.tenant_id",
        "app.workspace_id",
    ):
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


def test_only_sealed_fields_persisted_no_plaintext_column():
    for sealed in ("wrapped_dek", "dek_nonce", "ciphertext", "nonce"):
        assert re.search(rf"\b{sealed}\s+bytea NOT NULL", SQL), sealed
    assert "kek_id" in SQL
    # No COLUMN stores the secret in cleartext (ignore prose comments).
    code = "\n".join(
        ln for ln in SQL.splitlines() if not ln.lstrip().startswith("--")
    )
    assert re.search(r"\b(secret|plaintext|credential_value)\b", code) is None


def test_status_is_active_revoked_transition():
    assert "CHECK (status IN ('ACTIVE', 'REVOKED'))" in SQL
