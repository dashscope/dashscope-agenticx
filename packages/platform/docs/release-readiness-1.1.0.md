# M10 发布就绪（Release READINESS）清单 — v1.1.0

Status: **infra-independent 逻辑已交付（DONE）— 真实构建/三仓库 E2E/供应链/
迁移演练/正式发布均 PARTIAL/deferred** · Date: 2026-12-16
Owner: Coding Agent · Reviewer: zhansheng.lzs
Authority: 开发计划 `md/agenticx-1.1.0-development-plan.md` §18（R01–R06）、
§20.1 场景 64（F6 证据绑定）、§20.2 三层测试；M9 `deploy/manifest.py` /
`deploy/recovery.py` 冻结契约；`docs/integration-readiness-checklist.md`
§15/§16 的 DONE/PARTIAL 口径。

> **版本冻结红线（R05）**：Core `dashscope_agenticx.__version__` 保持
> **1.0.2**，platform 保持 **1.1.0.dev0**。冻结到 1.1.0、更新
> `scripts/release_check.py` 与硬编码版本断言（tests/ut 包装/SDK golden
> 契约）**只在正式授权的发布阶段执行**，本里程碑只做 PREP（读取/报告/
> 守卫），**未改任何版本、未改 release_check.py、未改 golden 文件**。
> 正式发布/创建 PR/推送/上架/云市场均为外部动作，需显式授权，不由
> Coding Agent 自行推断许可。

---

## 1. 已交付（DONE — 纯逻辑/只读，内存 double + 冻结契约）

模块：`packages/platform/src/dashscope_agenticx_platform/release/`
测试：`packages/platform/tests/release/`（116 项，全绿）。

- `release/build_matrix.py`（R01）：Core/Platform/Web/Experts 构建矩阵 —
  每组件声明 artifact ref + 钉死 sha256 ContentDigest + install_source；
  `guard_install_from_artifact` 拒绝 editable 安装
  （editable_install_forbidden）与未钉死 digest；`interface_matrix`
  检测破坏性接口漂移（同 id+version 签名 digest 变 → interface_drift；
  删除/改名公共接口 → interface_removed；新增接口为 additive 不破坏）。
  **真实 wheel 构建/从构建物安装未执行（deferred）。**
- `release/compat.py`（R02）：旧配置/文件升级降级兼容 — 复用 E06
  `check_compatibility`（legacy 旧专家无 range 仍可运行；新能力包低于
  最低 Runtime → runtime_below_minimum；显式 `minimum_runtime`）；
  `guard_downgrade` 拒绝要求高于已装 Runtime 的降级目标；SDK/CLI golden
  surface **只读** digest 计算 + 与发布 manifest 期望 digest 比对
  （mismatch → sdk_golden_drift，绝不改写 golden）；平台重型 infra 依赖
  （fastapi/sqlalchemy/asyncpg/alembic/authlib/uvicorn…）不得进入 Core
  base（platform_dep_in_core_base），httpx/packaging 共享不算泄漏。
  **真实三仓库（SDK/Experts/Web）E2E 未执行（deferred）。**
- `release/packaging.py`（R03）：package-data 必含 bundled_apps profiles
  （含 `.agenticx/*.md`），无 legacy `.agenticcli`；API surface（ canonical
  namespace、`agenticx` script、py.typed、dynamic version 源）不变；
  MANIFEST 公共文档 include + md/bench prune；SBOM 描述符生成
  （name/specifier/pin/extras/marker）+ 依赖审查 PREP（标记缺 pin，
  `audit_executed` 恒 False）；覆盖率门禁棘轮不降
  （current<baseline → coverage_gate_lowered）。
  **真实 pip-audit/跨平台/前端锁文件检查未执行（deferred）。**
- `release/migration.py`（R04）：复用 M9 `guard_rollback` — 回滚不删新
  数据（rollback_deletes_new_data）、RC→正式迁移只应用一次不重复
  （repeated_rc_to_final_migration）；`maintenance_signout` 复用
  `maintenance_window_plan` 签出带期限维护窗（停新准入、drain/隔离在途、
  对账 UNKNOWN、保留待批、声明 RPO/RTO/停顿/人工责任，绝不承诺滚动升级；
  无界窗口/缺 RPO/RTO/缺责任人/滚动承诺均拒绝）；
  `guard_mixed_version` 仅在向前+向后兼容演练都通过时开放混版本
  （否则 mixed_version_not_verified）。
  **真实 DB/ObjectStore 迁移/备份恢复/回滚演练未执行（deferred）。**
- `release/version.py`（R05 PREP，**零变更**）：`read_versions` 读取 live
  Core 1.0.2 / platform 1.1.0.dev0；`version_consistency_report` 报告
  一致性/漂移（含 pyproject 声明比对），`mutated` 恒 False；
  `guard_premature_bump` 在 release_authorized=False 时拒绝任何版本变更
  （premature_version_bump）；changelog/迁移/部署说明仅生成 DRAFT
  描述符（frozen=False，敏感内容 redact + 发现码）；构建版本一致性守卫
  （build_version_mismatch）。**未写任何版本文件。**
- `release/readiness.py`（R06/F6）：`go_no_go` 绑定 M0..M10 必需里程碑
  证据 — 无 evidence ref / 以计划替代完成 → milestone_evidence_missing；
  验收制品 image/package/schema/config digest 必须等于最终候选 digest
  （复用 M9 `verify_artifact_digest`/`bind_artifacts`，mismatch →
  acceptance_digest_mismatch，未钉死 → acceptance_digest_not_pinned）；
  影响验收的差异必须给出范围说明 + 关键链路复跑
  （否则 acceptance_diff_unrerun）；未验收正式包不得替换
  （unaccepted_package_substitution）；全部满足 → GO，否则 NO_GO，
  reasons 仅非敏感码，`release_executed` 恒 False。

复用（未改动）：`experts/compatibility.py`、`deploy/recovery.py`、
`deploy/manifest.py`、`assets/contribution.py`（scan_sensitive/redact）、
`assets/_schema.py`（contract_errors）、`skills/definition.py`
（DefinitionValidation）、`contracts/errors.py`、`web/dto.py`
（content_digest）。`ReleaseRejected(ContractError)` code=
`release_rejected`，镜像 DeployRejected/SkillRejected 风格。

## 2. PARTIAL / deferred（需 infra 或外部授权，未宣称已验收）

- [ ] **M10-BUILD-01**（R01）真实 Core/Platform/Web/Experts wheel/镜像
  构建 + 从构建物（非 editable）安装验证。依赖：构建链 + 发布授权。
- [ ] **M10-COMPAT-01**（R02）真实三仓库（EXPERTS_REPO_ROOT/SDK_REPO_ROOT
  实际检出）兼容 E2E + SDK 25 项 golden 全绿复跑。依赖：三仓库检出 + E2E。
- [ ] **M10-SUPPLY-01**（R03）真实 pip-audit 供应链审计、跨平台 UT/E2E、
  前端锁文件核验、正式 SBOM 签出。依赖：审计环境 + 前端构建链。
- [ ] **M10-MIGRATE-01**（R04）真实 DB/ObjectStore 迁移演练、备份/恢复/
  回滚实测、维护窗升级/回滚演练（在途/待审批/UNKNOWN/旧 Worker 尚存，
  不重放已提交写入，F6/场景 64）。依赖：PostgreSQL/ObjectStore + 环境。
- [ ] **M10-FREEZE-01**（R05）**仅在授权发布阶段**：冻结 1.1.0 版本与
  协议、协调更新 `scripts/release_check.py` 与硬编码版本断言、正式
  Changelog/迁移/部署说明。当前一律 PREP，未冻结。
- [ ] **M10-RELEASE-01**（R06）正式 Go/No-Go 评审 + 发布执行（外部动作，
  需显式授权）；M9 验收证据与 M10 最终候选 digest 绑定已在纯逻辑层
  证明，真实候选制品 digest 待构建后填入。

## 3. 红线

- 内存/只读证明的是**发布就绪策略与守卫逻辑**，不替代真实构建安装、
  三仓库 E2E、供应链审计、DB/ObjectStore 迁移演练与正式发布验收。
- 不用计划替代完成：每个必需里程碑必须有证据 ref；验收制品 digest 必须
  等于最终候选 digest；影响验收的差异必须说明范围并复跑关键链路；
  不用未验收正式包替换（F6）。
- Core 公共名称、导入空间、CLI 命令、Expert extras 不变；平台依赖不
  挤进 Core base；`scripts/release_check.py`、root pyproject、MANIFEST.in、
  tests/golden/*、tests/ut/*、src/dashscope_agenticx/** 一律未改。
- 对应 infra/授权门禁未过前，M10 整体保持 **PARTIAL（READINESS 逻辑
  DONE）**，不宣称已发布。