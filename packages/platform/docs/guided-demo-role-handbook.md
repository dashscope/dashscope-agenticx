# 企业引导试用 · 角色手册（Guided Demo Role Handbook）

> **本地企业引导试用：真实 Runtime + 可运行的参考治理 + 合成宿主。**
> 内存记录重启即失 · 离线确定性 Provider · 参考环境**非强沙箱** · 无云 Token/费用 ·
> 仅回环 `127.0.0.1`，无公网入口。

Status: **measured(2026-12-18)** · Owner: Coding Agent · Reviewer: zhansheng.lzs (pending)
关联：[capability-index.md](capability-index.md) §7 ·
[integration-readiness-checklist.md](integration-readiness-checklist.md) §16.1 ·
[gap-report-1.1.0.md](gap-report-1.1.0.md) §5 ·
平台 [README](../README.md)「Local enterprise guided trial」。

本手册描述**本地引导试用**（`/guided`）的角色走查、禁止项、demo 标记与手动浏览器
冒烟清单。它是快速对账预览（`/`）之外的第二条入口，复用同一 loopback app、同一
冻结契约校验与同一套真实守卫，**不**新增依赖、**不**接真实基础设施。

业务价值主张：跨系统状态对账与丢失断点排查，传统上需定制开发规则引擎、周期长；
本试用用受治理的 Agent + 可发布候选专家承载排查规则，规则变更走 holdout 评测→
审批发布→灰度→回退，**无需定制开发上线**。

---

## 0. 诚实标签（先读）

| 维度 | 本试用**是** | 本试用**不是** |
| --- | --- | --- |
| Runtime | 真实 Core Agent Loop（离线确定性 Provider 驱动） | 真实模型质量证据 / 云 LLM 调用 |
| 治理 | 可运行的参考治理（授权矩阵/幂等/唯一发送/对账/审批/候选生命周期/并发/守卫） | 生产企业版治理验收 |
| 宿主 | 合成宿主 + 合成包裹数据（内存记录） | 真实 PG 持久化 / 真实 IdP / 真实业务靶系统 |
| 环境 | 固定程序参考环境（`reference_minimal`，只读 schema 校验） | 强隔离沙箱（`strong_sandbox=False`） |
| 出口 | 进程内守卫 fail-closed，零外呼（`external_requests=0`） | 云 Provider / Token / 计费已联通 |
| 接口 | 经冻结 Schema 校验（catalog=`guided-preview-demo`） | 正式 API 签出（signouts.json 全 DRAFT） |
| 前端 | vanilla JS + TestClient HTTP E2E + 本手动清单 | 真实浏览器自动化 / Web Lite / reference_full 门禁 |
| 持久 | 内存记录，**重启即失**（UI 常驻横幅披露） |  durable tasks / 跨重启恢复 |

**不得宣称**：生产企业版、公网 demo、已过 Web Lite 或 reference_full 门禁、正式 API
签出、真实 SSO/PG 隔离、真实模型效果。拒绝/取消在 UI 映射为 Run/Task `CANCELLED`
（冻结状态机无 `WAITING_APPROVAL→FAILED` 边），**不改契约**。

---

## 1. 启动

仓库根目录，平台开发环境已就绪（无需 Node 构建 / PostgreSQL / IdP / API key）：

```bash
PYTHONPATH="$PWD/src:$PWD/packages/platform/src" \
  packages/platform/.venv/bin/python -m dashscope_agenticx_platform.web.preview
```

打开 `http://127.0.0.1:8765/guided`（`--port` 可覆盖）。`/` 仍是快速对账预览，
两条入口互不影响。所有演示密码均为 `demo-only`，**请勿输入真实凭据**。

---

## 2. 租户与账号矩阵

双租户 `north` / `south`，五类人角色 + 一个 Worker 服务身份。用户名
`{tenant}-{persona}`；角色/能力是**服务端 authored 的可信 demo claims**
（`source="gateway"`），浏览器永不提供身份。切换角色＝重新登录（旧 Cookie 失效）。

| 用户名示例 | persona | 角色 | 独立能力 | 主面板 |
| --- | --- | --- | --- | --- |
| `north-employee` / `north-employee2` | employee / employee2 | MEMBER | （无） | 任务列表/详情 |
| `north-approver` | approver | OWNER | `body_read` | 审批收件箱 + 候选复核 |
| `north-admin` | admin | ADMIN | `policy_change` | 管理员治理面板 |
| `north-auditor` | auditor | AUDITOR | `reconciliation_read` | 脱敏审计时间线 |
| `north-developer` | developer | MEMBER | `demo_developer`* + `investigation` | 开发者面板 |
| `guided-worker`（服务身份，非登录账号） | — | MEMBER | （无） | 后台串行 Worker |

\* `demo_developer` 是 `demo_*` 命名空间的**演示 persona 标记**，**不是**冻结独立
能力（不在 `INDEPENDENT_CAPABILITIES` 内）。开发者路由用矩阵能力 `investigation`
＋路由 persona 门双重把关。生产 IdP groups 映射属**批次 C**。

包裹夹具（每租户）两族：状态族 `PKG-{N|S}-001` 末端已签收但状态中心滞后
（建议修正为 `delivered`）、`-002` 末端报告冲突（建议转人工，永不改状态）、
`-003` 候选评测 holdout 保留；丢失族 `LST-{N|S}-001` 链路在分拨后中断且客户报失
（建议开立理赔 `claims-hub`）、`-002` 链路完整已签收（建议转人工，永不擅自开立理赔）。
理赔单 `CLM-{N|S}-101` 经审批后唯一创建，不预置。

---

## 3. 三个入口

1. **运行只读排查**：员工选场景（`status_reconcile` 状态不一致 / `lost_trace`
   丢失断点）+ 包裹 + 幂等键提交只读排查；服务端业务状态徽章派生自权威记录
   （建议修正 / 建议开立理赔 / 建议转人工 / 待审批 / 已验收 …）。
2. **切换角色继续**：服务端 `GET /api/guided/me` 派生 `navigation` 下一步提示与
   角色视图；重新登录即换角色。
3. **接入我的系统**（折叠面板）：可复用真实守卫清单 + 最小集成清单；批次 C 项标
   「待联调」（真实 IdP/PG/生产 ASGI/云 Provider）。

证据以 `<details>` 折叠；B1–B4 治理面板按角色显示；常驻横幅披露内存重启即失/离线/
非强沙箱/无云费用。前端 500ms 轮询 + `viewVersion` 防 stale + DOM-only
（`textContent`/`createElement`/`replaceChildren`，无 `innerHTML`）。

---

## 4. 各角色走查与禁止项

### 4.1 员工（employee / employee2，MEMBER，无独立能力）

走查（north-employee）：
1. 状态 tab 选 `PKG-N-001` + 幂等键 → **提交排查任务**（只读，不产生业务回执）。
2. 任务详情出现 `advice_dispatch`（建议修正状态为 `delivered`，**未写入**），
   全链路时间线高亮状态中心滞后于末端签收。
3. 填目标状态/期望版本/幂等键 → **申请修正状态（需审批）** → `awaiting_approval`。
4. 切换审批人批准后回到员工视图 → `dispatching`→回执→`accepted`（业务验收）。
5. `PKG-N-002` 冲突 → `advice_manual`（建议转人工），**永不改状态**，无 dispatch 表单。
6. 丢失 tab 选 `LST-N-001` → `advice_dispatch`（建议开立理赔至 `claims-hub`），
   时间线高亮断点 `hub-b`；**申请开立理赔（需审批）**（期望版本 0→1）→ 批准后
   唯一创建 `CLM-N-101`；`LST-N-002` 链路完整 → `advice_manual`，永不擅自开立理赔。
7. 若管理员开启「丢回包」故障，修正/理赔写入可能停在 `unknown` → 任务详情出现
   **对账（结果未知，按原 operation）** 表单，按原 `operation_id` 对账（永不重放）。

禁止项（均有负向测试）：
- 读他人任务（employee2→employee1）≡ 不存在，**字节级一致 404**。
- 跨租户读（north→south 对象）≡ 不存在，404。
- 自批审批（无 OWNER）→ 403；正文按能力扣留（`withheld`，无 `body_read`）。
- 管理员/开发者/审计面板路由 → 403 `capability_required` / `denied`。

### 4.2 审批人（approver，OWNER，body_read）

走查：
1. **审批收件箱**列出 `REQUESTED` 审批（绑定参数摘要/对象版本/现行政策）。
2. **批准** / **拒绝**：批准→Worker 唯一发送→回执→验收；拒绝→零写入，Run/Task
   `CANCELLED`。
3. **候选复核（OWNER）**：`REVIEW` 候选 → 复核通过/拒绝；`APPROVED` → 发布灰度；
   **回退灰度绑定**（只改新绑定）。

禁止项：
- **不可自审**（发起人 == 决定人 → 403）；评测非 PASS 不可发布。
- 审批 TTL（300s）/职责分离在 BFF+Worker 清扫强制；过期或撤权后必须重新申请
  （冻结 Approval 记录无 expiry 字段，TTL 由投影/清扫强制，披露）。
- 重复 decide → 409，无双写。

### 4.3 管理员（admin，ADMIN，policy_change）

走查：
1. **并发上限（1–8）**：调整 `max_concurrent`；强制点在准入
   （`admit_and_claim`），`cap=1` 时第二 run `QUEUED` 且原因可见。
2. **故障注入（丢回包）**：演示开关，审计留痕；开启后修正/理赔写入回执丢失 →
   `NEEDS_RECONCILIATION`/`unknown`，由对账覆盖。
3. **治理事实（记录派生）**：并发/故障/候选/环境/出口事实，全部读权威记录。

禁止项：
- 管理员**不默认持有**任何独立能力（`body_read`/`investigation`/`disposition`
  需显式授予）；读正文 → 拒绝。
- 非 OWNER → 不能 decide 审批；非 developer → 不能候选/程序/预检面板。
- `WAITING_APPROVAL`/`QUEUED` **不占**并发槽（仅 `RUNNING` 计数）。

### 4.4 审计员（auditor，AUDITOR，reconciliation_read）

走查：
1. **脱敏审计时间线**：按任务过滤；事件关联发起人/Worker 身份/审批人/专家版本/
   Task/Run/action/回执。
2. **对账任务 ID（reconciliation_read）**：按原 `operation_id` 对账（独立能力
   `reconciliation_read` 授权，非任务 owner 也可）。

禁止项：
- `capability_required` → decide 审批拒绝；无 `body_read` → 正文扣留。
- 审计正文脱敏，denial 非敏感（无 cross_tenant_details/body_content_in_message）。

### 4.5 开发者（developer，MEMBER，demo_developer + investigation）

走查：
1. **候选生命周期（状态排查专家）**：构建候选（`cand-{tenant}-status`）→ 提交
   holdout 评测（`PKG-*-003`，离线 Provider 跑真实 Core loop）→ 候选详情显示评测
   PASS/差异（基准修正 `delivered` vs 候选修正 `signed`）。规则变更走评测→审批→
   灰度→回退，**替代定制开发上线**。
2. **固定程序参考环境**：选包裹 → 运行 `schema-validate-v1`（只读 jsonschema
   校验）→ allocate→attach→run→snapshot→stop，租约 `RELEASED`，包裹**不被修改**。
3. **出口预检**：进程内三守卫 fail-closed → `{provider:"offline", blocked:true,
   reasons:[model_admission_denied, data_boundary_violation, egress_blocked],
   external_requests:0}`。
4. **治理事实**：同管理员（记录派生）。

禁止项：
- 请求 `production_network_isolation`/`arbitrary_continuation`/
  `dynamic_inner_approval` → `ControlUnsupported`，**先于处置**拒绝，无宿主回退、
  无执行、无记录。
- 未声明程序（如 `arbitrary-code-v9`）→ `CapabilityDenied`；非 ACTIVE 租约 →
  `ActiveOperations`。
- 非 OWNER → 不能复核/发布候选（不可自审）；非 admin → 不能调并发/故障。
- 参考环境**非强沙箱**（`strong_sandbox=False`，`backend_profile=reference_minimal`）。

---

## 5. 治理差异演示（批次 B）走查

| 演示 | 操作 | 观察 |
| --- | --- | --- |
| B1 并发上限 | admin 设 `cap=1`，employee 连发两任务 | 第二 run `QUEUED`，原因 `concurrency_cap`，位次可见；`WAITING_APPROVAL` 不占槽 |
| B2 候选发布/回退 | developer 构建+评测 → approver 复核+发布 → 新任务 pin 新版本 | 旧任务不漂移；回退只改新绑定；验证失败/权限差异/自审不可发布 |
| B3 丢回包对账 | admin 开故障 → 修正/理赔停 `unknown` → 按原 operation 对账 | 恰一条 ledger 记录、version 只 +1 一次；超窗 `ReceiptExpired` 不重放；miss 保持 `UNKNOWN` |
| B4 固定程序 + 出口预检 | developer 运行 `schema-validate-v1` / 出口预检 | 只读校验+snapshot+stop；拒绝能力先于处置；预检 blocked 零外呼 |

---

## 6. demo 标记说明（合成 vs 真实）

- **真实**：Core Agent Loop、授权矩阵（`AuthorizationMatrix`）、幂等
  （`IdempotencyLedger`）、唯一发送（`UniqueSender`+`GrantAuthority`）、对账
  （`OperationLedger`+`BusinessReconciliation`）、审批挂起/恢复、候选生命周期、
  调度并发准入、模型/数据边界/出口守卫、冻结契约 Schema 校验。
- **合成/演示**：包裹数据与宿主（内存）、离线确定性 Provider（`offline`）、
  `demo_developer` persona 标记、固定程序参考环境（`reference_minimal`，非强沙箱）、
  故障注入开关（仅演示，审计留痕）、demo 账号与 `demo-only` 密码。
- **接口非签出**：catalog=`guided-preview-demo`，wave 为 schema 必填标签；经冻结
  Schema 校验但 signouts.json 全 DRAFT，**非正式签出**。
- ** ledger effect 先于平台 record_result 提交**（内存、异域）：不宣称跨库原子；
  崩溃窗口由 `UNKNOWN`→对账覆盖。

---

## 7. 接口地图（均经 `X-AgenticX-Preview: 1` + 冻结 Schema 校验）

| 方法 路径 | 用途 | 主角色 |
| --- | --- | --- |
| GET `/api/guided/me` | 会话 + 导航 + persona | 全部 |
| POST `/api/guided/tasks` | 提交只读排查（status_reconcile / lost_trace） | employee |
| GET `/api/guided/tasks` / `/{task_id}` | 我的任务 / 详情 | employee |
| POST `/api/guided/tasks/{task_id}/dispatch-apply` | 申请修正/理赔（需审批） | employee |
| POST `/api/guided/tasks/{task_id}/reconcile` | 按原 operation 对账 | owner / auditor |
| GET `/api/guided/approvals` | 审批收件箱 | approver |
| POST `/api/guided/approvals/{approval_id}/decide` | 审批决定 | approver |
| GET `/api/guided/audit` | 脱敏审计时间线 | auditor |
| POST `/api/guided/admin/concurrency` | 并发上限 | admin |
| POST `/api/guided/admin/fault` | 故障注入 | admin |
| POST `/api/guided/candidates` | 构建候选 | developer |
| POST `/api/guided/candidates/{id}/evaluate` | holdout 评测 | developer |
| GET `/api/guided/candidates/{id}` / `/api/guided/candidates` | 候选详情 / 收件箱 | developer / approver |
| POST `/api/guided/candidates/{id}/review` / `/publish` | 复核 / 发布 | approver |
| POST `/api/guided/candidates/rollback` | 灰度回退 | approver |
| POST `/api/guided/environment/program` | 固定程序参考环境 | developer |
| POST `/api/guided/boundary/egress-precheck` | 出口预检 | developer |
| GET `/api/guided/boundary` | 治理事实面板 | developer / admin |

---

## 8. 手动浏览器冒烟清单

无新依赖⇒无 playwright；自动化证据为 TestClient HTTP E2E
（`tests/web/guided/`，127 项），本清单为**人工浏览器走查**补充。逐项勾选：

- [ ] 启动 app，`/guided` 加载，常驻横幅显示「内存重启即失/离线/非强沙箱/无云费用」。
- [ ] `/` 快速对账预览仍可用（north ¥5.00 unmatched / south ¥143.00），互不影响。
- [ ] north-employee 登录 → 状态 tab 提交 `PKG-N-001` → `advice_dispatch`；`PKG-N-002`
      → `advice_manual` 且无修正按钮。
- [ ] 申请修正状态 → `awaiting_approval`；切换 north-approver 批准 → 回员工视图见
      `accepted` + 回执引用。
- [ ] 丢失 tab 提交 `LST-N-001` → 建议开立理赔、时间线高亮断点；申请开立理赔（v0）→
      批准 → `CLM-N-101` 唯一创建；`LST-N-002` → `advice_manual`。
- [ ] approver 拒绝另一审批 → 零写入，状态 `CANCELLED`；自批 → 拒绝提示。
- [ ] employee2 登录看不到 employee1 任务；north 登录看不到 south 对象。
- [ ] admin 设 `cap=1` → 第二任务排队且原因可见（`fair_queue`）；开「丢回包」→ 修正/理赔停 `unknown`。
- [ ] employee/auditor 对账 `unknown` 任务 → `accepted`；重复对账不二次写入。
- [ ] auditor 时间线脱敏、可按任务过滤；decide 被拒（capability_required）。
- [ ] developer 构建+评测候选 → approver 复核+发布 → 新任务 pin 新版本；回退只改新绑定。
- [ ] developer 运行 `schema-validate-v1` → 校验通过+快照+租约 RELEASED，包裹未改。
- [ ] developer 出口预检 → blocked、三原因、外呼 0。
- [ ] 重启 app → 记录清空，横幅披露重启即失。
- [ ] 切换角色后旧 Cookie 失效；退出登录回到登录面板。

---

## 9. 仍 gated（批次 C · 客户试点，未验收）

- [ ] 真实 IdP groups 映射与生产会话（`demo_developer` → 真实 claim）。
- [ ] PG 持久化与迁移（内存记录 → durable tasks / 跨重启恢复 / RLS 两租户）。
- [ ] 生产 ASGI 入口与公网网关（当前仅 loopback local-preview）。
- [ ] 云 Provider / Token / 计费（当前离线确定性 Provider，零外呼）。
- [ ] 强隔离沙箱（T10b，当前参考环境 `strong_sandbox=False`）。
- [ ] 正式 API 签出（signouts.json DRAFT→FROZEN）/ 发布 / push / PR（需用户显式确认）。

---

## 10. 验证命令（本机可复跑，内存 double）

```bash
# 平台套件（含引导试用 127 项 HTTP E2E；真 infra 集成按 env 缺失自动 skip）
PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 \
PYTHONPATH="$(pwd)/src:$(pwd)/packages/platform/src" \
packages/platform/.venv/bin/python -m pytest -q packages/platform/tests \
  -p no:cacheprovider --confcutdir="$(pwd)" --rootdir="$(pwd)" -o asyncio_mode=auto
# 期望：2100 passed / 78 skipped · measured(2026-12-18)

# 仅引导试用
… -m pytest -q packages/platform/tests/web/guided …   # 127 项

# Core 回归（证 Core 未触碰）
.venv/bin/python -m pytest -q tests/ut
# 期望：3497 passed / 5 skipped（基线不变）
```