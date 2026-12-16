-- 0003_credential_vault.sql
-- M2 credential vault (plan I05). Envelope-encrypted secrets persisted under
-- the SAME two-role / RLS contract as 0001/0002: the app role only ever sees
-- rows in its authenticated deployment/tenant/workspace; a missing app.*
-- setting yields NULL -> fail-closed (zero rows). Cross-tenant resolve is
-- therefore denied by the database, not merely by application code.
--
-- Only sealed fields are stored: wrapped_dek (DEK wrapped by the KEK),
-- dek_nonce, ciphertext (secret under the DEK), nonce. The plaintext secret and
-- the unwrapped DEK are NEVER persisted. kek_id binds the key version so a
-- rotated/foreign KEK fails closed at open time.
--
-- Depends on 0001 (agenticx_app role). Reviewed artifact; static structural
-- tests assert the RLS + DML-only invariants without a database.

BEGIN;

CREATE TABLE IF NOT EXISTS credentials (
  deployment_id text NOT NULL,
  tenant_id     text NOT NULL,
  workspace_id  text NOT NULL,
  credential_ref text NOT NULL,
  purpose       text NOT NULL,
  kek_id        text NOT NULL,
  wrapped_dek   bytea NOT NULL,
  dek_nonce     bytea NOT NULL,
  ciphertext    bytea NOT NULL,
  nonce         bytea NOT NULL,
  status        text NOT NULL CHECK (status IN ('ACTIVE', 'REVOKED')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (deployment_id, tenant_id, workspace_id, credential_ref),
  FOREIGN KEY (deployment_id, tenant_id, workspace_id)
    REFERENCES workspaces (deployment_id, tenant_id, workspace_id)
);

ALTER TABLE credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE credentials FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_workspace_isolation ON credentials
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

GRANT SELECT, INSERT, UPDATE, DELETE ON credentials TO agenticx_app;

COMMIT;