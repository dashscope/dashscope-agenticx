# Platform PostgreSQL migrations (M2)

**Status: AUTHORED, NOT EXECUTED.** These SQL artifacts are reviewed deliverables
for the infrastructure-independent part of M2. Running them, wiring Alembic, and
proving real-PostgreSQL RLS isolation + queue concurrency are **deferred** until
the user provisions PostgreSQL/IdP and the B06 dependency freeze is signed out.
No database driver is imported and no dependency is installed by this directory.

## Files (apply in order)

| File | Contents |
|---|---|
| `0001_identity_tenancy.sql` | Two-role model; `tenants`, `workspaces`, `identities`, `memberships`; RLS enable+force; tenant / tenant+workspace isolation policies; DML-only grants to the app role. |
| `0002_run_queue.sql` | `task_runs` authoritative metadata + queue; RLS; partial queue index; `claim_next_run()` using `FOR UPDATE SKIP LOCKED` + fencing-token bump. |

## Frozen invariants (asserted by static tests, no DB required)

- **Two roles.** `agenticx_migrator` (migration/init, owns schema) is separate
  from `agenticx_app` (business API). The app role is `NOSUPERUSER`,
  `NOCREATEDB`, `NOCREATEROLE`, **`NOBYPASSRLS`** — it can never escape RLS.
- **RLS on every scoped table.** Each `CREATE TABLE` has `ENABLE ROW LEVEL
  SECURITY` + `FORCE ROW LEVEL SECURITY` + a `CREATE POLICY`.
- **Fail-closed predicates.** Policies compare each row to
  `current_setting('app.deployment_id'/'app.tenant_id'/'app.workspace_id', true)`
  set per-transaction from the authenticated principal. A missing setting yields
  NULL → predicate false → no rows visible.
- **Tenant + workspace boundaries.** Tenant-scoped tables filter on
  deployment+tenant; `memberships` and `task_runs` additionally filter on
  workspace. `WITH CHECK` blocks writing a row into another scope.
- **PostgreSQL is the queue authority.** `claim_next_run()` claims via
  `FOR UPDATE SKIP LOCKED`; Redis is optional and never a recovery prerequisite.
- **DML-only grants.** The app role gets `SELECT/INSERT/UPDATE/DELETE`, never
  DDL/ownership.

## Deferred to infra provisioning (full M2)

- Alembic env wiring + `alembic upgrade head` against a real `postgres:16`.
- Separate migration/API DB roles created in the real cluster; RLS verified by
  a two-tenant connection test (tenant A cannot read tenant B).
- Real-IdP (Keycloak) login feeding `app.*` settings; two-tenant integration gate.
- B06 lockfile freeze (pins + `pip-audit` + SBOM) before any install.

The record schemas these tables persist are the single-authority M2 contracts in
`../contracts/schemas/M2/` (Tenant, Workspace, Identity, Membership). The
in-memory storage doubles in
`../src/dashscope_agenticx_platform/identity/stores.py` enforce the same
isolation contract for automated tests until the real database is available.