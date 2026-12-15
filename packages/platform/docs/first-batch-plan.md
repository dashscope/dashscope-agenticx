# M0-A 第一批可承诺清单（F7）

日期：2026-12-15。按复审 F7 要求，列出可承诺的第一批工作、责任与外部前提。
未知项显式标 **待定**，不伪造 owner/授权/预算。

## 主线（本仓库，可立即承诺）

| 项 | 内容 | 负责人 | 评审 |
|---|---|---|---|
| M0-A | 基线 manifest、SDK 黄金 Fixtures、Eval 兼容（B08）、契约目录入库、ignore 收窄 | Coding Agent（本会话） | 用户（zhansheng.lzs） |
| M0-B | 首交付决策一页纸 + 核心契约分批冻结 | Coding Agent | 用户 |
| M0-C | 审批 unwind/重入、并行批、子 Run 恢复 spike | Coding Agent | 用户 |
| M0-D | 工具/Auth/Reservation/T09/API/后端契约 | Coding Agent | 用户 |
| M0-E | 资产/学习/Inspector 组合契约、性能基线（B07） | Coding Agent | 用户 |
| M1/M2 | 兼容内核、身份与租户存储 | Coding Agent | 用户 |

源码与制品：本仓库 `dev/v1.1.0` 分支；平台包 `packages/platform/`；
1.0.2 冻结 wheel hash 见 `baseline/m0a-baseline.json`。

## 可并行（不阻塞主线）

- 真实流程走查与同场现成对照（复审 §4"现在"行）：需用户指定流程与授权。
- Web Playground 静态样例（三端 §3.3）：纯前端，可在 M0-A 后并行。

## 外部前提（待定，缺失时降级）

| 前提 | 状态 | 缺失时降级 |
|---|---|---|
| 首交付流程 owner（F1/F5） | **待定：需用户指定** | M0-B 交付决策不能签出；只做契约与 spike，不接客户数据 |
| IdP/云环境授权与花费上限 | **待定** | M2 用测试身份源；M9 云实测阻塞，纯 Core/身份开发不阻塞 |
| 真实业务接口 owner | **待定** | T09 只用确定性参考靶，出 GapReport，不宣称客户系统接入 |
| 对照/商业负责人与预算上限（F5） | **待定** | PV 仅验协议，如实标注无客户证据 |
| 最晚可用时间 | 不承诺日历交期（plan §7.1） | M0-C/D 后给工作量区间与关键路径 |

## 验收命令（本批）

```bash
PYTHONPATH="$(pwd)/src" .venv/bin/python -m pytest -q tests/ut/test_eval.py tests/ut/test_sdk_golden.py
PYTHONPATH="$(pwd)/src:$(pwd)/packages/platform/src" .venv/bin/python -m pytest -q packages/platform/tests
EXPERTS_REPO_ROOT=../dashscope-agenticx-experts PYTHONPATH="$(pwd)/src" .venv/bin/python -m pytest -q tests/ut/test_eval.py
# 跨仓测试必须带 --confcutdir/--rootdir，避免收集 ~/ali/pro/conftest.py（导入 transformers）
PYTHONPATH="$(pwd)/src" .venv/bin/python -m pytest -q ../dashscope-agenticx-experts/tests/test_apps.py --confcutdir=../dashscope-agenticx-experts --rootdir=../dashscope-agenticx-experts
PYTHONPATH="$(pwd)/src:$(pwd)/../dashscope-sdk-python" .venv/bin/python -m pytest -q ../dashscope-sdk-python/tests/legacy_1x/unit/test_agenticx_sdk_contract.py ../dashscope-sdk-python/tests/cli/test_expert.py --confcutdir=../dashscope-sdk-python --rootdir=../dashscope-sdk-python
```