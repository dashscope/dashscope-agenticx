# B06 — Frozen Dependency Manifest (Platform / Frontend / Migrations / CI)

Batch: B06 · Status: **FROZEN — reviewer signed out 2026-12-16 (DB+IdP scope)**
(stack approved 2026-12-15; lockfile pins + pip-audit clean + SBOM generated and
approved 2026-12-16) · Date: 2026-12-16
Owner: Coding Agent · Reviewer: zhansheng.lzs (FROZEN sign-out given 2026-12-16)
Authority: development plan B06 row ("冻结平台包、前端、迁移与CI依赖版本；本地与CI安装一致，
不导入旧 site-packages") + 技术基线段 ("Python ASGI API、React/TypeScript Web、PostgreSQL
权威元数据与队列、ObjectStore 产物与受控内容、独立 Worker；M0 核验依赖并锁版本；Redis 只在
需要热事件分发/缓存时增加，不是恢复正确性的前提").

> **Freeze artifacts generated 2026-12-16 for the DB+IdP scope; install still gated on
> reviewer sign-out.** The B06-approved ranges (§1.1–1.3 + §1.5 dev/test) are now declared
> in `packages/platform/pyproject.toml`; `uv.lock` (hash-pinned) + `pip-audit` (clean) +
> CycloneDX SBOM are generated under `docs/baselines/B06-freeze/`. **No dependency has been
> installed into the project venv yet** — that happens only after FROZEN sign-out. Core
> (`pyproject.toml` root) `dependencies` are UNCHANGED; no `package.json` modified.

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
| cryptography | `>=51.0.1,<52` | tenant credential encryption / key wrapping. **AMENDED at freeze** from proposed `>=42,<46`: pip-audit found 13 vulns in 45.0.7 (see §8); 51.0.1 matches the proven .venv baseline and is clean. |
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
10. Exact version pins + lockfile hashes: **finalized 2026-12-16** (§8.1/§8.2) for the
    DB+IdP scope; cryptography amended to 51.0.1 for a clean audit (§8.3). Install into
    the project venv pending reviewer FROZEN sign-out; no install performed yet.

## 8. Sign-out block (freeze artifacts ready 2026-12-16 — pending reviewer FROZEN)

- Status: stack approved 2026-12-15 → **freeze artifacts generated 2026-12-16** →
  **pending reviewer sign-out → FROZEN** → install permitted.
- Scope frozen now: platform Python §1.1–1.3 (ASGI/DB/IdP) + §1.5 dev/test, for the
  DB+IdP integration. §1.4 optional (redis/oss2/structlog/otel) and §2 frontend remain
  DEFERRED to their milestones via B06 amendment.

### 8.1 Exact resolved direct dependencies (uv.lock)

| Package | Pin | Package | Pin |
|---|---|---|---|
| fastapi | 0.168.1 | sqlalchemy | 2.0.59 |
| uvicorn | 0.57.0 | asyncpg | 0.32.0 |
| pydantic | 2.14.4 | alembic | 1.20.1 |
| pydantic-settings | 2.16.4 | greenlet | 3.5.6 |
| python-multipart | 0.0.34 | authlib | 1.9.11 |
| cryptography | **51.0.1** (amended) | httpx | 0.29.0 |
| pytest | 9.2.0 | pytest-asyncio | 1.5.0 |
| pytest-cov | 7.1.0 | jsonschema | 4.26.0 |
| referencing | 0.37.0 | testcontainers | 4.15.0 |

Total resolved (incl. transitive): 58 packages. Test pins (pytest 9.2.0 /
pytest-asyncio 1.5.0 / pytest-cov 7.1.0 / jsonschema 4.26.0 / referencing 0.37.0)
match the current green .venv baseline exactly — no test-suite version jump.

### 8.2 Frozen artifacts + sha256

| Artifact | Path | sha256 |
|---|---|---|
| Lockfile (hash-pinned) | `packages/platform/uv.lock` | `33dd186f3068b725610e7d11e7a658e88085c9676823a1ed4ec9a657347a2ccf` |
| Requirements (hash-pinned, readable) | `docs/baselines/B06-freeze/requirements.txt` | `ae9d08ed1c4919b675fa73cd9dd6aa18260199ac8b582470ab0d298c501e5381` |
| SBOM (CycloneDX 1.6, 36 components) | `docs/baselines/B06-freeze/sbom.cdx.json` | `71efc893a18aa7d5b5b6a466ef7599c8029cfb604166d5df6f2a9a5f3c7cfd1b` |
| pip-audit report (JSON) | `docs/baselines/B06-freeze/pip-audit.json` | `fb003a502052b07609c207426ca710e23e826fc8c69a88ffe9aeeecc475546c7` |

### 8.3 Security gate result

- `pip-audit --no-deps -r requirements.txt`: **No known vulnerabilities found**
  (36 packages audited, 0 with vulns), exit 0.
- **Amendment recorded:** proposed `cryptography>=42,<46` resolved to 45.0.7, which
  pip-audit flagged with 13 findings (PYSEC-2026-2141 / -35 / -36 / -3552 / -3553 /
  -3554, GHSA-537c-gmf6-5ccf; fix versions up to 50.0.0). Range amended to
  `>=51.0.1,<52` → 51.0.1 (matches proven .venv baseline) → re-audit clean.
- `npm audit`: **N/A this freeze** — frontend (§2) deferred, no web install performed.

### 8.4 Reviewer approval

- zhansheng.lzs — proposed stack approved 2026-12-15. **FROZEN sign-out GIVEN
  2026-12-16** for the DB+IdP scope (§8.1–8.3: pins + clean audit + SBOM +
  cryptography amendment reviewed and approved). Install into the isolated platform
  venv and the DB+IdP integration are now permitted. §1.4 optional / §2 frontend
  remain deferred to their milestones via amendment.

## 9. Exit gate (B06 freeze artifacts)

Manifest drafted covering platform / frontend / migrations / CI ✅ · Core-isolation and
local==CI rules frozen ✅ · no-ad-hoc-dep + lockfile/hash policy stated ✅ · stack decisions
approved by reviewer (2026-12-15) ✅ · **exact lockfile pins + hash-pinned requirements +
clean pip-audit + CycloneDX SBOM generated 2026-12-16 (§8) ✅** · cryptography range amended
for a clean audit ✅. Platform ranges declared in `packages/platform/pyproject.toml`; Core
root `pyproject.toml` UNCHANGED; no `package.json` modified. **Install into the project venv
and the DB+IdP integration remain gated on reviewer FROZEN sign-out (§8.4).** No project-venv
install performed by this freeze step (audit/SBOM tooling ran via ephemeral `uvx`).