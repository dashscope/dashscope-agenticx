---
description: "DashScope AgenticX 1.1 — 面向企业场景的 AI 专家运行时，提供隔离执行、治理、恢复与运营管控能力。"
---
# DashScope AgenticX

<p class="hero-badges" markdown>
[**v{{ agenticx_version }}**](release-notes.md){ .hero-badge }
[**Python 3.10+**](about.md#requirements){ .hero-badge }
[**Apache-2.0**](https://github.com/dashscope/dashscope-agenticx/blob/main/pyproject.toml){ .hero-badge }
</p>

**AgenticX 1.1：面向企业场景的 AI 专家运行时。** AgenticX 是一个用于构建和
运行领域专家的 Python Agent 运行时。它通过统一的运行时将模型、工具、技能、
权限与持久化会话连接起来，并提供终端界面以及面向嵌入式应用的 API。

<div class="hero-cta" markdown>
[快速开始](quickstart.md){ .md-button .md-button--primary }
[了解 1.1 企业能力](enterprise.md){ .md-button }
[Guided 本地预览](enterprise.md#local-guided-preview){ .md-button }
</div>

你可以直接把它当作本地助手使用，嵌入到 Python 应用中，或将领域专家打包为
带版本的 App Bundle。1.1 为 Core 增加隔离运行上下文内核与过程路径资产，
并通过 Platform 本地预览展示企业治理与引导式工作流。

## 1.1 新增企业能力

<div class="grid cards" markdown>

-   :material-account-group:{ .lg .middle } **身份与多租户隔离**

    ---

    实例独立的运行时状态、可注入的工作区路径，以及
    deployment/tenant/workspace 作用域。Platform 将认证身份与客户端
    提交的请求严格区分。

    [了解隔离模型](enterprise.md#identity-and-tenant-isolation)

-   :material-shield-check:{ .lg .middle } **授权审批与安全派发**

    ---

    权限策略、作用域工具授权、审批流、撤销、Run 租约与 fencing token。
    派发事务提交前重新校验当前租约和授权上下文。

    [了解执行管控](enterprise.md#authorization-approval-and-safe-dispatch)

-   :material-refresh:{ .lg .middle } **执行编排与恢复**

    ---

    Task/Run 生命周期、Checkpoint 恢复、租约接管、子任务编排与受控的
    跨 Run 重试。业务对账处理不确定写入，而不是盲目重复业务操作。

    [了解恢复边界](enterprise.md#execution-orchestration-and-recovery)

-   :material-clipboard-check:{ .lg .middle } **过程资产与运营治理**

    ---

    可选过程轨迹、宿主审批的不可变路径卡片、计量、审计事件与基于证据的
    验收，用于复核执行结果和成本。

    [了解运营治理](enterprise.md#process-assets-and-operational-governance)

</div>

!!! warning "Platform 1.1.0 仅供本地预览"
    **Core `dashscope-agenticx` 1.1.0 是正式 Runtime 版本；Platform
    `dashscope-agenticx-platform` 1.1.0 仅供本地预览，不是企业生产版。**
    Platform 契约仍为 DRAFT，真实基础设施验收不属于本次发布范围。准确边界见
    [Enterprise 1.1](enterprise.md#release-scope)。

## 特性

<div class="grid cards" markdown>

-   :material-robot:{ .lg .middle } **统一运行时**

    ---

    工具、技能、Hook 与会话状态归实例所有；通过 `RuntimeBuilder`
    共享构建流程。

-   :material-console:{ .lg .middle } **终端与 TUI**

    ---

    功能完整的交互式 CLI，提供 40+ 条斜杠命令，另有可选的
    Textual TUI，支持丰富的 Markdown 输出。

-   :material-code-braces:{ .lg .middle } **可嵌入 SDK**

    ---

    `run_once`、`run_stream` 与带类型的 `run_events`，适用于脚本、CI、
    IDE 插件和应用。

-   :material-toolbox:{ .lg .middle } **工具与技能**

    ---

    文件系统、Shell、Web、浏览器、摄像头、MCP 服务、Markdown
    技能，以及声明式 TOML 扩展 — 无需编写代码。

-   :material-shield-check:{ .lg .middle } **受治理的执行**

    ---

    权限分级、策略文件、操作系统沙箱后端、审计日志、隐私模式
    与事件 Hook。

-   :material-package-variant:{ .lg .middle } **应用与专家**

    ---

    带版本的 App 清单，支持校验和验证与权限差异对比；一条命令
    即可初始化专家工作区。

</div>

## 环境要求

- Python 3.10+（基于 Pillow 的 `vision`/`media` 扩展需要 3.11+）。
- 所用 Provider 的模型 API Key — 对于默认的 Tongyi/DashScope
  Provider：

```shell
export DASHSCOPE_API_KEY="<your-api-key>"
```

## 安装

```shell
python -m pip install "dashscope-agenticx[tui]"
agenticx --version
```

如需最小化的非 TUI 安装，使用 `pip install dashscope-agenticx` 并通过
`agenticx --cli` 启动。可选扩展（Provider SDK、web、browser、media）
见[快速开始](quickstart.md#optional-extras)。

## 示例

### 在终端中运行

```shell
agenticx                                    # interactive session
agenticx -c "Summarize this project"        # one-shot, then exit
```

### 在 Python 中运行

```python
from dashscope_agenticx.sdk import run_once_sync

reply = run_once_sync("Inspect this project's structure without changing files")
print(reply)
```

### 消费带类型的事件

```python
import asyncio

from dashscope_agenticx.sdk import run_events


async def main():
    async for event in run_events("Summarize the project"):
        print(event.type.value, event.payload)


asyncio.run(main())
```

一次性运行会执行工具，而不仅仅是生成文本 — 请在合适的工作区中启动，
并为任务选择恰当的权限。

## 下一步

- [Enterprise 1.1](enterprise.md) — 企业能力、架构、典型场景与 Guided 本地预览。
- [快速开始](quickstart.md) — 安装、首次运行、首次 SDK 调用。
- [配置](configuration.md) — 配置层级、Provider、密钥。
- [命令行与斜杠命令](cli.md) — 所有斜杠命令与 CLI 选项。
- [参考](reference/sdk.md) — 完整的 API 接口。

AgenticX 不是托管服务、不是加固的操作系统沙箱，也不是完整的工作流平台。
语音、摄像头、浏览器、Web 搜索、调度器与实验性功能均为可选项，
并非核心运行时的前置条件。