# 契约目录规范（单一权威，F1）

本目录是 v1.1.0 全部动作/状态/回执 Schema、Fixtures 与拒绝语义的唯一权威。
SDK 预览、Web、平台服务均引用此处，不在第二仓库另定义同名类型。

## 目录布局

```
contracts/
  manifest.json            # 注册表：id/batch/status/consumers/schema/fixtures
  signouts.json            # 签出记录：owner/reviewer/digest/deps/commit/命令/结果
  CONVENTIONS.md           # 本文
  schemas/
    common/core.schema.json        # 公共 $defs（Scope/ObjectRef/Digest/错误模型等）
    M0-B/<ContractId>.schema.json  # 每契约一个 JSON Schema（draft 2020-12）
    M0-D/...  M0-E/...
  state_machines/
    M0-B.json              # 机器可读状态转换表（见下）
  fixtures/
    M0-B/<ContractId>/valid/*.json    # 合法实例（直接是实例本体）
    M0-B/<ContractId>/invalid/*.json  # 必须被拒绝的实例（直接是实例本体）
```

## Schema 规则

- JSON Schema draft 2020-12；`$id` 用 URN：`urn:agenticx:contract:<Batch>:<ContractId>:<schema_version>`。
- 顶层 `properties` 必含 `schema_version`（const 整数，当前 1）与 `contract_id`（const 字符串）。
- 公共类型一律 `$ref: "urn:agenticx:contract:common:core:1#/$defs/<Name>"`（绝对 URN，
  注册表按 `$id` 解析；相对路径无法基于 URN 解析），不复制字段定义。
- 必填/可空显式列出；可空用 `["null", ...]` 或省略 required，不用隐式约定。
- 枚举即事实来源：状态/种类枚举只在 Schema 定义一次，Python/TS 类型由其生成或经一致性测试锁定。
- 字段语义注释写在 `description`；拒绝规则中 Schema 表达不了的（条件必填、跨字段不变量）
  用 `allOf/if-then` 表达，仍表达不了的写入状态机/接口语义文档并在 signouts.json 注明。
- 秘密字段只允许引用（`credential_ref` 等），Schema 拒绝明文 token 字段名
  （`token`/`secret`/`password`/`api_key` 不得作为属性出现）。

## Fixtures 规则

- valid/：实例本体，必须通过 Schema 校验；覆盖每个枚举值至少一次（枚举覆盖率测试强制）。
- invalid/：实例本体，必须被拒绝；文件名即拒绝原因 slug（如 `missing-run-id.json`、
  `unknown-kind.json`、`plaintext-token.json`）。
- 语义级拒绝（非法状态转换、CAS 冲突、唤醒时序）放状态机 Fixtures，见下。

## 状态机（state_machines/M0-B.json）

每个实体：`states`（含 `terminal: true` 标记）、`transitions` 数组，每行：
`from`/`to`/`trigger`/`actor`（可信发起方）/`preconditions`/`cas`（DB 条件/锁）/
`tx_writes`（同事务写入/Outbox）/`side_effects`（外部副作用）/`recovery`（恢复/重发/计量规则）。
另含 `forbidden`（禁止转换及原因）、`cross_layer_map`（跨层映射，如
WAIT_CHILDREN→Run.WAITING_EXTERNAL）、`failure_windows`（失败窗口矩阵引用）。
转换合法性 Fixtures：`fixtures/M0-B/state_machine/valid/*.json` 与 `invalid/*.json`，
实例为 `{"entity": ..., "from": ..., "trigger": ..., "to": ...}`。

## 状态生命周期

PLANNED → DRAFT → FROZEN → VERIFIED。
- DRAFT：Schema/Fixtures 入库且校验通过，但语义未获用户签出。
- FROZEN：接口/语义获批准且引用已解析（需 delivery-decision.md 签出，F1）。
- VERIFIED：对应契约验证测试通过。
- 非 PLANNED 条目必须在 manifest 填 schema/fixtures 路径（test_manifest 强制）。
- 更改已冻结契约必须升 schema_version、更新依赖与 Fixtures 并重新验收受影响节点。

## 验证命令

```bash
PYTHONPATH="$(pwd)/src:$(pwd)/packages/platform/src" \
  .venv/bin/python -m pytest -q packages/platform/tests/contracts
```