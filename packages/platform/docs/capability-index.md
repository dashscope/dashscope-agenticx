# 平台能力索引（Capability Index）

按**能力**组织的长期导航入口。能力是稳定的查阅主线；里程碑（M0-B / M3-A /
M4-B …）是**交付记录**，用来复盘「这批交付了什么、依赖哪些前置、用什么验收」。

- 新同事想知道「审批后怎么恢复任务」→ 从 [任务执行与恢复](#3-任务执行与恢复) 进入。
- 做交付复盘 / 追溯某批范围 → 查对应的 [实施卡](implementation-cards/) 与
  [集成就绪清单](integration-readiness-checklist.md)。
- 面向用户的快速开始 / 配置 / 指南 / API 参考 → 根目录
  [docs/zh](../../../docs/zh/index.md) / [docs/en](../../../docs/en/index.md)
  （用户文档**不需要**知道里程碑编号）。

## 阅读约定（重要）

1. **实施卡是交付快照，不是当前能力状态。** 卡片里的 `PARTIAL` / `Deferred` /
   测试计数是**当时**那批交付的状态。判断「现在能不能做某事」以**代码 + 集成就绪
   清单**为准，不要把旧卡的 `PARTIAL` 读成今天的能力边界。
2. **契约批次是来源，不是归属。** `contracts/schemas/M0-B/ToolAction.schema.json`
   的 `M0-B` 表示它**首次定义**于该批，却被 M3/M4/M5 共用。批次已写进
   [manifest.json](../contracts/manifest.json) 的 `batch`/`consumers` 与 Schema
   `$id`，代码也直接读取部分状态机文件——**不要只为目录好看搬文件**。查归属看
   `consumers`，查来源看 `batch`。
3. **契约签出状态**以 [signouts.json](../contracts/signouts.json) 与
   [delivery-decision.md](delivery-decision.md)（F1）为准；当前多为 `DRAFT`
   （schema/fixture 校验通过，正式 FROZEN 签出待首批交付流 owner 确认）。

每个能力下列出：**当前实现**（代码）、**对外契约**（schema）、**验证证据**
（测试 + 清单）、**交付记录**（实施卡 / 清单章节）。

---

## 1. 身份与租户

**能力**：租户 / 工作空间 / 身份 / 成员关系，OIDC 登录、可信 IdP 同步、凭据保险库、
撤销 epoch 与恢复 generation、服务/workload 身份、RLS 范围隔离。

- **当前实现**：
  [`identity/`](../src/dashscope_agenticx_platform/identity/)
  （`oidc.py` `sync.py` `admin_authz.py` `pg_vault.py` `pg_evidence.py`
  `pg_stores.py` `stores.py`）、
  [`db/pg.py`](../src/dashscope_agenticx_platform/db/pg.py)、
  [`gateway/epoch.py`](../src/dashscope_agenticx_platform/gateway/epoch.py)
  （`pg_epoch.py` `external_identity.py`）、
  [`security/workload.py`](../src/dashscope_agenticx_platform/security/workload.py)、
  [`repositories/base.py`](../src/dashscope_agenticx_platform/repositories/base.py)
  （scope 分区 / `ScopeViolation`）。
- **对外契约**：`Tenant` `Workspace` `Identity` `Membership`（批次 M2）、
  `ConnectionAuthProfile` `AuthorizationFreshnessProfile` `PolicyBundle`
  `SecurityDecision`（批次 M0-D/M0-B）。归属见 manifest `consumers`。
- **验证证据**：`tests/identity/`、`tests/migrations/`、`tests/security/`
  （workload mTLS）；清单 [§4 DB/RLS](integration-readiness-checklist.md)、
  [§5 IdP](integration-readiness-checklist.md)。
- **交付记录**：[M2.md](implementation-cards/M2.md)；IdP 真实联调
  （IDP-C2…C6）见清单 §5 与分支提交。
- **从这里进入**：「跨租户为什么读不到对象」→ `repositories/base.py` 范围守卫 +
  `identity/stores.py`；「撤销后旧 token 为何失效」→ `gateway/epoch.py`。

## 2. 工具与连接

**能力**：工具注册/生命周期、MCP 导入、插件制品、连接绑定与鉴权 freshness、
网关调用授权（grant）、模型网关、出口/数据边界守卫、沙箱与参考环境后端。

- **当前实现**：
  [`tools/`](../src/dashscope_agenticx_platform/tools/)
  （`registry.py` `lifecycle.py` `mcp.py` `sandbox.py` `data_guard.py`）、
  [`gateway/`](../src/dashscope_agenticx_platform/gateway/)
  （`tool_gateway.py` `grant.py` `model_gateway.py` `egress_guard.py`
  `data_boundary.py`）、
  [`environment/`](../src/dashscope_agenticx_platform/environment/)
  （`backend.py` `lease.py` `manager.py` `supervisor.py`）。
- **对外契约**：`ToolAction` `GatewayInvocationGrant` `EnvironmentLease`
  （M0-B）、`ToolDefinition` `PluginArtifact` `ConnectionBinding`
  `ConnectionAuthProfile` `DomainOperationPort` `BackendExecutionProfile`
  `ReferenceEnvironmentBackend` `EgressBinding` `ModelBinding`（M0-D）。
- **验证证据**：`tests/tools/`、`tests/gateway/`、`tests/environment/`；清单
  [§7 HTTP 网关](integration-readiness-checklist.md)、
  [§8 生产沙箱/网络](integration-readiness-checklist.md)。
- **交付记录**：[M3-A.md](implementation-cards/M3-A.md)（网关控制点 / T09 目标 /
  工具注册）、[M3-B.md](implementation-cards/M3-B.md)（MCP / 沙箱 / 生命周期 /
  NoSendProof）。
- **从这里进入**：「一个工具调用如何被授权」→ `gateway/grant.py` +
  `gateway/tool_gateway.py`；「连接凭据过期怎么刷新」→ `ConnectionAuthProfile` +
  `AuthorizationFreshnessProfile`。

## 3. 任务执行与恢复

**能力**：Task/Run 准入与调度、唯一发送与跨 Run 重试、审批挂起/恢复（F3）、
批量屏障、子 Run 扇出、checkpoint 恢复、验收投影、业务对账/补偿（F4）、
独立恢复权威与发送锁（§4.3.8）。

- **当前实现**：
  [`execution/`](../src/dashscope_agenticx_platform/execution/)
  （`scheduler.py` `sender.py` `approval_flow.py` `batch_flow.py`
  `child_flow.py` `checkpoint_flow.py` `acceptance.py` `business_flow.py`
  `recovery.py` `no_send_proof.py` `control.py`）、
  [`business/`](../src/dashscope_agenticx_platform/business/)
  （`ledger.py` `targets.py`）、
  [`kernel.py`](../src/dashscope_agenticx_platform/kernel.py)、
  [`repositories/`](../src/dashscope_agenticx_platform/repositories/)
  （`tasks.py` `actions.py` `approvals.py` `batches.py` `checkpoints.py`
  `pg_queue.py`）。
- **对外契约**：`RunContext` `TaskKind` `TaskRunStateMachine` `ToolBatchRecord`
  `ChildExecutionRef` `SuspensionRecord` `ResumeTicket` `RunCheckpointManifest`
  `ActionLineageRef` `DispatchClaim` `CheckpointUploadLease`
  `UnitOfWorkParticipation` `ExecutionDataPolicy`（M0-B）、`Reservation`
  `RecoveryManifest` `NoSendProof` `T09BusinessOperationAPI`
  `WriteProfileDedupWindow`（M0-D）。状态机：
  [M0-B.json](../contracts/state_machines/M0-B.json) /
  [M0-D.json](../contracts/state_machines/M0-D.json)。
- **验证证据**：`tests/execution/`、`tests/business/`、`tests/kernel/`、
  `tests/repositories/`、`tests/contracts/`；清单 §4 / §7。
- **交付记录**：[M1.md](implementation-cards/M1.md)（统一 run context + 兼容内核）、
  [M4-A.md](implementation-cards/M4-A.md)（冻结状态守卫 + 权威 repository）、
  [M4-B.md](implementation-cards/M4-B.md)（J02–J12 编排 / 恢复 / 对账）。
- **从这里进入**：**「审批后怎么恢复任务」→ `execution/approval_flow.py`
  （F3 唤醒汇合）+ `execution/recovery.py`（恢复 generation / 发送锁）+
  `SuspensionRecord`/`ResumeTicket` 契约**；「重复投递为何不二次执行」→
  `execution/scheduler.py` fencing + `sender.py` 幂等。

## 4. 计量与审计

**能力**：用量归一化与配额、预留/结算、审计记录、Outbox/Sink 投递与持久游标
（SEC06）、trace 策略、生产者 manifest、安全事件案例与数据信封。

- **当前实现**：
  [`metering/`](../src/dashscope_agenticx_platform/metering/)
  （`usage.py` `normalizer.py` `quota.py` `reservation.py` `audit.py`
  `producers.py` `query.py` `reports.py` `trace_policy.py`）、
  [`security/`](../src/dashscope_agenticx_platform/security/)
  （`cases.py` `envelope.py` `supervisor.py`）。
- **对外契约**：`UsageRecord` `AuditRecord` `OutboxMessage`（M5-A）、
  `ProducerManifest` `Reservation` `DataEnvelope` `SecurityEventCase`（M0-D）。
- **验证证据**：`tests/metering/`、`tests/security/`；清单
  [§6 SLS/Outbox/Sink + SEC06](integration-readiness-checklist.md)。
- **交付记录**：[M5-A.md](implementation-cards/M5-A.md)（计量契约 + repository）、
  [M5-B.md](implementation-cards/M5-B.md)（ProducerManifest / 配额 / 对账 /
  trace / SEC06-07）。
- **从这里进入**：「用量为什么没计入业务完成」→ `metering/producers.py` +
  `trace_policy.py`（独立 purpose）；「审计事件如何可靠落盘」→
  `metering/audit.py` + `OutboxMessage`。

## 5. 专家与 Skills

**能力**：Expert/Skill 资产治理（定义/构建/兼容/配置/注册）、能力授权与组合、
导入与贡献脱敏、验证与发布生命周期；记忆（记录/策略/检索/整理）、持续学习
（准入/触发/候选/作业/episode）、受控监察分析（analysis/binding/投毒检测）。

- **当前实现**：
  [`experts/`](../src/dashscope_agenticx_platform/experts/)、
  [`skills/`](../src/dashscope_agenticx_platform/skills/)、
  [`assets/`](../src/dashscope_agenticx_platform/assets/)
  （`lifecycle.py` `verification.py` `contribution.py` `_schema.py`）、
  [`memory/`](../src/dashscope_agenticx_platform/memory/)、
  [`learning/`](../src/dashscope_agenticx_platform/learning/)、
  [`inspector/`](../src/dashscope_agenticx_platform/inspector/)。
- **对外契约**：`ExpertDefinition` `SkillDefinition` `SkillBinding`
  `VerificationResult` `ExpertExecutionRef`、`MemoryRecord` `MemoryPolicy`
  `Candidate` `LearningTrigger` `LearningPolicy` `InspectorBinding`
  `AnalysisRecord`（M0-E）。状态机：
  [M0-E.json](../contracts/state_machines/M0-E.json)
  （LearningJob / Candidate / Verification）。
- **验证证据**：`tests/experts/`、`tests/skills/`、`tests/assets/`、
  `tests/memory/`、`tests/learning/`、`tests/inspector/`；清单
  [§13 M6](integration-readiness-checklist.md)、
  [§14 M7](integration-readiness-checklist.md)。
- **交付记录**：[M0-E.md](implementation-cards/M0-E.md)（资产/记忆/候选/监察
  契约）；M6/M7 交付与 deferred 见清单 §13/§14（**无独立实施卡**）。
- **从这里进入**：「学习候选如何避免自批准/越权」→ `learning/candidate.py` +
  `learning/admission.py`（S11 单一准入）；「记忆为何只注入 VALID」→
  `memory/retrieval.py`。

## 6. 部署与运维

**能力**：交付 manifest 与能力否认、独立恢复/维护窗、凭据适配（RAM/STS/KMS/RRSA）、
可观测脱敏、容量/公平/限流、静态 compose/Dockerfile 制品；发布就绪（构建矩阵/
兼容/打包/迁移守卫/版本 PREP/Go-No-Go）；契约驱动 Web/BFF 客户端与 admin API。

- **当前实现**：
  [`deploy/`](../src/dashscope_agenticx_platform/deploy/)
  （`manifest.py` `recovery.py` `credentials.py` `observability.py`
  `capacity.py` `templates.py`）、
  [`release/`](../src/dashscope_agenticx_platform/release/)
  （`build_matrix.py` `compat.py` `packaging.py` `migration.py` `version.py`
  `readiness.py`）、
  [`web/`](../src/dashscope_agenticx_platform/web/)
  （`snapshot.py` `authorization.py` `submit.py` `events.py` `navigation.py`
  `session.py` `dto.py` `states.py`）、
  [`api/admin.py`](../src/dashscope_agenticx_platform/api/admin.py)。
  静态制品：[`deploy/compose/`](../deploy/compose/)。
- **对外契约**：`DeliveryManifest` `HostIntegrationContract`
  `CoreBackendInterfaces`（M0-B）、`RecoveryManifest` `PlatformAPIContract`
  `ReuseSupportProfile` `CheckpointUploadLease`（M0-D/M0-B）。
- **验证证据**：`tests/deploy/`、`tests/release/`、`tests/web/`、
  `tests/integration/`；清单 [§15 M9](integration-readiness-checklist.md)、
  [§16 M8](integration-readiness-checklist.md)、
  [§17 M10](integration-readiness-checklist.md)；
  [release-readiness-1.1.0.md](release-readiness-1.1.0.md)。
- **交付记录**：M8/M9/M10 见清单 §15–§17 + 发布就绪文档（**无独立实施卡**）。
  正式发布 / 版本冻结 / PR / 云市场上架是 **gated 外部动作**，不在代码导航内宣称完成。
- **从这里进入**：「回滚后旧 generation 为何不能复活」→ `deploy/recovery.py`
  `check_startup`；「发布前 Go/No-Go 怎么判」→ `release/readiness.py`。

## 7. 企业引导试用（本地 Web）

**能力**：loopback 本地企业引导试用（`/guided`），把真实 Runtime + 可运行的参考
治理 + 合成宿主接成一条可走查的物流业务流（全链路排查证据→审批→唯一发送→业务
回执→验收）：状态不一致排查（`status_reconcile`，末端签收 vs 状态中心滞后）与
丢失断点排查（`lost_trace`，链路中断→唯一开立理赔）。双租户五角色 + Worker 服务
身份，业务状态全部由权威内存记录派生；批次 B 治理差异演示（候选发布/回退、并发
上限、丢回包对账、固定程序参考环境、出口预检）。

- **当前实现**：
  [`web/guided/`](../src/dashscope_agenticx_platform/web/guided/)
  （`routes.py` `composition.py` `worker.py` `catalog.py` `accounts.py`
  `fixtures.py` `agents.py` `programs.py` `projection.py`）、
  [`web/preview.py`](../src/dashscope_agenticx_platform/web/preview.py)
  （`/guided` + assets 白名单接线）、前端
  [`web/preview_assets/`](../src/dashscope_agenticx_platform/web/preview_assets/)
  （`guided.html/js/css`，vanilla、DOM-only）。复用 §1–§6 的真实守卫，无平行系统。
- **对外契约**：复用冻结 `PlatformAPIContract`（M0-D）+ 各域 schema；引导接口
  catalog=`guided-preview-demo`，经 Schema 校验但**非正式签出**（signouts 全 DRAFT）。
- **验证证据**：`tests/web/guided/`（110 项 TestClient HTTP E2E，业务侧断言读
  `app.state.guided` 权威对象）；平台套件实测 **2083 passed / 78 skipped**
  · measured(2026-12-17)；清单
  [§16.1](integration-readiness-checklist.md)、[gap-report §5](gap-report-1.1.0.md)。
- **交付记录**：A1–A7 + B1–B5 + D1（本地提交，未 push）；角色走查/禁止项/demo
  标记/手动浏览器冒烟清单见 [guided-demo-role-handbook.md](guided-demo-role-handbook.md)。
- **从这里进入**：「业务状态为何不是第二套状态机」→ `web/guided/projection.py`
  （记录派生）；「拒绝/取消为何零写入」→ `web/guided/worker.py` + `execution/`；
  「参考环境为何非强沙箱」→ `environment/backend.py`（`reference_minimal`）。
- **诚实边界**：内存重启即失、离线 Provider、参考环境非强沙箱、零外呼/无云费用；
  真实 IdP/PG/网络/云/生产入口/强沙箱/正式签出仍 gated（批次 C），**不**称生产企业版
  /公网 demo/已过 Web Lite 或 reference_full 门禁。

---

## 能力 ↔ 里程碑交付（复盘用）

| 能力 | 主要交付批 / 实施卡 | 当前状态入口 |
|---|---|---|
| 身份与租户 | M2；IdP 真实联调 IDP-C2…C6 | 清单 §4–§5 |
| 工具与连接 | M3-A、M3-B | 清单 §7–§8 |
| 任务执行与恢复 | M1、M4-A、M4-B | 清单 §4 / §7 |
| 计量与审计 | M5-A、M5-B | 清单 §6 |
| 专家与 Skills | M0-E；M6、M7 | 清单 §13–§14 |
| 部署与运维 | M8、M9、M10 | 清单 §15–§17 + 发布就绪文档 |
| 企业引导试用（本地 Web） | A1–A7 + B1–B5 + D1（本地提交） | 清单 §16.1 + 角色手册 |

> M0-A/M0-B/M0-C/M0-D 是契约与基线批（schema/状态机/spike），见
> [M0-C.md](implementation-cards/M0-C.md) / [M0-D.md](implementation-cards/M0-D.md) /
> [M0-E.md](implementation-cards/M0-E.md) 与 [contracts/](../contracts/)。

## 相关入口

- 契约注册表 / 签出：[manifest.json](../contracts/manifest.json) ·
  [signouts.json](../contracts/signouts.json) ·
  [CONVENTIONS.md](../contracts/CONVENTIONS.md) ·
  [delivery-decision.md](delivery-decision.md)
- 交付状态总表：[integration-readiness-checklist.md](integration-readiness-checklist.md)
  · [release-readiness-1.1.0.md](release-readiness-1.1.0.md)
- 实施卡（交付记录）：[implementation-cards/](implementation-cards/)
- 用户文档（无里程碑编号）：[docs/zh](../../../docs/zh/index.md) ·
  [docs/en](../../../docs/en/index.md)
- 企业引导试用角色手册：[guided-demo-role-handbook.md](guided-demo-role-handbook.md)
- 验证命令（平台套件，仓库根目录执行）：
  `PYTHONPATH=src:packages/platform/src packages/platform/.venv/bin/python -m pytest -q packages/platform/tests -o asyncio_mode=auto`