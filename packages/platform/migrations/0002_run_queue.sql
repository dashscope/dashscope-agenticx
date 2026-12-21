-- 0002_run_queue.sql
-- M2 authoritative run metadata + queue (plan I03). PostgreSQL is the queue
-- authority via FOR UPDATE SKIP LOCKED; Redis is optional hot-event dispatch and
-- is NEVER a recovery-correctness prerequisite (B06 §1.4).
--
-- STATUS: AUTHORED, NOT EXECUTED. Execution + real-Postgres concurrency proof
-- are deferred to infra provisioning (B06 freeze). Static structural tests
-- assert the RLS + SKIP LOCKED invariants without a database.
--
-- Depends on 0001 (agenticx_app role). Same two-role / RLS contract applies.

BEGIN;

CREATE TABLE IF NOT EXISTS task_runs (
  deployment_id text NOT NULL,
  tenant_id     text NOT NULL,
  workspace_id  text NOT NULL,
  run_id        text NOT NULL,
  task_id       text NOT NULL,
  state         text NOT NULL,
  revision      integer NOT NULL DEFAULT 0,
  fencing_token integer NOT NULL DEFAULT 0,
  payload_ref   text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (deployment_id, tenant_id, workspace_id, run_id)
);

-- Partial index serves the queue scan (only QUEUED rows).
CREATE INDEX IF NOT EXISTS task_runs_queued_idx
  ON task_runs (created_at)
  WHERE state = 'QUEUED';

ALTER TABLE task_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_runs FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_workspace_isolation ON task_runs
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

GRANT SELECT, INSERT, UPDATE, DELETE ON task_runs TO agenticx_app;

-- Authoritative claim: the inner SELECT takes a row lock with SKIP LOCKED so
-- concurrent workers never claim the same run; the outer UPDATE bumps the
-- fencing token (stale workers cannot write after takeover). SECURITY INVOKER
-- (default) keeps RLS in force, so a worker only claims runs in its own scope.
CREATE OR REPLACE FUNCTION claim_next_run()
RETURNS task_runs
LANGUAGE sql
AS $$
  UPDATE task_runs
  SET state = 'CLAIMED',
      fencing_token = fencing_token + 1,
      updated_at = now()
  WHERE (deployment_id, tenant_id, workspace_id, run_id) = (
    SELECT deployment_id, tenant_id, workspace_id, run_id
    FROM task_runs
    WHERE state = 'QUEUED'
    ORDER BY created_at
    FOR UPDATE SKIP LOCKED
    LIMIT 1
  )
  RETURNING *;
$$;

COMMIT;