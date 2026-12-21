# DB / IdP / SLS 联调任务清单与验收 Checklist

Status: **DB + IdP 联调已执行（PARTIAL）— SLS/HTTP/沙箱待 infra** · Date: 2026-12-16
Owner: Coding Agent · Reviewer: zhansheng.lzs (B06 FROZEN 已签出；DB+IdP 授权执行)
Authority: 开发计划 `md/agenticx-1.1.0-development-plan.md`（I/J/U/T/S 门禁）、
安全专题 `md/agenticx-1.1.0-agent-security-foundation-spec.md` §10（SEC01–12）、
B06 依赖清单 `docs/baselines/B06-dependency-manifest.md`、迁移
`migrations/README.md`，以及 M2/M4-A/M5-A/M3-A/M4-B/M3-B/M5-B 各卡片的
**Deferred** 段。本文件把每个"真实退出门禁"拆成**可执行测试项**，并逐条标注
它对应的卡片 deferred 项与计划门禁编号。

> 本清单只描述"联调要做什么、怎么验"。当前所有里程碑均为 **PARTIAL（内存
> double 上证明策略/权威逻辑）**，本清单列出的真实门禁**尚未满足**。内存 double
> 当初按真实隔离契约编写（`_scope_key` ↔ RLS 谓词、UoW staging ↔ 真实事务、
> 状态机读冻结 JSON），因此联调 = **在同一契约后把 double 换成真适配器 + 证明
> 下列门禁**，不是重新设计。

> **按能力查阅** → [capability-index.md](capability-index.md)（长期导航：身份与
> 租户 / 工具与连接 / 任务执行与恢复 / 计量与审计 / 专家与 Skills / 部署与运维）。
> 本清单是**交付/联调状态总表**；能力索引把每个主题指向当前实现、对外契约与验证证据。

> **状态标注约定（snapshot vs measured）**：
> - **measured(日期)** = 该日在本机**实际执行/探测**得到的结果（如 §1 环境探测、
>   内存 double 的 platform pytest 套件、此前获授权的 DB/IdP 真集成跑）。
> - **snapshot(2026-12-16)** = 分支对照评审当日的**计划派生交付状态断言**，
>   本轮修复**未重新实测**；其真实基础设施退出门禁仍 **PARTIAL/未满足**。
>
> §3–§8 记录的是此前获授权执行的 DB/IdP 联调（PARTIAL），本轮未重跑真 infra。

> **本轮修复实测更新 · measured(2026-12-17)**：纯逻辑发现 3/4/5/6/7/8 + 发现 2
> 的 sender 授权上下文已修复，经 platform pytest 实测 **1939 passed / 78 skipped**
> （内存 double；真 infra 集成按 env 缺失自动 skip）；发现 1 仅修打包元数据
> （jsonschema/referencing 提升为运行时依赖 + web 镜像 CMD 改用 preview app）。
> **未** install、**未**接真 infra、**未**签出（signouts.json 全 DRAFT）、**未** push。
> 仍 gated 的项（实际安装/启动、真实 Worker 纵切、容器 PG/IdP 重跑、wheel 构建
> smoke、入口点 api/kernel `__main__` + db.migrate、wheel 资源打包、B06 重签出、
> 正式发布）逐条见 [gap-report-1.1.0.md](gap-report-1.1.0.md)，**均未验收**。

> **企业引导试用实测更新 · measured(2026-12-17)**：在既有 loopback preview app 上
> 接通 `/guided` 企业引导试用（A1–A7 + B1–B5 + D1，本地提交未 push），platform
> pytest 实测 **2083 passed / 78 skipped**（含 `tests/web/guided/` 110 项 HTTP
> E2E）；Core UT **3497/5** 不变。**未**新增依赖、**未**接真 infra、**未**改
> Core/契约、**未**签出/push。诚实标签：真实 Runtime + 可运行的参考治理 + 合成宿主
> （内存重启即失/离线 Provider/参考环境非强沙箱/零外呼/无云费用）；真实
> IdP/PG/网络/云/生产入口/强沙箱/正式签出仍 gated（批次 C）。详见 §16.1 与
> [guided-demo-role-handbook.md](guided-demo-role-handbook.md)。

> **生产入口与 wheel 资源轮 · measured(2026-12-18)**：api / db.migrate / kernel
> 三个入口已实现（fail-closed；worker **故意**非零退出），wheel 运行资源由
> `setup.py` + `_resources_build.py` 复制进包内 `_resources/`，解析收敛到
> `contracts/paths.py`（完整性校验 + 启动期一次解析 + 失败不回退）。platform pytest
> 实测 **2148 passed / 78 skipped**；pre-commit 全绿。**仍未验收**：真实 wheel
> 构建/安装（`platform-wheel-smoke` CI job 已写但**未跑过**；workflow 只在 main
> push / 面向 main 的 PR 触发）、容器启动、真实 PG/IdP、真实 Worker 纵切。
> 可部署 profile **不再启动未实现的 Worker**（仅 `worker_diagnostic`，
> `restart: no`）；结构校验通过 **≠** `reference_full` 可部署。详见
> [gap-report-1.1.0.md](gap-report-1.1.0.md) §1.1 与 §6。

---

## 0. 硬约束（执行前必须遵守）

- **B06 冻结前不得 install 任何依赖**（B06 §0.4 / 各卡片 deferred 末条）。
  真适配器要 import `asyncpg/sqlalchemy/alembic/authlib/fastapi`，这些当前未装；
  写适配器代码本身也 gated 在冻结 + install 之后。
- **Core 不可改**：`src/dashscope_agenticx/**` 不动；平台依赖不得泄漏进 Core base。
- **不改 `pyproject.toml` / `package.json`**，除非走 B06 增补 + 签出。
- **不造假证明**：不用 SQLite 冒充 PostgreSQL RLS；不用临时 allow / 假审计 /
  Mock 安全控制替代节点验收（计划 M3-B 退出门禁明文禁止）。
- **SLS SDK 不在 B06**：需一次 B06 增补 + 签出才能加（见 §6）。
- **push & PR 仍需用户显式确认**；本清单执行不改变该门禁。

---

## 1. 环境就绪评估（本机实测）· measured(2026-12-16)

| 组件 | 状态 | 说明 |
| --- | --- | --- |
| 网络 → pypi.org | **可达 (200)** | `uv`/`pip` 可拉包 |
| 网络 → docker.io / ghcr.io | **可达 (401 鉴权挑战)** | 可拉镜像 |
| Docker CLI | 存在 (`/opt/homebrew/bin/docker`) | 走 **colima** |
| Docker daemon | **未运行** | `~/.colima/default/docker.sock` 连不上；需 `colima start` |
| 本地 postgres/psql/initdb | ** absent** | 无原生 PG，需容器或远程实例 |
| `uv` / `brew` / `pip` | 存在 | 可装依赖（需授权 + B06 冻结） |
| Python 驱动 | `cryptography`/`pydantic`/`sqlite3` 在；`asyncpg`/`sqlalchemy`/`alembic`/`authlib`/`fastapi`/`uvicorn`/`redis`/`oss2` **均 absent** | 待 B06 冻结后装 |
| SLS / Aliyun 凭据 | **未提供** | 需用户云账号（见 §6 / §11） |

结论：**技术上本机可完成大部分联调**（网络通 + colima 可起 PG/Keycloak 容器），
但属于系统级改动且推翻"不装依赖"约束，**必须先拿到用户明确授权 + 过 B06 冻结**。
SLS 真实投递需用户阿里云凭据，无法凭空 provision。

---

## 2. 阶段 0 — B06 依赖冻结门禁（任何 install 前）

对应：M2/M4-A/M5-A/M3-A deferred 末条 "B06 final freeze before ANY install"；
计划 B06 行 "本地与 CI 安装一致，不导入旧 site-packages"。

代码/文档工作：
- [ ] **B06-01** resolve 平台依赖 → 生成 hash 锁文件（`uv.lock` 或
  `requirements --hash`）：`fastapi/uvicorn/pydantic/pydantic-settings/
  python-multipart`、`sqlalchemy[asyncio]>=2.0.30/asyncpg/alembic/greenlet`、
  `authlib/cryptography/httpx`；可选 `redis(defer)/oss2(M9)/structlog/
  opentelemetry(M9)`；测试 `testcontainers[postgres]`（可选）。
- [ ] **B06-02** `pip-audit`（PyPI）+ `npm audit`（前端）干净，无未处置漏洞。
- [ ] **B06-03** 生成 `cyclonedx-bom` SBOM，记录精确版本。
- [ ] **B06-04** SLS SDK 增补条目（若做真实 SLS）：版本 + 理由 + 签出。
- [ ] **B06-05** 隔离 venv（`PYTHONNOUSERSITE=1`），不导入旧 site-packages；
  本地 == CI 同一锁文件。
- [ ] **B06-06** Reviewer 签出 → 状态 DRAFT→**FROZEN** → 才允许 install。

通过判据：锁文件 + SBOM + audit 干净 + 签出齐全；`pip install` 仅从锁文件装。
**未过此门禁，后续所有阶段不得开始。**

---

## 3. 阶段 1 — 基础设施 provisioning

对应：M2 deferred "Real PostgreSQL 16 provisioning / real cluster roles"；
B06 "PostgreSQL 16 frozen / Keycloak container IdP / local-FS ObjectStore"。

- [x] **INFRA-01** PostgreSQL 16 实例。**DONE**：colima 容器 `agenticx-pg`
  （`postgres:16`，127.0.0.1:5432，db agenticx）。
- [x] **INFRA-02** 双角色。**DONE**：`agenticx_migrator` + `agenticx_app`
  （`rolsuper=f rolbypassrls=f`，仅 DML grant，DDL 被拒 42501）。
- [x] **INFRA-03** Keycloak 容器 + realm/client/测试用户。**DONE**：
  `agenticx-kc`（Keycloak 26.0，127.0.0.1:8080），realm agenticx，两租户
  human（alice/bob）+ service client。
- [ ] **INFRA-04** ObjectStore：M2 用本地 FS 参考适配器（OSS 推到 M9）。
  **PENDING**。
- [ ] **INFRA-05**（SLS 联调才需）阿里云 SLS project/logstore + 凭据，或本地
   stand-in Sink。**PENDING**（需用户阿里云凭据；stand-in 只证 outbox/审计）。

通过判据：PG 可连、双角色权限正确、Keycloak 可发 token——**已满足**；
ObjectStore 读写待 INFRA-04。

---

## 4. 阶段 2 — DB（PostgreSQL）联调

对应 deferred：
- M2 "Alembic env wiring / `alembic upgrade head` / real cluster roles /
  **real-Postgres RLS two-tenant connection proof**"。
- M4-A "Real PostgreSQL persistence + multi-repository atomicity (real tx) /
  Real 2-worker tenant-fair queue (SKIP LOCKED) / real lease expiry under load /
  J03/J08 per-boundary kill/restart / orphan-object GC / cross-store recovery"。
- M5-A "Real PostgreSQL atomic ledger writes + concurrent settlement under load"。
- M5-B "Real PostgreSQL persistence of manifest/usage/reservation/audit/case +
  cross-store UoW"。

### 4.1 代码工作
- [x] **DB-C1** Alembic env 接线（asyncpg/SQLAlchemy），`alembic upgrade head`
  执行 `migrations/0001_identity_tenancy.sql` + `migrations/0002_run_queue.sql`。
  **DONE**：`migrations/env.py` + `versions/0001,0002`（raw asyncpg simple-query
  执行多语句批；`exec_driver_sql`  prepared 协议会 f405，故走
  `driver_connection.execute` + `await_only`）。clean state `upgrade head` →
  `alembic_version=0002`，5 表 5 策略，两角色 `rolsuper=f rolbypassrls=f`。
  （IDP-C2 vault `0003`、IDP-C5 epoch `0004`、IDP-C4 授权证据 `0005` 后续将
  head 推进至 `0005`，9 表 9 策略。）
- [~] **DB-C2** 真实 repository 适配器替换 `MemoryStore` double。
  **PARTIAL**：`identity/pg_stores.py`（PgTenancyStore/PgIdentityStore/
  PgMembershipStore）+ `repositories/pg_queue.py`（PgRunQueue）已实现并真 PG
  证明。`repositories/{tasks,actions,approvals,batches,checkpoints}`、
  `metering/{usage,reservation,audit}`、`security/cases` 仍为 double——**需先
  增补对应表迁移**（当前仅 identity+queue SQL），属 M4/M5 DB 持久化 deferred。
- [~] **DB-C3** 真实 `UnitOfWork` 包一个 DB 事务。**PARTIAL**：`db/pg.py`
  `scoped_transaction` 已把 identity/queue 每次操作包进真事务；跨 store
  （动作+Audit+Reservation+Outbox+Case）同一真实事务待 M4/M5 表就绪。
- [x] **DB-C4** 每事务从已认证 principal 设
  `app.deployment_id/tenant_id/workspace_id`（喂 RLS）。**DONE**：
  `set_config(..., true)` 事务局部，连接归还池前自动失效，不泄漏给下一借用者。
- [x] **DB-C5** `claim_next_run()` 真 `FOR UPDATE SKIP LOCKED` + fencing bump。
  **DONE**：4 worker 并发 drain 24 run，无重复认领，fencing 0→1。
  **陷阱**：函数 `RETURNS task_runs` 复合类型，无 QUEUED 行时 UPDATE 影响 0 行
  → 返回 NULL 复合，`SELECT *` 展开成**一行全 NULL**（非零行）；适配器以
  `run_id IS NULL` 判"无可认领"，否则死循环。

### 4.2 可执行测试项（真 PostgreSQL，非内存）
- [x] **DB-RLS-01**（I03 / M2）两租户 × 两 workspace × human/service 矩阵：
  自 scope 可见、跨租户/跨 workspace 不可见。**DONE**：
  `tests/integration/test_pg_rls_isolation.py`（11 项，真 PG 0.6s 绿）。
- [x] **DB-RLS-02**（I03 / M2）缺 `app.*` setting → NULL 谓词 → **零行可见**
  （fail-closed）；`agenticx_app` 无 `BYPASSRLS`、DDL 被拒（42501）；跨租户
  INSERT 被 RLS WITH CHECK 拒（42501）。**DONE**。（`SET ROLE` 提权未单测：
  app 角色非超级且无成员授予，结构上不可提权。）
- [ ] **DB-RLS-03**（I03）JOIN / 统计 / 导出路径不漏他租户行。**PENDING**：
  当前 list 为单表查询；多表 JOIN/聚合导出路径待补测。
- [ ] **DB-TX-01**（M4-A/M5-B）动作 + Audit + Reservation + Outbox 同事务；
  注入 Audit 失败 → **整笔回滚**。**PENDING**：需 M4/M5 表迁移。
- [ ] **DB-TX-02**（M5-A）并发结算/预留竞争不重复扣减；超额预留真阻止。
  **PENDING**：需 metering 表迁移。
- [~] **DB-Q-01**（J02 / M4-A）≥2 Worker 真 SKIP LOCKED：重复投递不双跑、
  fencing bump。**PARTIAL DONE**：`test_pg_queue.py` 证明 4 worker 无重复认领
  + scope 限制 + fencing 0→1。**过期租约回收 / 旧 Worker 复活写被 fencing 拒**
  待 lease 列 + 带 fencing 的写路径（当前 task_runs 无 lease/heartbeat 列）。
- [ ] **DB-Q-02**（J02）负载下 lease 过期 + 续约：在途 Run 不被误抢。
  **PENDING**：需 lease schema。
- [ ] **DB-REC-01**（J03 / M4-A）每边界 kill/restart + Checkpoint 持久恢复。
  **PENDING**：需 checkpoint 表 + 进程监督。
- [ ] **DB-REC-02**（J08 / M4-A）环境丢失 / 孤立对象 / 坏 digest → GC + 恢复。
  **PENDING**：需 M4 表 + 环境存储。
- [ ] **DB-IDEM-01**（U02 / M5-A）乱序/重复投递不重复计费；服务主体不冒充人员。
  **PENDING**：需 ledger 表（DB 约束侧）；归因逻辑已在内存 double 证明。

通过判据：两租户 RLS 连接证明（DB-RLS-01/02）是 M2 硬门禁——**已满足**。
队列权威无重复认领（DB-Q-01 核心）——**已满足**；lease/恢复/计费/跨 store
原子性随 M4/M5 表迁移后续联调。

> **执行证据（2026-12-16）**：postgres:16.16 容器 `agenticx-pg`
> （127.0.0.1:5432，db agenticx），`agenticx_app` 经 TCP 连接。
> `AGENTICX_TEST_PG_DSN` + `AGENTICX_TEST_OIDC_BASE` 设置时 `tests/integration`
> **70 passed**（DB + IdP 全门禁）；未设置时干净跳过，全套
> **939 passed, 78 skipped**（CI 无基础设施仍绿）。

---

## 5. 阶段 3 — IdP（Keycloak OIDC）联调

对应 deferred：
- M2 "Real IdP (Keycloak) login (I01) + iss/aud/sig/exp verification / credential
  vault encryption / key wrapping (I05/I09) / identity/admin API (I02/I03) /
  IdP sync"。
- M5-A "Real IdP attribution (human vs service principal proof)"。
- M3-A "Real distributed revocation-epoch authority + recovery-generation source /
  real Connector source-ACL enforcement and online IdP re-verification /
  real mTLS/workload identity sender_binding"。
- M5-B "real IdP trusted-identity source"。

### 5.1 代码工作
- [x] **IDP-C1** 真实登录 I01：iss/aud/sig/exp 校验；登录结果喂 `app.*`
  （接 DB-C4）。**DONE**：`identity/oidc.py` `OidcVerifier`（**joserfc**——
  authlib 1.9 传递依赖、非弃用 JOSE 库；`authlib.jose` 已 deprecated）+ httpx
  取 JWKS。`tests/integration/test_oidc_rls_e2e.py` 证明 Keycloak 登录派生
  principal → `set_scope` 喂真 PG → RLS 按 principal 隔离两租户。
- [x] **IDP-C2** 凭据 vault 加密 / key wrapping（cryptography，I05）。
  **DONE**：`security/envelope.py` `EnvelopeCipher`（AES-256-GCM 信封加密：
  每凭据随机 DEK 加密 secret，DEK 由调用方注入的 KEK 包裹；仅持久化
  wrapped_dek/ciphertext/nonce，明文与解包 DEK 永不落库）+
  `identity/pg_vault.py` `PgCredentialVault`（实现 `CredentialResolver`，
  store/describe/revoke 仅返回元数据，resolve 为可信 sender 路径返回材料）。
  迁移 `0003_credential_vault.sql`（credentials 表，FORCE RLS 工作空间隔离，
  DML-only grant，已 alembic upgrade head 应用至真 PG，head=0003）。
  KEK 注入/env-KMS 与密钥轮换（多 KEK）待真实部署；I09 同步见 IDP-C4。
- [x] **IDP-C3** 身份/admin API（I02/I03）：平台/租户管理员区分，成员越权拒绝，
  审计员不可写。**DONE**：`identity/admin_authz.py` `AdminAuthorizer`（真实
  OIDC principal + `PgMembershipStore` RLS 角色）+ `api/admin.py`
  `create_admin_app`（FastAPI：POST /admin/tenants、POST /admin/memberships、
  GET /admin/identities；每路由先 OidcVerifier 验签→principal，再 AdminAuthorizer
  鉴权，后触 PG store；验签失败 401，鉴权/scope 失败 403，绝不返回凭证明文）。
  权限模型：平台管理员（verified `platform_admin` claim）独占建/管租户；租户
  OWNER/ADMIN 仅管本租户成员，MEMBER 不可授予/升权，仅 OWNER 可授 OWNER/ADMIN
  （ADMIN 不可自升），VIEWER 审计员只读，跨租户经 RLS 不可见→fail-closed。
  `oidc.py` principal 增 `platform_admin`；`kc_provision.py` 增 carol(MEMBER)/
  dave(VIEWER)/root(platform-admin) 用户。真 Keycloak 令牌 + 真 PG membership
  经 httpx ASGITransport 在进程内证明（`test_idp_admin.py` 8 项）。
  **deferred**：I03 完整管理面（租户/工作空间 CRUD、身份生命周期）与生产
  uvicorn 部署/路由挂载待后续；当前为 I02 鉴权门禁最小可证面。
- [x] **IDP-C4** IdP 同步 + 授权证据/epoch Store（I09）。**DONE**：
  `identity/sync.py` `IdpSynchronizer`（真实 Keycloak admin API 拉取用户 →
  `PgIdentityStore` 身份 + `PgAuthorizationEvidenceStore` 授权证据 upsert；
  Keycloak 属性为多值数组，取首值归一化）+ `AuthorizationFreshnessProfile`
  （authority/mode/实测 max_auth_staleness_seconds，正窗口强制）。证据 Store
  迁移 `0005_authorization_evidence.sql`（subject_ref/source_revision/
  observed_at/valid_until/status，工作空间 FORCE RLS，DML-only，已应用真 PG，
  head=0005）。IdP 停用/离职 → 同步器 bump scope revocation epoch（接 IDP-C5
  `PgRevocationAuthority`）+ 证据置 REVOKED；`is_authorized` 对缺失/过期/撤销/
  陈旧证据 fail-closed。epoch Store 见 IDP-C5。**deferred**：源对象/行列 ACL
  同步协议与在线重验完整业务 E2E 在 T08/M4-B（IDP-ACL-01）。
- [~] **IDP-C5** 分布式撤销 epoch 权威 + recovery-generation 源（替换
  `gateway/epoch.py` 内存 double）。**PARTIAL**：`gateway/pg_epoch.py`
  `PgRevocationAuthority`（async，PG 为共享权威）+ 迁移 `0004_revocation_epoch.sql`
  （`revocation_epochs` 工作空间 RLS + `recovery_generations` deployment 级 RLS，
  已应用真 PG，head=0004）。原子单调 epoch bump（ON CONFLICT 行锁串行化，无丢失
  更新）、hard-deny、单快照 is_current、deployment 级 recovery generation 均在真
  PG 证明（`test_pg_epoch.py` 11 项）。**deferred**：sync 网关（tool/model/egress/
  data_boundary/grant/mcp/approval_flow）改接 async 权威会波及已提交 M3-A/M4-B
  代码，故内存 double 仍供 sync 网关单元测试；真实分布式权威已就绪并证明。
- [x] **IDP-C6** 真实 mTLS/workload sender identity。**DONE**：
  `security/workload.py` `WorkloadIdentityAuthority`（cryptography x509 真实链
  验证：签名/有效期/CA basicConstraints+keyUsage；提取唯一 SPIFFE URI SAN 并
  绑定 trust_domain → `sender_binding` ref，仅元数据无 wire token）+ mTLS
  server/client context 工厂（CERT_REQUIRED 对 trusted CA，SPIFFE 身份故 DNS
  hostname 匹配关闭但证书链验证全开）。不可信 CA/过期/错域/缺 SAN fail-closed。
  `tests/security/test_workload_mtls.py`（8 项，纯 crypto+stdlib TLS，CI 常绿）
  证明真实本地 mutual-TLS 握手：可信 workload 完成握手且服务端从传输层验证的
  peer cert 提取 SPIFFE→sender_binding；不可信 CA workload 无法完成握手；
  GrantAuthority pin 该 binding 后拒另一 workload 的 binding（无冒充/无可复制
  bearer）。**deferred**：生产 sandbox/gateway 传输路径挂载这些 context 在
  M3-B/T10b；当前为可复用身份权威 + context 工厂级可证面。

### 5.2 可执行测试项
- [x] **IDP-LOGIN-01**（I01 / M2）真 Keycloak 登录成功；错 aud/过期/坏签名/
  跨 realm token 全拒；跨租户 token 分离；IdP 不可达 fail-closed。**DONE**：
  `test_oidc_login.py`（9 项真 Keycloak 绿）。**注**：dev 容器用 admin/admin +
  测试口令，**非生产凭据**；生产无默认密码门禁待真实部署核验。
- [x] **IDP-LOGIN-02**（I01）服务凭据发行（client_credentials）已证明；
  **撤销后新动作被拒 DONE**：`test_pg_epoch.py::test_service_login_revoke_denies_new_action`
  真 Keycloak 服务登录派生 principal → 真 PG epoch 权威；撤销该 scope 后新动作
  `is_current` fail-closed（接 IDP-C5 真实权威）。
- [x] **IDP-ATTR-01**（U02 / M5-A）human vs service 归因：service token
  `actor_type=service` 绝不冒充 human；alice(t-a)/bob(t-b) 主体分离。**DONE**
  （归因侧）；用量按 actor_type 分账的 DB 侧待 metering 表（见 DB-IDEM-01）。
- [x] **IDP-VAULT-01**（I05 / M2）凭据引用跨租户解析拒绝；无明文。**DONE**：
  `tests/integration/test_pg_vault.py`（10 项真 PG 绿）证明信封 round-trip、
  store/describe 仅元数据（无 secret/ciphertext）、跨租户与跨工作空间 resolve
  拒绝（知悉精确 ref+purpose 仍 `CredentialNotFound`，不泄露存在性）、错 purpose
  fail-closed、撤销为状态转换、缺失 `app.*` 零行、RLS WITH CHECK 拒跨租户
  INSERT、篡改密文 fail-closed 且异常无明文。`tests/security/test_envelope.py`
  （9 项，无基础设施）+ `tests/migrations/test_vault_migration_structure.py`
  （7 项静态）CI 常绿。
- [x] **IDP-ADMIN-01**（I02 / M2）成员越权拒绝；审计员不可写。**DONE**：
  `tests/integration/test_idp_admin.py`（8 项真 Keycloak 令牌 + 真 PG membership
  经 httpx ASGITransport 绿）证明：平台管理员 root 建租户 200 / 租户 OWNER alice
  建租户 403；MEMBER carol 授予 403；OWNER alice 授 MEMBER 200；ADMIN carol 升
  OWNER 403 但授 MEMBER 200；VIEWER dave 读 200 / 写 403；跨租户 bob 管 ws-a1
  写/读均 403；无/坏令牌 401；AdminAuthorizer 平台/租户/升权/审计员直判。
- [x] **IDP-SYNC-01**（I09 / M2）真实身份源同步 + 陈旧窗口拒绝。**DONE**：
  `tests/integration/test_idp_sync.py`（8 项真 Keycloak+PG 绿）证明真实源同步
  写入身份+新鲜证据（subject_ref 与 IdP sub 一致）、实测陈旧窗口拒绝过期/回拨/
  缺失证据（fail-closed）、证据跨租户 RLS 隔离、重同步推进 source_revision 与
  observed_at、证据无密钥；IdP 停用 alice → bump epoch + 证据 REVOKED +
  `is_authorized` 拒（finally 恢复）。`test_evidence_migration_structure.py`
  （7 项静态）CI 常绿。
- [x] **IDP-EPOCH-01**（SEC02 / M3-A）撤销 epoch 作用于新动作/模型/输出；
  准入/撤销竞争。**DONE**（真实权威级正负证据）：`test_pg_epoch.py` 证明单次
  revoke 使 pinned action/model_input/output 三类信封在下次使用时全部 fail-closed
  （`test_epoch_applies_to_new_actions_models_outputs`）；12 路并发 revoke 无丢失
  更新、准入 pinned 旧 epoch 竞争失败（`test_concurrent_revokes_no_lost_update`）；
  两权威实例共享同一 bump（分布式）；hard-deny 即使当前 epoch 也拒；recovery
  generation deployment 级单调并使旧 grant 失效。**注**：证据针对真实 PG 权威；
  sync 网关改接见 IDP-C5（deferred）。
- [x] **IDP-ACL-01**（T08 / M3-A）低权限员工不能读更多；在线 IdP 重校验。
  **DONE**：`tests/integration/test_idp_acl.py`（8 项真 Keycloak+PG 绿）将真实
  在线重验（`IdpSynchronizer.is_authorized` 读真 PG 授权证据 + 实测陈旧窗口）
  与 T08 `ExternalIdentityEnforcer` 策略组合——enforcer 的 `evidence_fresh`
  在每次 dispatch 由活权威喂入（非硬编码 bool）。证明：低权限员工 carol 即便
  证据新鲜 + HTTP-200 式 binding 仍不可拓宽对象读 scope；IdP 停用→证据 REVOKED
  + bump epoch→下次 dispatch 在线重验 fail-closed（finally 恢复）；陈旧窗口/
  跨租户 RLS 不可见→dispatch 拒；admin_fallback 结构性禁、service_scoped 未知
  source ACL 拒、delegation 未验拒（共享服务凭证绝不拓宽低权限读）。
  **deferred**：生产 dispatch/retrieval/resume 路径改接 async 在线重验（enforcer
  仍 sync，由调用方喂真实 bool）与真实业务源对象/行列 ACL 同步完整 E2E 在
  T08/M4-B；当前为权威+enforcer 组合级可证面。
- [x] **IDP-MTLS-01**（M3-A）sender_binding 真 mTLS/workload identity。
  **DONE**：`tests/security/test_workload_mtls.py`（8 项纯 crypto+stdlib TLS
  绿）真实 mutual-TLS 握手 + cryptography x509 链验证 → 唯一 SPIFFE URI SAN
  绑定 trust_domain 成 sender_binding；不可信 CA 无法握手、过期/错域/缺 SAN
  fail-closed；grant pin 验证过的 binding 拒另一 workload binding。生产传输
  挂载 deferred（M3-B/T10b，见 IDP-C6）。

通过判据：真登录 + 两租户集成（I01→I03 e2e）**已满足**；epoch 撤销正负证据
（IDP-EPOCH-01）已在**真实 PG 权威级满足**（分布式共享、单调、竞争、作用于
action/model/output、recovery generation）；I09 真实身份源/授权 Store 同步与
陈旧窗口（IDP-SYNC-01）**已满足**（含 IdP 停用→bump epoch）；I02 admin API
平台/租户管理员区分、成员越权拒绝、ADMIN 不可升 OWNER、审计员只读、跨租户拒、
401（IDP-ADMIN-01）**已满足**（真 Keycloak 令牌 + 真 PG）；T08 在线 ACL 低权限
不可拓宽读 + 在线 IdP 重验 fail-closed（IDP-ACL-01）已在**权威+enforcer 组合级
满足**（真 Keycloak+PG）；mTLS/workload sender_binding（IDP-MTLS-01）已在
**真实握手+链验证级满足**（纯 crypto+TLS）。M2 IdP 退出门禁核心判据达成；
整体仍标 **PARTIAL**，余量仅为生产布线：sync 网关改接真实 async 权威
（IDP-C5 deferred）、T08 生产 dispatch 路径改接在线重验 + 真实业务源 ACL 同步
E2E（deferred）、mTLS context 生产 sandbox/gateway 传输挂载（M3-B/T10b）。

> **执行证据（2026-12-16）**：Keycloak 26.0 容器 `agenticx-kc`
> （127.0.0.1:8080，dev）。realm `agenticx`，human client `agenticx-platform`
> （password grant）+ service client `agenticx-svc-a`（client_credentials），
> audience/attribute/hardcoded claim mappers，用户 alice(t-a)/bob(t-b) +
> carol(MEMBER)/dave(VIEWER)/root(platform-admin)（I02/T08 角色）。
> provisioning 见 `tests/integration/kc_provision.py`（幂等；Keycloak 26 需
> `unmanagedAttributePolicy=ENABLED` 否则自定义属性被丢弃；partial PUT 会清空
> 省略字段，须发完整 user rep）。`oidc_config` 为 **session 级** fixture（只
> provision 一次）。`OidcVerifier` 默认 `leeway=30` 容忍 IdP/主机钟差——否则
> joserfc 的 `iat` 校验会偶发拒"issued in the future"的新 token（联调中发现
> 并修复的真实 flaky 根因）。
> 设 `AGENTICX_TEST_PG_DSN` + `AGENTICX_TEST_OIDC_BASE` 时 `tests/integration`
> **70 passed**（14 DB + 9 OIDC + 2 e2e + 10 vault + 11 epoch + 8 sync +
> 8 admin + 8 ACL，连跑 2 次稳定）；未设时干净跳过，全套
> **939 passed, 78 skipped**（含 8 项 mTLS/workload 纯 crypto+TLS，CI 常绿）。

---

## 6. 阶段 4 — SLS / Outbox / Sink + SEC06 持久游标 + U08

对应 deferred：
- M5-A "real transactional outbox + at-least-once Sink delivery/retry"。
- M5-B "Real SLS/Sink delivery of the Outbox / real distributed cursor
  persistence for SEC06 / real live-provider re-query / late-actual (U08) /
  real price-table versioning + currency (U03) / real ObjectStore retention/
  delete + trace export"。
- 计划 U05 "Audit 权威记录与 Outbox/SLS 等可选 Sink；所有被策略要求审计的动作
  失败关闭；投递幂等"。

> **SLS 定位**：SLS 是**可选投递侧**，权威审计是 DB 里的 AuditRecord。SLS 挂了
> 不能丢审计。SLS SDK 需 B06 增补（B06-04）。无阿里云凭据时可用本地 stand-in
> Sink 证 outbox/审计/SEC06 门禁，但**不宣称真实 SLS 投递已验收**。

### 6.1 代码工作
- [ ] **SLS-C1** 真实事务性 outbox：outbox 行与业务事实**同 DB 事务**；
  at-least-once 投递 + 重试；失败 Sink → FAILED+retryable，不丢消息。
- [ ] **SLS-C2** SLS Sink 适配器插入 `OutboxRepository.deliver(uow, ..., sink)`
  seam（需 B06-04 SDK）；或本地 stand-in Sink。
- [ ] **SLS-C3** SEC06 分布式游标持久化（替换靠 outbox delivery_cursor 重建）；
  `SecuritySupervisor.resume()` 从持久 store 续读。
- [ ] **SLS-C4** U08 live-provider re-query + late-actual ingestion pipeline。
- [ ] **SLS-C5** U03 价目表版本化 + 币种报表。
- [ ] **SLS-C6** ObjectStore retention/delete + trace export（真 ObjectStore）。

### 6.2 可执行测试项
- [ ] **SLS-OUTBOX-01**（U05 / M5-A）投递幂等：同 event_id 重复投递不重复生效。
- [ ] **SLS-OUTBOX-02**（U05 / M5-A）Sink 失败 → FAILED+retryable，重试后送达；
  权威 AuditRecord 不丢。
- [ ] **SLS-AUDIT-01**（U05 / SEC06）所有被策略要求审计的动作，审计失败**按政策
  关闭**（真 Sink 挂掉时拒绝动作，非静默放行）。
- [ ] **SLS-SEC06-01**（SEC06 / M5-B）持久 store 上：单调游标 / event_id 去重 /
  迟到关联不丢不回退 / 重启续读 / 积压告警全过。
- [ ] **SLS-SEC06-02**（SEC06 / M5-B）处理失败 → 游标**不越过**未处理事件，
  重试不静默跳过。
- [ ] **SLS-U08-01**（U08 / M5-A/B）UNKNOWN 不按 TTL 盲释放、不永久无说明冻结、
  不重复扣减；live-provider re-query + 迟到 actual 按 revision delta 替换。
- [ ] **SLS-U03-01**（U03 / M5-B）价目版本 + 币种正确；missing 可见；Task 完成
  不按 Run 计数。
- [ ] **SLS-TRACE-01**（U06/U09 / M5-B）真 ObjectStore retention/delete + 导出；
  跨租户导出拒绝；撤销内容不可恢复/不重放。

通过判据：审计 fail-closed + 投递幂等 + SEC06 持久续读全绿（M5-B 退出门禁）。

---

## 7. 阶段 5 — HTTP 网关 + 业务 E2E（SEC02/03/04/07 / T09 / J12）

对应 deferred：
- M3-A "Real HTTP gateway server + basic authorization transport / real remote
  business DB / shared-UoW for T09 / real credential vault / network policy T03 /
  real rate-limit storage / PREPARED ToolAction + Audit/Reservation/Outbox
  persistence + TrustedSender PREPARED→DispatchClaim CAS"。
- M4-B "Real DB persistence + cross-store UoW / real HTTP business E2E
  (SEC02/03/04/07) / J12 real independent-process supervision / heartbeat /
  real ObjectStore snapshots / real multi-worker cluster liveness / lease
  renewal / real distributed recovery-generation / real UniqueSender
  DispatchClaim → live tool/process"。

### 7.1 代码工作
- [ ] **HTTP-C1** 真 HTTP 网关 server（fastapi/uvicorn）+ 授权传输；T10a 网关侧
  Grant/sender/revocation。
- [ ] **HTTP-C2** T09 真远程业务 DB / shared-UoW（preview/apply/receipt/
  compensate）；OperationLedger 去重/回执窗口。
- [ ] **HTTP-C3** T03 真凭据 vault / 网络政策；真 rate-limit storage。
- [ ] **HTTP-C4** PREPARED ToolAction + Audit/Reservation/Outbox 持久化 +
  TrustedSender PREPARED→DispatchClaim CAS（复用 M4-A repository，无第二套
  批准事实、无 in-process 旁路）。
- [ ] **HTTP-C5** J12 真独立进程监督 / heartbeat liveness / 真 ObjectStore
  快照 / generation / 引用约束 GC / root 取消。
- [ ] **HTTP-C6** UniqueSender DispatchClaim → 真 tool/process 后端接线。

### 7.2 可执行测试项
- [ ] **HTTP-SEC-01**（SEC02/03/04 / M4-B）真 HTTP 业务首 E2E：受限数据入模/
  输出均被闸门控制；撤销 epoch 作用于新动作/模型/输出。
- [ ] **HTTP-SEC-02**（SEC07 / M4-B）子 Run/审批恢复不继承失效 allow；审计失败
  按政策关闭。
- [ ] **HTTP-T09-01**（T09 / J09 / F4）同 key 不重复效果；异 payload 拒绝；
  补偿冲突不覆盖新状态；回执过期/回调迟到/回档后不二次生效。
- [ ] **HTTP-J12-01**（J12 / M4-B）独立进程/持久状态重接/快照重建；generation；
  引用约束 GC；T10a Grant 撤销/root 取消（不声称生产代码隔离）。
- [ ] **HTTP-SENDER-01**（T06 / M4-B）PREPARED→DispatchClaim 唯一 Sender；
  验准入后 send 前暂停/接管/撤销 + NoSendProof；deny 不被 AUTO/auto_approve 绕过。
- [ ] **HTTP-REC-01**（J04/J10/J11 / F3）先批后挂 / 先子完成后登记 / Outbox
  重复 / 任一方重启：不丢唤醒、不重复恢复。
- [ ] **HTTP-RATE-01**（T06 / U04）真 rate-limit storage：限流公平、超时不盲目
  重放写动作。

通过判据：M4-B 退出门禁（杀 Worker/重启/重复投递结果可解释；未知写入不自动
重做；SEC02/03/04/07 首 E2E 正负证据）。

---

## 8. 阶段 6 — M3-B 生产沙箱 / 网络（T05/T10b，较重，单列）

对应 deferred：
- M3-B "T10b real production SandboxBackend / Supervisor adapter, actual network
  whitelist + isolation/attack/reconnect/snapshot/root-cancel/GC / real MCP stdio
  process lifecycle / real HTTP MCP server identity/target/network enforcement /
  real dependency build/scan pipeline / real connector ACL / network DLP /
  ObjectStore evidence / real mTLS workload sender identity + signed-attestation
  persistence for NoSendProof / real DB persistence of lifecycle/proof records"。

> 此阶段需真实生产执行隔离后端 + 网络攻击测试，比 DB/IdP/SLS 更重，建议在
> DB/IdP/SLS 联调通过后单独排期。计划明文：至少一种真实生产执行隔离后端通过
> 网络/攻击/恢复测试，且不存在代码/MCP 旁路。

- [ ] **SBX-01**（T05/T10b）真生产 SandboxBackend：任意代码不能读宿主/元数据/
  其他租户；清理与取消；网络白名单 + 隔离/攻击/重连/快照/root-取消/GC。
- [ ] **SBX-02**（T04）真 MCP stdio 进程生命周期（spawn/heartbeat/crash/cancel）；
  真 HTTP MCP server identity/target/network enforcement；混租 Session 拒绝。
- [ ] **SBX-03**（T07）真依赖 build/scan pipeline（隔离构建环境、artifact digest、
  scan/review 报告）；依赖 install 永不在控制面。
- [ ] **SBX-04**（SEC04）真 connector ACL / network DLP / ObjectStore evidence；
  真 mTLS workload sender identity + NoSendProof signed-attestation 持久化。
- [ ] **SBX-05**（M3-B）lifecycle/proof 记录真 DB 持久化 + cross-store UoW。

通过判据：M3-B 退出门禁（开发者贡献工具→管理员绑定连接→专家调用→审批/审计/
回滚闭环；DataEnvelope/ModelGateway/EgressGuard 覆盖所有本阶段后端，无旁路）。

---

## 9. 验收门禁总表（gate → 可执行测试 → deferred 来源 → infra 依赖）· snapshot(2026-12-16)

| 门禁 | 测试项 ID | 卡片 deferred 来源 | infra 依赖 |
| --- | --- | --- | --- |
| I03 RLS | DB-RLS-01/02/03 | M2 | PG16 + 双角色 |
| J02 队列 | DB-Q-01/02 | M4-A | PG16 + ≥2 Worker |
| J03/J08 恢复 | DB-REC-01/02 | M4-A | PG16 + ObjectStore + 进程 kill |
| U02 账本 | DB-IDEM-01 / DB-TX-02 | M5-A | PG16 |
| U04 配额 | DB-TX-02 / HTTP-RATE-01 | M5-A/B | PG16 + rate-limit storage |
| U05 审计/Outbox | SLS-OUTBOX-01/02 / SLS-AUDIT-01 | M5-A/B | PG16 + Sink(SLS/stand-in) |
| U08 UNKNOWN | SLS-U08-01 | M5-A/B | live provider |
| U03 报表 | SLS-U03-01 | M5-B | 价目表 + 币种 |
| U06/U09 轨迹 | SLS-TRACE-01 | M5-B | ObjectStore |
| I01 登录 | IDP-LOGIN-01/02 | M2 | Keycloak |
| I02/I03 管理 | IDP-ADMIN-01 | M2 | Keycloak + PG16 |
| I05/I09 凭据/同步 | IDP-VAULT-01 / IDP-SYNC-01 | M2 | vault + IdP |
| SEC02 epoch | IDP-EPOCH-01 / HTTP-SEC-01 | M3-A/M4-B | 分布式 epoch + HTTP |
| T08 ACL | IDP-ACL-01 | M3-A | 在线 IdP + 业务源 |
| SEC06 监测 | SLS-SEC06-01/02 | M5-B | 持久游标 + Sink |
| SEC07 处置 | HTTP-SEC-02 | M4-B/M5-B | HTTP + 控制器 |
| T09/J09 业务 | HTTP-T09-01 | M3-A/M4-B | 远程业务 DB |
| J12 监督 | HTTP-J12-01 | M4-B | 独立进程 + ObjectStore |
| T06 Sender | HTTP-SENDER-01 | M3-A/M4-B | 真 tool/process |
| T05/T10b 沙箱 | SBX-01..05 | M3-B | 生产隔离后端 + 网络 |

---

## 10. 执行顺序与依赖

```
B06 冻结(§2) ──> install ──> INFRA(§3)
   └─> DB 联调(§4)  [先打通 RLS 隔离 + 真 repository/UoW]
         └─> IdP 联调(§5)  [登录喂 app.* + epoch 分布式]
               └─> SLS/Outbox/SEC06(§6)
                     └─> HTTP 网关 + 业务 E2E(§7)
                           └─> M3-B 生产沙箱/网络(§8)  [单独排期]
```

每阶段跑通对应门禁后再进下一阶段；DB RLS 两租户证明是后续一切隔离的基础。

---

## 11. 我能做 / 需要你提供（诚实边界）

**我能在本机做（需你授权 + 过 B06 冻结）**：
- 装平台驱动（网络通，`uv`/`pip` 可用）；起 colima + 跑 `postgres:16` /
  Keycloak 容器；写 Alembic env / SQLAlchemy 模型 / 真 repository/UoW 适配器 /
  IdP 接线 / SLS Sink 适配器；跑 §4–§7 的真集成测试。

**需要你提供 / 决定**：
- **授权**：明确同意我 install 依赖 + 起 colima + 拉/跑容器（推翻"不装依赖"
  约束，系统级改动）。
- **B06 签出**：锁文件 + pip-audit + SBOM 后由你签出 FROZEN。
- **SLS 凭据**：真实 SLS 投递需你的阿里云账号/project/logstore + 凭据；否则
  只能用本地 stand-in Sink 证 outbox/审计/SEC06 门禁，**不宣称真实 SLS 已验收**。
- **远程业务 DB（T09）**：真客户业务系统适配是明确集成工作，需靶系统可达。
- **生产沙箱后端（T10b）**：真实隔离后端 + 网络攻击测试环境。

**我做不了 / 不会做**：
- 凭空 provision 阿里云 SLS / 客户存量系统（需你的凭据/靶）。
- 用 SQLite 假证 PostgreSQL RLS；用 Mock 安全控制假证节点验收。

---

## 12. 诚实性红线

- 内存 double 已证明的是**策略/权威逻辑**；本清单门禁证明的是**真实基础设施
  上的隔离/持久/恢复/投递**。两者不可互相替代宣称。
- 任一阶段未过门禁，对应里程碑保持 **PARTIAL**，不得宣称 full 退出门禁已满足。
- stand-in Sink / 本地 ObjectStore 只证其能证的门禁，真实 SLS/OSS/生产沙箱
  投递/隔离须各自单独验收。
- M6/M7 生产者（expert_evaluation/skill_learning/diagnostic/maintenance/
  security_analysis）仍 unverified，本清单不把它们算作已覆盖。

---

## 13. M6 资产治理（Expert/Skill）交付状态 · snapshot(2026-12-16)

Date: 2026-12-16 · 范围：M6 **不依赖基础设施**的部分（内存策略/权威逻辑）。

**已交付（DONE，内存 double 证明策略/权威逻辑）**：
- `assets/`：E01 严格 Verification（无 Oracle→UNVERIFIED、空检查不给满分、
  COMMAND_ORACLE 须 authorized+isolated、PASS 须 evidence_ref）；E05/S04 冻结
  Candidate 生命周期 + publish guard（seed 永不发布、无自审、holdout 独立、
  权限 diff、灰度/回滚）+ rollback 保留在途版本 + revoke 须理由；E07 公共贡献
  预览/脱敏/授权门禁 + 本地 PR bundle（默认不上传、评审前不持发布凭据、阻断
  凭据/内网地址/原始企业轨迹）。
- `skills/`：S01 SkillDefinition 校验 + 旧格式 Importer（只读 metadata/prompt，
  绝不导入/执行 tools.py，compat 模式永不标 platform-verified）；S02 Registry/
  Binding（不可变版本、跨 scope 隔离、digest 钉死、share-scope）；S10 requested
  UNION vs effective 逐动作 INTERSECTION（不并作者权限）；依赖组合固定版本
  （缺失/冲突/环/超深）；S03 activation/load/execution/acceptance 分离
  （load≠业务成功、EXECUTED≠ACCEPTED）；S04 publish/revoke 停新动作不 swaps 在途。
- `experts/`：E02 ExpertDefinition 跨字段不变量；E03 import/validate/不可变版本/
  租户 Binding（复用 M2/E00a，无第二 resolver）；E04 配置双向编辑/diff/往返不丢
  权限字段；E06 兼容矩阵（旧 SDK legacy 兼容、新能力包须最低 Runtime、未知/更旧
  版本不假定适用）；E05 publish/revoke。

测试：`tests/assets`、`tests/skills`、`tests/experts`（M6 新增 111 项）。
命令：`PYTHONPATH=src:packages/platform/src packages/platform/.venv/bin/python
-m pytest -q packages/platform/tests -o asyncio_mode=auto` → 1050 passed/78 skipped。
复用冻结 M0-E schema + Candidate 状态机，**未改** Core 与已签出 `_TABLE_FILES`。

**PARTIAL / deferred（需 infra，未宣称已验收）**：
- [ ] **M6-DB-01** Expert/Skill Definition+Binding 的真实 PostgreSQL 持久化
  （当前全部 STAGE 进 `InMemoryUnitOfWork`，RLS 隔离仅内存 partition 证明）。
  依赖：M4/M5 资产表迁移 + 真 UoW（接 DB-C3）。
- [ ] **M6-OBJ-01** method_body/artifact/schema 的真实受控 ObjectStore 持久化
  （当前仅返回 body + ref/digest，未落对象存储）。依赖：ObjectStore（同 U06/U09）。
- [ ] **M6-PR-01** E07 公共贡献真实 Git PR 上传（当前只物化本地 bundle，
  `uploaded=False`）。依赖：远程 Git 凭据 + 靶仓库（需用户提供）。
- [ ] **M6-EVAL-01** E05 真实评测 Task 执行/审批流（当前 publish guard 只校验
  传入 facts，未跑真实评测生产者）。依赖：expert_evaluation 生产者（仍 unverified）。
- [ ] **M6-UI-01** E04/E06 管理 Web UI（当前仅后端配置往返/兼容逻辑）。依赖：HTTP 网关 + 前端。

红线：以上内存证明的是**策略/权威逻辑**，不替代真实持久化/上传/评测/UI 验收；
对应 infra 门禁未过前 M6 整体保持 **PARTIAL**。

---

## 14. M7 Memory/学习/监察交付状态 · snapshot(2026-12-16)

Date: 2026-12-16 · 范围：M7 **不依赖基础设施**的部分（内存策略/权威逻辑）。

**已交付（DONE，内存 double 证明策略/权威逻辑）**：
- `memory/`（P01–P05）：MemoryRecord 指针化 + verified 仅来自 Oracle 业务结果/
  用户纠正/授权人工策展（derived 永不 verified）、来源信任准入、policy 非记忆、
  supersedes 原子置 SUPERSEDED、非 VALID 永不复活；MemoryPolicy 校验
  （per_item<=total、OFF 零预算）；确定性 rank+trim（必要事实先保留永不被裁、
  放不下显式降级、dedup NONE/FINGERPRINT/SOURCE_REVISION 不丢必要事实、
  version/digest pin、TTL、time_budget 降级、scope/权限/版本/撤销 epoch 入
  cache_key 不跨租户命中）；P05 条件整理 + 独立 purpose + 同源撤销/过期同事务
  失效传播；MemoryRegistry（UoW staging、revision CAS）。
- `learning/`（L01–L03/S05–S08/S11）：S11 单一事实源准入（AUTO_ALLOWED 仅
  root business 非 child；全部非 business kind + 所有 child run 排除；学习输出
  永不为源；人工选择需授权且不放松自动规则）+ dedup_key 幂等 + 防递归参数化测试；
  LearningPolicy/Trigger 校验 + 节流（cooldown/interval/max_jobs）+ 快照 digest
  钉死；Candidate 生成（声称成功不 verified、错误事实只生成候选）、权限 diff
  超授权拒绝、脱敏、留出独立/无自批准、publish/rollback/revoke 复用 M6 guard +
  冻结 Candidate 状态机、修订/合并/失效新版本；LearningJob 独立 LOW 队列 + 预算
  预留 + UNKNOWN 对账不自动重放 + 超时取消；Episode 提炼证据不足显式跳过。
- `inspector/`（SEC08/SEC09）：AnalysisRecord 校验 + 独立 security_analysis 预算
  （业务预算禁用）、RULE_FACT/MODEL_SPECULATION/HUMAN_CONCLUSION 分离
  （高置信推测仍非事实证明）、proposal 永不直接处置（requires_human_review、
  非 NONE 需 target、containment 需 approved_runbook）、UNKNOWN/TIMEOUT 对账
  不计零用量不盲重试；InspectorBinding 工具白名单（仅 evidence_read/case_proposal，
  禁业务写/凭据/改政策/删日志/任意执行）、正文访问需授权、service 身份、
  enabled=false 永不关强制门禁、冻结排除规则；SEC09 投毒检测（凭据/内网/伪造来源/
  跨租户标签/撤销来源/证据提示注入），注入证据不能扩工具白名单或翻转人审。

测试：`tests/memory`(119)、`tests/learning`(137)、`tests/inspector`(101)，
M7 新增 357 项。全平台套件 1407 passed/78 skipped。复用冻结 M0-E schema +
Candidate/LearningJob/Verification 状态机 + M0-B TaskKind 单一枚举；**未改** Core
与已签出文件。

**PARTIAL / deferred（需 infra，未宣称已验收）**：
- [ ] **M7-DB-01** MemoryRecord/MemoryPolicy/Candidate/LearningJob/Trigger/
  AnalysisRecord 的真实 PostgreSQL 持久化（当前全部 STAGE 进 InMemoryUnitOfWork，
  RLS 隔离仅内存 partition 证明）。依赖：M4/M5 资产/学习表迁移 + 真 UoW。
- [ ] **M7-OBJ-01** memory content_ref/candidate artifact/holdout 测试集的真实
  ObjectStore 持久化（当前仅 ref/digest + 内存 object double）。依赖：ObjectStore。
- [ ] **M7-QUEUE-01** 独立 LOW 优先级学习队列的真实调度/并发 drain/取消/超额停止
  （当前 max_jobs/cooldown 仅策略判定，未跑真实队列 worker）。依赖：队列后端。
- [ ] **M7-LLM-01** 真实模型候选生成/整理/监察分析生产者（当前生成/提炼/分析为
  确定性逻辑 + 传入证据，未接 ModelGateway 真实模型）。依赖：受控模型工厂 +
  ProducerManifest（13.1 清单本阶段新增生产者仍 unverified）。
- [ ] **M7-EVAL-01** 留出集独立评测真实执行 + 至少一个授权轨迹人工策展候选通过
  冻结独立测试并由另一用户复用（当前 guard 校验 facts，未跑真实评测/复用闭环）。
  依赖：expert_evaluation 生产者 + 独立评测隔离。
- [ ] **M7-SEM-01** 语义检索可配置后端（当前默认轻量确定性检索）。依赖：检索后端。
- [ ] **M7-SEC08-01** 真实 Inspector 分析最小授权证据/只读工具/独立预算/UNKNOWN
  对账端到端 + SEC09 真实来源/标签/撤销/投毒联调。依赖：HTTP + 安全服务 + Sink。

红线：内存证明的是**策略/权威逻辑**，不替代真实持久化/队列/模型生成/评测/监察
验收；自动候选通过率/泛化/经济收益是预冻结实验目标，不拿手工策展示例冒充自动
成功。对应 infra 门禁未过前 M7 整体保持 **PARTIAL**。

---

## 15. M9 部署/恢复/可观测/容量交付状态 · snapshot(2026-12-16)

Date: 2026-12-16 · 范围：M9 **不依赖基础设施**的部分（部署/交付/凭据/可观测/
恢复/容量 策略与契约逻辑 + 静态部署制品模板）。

**已交付（DONE，内存 double + 冻结 schema 证明策略/权威逻辑）**：
- `deploy/manifest.py`（A01/F6）：DeliveryManifest 校验 + 能力否认
  （SDK-only/local_sdk_compat 无可靠后端不得宣称企业全量 →
  enterprise_claim_without_backend；reference_full 交付同一组件/服务，
  绝不第二套 Agent Loop/事实源；host_replaceable_ports 仅同契约验证后复用；
  可选厂商依赖在授权下调用 ≠ 模型数据出客户域）；F6 不可变制品 digest 绑定
  （bind_artifacts/verify_artifact_digest，镜像/包/schema/配置钉死，mismatch 拒绝）。
- `deploy/recovery.py`（A06/R04）：RecoveryManifest 校验 + 独立权威
  check_startup（generation 缺失/不一致/轮转签名未验 → RECOVERY_LOCKED，
  旧 Grants/Sessions/服务凭据/环境不能复活）；previous_generation <
  deployment_recovery_generation；冻结生命周期边 RECOVERY_LOCKED →
  INVENTORY_IN_PROGRESS → RESYNC_IN_PROGRESS → NORMAL；guard_normal 强制
  startup_verification.verified + admin_signout + authorization_resynced +
  budget_cursor_reconciled + scheduling_open，auto_cross_domain_resume 恒 false；
  external_receipt_inventory MISSING/UNKNOWN/原 key 不可恢复 → 经
  original_operation_missing_exit（BLOCKED_BY_AUTH/MANUAL_RECONCILIATION/
  GAP_REPORT）交责任人，绝不为抹平而新铸 operation；R04 首版带期限维护窗
  （停新准入、drain/安全隔离在途、对账 UNKNOWN、保留待批、声明 RPO/RTO/停顿/
  人工责任，不承诺滚动升级）；guard_rollback 回滚不删新数据、RC→正式不重复迁移。
- `deploy/credentials.py`（A03）：RAM/STS/KMS/RRSA 凭据适配契约守卫——
  拒长期全权限 key、secret 不入镜像/日志（scan_sensitive + redact）、
  短时效最小权限 STS/RRSA、凭据绑定 scope 跨租户拒用、独立恢复权威/签名按
  generation 轮转（旧 generation 不能复活）。
- `deploy/observability.py`（A05）：OTel/ARMS/SLS 适配契约 + 脱敏——
  Task/Run 关联 id、span/日志禁高基数敏感正文（redact_span）、Sink 失败
  FAILED+retryable 不静默丢弃不阻塞前台（outbox 语义）、独立 purpose 计量
  （security_analysis/learning 与业务分离，永不计入业务完成）。
- `deploy/capacity.py`（A06）：确定性准入/公平/限流策略——per-tenant 公平
  （max-min fair_share + 轮转，无租户饿死）、并发上限、硬预算超额真阻断、
  UNKNOWN 结算（settle_unknown 绝不按 TTL 盲放、绝不永久无解释冻结）。
- `deploy/templates.py` + `deploy/compose/`（A01）：静态 compose/Dockerfile/
  healthcheck 制品生成 + 结构校验（API/Worker/Web 独立镜像、迁移 + 健康检查、
  从不可变预发布制品 + 部署 manifest 启动、digest 钉死占位、无内联 secret）；
  制品已 authored 但**未执行**（真实容器启动 deferred）。
- `deploy/_schema.py`：复用 assets._schema._registry 的本地通用 Draft2020-12
  校验器（任意 batch），**未改**已签出的 assets/_schema.py。

测试：`tests/deploy`(156)，M9 新增 156 项。复用冻结 M0-B DeliveryManifest +
M0-D RecoveryManifest/Reservation + common core；**未改** Core 与已签出文件。

**PARTIAL / deferred（需 infra，未宣称已验收）**：
- [ ] **M9-CLOUD-01** 真实阿里云参考架构 provisioning（A02 VPC/ACK/OSS/
  网络/隔离）+ 真实云测试环境部署。依赖：云账号 + 基础设施。
- [ ] **M9-SANDBOX-01** A04 真实生产沙箱后端/网络隔离执行。依赖：沙箱运行时。
- [ ] **M9-LOAD-01** A06 真实负载/并发/公平/限流压测 + 失败注入/备份恢复演练
  （当前 capacity/recovery 为确定性策略判定，未跑真实 worker/云资源）。
  依赖：队列/DB/ObjectStore + 云环境。
- [ ] **M9-OBS-01** A05 真实 OTel/ARMS/SLS Sink 端到端 + 脱敏/关联/purpose 计量
  联调（当前为契约守卫 + redact 逻辑，未接真实 Sink）。依赖：可观测后端。
- [ ] **M9-CRED-01** A03 真实 RAM/STS/KMS/RRSA 凭据签发/轮转/租户映射联调
  （当前为契约守卫，未接真实云凭据服务）。依赖：云 IdP/凭据服务。
- [ ] **M9-COMPOSE-01** A01 真实容器构建/启动/健康检查/迁移演练（当前制品
  authored 未执行）。依赖：Docker/容器运行时。
- [ ] **M9-SEC-01** SEC11/SEC12 跨模块安全验收真实端到端。依赖：HTTP + 安全
  服务 + 云环境。

红线：内存证明的是**部署/恢复/凭据/可观测/容量 策略与权威逻辑**，不替代真实
云 provisioning/沙箱/压测/失败注入/Sink/凭据签发/容器启动验收；静态 compose/
Dockerfile 制品已 authored 但未执行，不拿模板冒充已部署。对应 infra 门禁未过前
M9 整体保持 **PARTIAL**。

---

## 16. M8 Web/BFF 契约客户端交付状态 · snapshot(2026-12-16)

Date: 2026-12-16 · 范围：M8 **不依赖基础设施**的部分（契约快照驱动的 typed
DTO/BFF 客户端 + 纯 UI 控制逻辑 UI-C01..C05）。真实 React/TS 前端、真实 API
E2E、Web Lite 本地启动（agenticx web + compose stack）均 infra-dependent，deferred。

**已交付（DONE，冻结 PlatformAPIContract 快照 + 内存 double 证明控制逻辑）**：
- `web/snapshot.py`：从冻结 M0-D PlatformAPIContract catalog 加载 + 校验
  （contract_errors batch=M0-D）、钉死 revision、drift guard（同 catalog_id+
  revision 但接口 digest 变 → contract_drift；陈旧 revision 拒绝）、纯由快照
  派生 typed-client/schema-form 描述符 + 正/负 fixture，绝不第二套手写 JSON 模型；
  pin stage 进调用方 UoW。
- `web/dto.py`（API-A）：统一 ErrorModel/分页 cursor/公共 state DTO 往返无漂移；
  execution_state 与 diagnostic/learning 内容授权区分；UNVERIFIED 永不渲染成功。
- `web/session.py`（UI-C01/C02）：subject/service 身份仅来自可信 auth claims，
  浏览器/模型 supplied tenant/actor 忽略/拒绝；remote default-tenant 字符串拒绝；
  token 不入 URL/日志；API key 不发浏览器（redact/guard）。
- `web/navigation.py`（UI-C03）：权限感知导航由 roles+scope+独立 capabilities
  计算；admin 不默认获 body_read/investigation/disposition；summary 访问 ≠
  body 访问；跨租户导航拒绝。
- `web/authorization.py`：BFF AuthorizationMatrix 强制——tenant_workspace_enforced、
  结构化 resource/action、purpose、独立 capabilities（export/investigation/
  disposition/body_read/policy_change/reconciliation_read/recovery_signout/
  credential_rotation）分别校验；守卫顺序 scope/identity（uniform existence
  oracle，foreign/missing object 拒绝字节一致）→ action/purpose/capability →
  approval **最后**（approval_expands_acl 恒禁止）；approver≠requester 且绑定
  本 requester、approval 绑定 payload digest/object/version/side_effects/policy、
  有效期窗；denial 非敏感（无 cross_tenant_details/body_content_in_message，
  details_ref 单独授权评估）。
- `web/submit.py`（UI-C05）：幂等提交——caller-generated domain-scoped key、
  ttl/expired_key_behavior（reject/treat_as_new）、同 key+不同 payload digest →
  409 conflict 绝不静默 dedup、并发同 key single_winner_replay（一胜者提交其余
  replay）；retry RESUME_CONFIRMED 保留逻辑 action+原审计、READ_ONLY_REPLAN 需
  no_writes_verified、禁 blanket-5xx/partial-write/identity-disaster 自动重试。
- `web/events.py`：SSE snapshot_plus_cursor 重连——reconnect 重新授权、过期
  cursor → error+fresh snapshot、不 replay 已撤销正文、不跳过未处理事件、
  重连纯逻辑无 IO（测试 monkeypatch MemoryStore 抛错证明）。
- `web/states.py`（UI-C04）：error/pagination/empty 状态描述符；unverified 永不
  成功；unknown usage/暂记/reconciliation 责任显式呈现不藏后端；denial 非敏感。
- `assets/_schema.py`：**仅 additive**（+26/-0）新增 contract_validator/
  contract_errors（任意 batch，复用同一 _registry 解析 $ref）；schema_errors/
  m0e_validator/_registry 未改。

测试：`tests/web`(233)，M8 新增 233 项。全平台套件 1796 passed/78 skipped。
复用冻结 M0-D PlatformAPIContract + common core $defs + 既有 committed fixtures；
除 additive _schema.py 外**未改** Core 与已签出文件。

**PARTIAL / deferred（需 infra，未宣称已验收）**：
- [ ] **M8-FE-01** 真实 React/TS 参考 Web 全量页面 W01–W10 + Web Lite 前端
  （当前为契约驱动 typed DTO/BFF 客户端 + 纯控制逻辑，未构建前端）。依赖：前端
  构建链 + 设计系统。
- [ ] **M8-E2E-01** 真实 API 端到端（API-A..D 全 wave）+ 真实 HTTP 网关授权矩阵
  联调（当前 authorization/submit/events 为纯逻辑 + 内存 double，未接真实 FastAPI
  server/网关）。依赖：HTTP 网关 + DB + IdP。
- [ ] **M8-WEBLITE-01** Web Lite 本地启动（agenticx web 命令 + compose stack +
  真实浏览器 golden path）。依赖：容器运行时 + 前端 + 后端服务。
- [ ] **M8-SSE-01** 真实 SSE 流式 snapshot+cursor 重连/重授权端到端（当前为纯
  cursor/snapshot 逻辑，未跑真实 event stream）。依赖：HTTP + 事件后端。

红线：内存证明的是**契约客户端/授权/幂等/重连/状态 控制逻辑**，后端仍是授权
唯一真相源，按钮隐藏不是安全测试；不替代真实前端/真实 API E2E/Web Lite 启动验收。
对应 infra 门禁未过前 M8 整体保持 **PARTIAL**。

### 16.1 企业引导试用（本地 Web）· measured(2026-12-17)

Date: 2026-12-17 · 范围：在既有 loopback preview app 上接通**企业引导试用**
（`/guided`），把真实 Runtime + 可运行的参考治理 + 合成宿主接成可走查业务流。
**不**新增依赖、**不**接真 infra、**不**改 Core/契约、**不** push/签出。

**已交付（DONE，内存 double + TestClient HTTP E2E 证明）**：
- A1–A7：`business/dispatch_target`、fixtures + `ticket_agent`（seed/tools/离线
  Provider/run）、accounts + catalog + projection（记录派生业务状态，无第二套
  状态机）、composition + 串行 Worker（Tx helper/清扫）+ scheduler setter、
  routes + preview 接线、denial/session E2E、vanilla 前端（`guided.html/js/css`）
  + index 链接 + assets 白名单。
- B1–B5：管理员并发上限路由（审计留痕）、候选生命周期 + published-asset pinning、
  丢回包故障注入 + 按原 operation 可信对账、固定程序参考环境（`schema-validate-v1`
  只读）+ 出口预检（三守卫 fail-closed 零外呼）+ boundary 事实面板、前端 B 面板。
- D1：[角色手册](guided-demo-role-handbook.md)（走查/禁止项/demo 标记/手动冒烟清单）
  + README/capability-index/gap-report 增补。

实测：platform pytest **2083 passed / 78 skipped**（含 `tests/web/guided/` 110 项
HTTP E2E，业务侧断言读 `app.state.guided` 权威对象）；Core UT **3497/5** 不变
（证 Core 未触碰）。每提交过 pre-commit（black/flake8 ≤79、mypy、pylint 全绿）。

**PARTIAL / deferred（批次 C · 客户试点，未宣称已验收）**：
- [ ] 真实 IdP groups 映射与生产会话（`demo_developer` 为演示 persona 标记）。
- [ ] PG 持久化与迁移（内存记录重启即失 → durable tasks/RLS 两租户）。
- [ ] 生产 ASGI 入口与公网网关（当前仅 loopback local-preview）。
- [ ] 云 Provider/Token/计费（当前离线确定性 Provider，零外呼）。
- [ ] 强隔离沙箱（T10b，参考环境 `strong_sandbox=False`）。
- [ ] 正式 API 签出（catalog=`guided-preview-demo`，signouts 全 DRAFT）/发布/push。

红线：内存证明的是**参考治理逻辑 + 真实 Core loop（离线 Provider）**，合成宿主与
合成数据；参考环境**非强沙箱**；接口经 Schema 校验但**非签出**；无真实浏览器自动化
（TestClient E2E + 手册手动清单）。**不**称生产企业版/公网 demo/已过 Web Lite 或
reference_full 门禁。M8 整体仍 **PARTIAL**（本试用是其 loopback 参考延伸，非替代）。

---

## 17. M10 兼容/打包/迁移/发布就绪交付状态 · snapshot(2026-12-16)

Date: 2026-12-16（2026-12-18 更新） · 范围：M10 **不依赖基础设施**的部分（发布
就绪纯逻辑/只读校验）。
**正式发布/打 tag/PR/push/云市场上架均为 gated 外部动作，本阶段不执行。**
树内版本冻结（Core/platform 1.1.0 + `scripts/release_check.py` 与硬编码版本断言
协调更新）已于 2026-12-18 经 owner 显式授权完成，并经本地 wheel/sdist 构建 +
pip 从构建物安装验证；该授权**仅限树内**，不含任何外部发布动作。

**已交付（DONE，纯逻辑 + 只读校验 + 内存 double 证明发布就绪门禁）**：
- `release/build_matrix.py`（R01）：Core/Platform/Web/Experts 构建与接口矩阵；
  install-from-build-artifact 守卫（release candidate 禁 editable 安装、制品
  digest 钉死 ContentDigest）；接口 drift/移除检测（同 id+version 签名 digest
  变 → interface_drift）。
- `release/compat.py`（R02）：三仓库兼容——旧配置/文件升级降级（复用 E06
  check_compatibility：旧 expert 无 range → legacy 仍可运行；新能力包低于最低
  runtime → runtime_below_minimum）、显式 minimum_runtime、SDK golden 表面
  只读 digest 守卫（sdk_golden_drift，**绝不写 golden**）、平台依赖与 Core base
  隔离（重 infra 依赖不得入 Core base → platform_dep_in_core_base）。
- `release/packaging.py`（R03）：package-data 包含/API 表面/namespace/py.typed/
  MANIFEST 只读校验、SBOM 描述符生成 + 依赖审查 prep、覆盖率门禁不降
  （current<baseline → coverage_gate_lowered）。
- `release/migration.py`（R04）：RC→正式不重复迁移、回滚不删新数据（复用 M9
  guard_rollback）、带期限维护窗签出（复用 maintenance_window_plan：停新准入/
  drain 隔离在途/对账 UNKNOWN/保留待批/声明 RPO/RTO/停顿/人工责任，不承诺滚动）、
  混版本门禁（向前/向后兼容演练均过才开放，否则 mixed_version_not_verified）。
- `release/version.py`（R05 **只读/报告，绝不 mutate**）：read_versions 只读
  （Core 1.1.0 / platform 1.1.0）、version_consistency_report 报告漂移/
  一致性（`release_authorized` 恒 False、`freeze_stage=FROZEN_IN_TREE`）、
  guard_premature_bump（release_authorized=False 时任何进一步 bump →
  premature_version_bump）、changelog/迁移/部署说明 **DRAFT** 描述符（脱敏）；
  **本模块绝不写任何版本**。树内版本冻结 + release_check.py 硬编码断言更新
  已在模块外经 owner 授权执行（2026-12-18）。
- `release/readiness.py`（R06）：Go/No-Go——必需里程碑证据绑定（plan-only →
  milestone_evidence_missing）、验收制品 image/package/schema/config digest ==
  最终候选 digest（F6，复用 verify_artifact_digest/bind_artifacts，否则
  acceptance_digest_mismatch/not_pinned）、影响验收的 diff 需 scope_statement +
  key_paths_rerun（否则 acceptance_diff_unrerun）、替换包须 accepted 且匹配最终
  候选 package digest（否则 unaccepted_package_substitution）；decision GO/NO_GO，
  **release_executed 恒 False**（绝不执行发布）。
- `docs/release-readiness-1.1.0.md`：Go/No-Go 就绪清单（DONE vs PARTIAL/deferred）。

测试：`tests/release`(116)，M10 新增 116 项。Core golden 只读复跑
（test_packaging_contract + test_sdk_golden）34 passed 未破坏；全平台套件
1912 passed/78 skipped。复用 M6 E06 兼容矩阵 + M9 recovery/manifest 守卫 +
M8 snapshot drift 概念 + assets 脱敏/校验；**未改** tests/golden/* 及任何已签出
文件。树内仅改版本号与许可证（`_version.py`、root pyproject、`release_check.py`、
MANIFEST.in +LICENSE/NOTICE、tests/ut 与 tests/e2e 的硬编码版本断言），经 owner
授权于 2026-12-18 执行。

**PARTIAL / deferred（需 infra / 需授权，未宣称已验收）**：
- [ ] **M10-BUILD-01** R01 真实从构建物（wheel/sdist）安装 Core/Platform/Web/
  Experts + 接口矩阵真实联调。Core/Platform 已在本地从构建物 pip 安装验证
  （2026-12-18，非 editable，wheel 与 sdist 两条路径，`pip check` 干净）；
  Web/Experts 与接口矩阵真实联调**未跑**。依赖：构建链 + 包仓库。
- [ ] **M10-COMPAT-01** R02 真实三仓库兼容 E2E + 旧配置/文件升级降级真实演练
  （当前为兼容守卫逻辑；SDK golden 21+ 项由既有 Core 套件覆盖）。依赖：三仓库
  checkout + 真实运行时。
- [ ] **M10-SUPPLY-01** R03 真实全量 UT/E2E/跨平台/供应链审计（pip-audit/SBOM
  真实生成）/前端锁文件（当前为只读元数据校验 + SBOM 描述符 prep）。依赖：
  构建/审计工具链 + 前端。
- [ ] **M10-MIGRATE-01** R04 真实 DB/ObjectStore 迁移演练 + 备份恢复/回滚 +
  混版本向前/向后兼容真实演练（当前为守卫逻辑 + 维护窗计划，未跑真实迁移）。
  依赖：DB/ObjectStore + 云环境。
- [ ] **M10-RELEASE-01** R05/R06 **协议冻结 + Changelog/迁移/部署说明定稿 +
  发布脚本协调 + 打 tag/正式发布/PR/云市场上架**。这些是 gated 外部动作，需
  相应授权，**本阶段不执行**；当前为只读版本报告 + DRAFT 描述符 + Go/No-Go
  证据绑定逻辑。树内版本冻结 1.1.0 与 release_check.py 硬编码断言更新已完成
  （2026-12-18 授权，范围仅限树内）。依赖：用户明确授权发布。

红线：内存证明的是**发布就绪门禁逻辑**（构建矩阵/兼容/打包/迁移守卫/版本 PREP/
Go-No-Go 证据绑定），不替代真实 build/install/三仓库 E2E/供应链审计/迁移演练；
**绝不以计划冒充完成、绝不以未验收正式包替换最终候选、绝不在未授权时 bump 版本
或执行发布**。对应 infra/授权门禁未过前 M10 整体保持 **PARTIAL**。