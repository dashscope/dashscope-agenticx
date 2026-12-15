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

## Layout

- `contracts/` — versioned JSON Schema/enums/fixtures registry (M0 batches)
- `tests/contracts/` — contract validation tests
- `docs/baseline/` — B01 baseline manifests
- `docs/implementation-cards/` — per-node construction cards (§22.1)
- `src/dashscope_agenticx_platform/` — implementation (grows per DAG node)