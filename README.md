<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg"><img src="docs/assets/wordmark-light.svg" width="208" alt="AI Eval"></picture></p>

<h2 align="center">AI Eval：通用 AI 评测与可观测性平台</h2>

<p align="center">面向大语言模型、AI Agent 与 AI 应用的一体化评测平台，提供混合评测、全链路追踪、实验对比、Prompt 管理与失败回归能力，让 AI 应用的质量可衡量、问题可追踪、迭代可验证。</p>

<p align="center"><img src="docs/assets/badge-version.svg" alt="Version: v0.9.0"> <img src="docs/assets/badge-python.svg" alt="Python: 3.13"> <img src="docs/assets/badge-backend.svg" alt="FastAPI: Backend"> <img src="docs/assets/badge-frontend.svg" alt="React: Frontend"> <img src="docs/assets/badge-deepeval.svg" alt="DeepEval: 4.3.7"></p>

<p align="center"><a href="README.md">中文文档</a> · <a href="README_EN.md">English</a> · <a href="#quick-start">快速入门</a> · <a href="docs/openapi.json">API 文档</a></p>

---

<p align="center"><a href="#intro">项目介绍</a> · <a href="#features">核心功能</a> · <a href="#screens">产品展示</a> · <a href="#architecture">系统架构</a> · <a href="#deployment">快速部署</a> · <a href="#roadmap">开发路线</a></p>

![AI Eval Platform — Evaluate. Observe. Improve.](docs/assets/banner.png)

<a id="intro"></a>

## 项目介绍

一次回复变差，究竟是模型输出改变、Prompt 调整，还是裁判缺少证据？从报告回到原始回复、评分理由和调用链，再把已经确认的问题加进下一版回归集。这是从调试到验证的同一条工作流。

**验收边界：** 当前版本在本机模拟环境完成工程验收，含 200 个合成用例、共 209 轮的批量验证。这是执行量级，不是吞吐基准或模型准确率。未验收真实产品接入、真实裁判质量校准或生产部署。

[![Local acceptance: 78 tests + 3 subtests passed](docs/assets/tests.svg)](docs/ACCEPTANCE.md)

<a id="features"></a>

## 九大核心功能

五个功能中心，九个主页面；Prompt 管理在项目配置内，失败案例与报告共用入口。

| 页面 | 可以做什么 |
|---|---|
| 评测总览 | 有效通过率与覆盖率分列，控制条件不兼容的实验不混算。 |
| 评测工作台 | 切换调试与评分，保持多轮上下文，保存对话为用例。 |
| 评测任务 | 选择已发布版本，控制串行任务、查看进度及安全重跑。 |
| 实验对比 | 配对实验、切换基线、查看逐条差异。 |
| 数据集管理 | 审核候选、维护初始条件和逐轮参考，发布新版本。 |
| 指标管理 | 试跑规则或裁判量表，分开管理草稿及正式版本。 |
| 全链路追踪 | 从任务下钻到回复和节点，查看真实采集到的证据。 |
| 报告与失败案例 | 导出 PDF、Excel、JSON；区分根因与假设，手动回归。 |
| 项目与模型 | 配置项目默认资源、测试 Prompt 版本、裁判及授权。 |

<a id="screens"></a>

## 实际产品界面

**双轮调试与评分**

![双轮调试与评分](docs/assets/screens/02-bench.png)

**同一数据集的基线与候选**

![同一数据集的基线与候选](docs/assets/screens/04-experiments.png)

**逐轮链路证据**

![逐轮链路证据](docs/assets/screens/07-traces.png)

**回归通过后保留原始失败**

![回归通过后保留原始失败](docs/assets/screens/08b-fixed.png)

[查看全套实拍](docs/assets/screens/) · [中文图解手册](docs/GUIDE_ZH.md)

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

`get_capabilities()` 声明模式、会话、重置和追踪能力；`execute()` 接受规范化请求。直接模型可在能力允许时设置测试 Prompt 和推理参数，完整业务模式不接受临时覆盖。附带三个本机模拟适配器；有接口契约不代表已经接通生产系统。

[Adapter contract](backend/app/adapters/contract.py)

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

访问 `http://127.0.0.1:8109/#projects`，点击「体验 A/B 对比与回归」创建独立模拟项目。首次打开无数据是正常的；不要输入生产凭证。

<a id="deployment"></a>

## 安装与部署

启动脚本先迁移独立数据库，绑定回环地址；默认禁止真实裁判与外发。可用 `-Port` 选其他空闲端口。要运行完整 SDK 协议与浏览器测试，还需安装独立裁判环境和本机 Chromium/Edge，并按需设置 `AI_EVAL_BROWSER` 为浏览器可执行文件路径：

```powershell
python -m venv artifacts/judge-env
.\artifacts\judge-env\Scripts\python.exe -m pip install -r docs/deepeval.lock
.\scripts\test.ps1
```

请使用 SQLite 在线备份，恢复到新文件后再运行迁移。勿直接覆盖正在运行的数据库。启动参数、API 和备份细节见[部署说明](docs/OPERATIONS.md)。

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

已交付：本机五中心九页、混合评测、逐用例对比、手动回归和版本保护。

后续验证项（不是交付承诺）：真实目标隔离与重置、基于人工标注的裁判一致性、服务器环境部署与运维。

<a id="credits"></a>

## 参考与致谢

[DeepEval](https://github.com/confident-ai/deepeval) · [Langfuse](https://github.com/langfuse/langfuse) · [Opik](https://github.com/comet-ml/opik) · [Promptfoo](https://github.com/promptfoo/promptfoo)

DeepEval 为实际运行依赖。Langfuse 仅为可观测性设计参考，未部署或集成其 SDK。Opik 与 Promptfoo 提供产品组织和评测设计参考，并非本版运行服务。第三方资产保留其声明，见[依赖及来源](docs/THIRD_PARTY.md)；本项目未授予开源许可证。

[验收结果](docs/ACCEPTANCE.md)
