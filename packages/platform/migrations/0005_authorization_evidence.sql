-- 0005_authorization_evidence.sql
-- M2 I09 authorization-evidence Store (plan §6.1.1 AuthorizationFreshnessProfile).
-- The trusted IdP synchronizer records, per actor, the verifiable source decision
-- (subject_ref + source_revision), when it was observed (observed_at), how long
-- it may be relied on (valid_until) and its status. Authorization without fresh
-- evidence is NEVER treated as infinitely valid: a missing/expired/revoked row
-- fails closed. IdP disable/departure flips status to REVOKED and the synchronizer
-- bumps the scope revocation epoch (0004) so in-flight grants fail at next use.
--
-- Same two-role / RLS contract as 0001-0004 (workspace-scoped, FORCE, DML-only,
-- fail-closed on missing app.*). Depends on 0001 (agenticx_app + workspaces FK).
-- Reviewed artifact; static structural tests assert invariants without a DB.

BEGIN;

CREATE TABLE IF NOT EXISTS authorization_evidence (
  deployment_id  text NOT NULL,
  tenant_id      text NOT NULL,
  workspace_id   text NOT NULL,
  actor_id       text NOT NULL,
  subject_ref    text NOT NULL,
  source_revision bigint NOT NULL DEFAULT 0,
  observed_at    timestamptz NOT NULL,
  valid_until    timestamptz NOT NULL,
  status         text NOT NULL CHECK (status IN ('ACTIVE', 'REVOKED')),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (deployment_id, tenant_id, workspace_id, actor_id),
  FOREIGN KEY (deployment_id, tenant_id, workspace_id)
    REFERENCES workspaces (deployment_id, tenant_id, workspace_id)
);

ALTER TABLE authorization_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE authorization_evidence FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_workspace_isolation ON authorization_evidence
  FOR ALL
  USING (
    deployment_id = current_setting('app.deployment_id', true)
    AND tenant_id = current_setting('app.tenant_id', true)
    AND workspace_id = current_setting('app.workspace_id', true)
  )
  WITH CHECK (
    deployment_id = current_setting('app.deployment_id', true)
    AND tenant_id = current_setting('app.tenant_id', true)
    AND workspace_id = current_setting('app.workspace_id', true)
  );

GRANT SELECT, INSERT, UPDATE, DELETE ON authorization_evidence TO agenticx_app;

COMMIT;