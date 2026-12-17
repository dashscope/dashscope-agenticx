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
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e ".[dev]" -e packages/platform
# or run tests with explicit source paths:
PYTHONPATH="$(pwd)/src:$(pwd)/packages/platform/src" \
  .venv/bin/python -m pytest packages/platform/tests -q
```

Frozen dependency versions and the CI install matrix are recorded in
`docs/baseline/` (B06). Platform deps (ASGI, DB, SSO, cloud adapters) must
not enter the Core `dashscope-agenticx` base install.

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

## Layout

- `contracts/` — versioned JSON Schema/enums/fixtures registry (M0 batches)
- `tests/contracts/` — contract validation tests
- `docs/baseline/` — B01 baseline manifests
- `docs/implementation-cards/` — per-node construction cards (§22.1)
- `docs/guided-demo-role-handbook.md` — guided trial role walkthroughs + smoke checklist
- `src/dashscope_agenticx_platform/` — implementation (grows per DAG node)
