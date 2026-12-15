# B06 — Frozen Dependency Manifest (Platform / Frontend / Migrations / CI)

Batch: B06 · Status: **DRAFT — proposed stack APPROVED by reviewer 2026-12-15; final
freeze (lockfile pins + audit + SBOM) pending M2 install** · Date: 2026-12-15
Owner: Coding Agent · Reviewer: zhansheng.lzs (stack approved; freeze pending)
Authority: development plan B06 row ("冻结平台包、前端、迁移与CI依赖版本；本地与CI安装一致，
不导入旧 site-packages") + 技术基线段 ("Python ASGI API、React/TypeScript Web、PostgreSQL
权威元数据与队列、ObjectStore 产物与受控内容、独立 Worker；M0 核验依赖并锁版本；Redis 只在
需要热事件分发/缓存时增加，不是恢复正确性的前提").

> **This document is a proposal for sign-out. No dependency has been installed and no
> `pyproject.toml` / `package.json` has been modified.** Version ranges below are
> PROPOSED; exact pins + content hashes are frozen in lockfiles at M2 install time,
> after this manifest is approved. Nothing here authorizes an install by itself.

## 0. Hard rules (frozen regardless of version choices)

1. **Core isolation.** Platform ASGI / DB / SSO / cloud-adaptation dependencies MUST NOT
   enter the Core (`dashscope-agenticx`) base install. Core `dependencies` stay exactly as
   1.0.2 (§6 below). Platform deps live only in `packages/platform/pyproject.toml`;
   frontend deps only in `web/package.json`.
2. **Local == CI.** Reproducible installs come from hash-pinned lockfiles, not floating
   ranges. The same lockfile resolves identically on a developer machine and in CI.
3. **No old site-packages.** Installs use an isolated virtualenv per package with
   `PYTHONNOUSERSITE=1`; the platform is installed editable from the local checkout. CI
   never imports a pre-existing global environment.
4. **No ad-hoc deps.** Any dependency not in this manifest requires a B06 amendment +
   sign-out before it is added (the platform `pyproject.toml` already states this rule).
5. **Frontend locked independently.** Web has its own lockfile and Node toolchain pin,
   decoupled from the Python resolve.
6. **Security gate.** `pip-audit` (Python) and `npm audit` (web) must report no known
   unresolved vulnerability at sign-out; an SBOM (`cyclonedx-bom`) is generated per env.

## 1. Platform Python package — PROPOSED dependencies

`requires-python = ">=3.11"` (platform may use 3.11+; Core stays 3.10+). Grouped by the
milestone that first needs them. Ranges are compatible-release bounds; exact versions are
lockfile-pinned at install.

### 1.1 ASGI / API surface (M2 identity/admin API; M3/M8 reuse)
| Package | Proposed range | Purpose |
|---|---|---|
| fastapi | `>=0.115,<1` | ASGI API framework (OpenAPI is the page/SDK single source) |
| uvicorn[standard] | `>=0.30,<1` | ASGI server |
| pydantic | `>=2.7,<3` | request/response DTO validation (aligns to frozen schemas) |
| pydantic-settings | `>=2.3,<3` | env/config loading |
| python-multipart | `>=0.0.9,<1` | form / upload parsing (ObjectStore upload) |

### 1.2 Database + migrations (M2 I03 authoritative metadata + queue)
| Package | Proposed range | Purpose |
|---|---|---|
| sqlalchemy[asyncio] | `>=2.0.30,<2.1` | async ORM/Core; UnitOfWork/repositories |
| asyncpg | `>=0.29,<1` | PostgreSQL driver |
| alembic | `>=1.13,<2` | schema migrations (separate migration DB role) |
| greenlet | `>=3.0,<4` | SQLAlchemy async runtime requirement |

### 1.3 Identity / SSO / credentials (M2 I01/I05/I09)
| Package | Proposed range | Purpose |
|---|---|---|
| authlib | `>=1.3,<2` | OIDC client + JWT/JWS verification (iss/aud/sig/exp) |
| cryptography | `>=42,<46` | tenant credential encryption / key wrapping |
| httpx | `>=0.27` | OIDC discovery / IdP sync HTTP (already a Core dep; reuse, do not fork) |

### 1.4 ObjectStore / queue / observability (optional, deferred unless needed)
| Package | Proposed range | Status | Purpose |
|---|---|---|---|
| redis | `>=5,<6` | **OPTIONAL — defer** | hot event dispatch/cache ONLY; not a recovery-correctness prerequisite (plan). PostgreSQL `SKIP LOCKED` is the authoritative queue. |
| oss2 | `>=2.18,<3` | **OPTIONAL — M9** | Aliyun OSS cloud ObjectStore adapter; M2 uses the local-FS reference adapter (no dep). |
| structlog | `>=24.1,<26` | OPTIONAL | structured logging; may reuse stdlib logging instead. |
| opentelemetry-api / -sdk | `>=1.25,<2` | **OPTIONAL — M9** | tracing/metrics for cloud deployment. |

### 1.5 Platform dev / test (extend existing `dev` extra)
| Package | Proposed range | Purpose |
|---|---|---|
| pytest | `>=8.0` | already present |
| pytest-asyncio | `>=0.23` | already present |
| pytest-cov | `>=5.0` | coverage ratchet |
| jsonschema | `>=4.21` | already present (contract validation) |
| referencing | `>=0.35` | already used by contract Registry |
| testcontainers[postgres] | `>=4.7,<5` | **OPTIONAL** — real-Postgres automated tests locally; CI uses a `postgres:16` service container instead. |

## 2. Frontend (Web, M8) — PROPOSED dependencies

Toolchain pin: **Node 24** (matches CI Node-24 runtime upgrade), package manager **npm**
with `package-lock.json` (consistent with the M0-A `.gitignore` narrowing to
`/package.json` `/package-lock.json`). Manifests/lockfile/build config are versioned;
only `node_modules/` and build output are ignored.

| Package | Proposed range | Purpose |
|---|---|---|
| react / react-dom | `>=18.3,<19` | UI runtime |
| typescript | `>=5.5,<6` | typed client |
| vite | `>=5.4,<7` | build/dev server |
| react-router-dom | `>=6.26,<8` | routing |
| @tanstack/react-query | `>=5.50,<6` | server-state / caching |
| zod | `>=3.23,<4` | runtime validation aligned to frozen schemas |
| openapi-typescript | `>=7,<8` | generate TS types from the frozen OpenAPI (single source) |
| tailwindcss | `>=3.4,<4` | styling (OPTIONAL; CSS modules acceptable) |
| vitest | `>=2.0,<4` | unit tests |
| @testing-library/react | `>=16,<17` | component tests |
| jsdom | `>=24,<27` | DOM test env |
| @playwright/test | `>=1.45,<2` | role/API E2E |
| eslint | `>=9,<10` | lint |
| typescript-eslint | `>=8,<9` | TS lint rules |
| prettier | `>=3.3,<4` | format |

## 3. Datastore / migration version pins

| Component | Frozen major | Notes |
|---|---|---|
| PostgreSQL | **16** | authoritative metadata + queue (`FOR UPDATE SKIP LOCKED`); CI service `postgres:16`. Two DB roles: migration/init identity vs business API (plan §10). Application role is non-superuser, RLS enforced, no bypass. |
| Alembic | 1.x | migration tooling; migration role separate from runtime API role. |
| Redis | 7 (OPTIONAL) | only if hot-event dispatch/cache is proven necessary; never a recovery prerequisite. |
| ObjectStore | local-FS reference (M2) → Aliyun OSS (M9) | reference adapter has no extra dep; cloud adapter is `oss2`, deferred. |
| IdP | Keycloak (PROPOSED, containerized) | real OIDC issuer for the §10 real-login + two-tenant gate; a customer-provided IdP may substitute under the same contract. |

## 4. CI dependency freeze (align with existing workflows)

| Item | Frozen value | Source |
|---|---|---|
| actions/checkout | `@v5` | existing test.yml |
| actions/setup-python | `@v6` | existing |
| actions/setup-node | `@v4` (node 24) | proposed for web CI |
| actions/upload-artifact | `@v6` | existing |
| pre-commit | `==4.3.0` (exact) | existing test.yml |
| pip | `>=26.2` | existing |
| setuptools | `>=84.1.0` | existing build-system |
| Python matrix | Runtime UT 3.10/3.13; platform 3.11/3.13 | plan: Core 3.10+, platform 3.11+ |
| Security tooling | `pip-audit`, `cyclonedx-bom` (SBOM); `npm audit` for web | existing package-and-security job, extended to platform + web envs |
| Install method | isolated venv, `PYTHONNOUSERSITE=1`, editable platform from local checkout; `npm ci` from lockfile | rule §0.2/§0.3 |
| Real-Postgres CI | `postgres:16` service container + separate migration/API roles | §10 gate |

## 5. Pinning & lock policy

- **Ranges in manifests, exact pins in lockfiles.** `pyproject.toml` / `package.json`
  carry compatible-release ranges (§1/§2); reproducible installs use hash-pinned
  lockfiles — proposed `uv.lock` (or `requirements.txt` with `--hash`) for the platform,
  `package-lock.json` for web. The lockfile is the frozen artifact B06 signs out.
- **Freeze procedure at M2 install:** resolve → generate lockfile + hashes → `pip-audit`
  / `npm audit` clean → generate SBOM → record exact versions in this manifest's sign-out
  block → reviewer approves. Only then is the manifest FROZEN and installs permitted.
- **Amendments:** adding/bumping a dependency outside the frozen lockfile requires a B06
  amendment + re-sign-out; CI fails on lockfile drift (`uv lock --check` / `npm ci`).
- **Core freeze:** Core lockfile is independent; platform resolve must not change Core's
  installed set (verified by the existing base-scope audit job).

## 6. Core dependency baseline (UNCHANGED — platform deps must not leak here)

From `pyproject.toml` (1.0.2), frozen for reference:
`prompt-toolkit>=3.0`, `rich>=13.0`, `httpx>=0.27`, `certifi>=2026.10.18`, `PyYAML>=6.0`,
`keyring>=25.0`, `packaging>=23.0`, `platformdirs>=4.0`, `tomli>=2.0; python_version<'3.11'`.
Optional extras (tui/providers/web/browser/voice/camera/vision/media/build/dev) unchanged.
**None of §1–§4 may be added to Core base `dependencies`.**

## 7. Resolved decisions (reviewer approved all proposed defaults, 2026-12-15)

1. ASGI framework: **FastAPI** — approved.
2. OIDC/JWT library: **Authlib** — approved.
3. Real IdP for the §10 gate: **Keycloak** container — approved (customer-provided IdP
   may substitute under the same contract).
4. PostgreSQL driver: **asyncpg** — approved.
5. ObjectStore cloud adapter: `oss2` deferred to **M9**; local-FS reference for M2 — approved.
6. Redis: **defer** until hot-event need is proven — approved.
7. Web package manager: **npm + package-lock.json** — approved.
8. Platform Python floor: **3.11** — approved.
9. Observability (structlog / OpenTelemetry): **defer to M9** — approved.
10. Exact version pins + lockfile hashes: finalized at M2 install after infra provisioning
    (real PostgreSQL + IdP) — pending; no install performed by this draft.

## 8. Sign-out block (to be completed at freeze)

- Status: DRAFT (stack approved) → (pending lockfile freeze at M2 install) → FROZEN.
- Exact resolved versions + lockfile sha256: _TBD at M2 install_.
- `pip-audit` / `npm audit` result: _TBD_.
- SBOM artifact refs: _TBD_.
- Reviewer approval: zhansheng.lzs — proposed stack approved 2026-12-15; final freeze
  pending lockfile pins + audit + SBOM at M2 install.

## 9. Exit gate (B06 draft)

Manifest drafted covering platform / frontend / migrations / CI ✅ · Core-isolation and
local==CI rules frozen ✅ · no-ad-hoc-dep + lockfile/hash policy stated ✅ · stack decisions
approved by reviewer (all proposed defaults, 2026-12-15) ✅. **Final freeze (exact lockfile
pins + audit + SBOM) and any install remain gated on the M2 infrastructure provisioning
(real PostgreSQL + IdP) the user is arranging.** This draft performs no install and changes
no `pyproject.toml` / `package.json`.