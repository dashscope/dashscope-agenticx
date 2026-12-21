# dashscope-agenticx-platform

Enterprise governance services for AgenticX v1.1.0: API, workers,
environment manager/supervisor, identity/tenancy, tool/connection
governance, usage/audit ledgers. This is the **only** Python implementation
root for the platform (plan §3.1); API/Worker/EnvironmentManager are
entrypoints of this package, not separate implementations.

## Development install (M0)

The platform depends on the local Runtime checkout, never on a remote
release during development:

```bash
# from repo root
uv venv --python 3.13 packages/platform/.venv
uv pip install --python packages/platform/.venv/bin/python \
  -e ".[dev]" -e packages/platform
# or run tests with explicit source paths:
PYTHONPATH="$(pwd)/src:$(pwd)/packages/platform/src" \
  packages/platform/.venv/bin/python -m pytest packages/platform/tests -q
```

`packages/platform/.venv` is the single platform environment: every command in
this README (tests, Web preview, guided trial, local SQLite Admin API) uses it.
The Core-only environment from the repository [README](../../README.md) is
separate, so platform deps (ASGI, DB, SSO, cloud adapters) never enter the
Core `dashscope-agenticx` base install.

Frozen dependency versions and the CI install matrix are recorded in
`docs/baseline/` (B06).

## Local enterprise Web preview

From the repository root, with the platform development environment already
available (no Node build, PostgreSQL, IdP, or API key needed):

```bash
PYTHONPATH="$PWD/src:$PWD/packages/platform/src" \
  packages/platform/.venv/bin/python -m dashscope_agenticx_platform.web.preview
```

Open `http://127.0.0.1:8765` (override with `--port`). Sign in as `north-demo`
or `south-demo` with password `demo-only`, then click **执行 Agent**. The same
order/payment reconciliation runs through the real Core Agent Loop with a
deterministic offline provider and two tenant-scoped read-only fixture tools.
The north result is ¥5.00 unmatched (`N-102`); the south result is ¥143.00
(`S-202`). Log out and switch accounts (or use a private window) to check
that only the current account's task history and results are visible.

This is a source-checkout, loopback-only preview: synthetic data, demo
accounts, an in-process queue/worker, and in-memory task records discarded
on restart. It proves neither real SSO nor PostgreSQL tenant isolation,
external LLM calls, durable tasks, production authorization, or deployable
Web Lite. Do not expose it through a proxy or use real credentials or data.

## Local enterprise guided trial

The same loopback app also serves a guided enterprise trial at
`http://127.0.0.1:8765/guided` (quick reconciliation at `/` is unchanged).
Sign in with `{tenant}-{persona}` accounts (`north`/`south` ×
employee/employee2/approver/admin/auditor/developer), password `demo-only`.
It walks 核对证据 → 审批 → 唯一发送 → 业务回执 → 验收 across two tenants and
five human roles plus a Worker service identity, with every business state
derived from authoritative in-memory records. Batch-B governance demos cover
candidate publish/rollback, concurrency caps, lost-receipt reconciliation, a
fixed-program reference environment, and an in-process egress precheck.

Honesty label: **本地企业引导试用：真实 Runtime + 可运行的参考治理 + 合成宿主** —
in-memory records lost on restart, offline deterministic provider, reference
environment is **not** a strong sandbox, zero cloud tokens/cost, loopback only.
See the [role handbook](docs/guided-demo-role-handbook.md) for per-role
walkthroughs, forbidden actions, demo markers, and a manual browser smoke
checklist. Real IdP/PG/network/cloud/production entry remain gated (batch C).

## Local identity storage without PostgreSQL

`SQLiteIdentityAdapter` implements the same `TenancyStore`, `IdentityStore`
and `MembershipStore` protocols as the PostgreSQL adapters. It persists
Tenants, Workspaces, Identities and Memberships in one local file using the
Python standard library (`sqlite3`, SQLite 3.35+). No database server or new
Python dependency is needed. PostgreSQL is still the default and there is no
automatic fallback from a failed PostgreSQL connection.

To run the Admin API with local storage, use your configured OIDC issuer
and audience. From the source checkout with the platform venv ready:

```bash
mkdir -p .agenticx
export AGENTICX_OIDC_ISSUER='https://idp.example/realms/your-realm'
export AGENTICX_OIDC_AUDIENCE='your-admin-audience'
PYTHONPATH="$PWD/src:$PWD/packages/platform/src" \
  packages/platform/.venv/bin/python -m dashscope_agenticx_platform.api \
  --sqlite "$PWD/.agenticx/local-identity.sqlite3"
```

Unset `AGENTICX_DATABASE_URL` and `ALEMBIC_DATABASE_URL` for this mode. The
file is initialized on first use; do not run the PostgreSQL Alembic entrypoint
against it. The API binds only `127.0.0.1` or `::1` and still verifies OIDC
bearer tokens and applies the same admin roles. The API exposes only the
existing admin routes. A trusted local integration can seed a Workspace,
Identity and initial Membership through the storage protocols; this option
creates no default accounts and grants no permissions on startup.

To try the adapter itself without an IdP, call it from Python as the trusted
host (the direct storage API is not an end-user authentication boundary):

```python
import asyncio

from dashscope_agenticx_platform.identity.sqlite_stores import (
    SQLiteIdentityAdapter,
)

async def main():
    path = ".agenticx/local-identity.sqlite3"
    scope = {"deployment_id": "local", "tenant_id": "example"}
    db = await SQLiteIdentityAdapter.open(path)
    if await db.get_tenant(scope, "example") is None:
        await db.create_tenant(scope, {**scope, "display_name": "Example"})
    reopened = await SQLiteIdentityAdapter.open(path)
    print(await reopened.get_tenant(scope, "example"))

asyncio.run(main())
```

**Scope:** local development, demos and trusted host integration. Scope is
checked by the application adapter, **not** by database row-level security.
Keep the file private and do not expose this mode through a proxy. It does not
replace the PG queue, credential vault, task persistence or production
isolation. The no-IdP `/guided` trial remains separate and in-memory.

## Layout

- `contracts/` — versioned JSON Schema/enums/fixtures registry (M0 batches)
- `tests/contracts/` — contract validation tests
- `docs/baseline/` — B01 baseline manifests
- `docs/implementation-cards/` — per-node construction cards (§22.1)
- `docs/guided-demo-role-handbook.md` — guided trial role walkthroughs + smoke checklist
- `src/dashscope_agenticx_platform/` — implementation (grows per DAG node)
