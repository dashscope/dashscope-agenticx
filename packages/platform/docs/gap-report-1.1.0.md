# AgenticX v1.1.0 修复缺口报告（Gap Report）

Status: **纯逻辑缺陷已修复并实测；本地构建/安装已实测（§7）；真实基础设施/
容器启动/签出/发布仍 gated（未验收）**
Date: 2026-12-17 · Owner: Coding Agent · Reviewer: zhansheng.lzs (pending)
Authority: 分支对照评审（2026-12-16，9 项发现）+ 已批准修复计划
（范围＝纯逻辑缺陷优先；platform pyproject 仅打包元数据授权，不 install）。
关联：[integration-readiness-checklist.md](integration-readiness-checklist.md)
（snapshot vs measured 标注）、[capability-index.md](capability-index.md)。

> 本报告只声明**本轮实际做了什么、什么仍未验收**。内存 double 证明的是策略/权威
> 逻辑；真实基础设施上的隔离/持久/恢复/投递/安装/启动须各自单独验收，两者不可
> 互相替代宣称（清单 §12 诚实性红线）。

---

## 0. 本轮已修复并实测 · measured(2026-12-17)

platform pytest 实测 **1939 passed / 78 skipped**（内存 double；真 infra 集成按
`AGENTICX_TEST_PG_DSN` / `AGENTICX_TEST_OIDC_BASE` 缺失自动 skip）。每提交均过
pre-commit（black/flake8 ≤79、mypy、pylint 全绿）。Core `src/dashscope_agenticx/**`
未触碰（Core UT 回归见 §4）。

| 发现 | 修复内容 | 提交 |
| --- | --- | --- |
| 7 | 每 Run 显式 `tool_root` 绑定 workspace，绝不落 `Path.cwd()` | `28f211d` |
| 5 | 通用 `advance()` 拒绝跳入受控签出态（PUBLISHED/REVOKED），走 publish/revoke 路径 | `6f9ec25` |
| 3 | 模型准入比对 binding/envelope 同 scope + envelope egress ACL；`derive` 跨 scope 拒、egress 取交集、epoch 取 max | `683675e` |
| 2（部分）+4 | sender dispatch 强制 grant 授权上下文（acting_scope/binding_ref/env generation）；cross-run retry 产出合规 14 字段 `ActionLineageRef`（RESUME 保原幂等键、READ_ONLY_REPLAN 拒已知/未知写入） | `56289e1` |
| 6 | 验收 ACCEPTED 需 verified+artifact_ref+receipt_ref；tally 按 root_task 去重计一次；单位成本除以 accepted_root_tasks（无根任务⇒未定义而非 0） | `db68e31` |
| 8 | Go/No-Go 仅接受已解析 `evidence://`（拒 plan://、其他 scheme、空路径、bool）；空 required_milestones ⇒ NO_GO | `6b09634` |
| 1（部分） | jsonschema/referencing 由 dev 提升为运行时 dependencies（5 个 src 模块运行时 import）；web 镜像 CMD 由 `http.server`（不服务 /healthz）改用 preview app `--port 3000`（generator 与静态 Dockerfile 字节一致）；新增打包元数据 drift-guard | `a7d5acd` |
| 9（部分） | 新增独立 `platform-tests` CI job（py3.11/3.13，内存 double，真 infra 自动 skip）；清单加 snapshot/measured 标注 + 本轮实测更新 | 本提交 |

发现 3/4/5/6/8 的本地反例已逐一转为「修复后拒绝/合规」断言；发现 4 显式
`contract_errors("ActionLineageRef", lineage, batch="M0-B") == []`。

---

## 1. 仍 gated（未验收，不得宣称完成）

### 1.1 发现 1 余量 — 打包 / 安装 / 启动（2026-12-18 轮更新）

**已实现、进程内已实测；wheel / 容器 / 真 infra 未验收（不得宣称完成）。**

- **入口点已补齐（fail-closed）**：
  - `api/__main__.py`：缺 `AGENTICX_DATABASE_URL` / `AGENTICX_OIDC_ISSUER` /
    `AGENTICX_OIDC_AUDIENCE` 即 exit 2；DSN 必须是 asyncpg 形式（`postgresql://` /
    `postgres://`）且**不得**与 `ALEMBIC_DATABASE_URL` 共用（迁移身份与应用身份
    分离）；连接池在服务的**同一事件循环**内创建/使用/关闭（stub 实测：正常启动、
    初始化失败、退出三条路径）；`/healthz` 只代表**存活**，不触 DB/IdP，不是就绪证明。
  - `db/migrate.py`：无 `ALEMBIC_DATABASE_URL` 即 exit 2（不回退 alembic.ini 默认）；
    只接受 `postgresql+asyncpg://`（迁移身份）。URL 由 `migrations/env.py` **唯一**
    写入并对 `%` 转义——含 `%40`/`%25` 的合法 URL 直接进 ConfigParser 会抛
    `ValueError`，该回归已测。
  - `kernel.py`：worker 入口**显式非零退出**（真实 Worker 循环未接线，见 §1.2）。
  - 以上**未**在容器 / 真实 PG / 真实 IdP 上启动验收。
- **wheel 运行资源（A2：已实现、未验收）**：`setup.py` + `_resources_build.py` 在
  `build_py` 之后把 `contracts/`、`migrations/` 字节一致复制进包内 `_resources/`
  （契约**未搬/未改名**）；单一解析点 `contracts/paths.py`（覆盖 → 打包 → in-tree；
  选中的目录必须含关键文件，否则报错**不回退**；进程内**只解析一次**，避免运行中
  混用两套契约）。`MANIFEST.in` 显式含 `_resources_build.py` 与 `setup.py`（sdist
  可重建 wheel）；package-data 补 `preview_assets/*.svg`（原只收 html/css/js，
  `logo.svg` 会被漏掉）。
  - **未验收**：本机无法构建 wheel（两个 venv 均无 setuptools/build/wheel，且禁止
    pip install）。新增 `platform-wheel-smoke` CI job（源码构建 + **sdist 重建
    wheel** + 干净环境安装 + `scripts/wheel_smoke.py` 冒烟：加载状态机、校验带
    `$ref` 的 Schema、发现 Alembic head、请求 `/guided` 与 `logo.svg`）**尚未跑过**；
    workflow 只在 main push / 面向 main 的 PR 触发，**本地提交拿不到 wheel 证据**。
    在获准的 CI 或隔离构建环境实际过关前，A2 保持「已实现、未验收」。
- **未实现的 Worker 不被默认部署误启动**：可部署 profile 只起 `migrate` + `api`
  （+ `web`）；`worker_diagnostic` profile 以 `restart: no` 起一次以显示明确失败；
  结构校验拒绝任何会重启 worker 的模板。**结构校验通过 ≠ `reference_full` 可部署。**
- **B06 重签出**：jsonschema/referencing 由 dev→dependencies 是**已批准依赖的归类
  纠正**（B06 §1.5 原列 dev，但 §1.1-1.3 运行时栈应含；总量不变）。B06 清单
  §1.5→运行时栈的重新归类 + 锁文件/audit/SBOM 重签出**仍 pending**（signouts.json
  全 DRAFT）。
- **web 镜像当前跑 local-preview app**（`mode: local-preview`，loopback 绑定）；
  生产 Web UI（M8 前端）仍 gated。

### 1.2 发现 2 余量 — 真实 Worker 纵切

sender 授权上下文 + 合规 lineage 的**策略/权威逻辑**已修复并实测（内存 double）。
真实 Worker 贯穿**真实模型 / PG / 审计 / Outbox** 的端到端纵切（dispatch→claim→
confirm→audit→recovery 在真基础设施上）仍 gated，需 infra provisioning + 真适配器。

### 1.3 发现 9 余量 — 真 infra 集成 / 签出 / 发布

- 隔离容器 **PG16 / Keycloak IdP** 集成重跑（RLS 两租户、SKIP LOCKED 队列、真
  UoW 原子性、OIDC 登录/新鲜度、Outbox/Sink 投递）——清单 §3–§8 记录的是此前获
  授权执行的 PARTIAL 跑，本轮**未重跑真 infra**。
- **wheel 构建 + 安装 + 容器启动 smoke**（含 §1.1 入口点/资源）——容器启动
  仍 gated；本地 wheel/sdist 构建 + pip 从构建物安装验证已于 2026-12-18 实测
  （见 §7）。
- **signouts.json DRAFT→FROZEN**：gated on delivery-decision.md（F1，待用户首交付
  流程 owner）。本轮**未签出**任何契约。
- **正式发布 / 打 tag / push / PR**：均需用户显式确认；**未执行**。树内版本冻结
  1.1.0 已于 2026-12-18 经 owner 授权完成（见 §7），版本不再停留在
  `1.1.0.dev0`。

---

## 2. 所需授权 / B06 增补（解锁 gated 项的前置）

1. 用户明确授权 install 依赖 + 起 colima + 拉/跑 PG/Keycloak 容器（推翻「不装
   依赖」约束，系统级改动）。
2. B06 冻结签出：hash 锁文件 + pip-audit + SBOM 干净 → Reviewer 签出 FROZEN；
   含 jsonschema/referencing 运行时归类纠正；若做真实 SLS 需一次 B06 增补（SLS SDK
   不在 B06）。
3. 真实 SLS 投递需用户阿里云凭据；远程业务 DB（T09）需靶系统可达；生产沙箱
   （T10b）需真实隔离后端 + 网络攻击测试环境。
4. F1 首交付流程 owner 决定 → 契约 DRAFT→FROZEN 签出。
5. 发布/版本冻结/push/PR 的显式确认。

---

## 3. 硬约束遵守声明（本轮）

- Core `src/dashscope_agenticx/**` **未改**；平台依赖未泄漏进 Core base。
- **未** pip install、**未**接真 PG/IdP/网络、**未** build wheel、**未**启动容器。
- **未** push / PR / 发布 / 版本冻结 / 签出（signouts.json 全 DRAFT 不变）。
- pre-commit 门禁**未削弱**（black line-length 79、flake8 E501 ≤79、mypy、pylint、
  add-trailing-comma 全绿）；契约文件**未搬/未改名**。
- 断言旧 buggy 行为的测试已改为断言正确行为并补负向测试；复用既有 guard/helper
  （`_scope_key`、`contract_errors`、`bind_artifacts`、`render_dockerfile`），未另建
  平行系统。

---

## 4. 验证命令（本机可复跑，内存 double）

```
# 平台套件（真 infra 集成按 env 缺失自动 skip）
PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 \
PYTHONPATH="$(pwd)/src:$(pwd)/packages/platform/src" \
packages/platform/.venv/bin/python -m pytest -q packages/platform/tests \
  -p no:cacheprovider --confcutdir="$(pwd)" --rootdir="$(pwd)" -o asyncio_mode=auto
# 期望：2148 passed / 78 skipped（入口/资源轮新增后；引导试用轮 2083，修复轮基线
# 1939，见 §5、§6）

# Core 回归（证 Core 未触碰）
.venv/bin/python -m pytest -q tests/ut
# 期望：3497 passed / 5 skipped（基线不变）
```

CI：`.github/workflows/test.yml` 的 `platform-tests` job（py3.11/3.13）在 GitHub
Actions 内 `pip install -e . -e "packages/platform[dev]"` 后跑同一平台套件；根 jobs
不变。该 install 仅发生在 CI 环境，**不**推翻本机「不 install」约束。
`platform-wheel-smoke` job（源码构建 + sdist 重建 wheel + 干净环境冒烟）为 A2 的
唯一验收路径，**本轮未跑过**（见 §1.1、§6）。

---

## 5. 企业引导试用（本地 Web）交付 · measured(2026-12-17)

在既有 loopback preview app 上接通 `/guided` 企业引导试用（快速对账 `/` 不变），
把真实 Runtime + 可运行的参考治理 + 合成宿主接成可走查业务流。**未**新增依赖、
**未**接真 infra、**未**改 Core/契约、**未** push/签出/发布/版本冻结。

platform pytest 实测 **2083 passed / 78 skipped**（修复轮基线 1939 + 引导试用新增
144，其中 `tests/web/guided/` 110 项 TestClient HTTP E2E，业务侧断言读
`app.state.guided` 权威对象）；Core UT **3497/5** 不变（证 Core 未触碰）。每提交过
pre-commit（black/flake8 ≤79、mypy、pylint、add-trailing-comma 全绿）。

| 批 | 范围 | 提交 |
| --- | --- | --- |
| A1 | dispatch_target + business/__init__ + 单测 | `6cd5cef` |
| A2 | fixtures + ticket_agent（seed/tools/离线 Provider/run）+ 单测 | `04a2eb0` |
| A3 | accounts + catalog + projection（记录派生）+ 单测 | `9fe4b73` |
| A4 | composition + 串行 Worker + scheduler setter + cap 单测 | `9a74058` |
| A5 | routes + preview 接线 + flow/idempotency E2E | `13f9890` |
| A6 | denials + session E2E | `15eb141` |
| A7 | vanilla 前端 + index 链接 + assets 白名单 | `7b3eff5` |
| B1 | 管理员并发上限路由 + 审计 + 测试 | `a39e76f` |
| B2 | published_resolver + 候选生命周期 + pinning + versions 测试 | `e3391f8` |
| B3 | 丢回包故障注入 + 按原 operation 可信对账 + 测试 | `f841b39` |
| B4 | 固定程序参考环境 + 出口预检 + boundary 面板 + 测试 | `93365a1` |
| B5 | 前端 B 面板（admin/candidate/program/precheck/boundary） | `184c95a` |
| D1 | 角色手册 + README/capability-index/checklist/gap-report 增补 | 本提交 |

### 5.1 诚实标签（本试用是什么 / 不是什么）

- **是**：真实 Core Agent Loop（离线确定性 Provider）+ 可运行参考治理（授权矩阵/
  幂等/唯一发送/对账/审批/候选生命周期/并发准入/模型·数据边界·出口守卫）+ 合成宿主。
- **不是**：生产企业版 / 公网 demo / 已过 Web Lite 或 reference_full 门禁 / 正式 API
  签出 / 真实 SSO·PG 隔离 / 真实模型效果 / durable tasks。
- 接口经冻结 Schema 校验但 catalog=`guided-preview-demo`，signouts.json 全 DRAFT，
  **非正式签出**；`demo_developer` 为演示 persona 标记（非冻结独立能力）。
- 拒绝/取消 UI 映射 Run/Task `CANCELLED`（冻结状态机无 `WAITING_APPROVAL→FAILED`
  边），**不改契约**；审批 TTL/职责分离在 BFF+Worker 清扫强制（冻结 Approval 无
  expiry 字段）；ledger effect 先于平台 record_result 提交（内存异域），不宣称跨库
  原子，崩溃窗口由 `UNKNOWN`→对账覆盖。

### 5.2 仍 gated（批次 C · 客户试点，未验收）

- [ ] 真实 IdP groups 映射与生产会话。
- [ ] PG 持久化与迁移（内存重启即失 → durable tasks/RLS 两租户/跨重启恢复）。
- [ ] 生产 ASGI 入口与公网网关（当前仅 loopback local-preview）。
- [ ] 云 Provider/Token/计费（当前离线 Provider，零外呼）。
- [ ] 强隔离沙箱（T10b，参考环境 `strong_sandbox=False`，`reference_minimal`）。
- [ ] 正式 API 签出（DRAFT→FROZEN）/发布/push/PR（需用户显式确认）。
- [ ] 真实浏览器自动化（无新依赖⇒TestClient E2E + 手册手动冒烟清单，诚实注明）。

详见 [guided-demo-role-handbook.md](guided-demo-role-handbook.md) 与清单 §16.1。

---

## 6. 生产入口与 wheel 资源轮 · measured(2026-12-18)

按评审意见（4 项 P1 + 1 项 P2）补齐生产入口与 wheel 资源。**未**新增依赖、**未**
pip install、**未** build wheel、**未**起容器、**未**接真 PG/IdP、**未** push/PR/
签出/版本冻结；Core `src/dashscope_agenticx/**` 与冻结契约**未触碰**。

platform pytest 实测 **2148 passed / 78 skipped**（上一轮 2083/78）；pre-commit
（black/flake8 ≤79、mypy、pylint、add-trailing-comma）全绿。

| 评审项 | 本轮处理 |
| --- | --- |
| P1 wheel 验收太浅 | `MANIFEST.in` 显式含 `_resources_build.py`/`setup.py`；package-data 补 `*.svg` 并加「preview_assets 每个文件都必须被 glob 覆盖」的 drift-guard；新增 `platform-wheel-smoke` CI job：源码构建 **与 sdist 重建 wheel** 各跑一次，干净环境安装后执行 `scripts/wheel_smoke.py`（状态机、带 `$ref` 的 Schema、Alembic head、`/guided` + `logo.svg`）。**CI 尚未跑过 ⇒ A2 仍「已实现、未验收」。** |
| P1 迁移 DSN 可复现失败 | URL 传递统一为「`migrations/env.py` 唯一写入 + `%` 转义」；`db/migrate.py` 不再写 URL，只校验存在与 `postgresql+asyncpg://` 形式；含 `%40`/`%25` 的回归覆盖入口与 env.py（子进程 stub context，离线）。应用侧只接受 `postgresql://`/`postgres://`，且拒绝与 `ALEMBIC_DATABASE_URL` 共用。 |
| P1 API 启动路径未覆盖 | 子进程 stub（`uvicorn` + `create_pool`）跑**实际入口**：正常启动（create→serve→close，同一事件循环）、初始化失败（不起服务、不关不存在的池）、服务失败仍关池；`/healthz` 明确为存活而非就绪。 |
| P1 默认 compose 反复重启未实现 Worker | 可部署 profile 不再包含 worker；新增 `worker_diagnostic`（`restart: no`）；结构校验拒绝会重启 worker 的模板。 |
| P2 资源解析只看 `is_dir()` | 选中的目录必须含关键文件（契约：`manifest.json`、`schemas/common/core.schema.json`、三张状态机表；迁移：`env.py` + `versions/*.py`），不完整即报错**不回退**；解析结果进程内只定一次（覆盖＝启动期配置）。 |

### 6.1 本轮验收口径

> 安装产物能加载真实契约与迁移资源；迁移和 Admin API 入口能正确启动或明确失败；
> 未实现的 Worker 不会被默认部署误启动。

其中「安装产物」一条**只能**由 `platform-wheel-smoke`（CI）或获准的隔离构建环境
验收；本机两个 venv 均无 setuptools/build/wheel，**本轮未验收**。

### 6.2 仍 gated

- [ ] `platform-wheel-smoke` 首次实跑（需 push 到 main 或面向 main 的 PR）。
- [ ] 容器启动 smoke（PG16 + Keycloak）、真实迁移与真实 Admin API 启动。
- [ ] 真实 Worker 纵切（§1.2）——worker 入口当前**故意**非零退出。
- [ ] B06 重签出 / signouts DRAFT→FROZEN / 发布（需用户显式确认）。

---

## 7. 树内版本冻结 1.1.0 + 本地构建安装验证 · measured(2026-12-18)

经 owner 显式授权，在**树内**冻结 1.1.0 并做本地构建/安装验证。§3/§5/§6 中
「未 build wheel / 未 pip install / 未版本冻结」等表述均为**该轮**历史口径，本节
记录其后发生的变化。

| 项 | 内容 |
| --- | --- |
| Core 版本 | `src/dashscope_agenticx/_version.py` → `1.1.0` |
| Platform 版本 | `pyproject.toml` / `__init__.py` → `1.1.0`（原 `1.1.0.dev0`） |
| 协调更新 | `scripts/release_check.py`、tests/ut 打包契约、tests/e2e 冒烟、platform release 套件硬编码断言 |
| 许可证 | MIT → Apache-2.0；新增 `LICENSE` / `NOTICE`（根与 platform 各一份），MANIFEST.in 收录 |
| R05 口径 | `release/version.py` 仍只读：`release_authorized` 恒 False、`freeze_stage=FROZEN_IN_TREE`、`mutated` 恒 False |

本地验证（Python 3.13 干净 venv + pip，产物在 `/tmp/agenticx-1.1.0-verify`）：

- `uv build` 产出 Core/Platform 的 wheel + sdist；wheel `dist-info/licenses/` 含
  LICENSE、NOTICE，两个 sdist 根目录同样包含。
- pip 从**构建物**（非 editable）安装 Core wheel：`agenticx --version` → `agenticx 1.1.0`；
  `import` 落在 site-packages；`sdk.RuntimeBuilder` / `sdk.AgentEventEnvelope` 可用。
- pip 安装 Platform wheel：`__version__ = 1.1.0`；`Requires-Dist: dashscope-agenticx<2,>=1.1`
  由已装 1.1.0 满足，未重装。
- 两个包的 `License-Expression: Apache-2.0`。
- Core base 依赖未变（无 fastapi/sqlalchemy/asyncpg 泄漏）；`pip check` 干净。
- sdist 独立构建安装路径同样验证通过。
- 回归：`scripts/release_check.py` → `release contract ok: 1.1.0`；打包契约 7 项、
  platform release 132 项、SDK golden 27 项、e2e 冒烟 5 项全绿。

### 7.1 仍 gated（未变）

- [ ] `platform-wheel-smoke` CI 首次实跑（§6.2 口径不变；本节是本机验证，不替代 CI）。
- [ ] 容器启动 smoke、真实 PG/IdP、真实迁移与 Admin API 启动。
- [ ] 正式 Changelog / 迁移 / 部署说明定稿；协议冻结签出。
- [ ] **打 tag / 发布候选 / PyPI 上架 / push / PR / 云市场**——均需显式授权，未执行。