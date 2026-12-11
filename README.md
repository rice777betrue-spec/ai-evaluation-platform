<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg"><img src="docs/assets/wordmark-light.svg" width="208" alt="AI Eval"></picture></p>

<h2 align="center">AI Eval：通用 AI 评测与可观测性平台</h2>

<p align="center">面向大语言模型、AI Agent 与 AI 应用的一体化评测平台，提供混合评测、全链路追踪、实验对比、Prompt 管理与失败回归能力，让 AI 应用的质量可衡量、问题可追踪、迭代可验证。</p>

<p align="center"><a href="https://github.com/rice777betrue-spec/ai-evaluation-platform/releases/tag/v0.9.5"><img src="docs/assets/version.svg" alt="Version: v0.9.5"></a> <a href="#技术栈与工程目录"><img src="docs/assets/stack.svg" alt="Stack: FastAPI + React"></a> <a href="docs/ACCEPTANCE_v0.9.5.md"><img src="docs/assets/tests.svg" alt="Tests: 393 passed + 3 subtests"></a></p>

<p align="center"><a href="README.md">中文文档</a> · <a href="README_EN.md">English</a> · <a href="#quick-start">快速入门</a> · <a href="docs/openapi.json">API 文档</a></p>

---

<p align="center"><a href="#intro">项目介绍</a> · <a href="#features">核心功能</a> · <a href="#screens">产品展示</a> · <a href="#architecture">系统架构</a> · <a href="#deployment">快速部署</a> · <a href="#roadmap">开发路线</a></p>

![v0.9.5 即时评测：连续独立单轮、逐轮评分与调用链入口](docs/assets/screens/v0.9.5/bench.png)

<p align="center">新版实拍 · 隔离验收中的模拟数据，不是小夜灯质量或性能基准。</p>

<a id="intro"></a>

> **v0.9.5 · 2026-12-11：**模型／业务双入口、网页接入管理，以及即时评测、调用链抽屉、数据集导入、失败回归、总览和实验对比的 UX-002 更新。见[版本说明](docs/RELEASE_v0.9.5.md)、[新版操作指南](docs/GUIDE_v0.9.5.md)。

## 项目介绍

一次回复变差，究竟是模型输出改变、Prompt 调整，还是裁判缺少证据？从报告回到原始回复、评分理由和调用链，再把已经确认的问题加进下一版回归集。这是从调试到验证的同一条工作流。

**验证边界：**已实现真实产品适配、mTLS 接入、历史真实回答与链路展示；自动化回归使用隔离数据库、模拟目标与 loopback 协议服务，不代表真实模型准确率、扬声器物理听感或全量硬件验收。证书自动续期候选源码已纳入，但首次信任迁移仍未完成，不能视为线上自动续期已启用。

<a id="features"></a>

## 核心功能

从项目和接入配置，到自由提问、批量评测、证据分析与回归，复用同一套评测引擎。

| 页面 | 可以做什么 |
|---|---|
| 模型评测 / 业务评测 | 单轮连续发送独立问题，多轮保持上下文；每轮就近评分、查看链路、保存用例。 |
| 项目管理 / 接入管理 | 网页创建与切换项目，配置目标、适配器及 mTLS 凭据；被测产品与 AI 裁判配置分开。 |
| 批量评测 | 选择已发布的数据集与评分标准，查看队列、进度和逐轮结果。 |
| 测试数据集 | 导入 Excel、CSV、JSON、JSONL 或 eval-cases-v1；字段映射、预览、错误与重复提示；新版本不覆盖历史。 |
| 评分标准 / Prompt 管理 | 规则与 DeepEval 指标、草稿与发布版本分离；只展示目标实际支持的参数能力。 |
| 运行记录 / 评测报告 | 当前页面打开调用链抽屉，查看 Waterfall、节点证据、评分和实际版本；支持报告导出。 |
| 失败案例 | 区分评分失败与人工标记，保留多轮上下文，补充正确期望后加入回归集。 |
| 总览 | 按业务、模型或模拟来源分别查看通过率、覆盖率、耗时、任务和趋势。 |
| 版本对比 | A/B 通过率、能力及耗时图表，可比历史趋势，逐条筛选改善、退化和保持。 |

<a id="screens"></a>

## 实际产品界面

以下均为新版应用的真实浏览器截图，使用**隔离合成项目**；未上传实际用户对话、认证配置或私钥。缺少证据的节点保留“未采集”，不补造成功或零耗时。

**当前页面查看本轮调用链与评分**

![本轮调用链抽屉：示例未采集节点时如实显示空状态](docs/assets/screens/v0.9.5/trace-drawer.png)

**拖入数据集，映射字段并预览后再导入**

![数据集字段映射与预览](docs/assets/screens/v0.9.5/dataset-import.png)

<details>
<summary><b>更多界面：实验对比、首页趋势、数据集与失败回归</b></summary>

**同一数据集的 A/B 对比与改善筛选**

![A/B 指标及耗时对比](docs/assets/screens/v0.9.5/experiments.png)

**按来源分开的首页总览**

![总览与任务列表](docs/assets/screens/v0.9.5/overview.png)

**可比实验历史趋势**

![可比历史趋势](docs/assets/screens/v0.9.5/trends.png)

**数据集列表与不可变版本**

![数据集与版本](docs/assets/screens/v0.9.5/datasets.png)

**保留多轮前置对话的失败案例**

![失败案例与回归](docs/assets/screens/v0.9.5/failures.png)

</details>

[全部 v0.9.5 截图](docs/assets/screens/v0.9.5/) · [操作指南](docs/GUIDE_v0.9.5.md)

<a id="architecture"></a>

## 系统架构

```mermaid
flowchart LR
  UI[React workspace] --> API[FastAPI / project token]
  API --> DB[(SQLite: versions and evidence)]
  DB --> W[Serial worker]
  W --> A[Capability-checked adapter]
  A --> T[Session / Trace / Span]
  W --> S[Rule engine or DeepEval subprocess]
  T --> DB
  S --> DB
```

API 和 Worker 共享版本化存储。任务生命周期不依赖当前浏览器标签页；体验服务使用单 Worker 和独立 SQLite 文件。

<a id="adapters"></a>

## 统一适配器

`get_capabilities()` 声明模式、会话、重置和追踪能力；`execute()` 接受规范化请求。直接模型可在能力允许时设置测试 Prompt 和推理参数，完整业务模式不接受临时覆盖。提供 `xiyue.model`、`xiyue.business` 真实产品适配器，兼容历史 `xy-eval/1` 与常驻服务 `xy-eval/2`；同时保留三个明确标识的本机模拟适配器。

`xy-eval/2` 调用设备正在运行的共享业务实例，不由中台另启模型或停止语音服务。首次完成身份、权限与连接配置后复用凭据；日常不强制时间窗口、问题白名单或手动运行清单。设备忙碌、未知结果、测试记忆隔离和资源回收仍按协议处理。音频播放进程回执不等于物理可听性验证。

[通用适配器接口](backend/app/adapters/contract.py) · [常驻服务协议](docs/RESIDENT-EVAL/xy-eval-v2.md) · [证书续期候选状态](docs/CERTIFICATES.md)

<a id="scoring"></a>

## 混合评测

自研规则引擎支持文本、数值、字段和行为等判定。DeepEval **4.3.7 SDK** 在独立 Python 子进程执行 G-Eval，只使用授权材料。缺少模型、材料或有效判定时，保留未评分或证据不足状态，不把它们算作质量失败。

```mermaid
flowchart LR
  C[Case + versioned metrics] --> R[Execute target]
  R --> E[Freeze reply and evidence]
  E --> K[Deterministic rules]
  E --> P{Judge authorized?}
  P -->|Yes| G[G-Eval on selected materials]
  P -->|No| U[Unscored]
  K --> A[Report: quality and coverage]
  G --> A
  U --> A
```

<a id="traces"></a>

## 全链路追踪

Session 串起多轮，Trace 对应一次请求，Span 是实际观测到的步骤。按任务或会话找到回复，再检查节点输入输出、层级、耗时和错误。缺失节点不会被补造成“执行成功”。

<a id="experiments"></a>

## A/B 实验对比

选择历史实验或原子提交两个任务。数据集、指标版本、裁判配置和初始条件一并核对；模型、Prompt、推理参数或声明的业务版本可作为变量。仅双方有明确判定的同一用例进入保持、修复、退化或仍失败四类。其余单列，不做因果归因。

<a id="regression"></a>

## 失败回归闭环

```mermaid
flowchart LR
  F[Confirmed failing result] --> I[Inspect evidence]
  I --> V[Publish new regression dataset version]
  V --> X[Fix outside platform]
  X --> M[Manually run regression]
  M --> D{Verified pass?}
  D -->|Yes| H[Mark fixed and retain history]
  D -->|No| I
```

失败案例与原始报告、指标和 Trace 关联。回归用例只能发布到新版本，修复由研发在平台外完成。回归必须手动触发，不包含自动部署或定时回归。

<a id="quick-start"></a>

## 快速入门

以下为已验证的 Windows PowerShell 路径。准备 Python 3.13、Node.js 24 和可用的新端口；在仓库根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
Push-Location frontend
npm.cmd ci
npm.cmd run build
Pop-Location
.\scripts\start.ps1 -Port 8109
```

访问 `http://127.0.0.1:8109/#projects`，创建项目；也可点击「体验 A/B 对比与回归」生成明确标识的模拟项目。已有日常 8112 实例不需要为了查看源码重复启动。真实产品在「接入管理」配置，不在「模型配置」（AI 裁判）里配置。

<a id="deployment"></a>

## 安装与部署

启动脚本先迁移独立数据库，绑定回环地址；默认禁止真实裁判与外发。可用 `-Port` 选其他空闲端口。测试须在独立检出目录运行。安装本机 Chromium/Edge、设置 `UX002_BROWSER` 后，可以先验证 UX-002：

```powershell
$env:UX002_BROWSER='C:\Program Files\Google\Chrome\Application\chrome.exe'
.\.venv\Scripts\python.exe tools/run_ux002_offline_tests.py backend/tests/test_ux002.py backend/tests/test_ux002_browser.py
```

完整历史回归还需独立 DeepEval 环境；跨端续期专项另需设备冻结候选源码与测试依赖，不能把上面的子集当作全量通过。步骤见[部署与复现说明](docs/OPERATIONS.md)。使用 SQLite 在线备份，恢复到新文件后再运行迁移，勿直接覆盖正在运行的数据库。

<a id="stack"></a>

## 技术栈与工程目录

```text
backend/app/        FastAPI · SQLAlchemy · adapters · evaluation · worker
backend/migrations/ Alembic · SQLite
backend/tests/      HTTP, migration, protocol and browser tests
frontend/src/       React · TypeScript · Vite
scripts/            loopback launcher, SDK bridge, backup and test tools
docs/               OpenAPI, guide, assets, acceptance and notices
```

<a id="roadmap"></a>

## 开发路线图

已交付：模型／业务双入口、网页项目与接入管理、混合评测、调用链抽屉、多格式数据集导入、失败回归、分来源总览与可比实验图表。

后续验证项：用户真实业务的持续验收、物理播报与硬件效果、基于人工标注的裁判一致性。证书自动续期首次迁移与部署单独推进；发布源码不代表已经迁移，也不会自动发题。

<a id="credits"></a>

## 参考与致谢

[DeepEval](https://github.com/confident-ai/deepeval) · [Langfuse](https://github.com/langfuse/langfuse) · [Opik](https://github.com/comet-ml/opik) · [Promptfoo](https://github.com/promptfoo/promptfoo)

DeepEval 为实际运行依赖。Langfuse 仅为可观测性设计参考，未部署或集成其 SDK。Opik 与 Promptfoo 提供产品组织和评测设计参考，并非本版运行服务。第三方资产保留其声明，见[依赖及来源](docs/THIRD_PARTY.md)；本项目未授予开源许可证。

[v0.9.5 验收结果](docs/ACCEPTANCE_v0.9.5.md) · [发布变更记录](CODEX_CHANGELOG.md) · [早期适配器记录](docs/DEV-004B/README.md)
