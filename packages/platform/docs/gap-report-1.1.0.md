# AgenticX v1.1.0 修复缺口报告（Gap Report）

Status: **纯逻辑缺陷已修复并实测；真实基础设施/安装/启动/签出/发布仍 gated（未验收）**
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

### 1.1 发现 1 余量 — 打包 / 安装 / 启动

- **入口点未实现**：deploy 模板（`deploy/templates.py`）已引用但目标缺失——
  - api 镜像 CMD `python -m dashscope_agenticx_platform.api`：`api/__main__.py`
    **不存在**（`create_admin_app` 需真实 PG 适配器 + OidcVerifier 布线，infra-gated）。
  - worker 镜像 CMD `python -m dashscope_agenticx_platform.kernel`：`kernel.py`
    **无 `__main__`/`main()`**，无真实 Worker 循环。
  - compose migrate 命令 `python -m dashscope_agenticx_platform.db.migrate`：
    `db/migrate.py` **不存在**（需 alembic over `migrations/env.py` 接线）。
  - 这些入口属真实启动纵切，需 infra 布线 + 容器启动 smoke 才能验收；本轮**未写
    骨架/未执行**，避免半成品与「可运行」假象。
- **wheel 不含运行资源**：`contracts/` 与 `migrations/` 位于 `packages/platform/`
  （在 `src/dashscope_agenticx_platform/` 包目录**之外**）；`packages.find where=["src"]`
  + package-data（仅 web preview_assets）**不会**把它们打进 wheel。运行时
  `_CONTRACTS_DIR = Path(__file__).resolve().parents[3]/"contracts"`
  （`contracts/statemachine.py:28`、`assets/_schema.py:18`、`assets/lifecycle.py:32`）
  在 installed wheel 内解析到包外⇒失效。
  - 修复需 setuptools build hook 把资源字节一致复制进包内 `_resources/` +
    `importlib.resources` 加载（保留 in-tree 回退）。**该 hook 只能由真实 wheel
    构建验证**，而本轮禁止 build/install；契约文件**不可搬/改名**（batch 来源已写进
    manifest/$id/代码）。故本轮**未加**未经构建验证的 build hook / 推测性
    `resources.py`（避免死代码与空 drift-guard），留待 gated build smoke。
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
- **wheel 构建 + 安装 + 容器启动 smoke**（含 §1.1 入口点/资源）——gated build。
- **signouts.json DRAFT→FROZEN**：gated on delivery-decision.md（F1，待用户首交付
  流程 owner）。本轮**未签出**任何契约。
- **正式发布 / 版本冻结 / push / PR**：均需用户显式确认；本轮**未执行**，版本仍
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
# 期望：2083 passed / 78 skipped（含企业引导试用新增；修复轮基线 1939，见 §5）

# Core 回归（证 Core 未触碰）
.venv/bin/python -m pytest -q tests/ut
# 期望：3497 passed / 5 skipped（基线不变）
```

CI：`.github/workflows/test.yml` 的 `platform-tests` job（py3.11/3.13）在 GitHub
Actions 内 `pip install -e . -e "packages/platform[dev]"` 后跑同一平台套件；根 jobs
不变。该 install 仅发生在 CI 环境，**不**推翻本机「不 install」约束。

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