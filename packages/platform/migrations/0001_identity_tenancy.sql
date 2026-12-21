-- 0001_identity_tenancy.sql
-- M2 identity & tenancy schema + row-level security.
--
-- STATUS: AUTHORED, NOT EXECUTED. Running these migrations, wiring Alembic and
-- proving real-PostgreSQL RLS isolation are deferred until the user provisions
-- infrastructure and the B06 dependency freeze is signed out. This file is a
-- reviewed artifact; static structural tests assert its invariants without a
-- database.
--
-- Two-role model (plan §10):
--   agenticx_migrator : migration/init identity, owns schema objects.
--   agenticx_app      : business API role. NON-superuser, NO BYPASSRLS, no
--                       DDL/ownership. Every row it touches is filtered by RLS.
--
-- Isolation contract: the API sets app.deployment_id / app.tenant_id /
-- app.workspace_id per transaction from the AUTHENTICATED principal (SET LOCAL).
-- RLS predicates compare each row against those settings. A missing setting
-- yields NULL (current_setting(..., true)) so the predicate is false and no rows
-- are visible -- fail-closed. The app role cannot escape because it has no
-- BYPASSRLS and is not the table owner (FORCE ROW LEVEL SECURITY also binds the
-- owner).

BEGIN;

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agenticx_migrator') THEN
    CREATE ROLE agenticx_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'agenticx_app') THEN
    CREATE ROLE agenticx_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
  END IF;
END
$$;

CREATE TABLE IF NOT EXISTS tenants (
  deployment_id text NOT NULL,
  tenant_id     text NOT NULL,
  display_name  text NOT NULL,
  status        text NOT NULL CHECK (status IN ('ACTIVE', 'SUSPENDED', 'ARCHIVED')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz,
  PRIMARY KEY (deployment_id, tenant_id)
);

CREATE TABLE IF NOT EXISTS workspaces (
  deployment_id text NOT NULL,
  tenant_id     text NOT NULL,
  workspace_id  text NOT NULL,
  name          text NOT NULL,
  status        text NOT NULL CHECK (status IN ('ACTIVE', 'ARCHIVED')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (deployment_id, tenant_id, workspace_id),
  FOREIGN KEY (deployment_id, tenant_id)
    REFERENCES tenants (deployment_id, tenant_id)
);

CREATE TABLE IF NOT EXISTS identities (
  deployment_id   text NOT NULL,
  tenant_id       text NOT NULL,
  actor_id        text NOT NULL,
  actor_type      text NOT NULL CHECK (actor_type IN ('human', 'service')),
  issuer_ref      text NOT NULL,
  subject_ref     text NOT NULL,
  status          text NOT NULL CHECK (status IN ('ACTIVE', 'DISABLED')),
  credential_refs text[] NOT NULL DEFAULT '{}',
  created_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (deployment_id, tenant_id, actor_id),
  FOREIGN KEY (deployment_id, tenant_id)
    REFERENCES tenants (deployment_id, tenant_id)
);

CREATE TABLE IF NOT EXISTS memberships (
  deployment_id text NOT NULL,
  tenant_id     text NOT NULL,
  workspace_id  text NOT NULL,
  actor_id      text NOT NULL,
  role          text NOT NULL CHECK (role IN ('OWNER', 'ADMIN', 'MEMBER', 'VIEWER')),
  status        text NOT NULL CHECK (status IN ('ACTIVE', 'REVOKED')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (deployment_id, tenant_id, workspace_id, actor_id),
  FOREIGN KEY (deployment_id, tenant_id, workspace_id)
    REFERENCES workspaces (deployment_id, tenant_id, workspace_id),
  FOREIGN KEY (deployment_id, tenant_id, actor_id)
    REFERENCES identities (deployment_id, tenant_id, actor_id)
);

-- Enable + force RLS on every scoped table.
ALTER TABLE tenants     ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants     FORCE ROW LEVEL SECURITY;
ALTER TABLE workspaces  ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspaces  FORCE ROW LEVEL SECURITY;
ALTER TABLE identities  ENABLE ROW LEVEL SECURITY;
ALTER TABLE identities  FORCE ROW LEVEL SECURITY;
ALTER TABLE memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE memberships FORCE ROW LEVEL SECURITY;

-- Tenant isolation (deployment + tenant). FOR ALL covers SELECT/INSERT/UPDATE/
-- DELETE; WITH CHECK prevents writing a row into another tenant.
CREATE POLICY tenant_isolation ON tenants
  FOR ALL
  USING (
    deployment_id = current_setting('app.deployment_id', true)
    AND tenant_id = current_setting('app.tenant_id', true)
  )
  WITH CHECK (
    deployment_id = current_setting('app.deployment_id', true)
    AND tenant_id = current_setting('app.tenant_id', true)
  );

CREATE POLICY tenant_isolation ON workspaces
  FOR ALL
  USING (
    deployment_id = current_setting('app.deployment_id', true)
    AND tenant_id = current_setting('app.tenant_id', true)
  )
  WITH CHECK (
    deployment_id = current_setting('app.deployment_id', true)
    AND tenant_id = current_setting('app.tenant_id', true)
  );

CREATE POLICY tenant_isolation ON identities
  FOR ALL
  USING (
    deployment_id = current_setting('app.deployment_id', true)
    AND tenant_id = current_setting('app.tenant_id', true)
  )
  WITH CHECK (
    deployment_id = current_setting('app.deployment_id', true)
    AND tenant_id = current_setting('app.tenant_id', true)
  );

-- Membership isolation adds the workspace boundary.
CREATE POLICY tenant_workspace_isolation ON memberships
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

-- App role gets DML only, never DDL/ownership/superuser/bypass.
GRANT SELECT, INSERT, UPDATE, DELETE
  ON tenants, workspaces, identities, memberships
  TO agenticx_app;

COMMIT;