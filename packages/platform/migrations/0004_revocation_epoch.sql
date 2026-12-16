-- 0004_revocation_epoch.sql
-- M3-A distributed revocation-epoch authority + recovery-generation source
-- (plan SEC02 / IDP-C5). PostgreSQL is the SHARED authority: every gateway
-- process reads the CURRENT epoch/generation from these tables, so a revocation
-- in one process fails closed at the next use in every other process. The
-- in-memory gateway/epoch.py double remains for infrastructure-independent unit
-- tests; rewiring the sync gateways onto this async authority is deferred.
--
-- Same two-role / RLS contract as 0001-0003. revocation_epochs is workspace-
-- scoped; recovery_generations is DEPLOYMENT-wide (a recovery takeover bumps the
-- generation for the whole deployment, invalidating older grants across tenants).
-- A missing app.* setting yields NULL -> fail-closed (zero rows / epoch 0).
--
-- Depends on 0001 (agenticx_app role + workspaces FK target). Reviewed artifact;
-- static structural tests assert the RLS + DML-only invariants without a DB.

BEGIN;

CREATE TABLE IF NOT EXISTS revocation_epochs (
  deployment_id text NOT NULL,
  tenant_id     text NOT NULL,
  workspace_id  text NOT NULL,
  epoch         integer NOT NULL DEFAULT 0,
  hard_deny     boolean NOT NULL DEFAULT false,
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (deployment_id, tenant_id, workspace_id),
  FOREIGN KEY (deployment_id, tenant_id, workspace_id)
    REFERENCES workspaces (deployment_id, tenant_id, workspace_id)
);

ALTER TABLE revocation_epochs ENABLE ROW LEVEL SECURITY;
ALTER TABLE revocation_epochs FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_workspace_isolation ON revocation_epochs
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

CREATE TABLE IF NOT EXISTS recovery_generations (
  deployment_id text NOT NULL,
  generation    integer NOT NULL DEFAULT 0,
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (deployment_id)
);

ALTER TABLE recovery_generations ENABLE ROW LEVEL SECURITY;
ALTER TABLE recovery_generations FORCE ROW LEVEL SECURITY;

-- Deployment-wide: every tenant in the deployment shares the generation, but a
-- different deployment is invisible (fail-closed on missing app.deployment_id).
CREATE POLICY deployment_isolation ON recovery_generations
  FOR ALL
  USING (
    deployment_id = current_setting('app.deployment_id', true)
  )
  WITH CHECK (
    deployment_id = current_setting('app.deployment_id', true)
  );

GRANT SELECT, INSERT, UPDATE, DELETE
  ON revocation_epochs, recovery_generations
  TO agenticx_app;

COMMIT;