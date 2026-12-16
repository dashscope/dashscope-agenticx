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

## Layout

- `contracts/` — versioned JSON Schema/enums/fixtures registry (M0 batches)
- `tests/contracts/` — contract validation tests
- `docs/baseline/` — B01 baseline manifests
- `docs/implementation-cards/` — per-node construction cards (§22.1)
- `src/dashscope_agenticx_platform/` — implementation (grows per DAG node)
