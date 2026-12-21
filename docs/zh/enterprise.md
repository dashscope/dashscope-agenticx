---
description: "AgenticX 1.1 企业能力：身份隔离、受治理执行、恢复、过程资产与 Platform 本地预览。"
---
# Enterprise 1.1

**构建在明确身份、权限、恢复与验收控制下执行任务的领域专家。**
AgenticX 1.1 将 Core Runtime 与 Platform 本地预览结合，让团队无需接入真实
业务系统，即可评估企业级执行模式。

[体验 Guided 本地预览](#local-guided-preview){ .md-button .md-button--primary }
[查看 1.1 发行说明](release-notes.md#110-2026-12-18){ .md-button }

## 发布范围 { #release-scope }

!!! important "Core 正式版本，Platform 本地预览"
    **Core `dashscope-agenticx` 1.1.0 是正式 Runtime CLI/SDK 版本；Platform
    `dashscope-agenticx-platform` 1.1.0 仅供本地预览，不是企业生产版。**

    Platform 契约仍为 DRAFT。本次发布不代表已通过 PostgreSQL、真实 IdP、
    容器、供应链、持久化或生产隔离验收。API、迁移和 Worker 入口的存在不改变
    这一边界。

| 组件 | 1.1 中的职责 | 发布状态 |
|---|---|---|
| **Core** `dashscope-agenticx` | Agent Loop、CLI/TUI、嵌入式 SDK、工具与技能、权限策略、隔离运行上下文、审计事件与过程路径资产 | 正式 Runtime 1.1.0 |
| **Platform** `dashscope-agenticx-platform` | 治理契约、身份集成、审批与派发控制、执行编排、恢复、计量、对账与引导式 Web 预览 | 仅供本地预览，非企业生产版 |

Platform 依赖 `dashscope-agenticx>=1.1,<2`，复用 Core Agent Loop，而不是
重复实现另一套 Agent Loop。

## 身份与多租户隔离 { #identity-and-tenant-isolation }

企业级执行首先需要明确的操作者与作用域。

- **Core 状态归实例所有。** 工具、技能、Hook、会话、审计与 Secret 状态属于
  对应运行时实例。`WorkspacePaths` 将每个上下文绑定到自己的目录和执行工具根；
  已绑定上下文之间不共享注册表、配置、记忆或凭据。
- **Platform 记录按作用域分区。** Repository 按 `deployment_id`、
  `tenant_id`、`workspace_id` 隔离记录。提交任务的操作者来自认证主体，而不是
  客户端传入的 actor 字段。
- **显式身份集成。** Platform 提供 OIDC 身份接缝和用于本地开发的 SQLite
  身份适配器；Guided 预览使用演示身份，不宣称已经接入真实 SSO。

这些能力在应用层隔离并行专家和租户，不代表本地预览已经提供操作系统、
数据库行级或网络隔离。

## 授权审批与安全派发 { #authorization-approval-and-safe-dispatch }

模型提出操作，不等于获得执行该业务操作的权限。

- **Core 权限策略。** 显式 deny 规则优先，写入默认需要确认，敏感路径始终受
  保护；绑定工作区后的文件修改与删除被限制在可写根内。
- **Platform 作用域授权。** 工具 Grant 绑定操作者、根任务、Run、发送方、工具与
  binding 引用、环境代次、预算和过期时间。派发前检查审批与撤销状态。
- **当前租约强制校验。** 派发在消费 Grant 前检查 Run 当前 fencing token，并把
  同一检查排在动作和 Claim 写入之前。租约已被接管的 Worker 无法提交过期
  Claim。
- **一个逻辑业务操作只派发一次。** Dispatch Claim 与操作标识让不确定结果显式
  可见。响应丢失后通过对账确认，而不是盲目重发；新的业务意图必须创建新操作。

Core 权限与审计配置见[安全、平台与 MCP 指南](guides/security-and-platform.md)。

## 执行编排与恢复 { #execution-orchestration-and-recovery }

当 Worker 停止、租约过期或结果不确定时，企业任务需要明确的处理行为。

- **权威生命周期。** 契约驱动的 Task/Run 状态机拒绝倒退或未批准的状态转换；
  队列认领与过期租约接管会推进单调递增的 fencing token。
- **有界编排。** 子任务深度、扇出、累计工作量、批次与挂起均受显式治理，而不是
  交给模型无约束地决定。
- **基于证据恢复。** Checkpoint、上传租约与恢复守卫定义可恢复范围；跨 Run
  重试仅限已确认恢复或只读重规划，并保留指向原动作与结果的 lineage。
- **业务对账。** 未知派发结果必须明确判定为已提交或未发送；验收与 Go/No-Go
  使用经过验证的证据引用，而不是模型自称成功。

这些是本地预览中的可运行参考控制。持久化 PostgreSQL 队列、真实容器与生产
恢复目标仍需独立的基础设施验收。

## 过程资产与运营治理 { #process-assets-and-operational-governance }

AgenticX 1.1 让执行过程可复核，同时不把模型推理过程当作审计记录。

- **可选过程记录。** `AGENTICX_RECORD_PATHS` 记录有界的动作类别、结果、退出码、
  拒绝、计划进度与验收检查；不保留提示词、推理、命令参数、文件路径、工具输出
  或既有授权。
- **宿主控制提升。** 只有经过独立验证、完整且未截断的轨迹，才能提升为内容寻址
  的不可变卡片与快照；Runtime 不会自动提升或消费路径。
- **计量与对账。** Platform 策略跟踪操作标识、已验收工作、成本与业务回执，使
  已验收根任务只统计一次，并保留不确定业务效果的可见性。
- **基于证据的验收。** 产物与回执引用将结果关联到证据；审计和可观测事件支持
  复核，但校验和或本地信任标志不等于发布者签名。

## 典型评估场景

- **受控领域专家：** 在明确的工作区、工具与权限边界内运行带版本的 App。
- **人工审批的业务动作：** 准备操作、完成审批、唯一派发、记录业务回执并核验
  验收证据。
- **Worker 故障与恢复：** 接管过期租约、拒绝旧 Worker、对账不确定写入，并且
  仅通过允许的 lineage 恢复。
- **租户与角色复核：** 切换演示租户和人员角色，比较可见任务、允许操作、审批
  与审计结果。

## Guided 本地预览 { #local-guided-preview }

引导试用围绕两个合成租户和多个人员角色，演示证据核对、审批、唯一派发、
业务回执与验收。它使用真实 Core Agent Loop、确定性离线 Provider 和参考治理
记录。

### 从源码启动

Platform 需要 Python 3.11+。在仓库根目录执行：

```bash
uv venv --python 3.13 packages/platform/.venv
uv pip install --python packages/platform/.venv/bin/python \
  -e ".[dev]" -e packages/platform
PYTHONPATH="$PWD/src:$PWD/packages/platform/src" \
  packages/platform/.venv/bin/python -m dashscope_agenticx_platform.web.preview
```

打开 **http://127.0.0.1:8765/guided**。使用 `{tenant}-{persona}` 账号登录，
例如 `north-employee`、`north-approver` 或 `south-auditor`；演示密码为
`demo-only`。此预览不需要 API Key、PostgreSQL、IdP、Node 构建或外部模型调用。

[Platform README](https://github.com/dashscope/dashscope-agenticx/tree/main/packages/platform#local-enterprise-guided-trial)
提供角色手册和额外的本地 Admin API 使用说明。

### 预览不能证明什么

- 演示身份不是真实 SSO，合成记录不构成生产租户隔离。
- 内存中的任务与治理记录在重启后丢失。
- 离线 Provider 不调用外部 LLM，也不产生模型费用。
- 参考环境不是加固沙箱。
- SQLite 身份存储与无 IdP 的 Guided 试用相互独立，不能替代 PostgreSQL 队列、
  持久化任务或凭据保险库。
- 服务仅绑定 loopback。不要通过代理暴露，也不要使用真实凭据或业务数据。

## 下一步

- [快速开始](quickstart.md) — 安装并运行 Core 1.1.0。
- [迁移到 1.1](migration.md) — Core 兼容性与升级说明。
- [安全、平台与 MCP](guides/security-and-platform.md) — Core 安全配置与本地 API
  边界。
- [发行说明](release-notes.md) — 完整 1.1 变更摘要。
