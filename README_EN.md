<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg"><img src="docs/assets/wordmark-light.svg" width="208" alt="AI Eval"></picture></p>

<h2 align="center">AI Eval: Evaluation and observability for AI applications</h2>

<p align="center">Evaluate LLMs, agents, and AI applications with rules and model judges. Trace each response, compare experiments and prompt versions, and turn failures into regression tests.</p>

<p align="center"><a href="https://github.com/rice777betrue-spec/ai-evaluation-platform/releases/tag/v0.9.5"><img src="docs/assets/version.svg" alt="Version: v0.9.5"></a> <a href="#stack-and-repository"><img src="docs/assets/stack.svg" alt="Stack: FastAPI + React"></a> <a href="docs/ACCEPTANCE_v0.9.5.md"><img src="docs/assets/tests.svg" alt="Tests: 393 passed + 3 subtests"></a></p>

<p align="center"><a href="README.md">中文文档</a> · <a href="README_EN.md">English</a> · <a href="#quick-start">Quick start</a> · <a href="docs/openapi.json">API docs</a></p>

---

<p align="center"><a href="#intro">Introduction</a> · <a href="#features">Features</a> · <a href="#screens">Product gallery</a> · <a href="#architecture">Architecture</a> · <a href="#deployment">Deployment</a> · <a href="#roadmap">Roadmap</a></p>

![v0.9.5: consecutive independent turns, scoring and trace actions](docs/assets/screens/v0.9.5/bench.png)

<p align="center">Current UI, synthetic isolated data — not a Xiyue quality or performance benchmark.</p>

<a id="intro"></a>

> **v0.9.5 · December 11, 2026:** model/business evaluation, web onboarding, and UX-002 improvements to conversations, trace drawers, imports, failures, overview and comparison. [Release notes](docs/RELEASE_v0.9.5.md) · [Current guide (Chinese)](docs/GUIDE_v0.9.5.md).

## Why this platform?

When a reply regresses, was it a model change, a different prompt, or missing judge evidence? Follow the report back to the reply, score rationale and trace, then preserve the failing input in a new regression dataset.

**Validation boundary:** real-product adapters, mTLS onboarding and stored real-result inspection are implemented. Automated regression uses isolated databases, synthetic targets and loopback services; it is not real-model accuracy, physical audibility or complete hardware acceptance. Certificate-renewal candidate code is included, but its initial trust migration has not completed and deployed automatic renewal is not claimed.

<a id="features"></a>

## Core workflow

One evaluation engine supports projects, connections, interactive runs, datasets, reports and regression.

| Page | What you can do |
|---|---|
| Model / business evaluation | Independent single-turn questions or a continuous multi-turn session; score, inspect and save each turn. |
| Projects / connections | Create and switch projects, configure targets, adapters and mTLS credentials separately from AI judge settings. |
| Batch evaluation | Run published datasets and metrics, inspect queue progress and individual results. |
| Datasets | Import XLSX, CSV, JSON, JSONL or eval-cases-v1 with mapping, preview, validation and duplicate detection; preserve historical versions. |
| Metrics / prompts | Version rules, DeepEval rubrics and supported prompt settings. Unsupported capabilities are not invented. |
| Traces / reports | Inspect per-turn drawers, Waterfall, evidence, scores and actual versions; export reports. |
| Failures | Separate automated failures from manual flags; preserve context and supply correct expectations before regression. |
| Overview | Separate business, model and mock statistics; inspect pass rate, coverage, latency, tasks and trends. |
| Comparison | Compare A/B metrics and collected latency, chart comparable history and filter case-level changes. |

<a id="screens"></a>

## Product gallery

Real browser captures of the current application using **synthetic isolated projects**. No production conversations or credentials are published. Missing evidence remains explicitly unavailable.

**Per-turn trace and scoring drawer**

![Trace drawer showing honest missing-node state](docs/assets/screens/v0.9.5/trace-drawer.png)

**Drag, map, preview, then import**

![Dataset import and mapping](docs/assets/screens/v0.9.5/dataset-import.png)

<details>
<summary><b>More: comparison, overview, datasets and regression</b></summary>

![A/B metrics and latency](docs/assets/screens/v0.9.5/experiments.png)

![Source-specific overview](docs/assets/screens/v0.9.5/overview.png)

![Comparable historical trends](docs/assets/screens/v0.9.5/trends.png)

![Immutable dataset versions](docs/assets/screens/v0.9.5/datasets.png)

![Failure capture with preceding turns](docs/assets/screens/v0.9.5/failures.png)

</details>

[All v0.9.5 screenshots](docs/assets/screens/v0.9.5/) · [Current guide (Chinese)](docs/GUIDE_v0.9.5.md)

<a id="architecture"></a>

## Architecture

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

The API and worker share a versioned store. Closing a browser tab does not cancel the task. The local deployment uses one worker and its own SQLite database.

<a id="adapters"></a>

## Adapter contract

`get_capabilities()` declares mode, session, reset and tracing support; `execute()` consumes a normalized request. Direct-model targets may accept supported prompts and inference settings; business targets reject overrides. Real `xiyue.model` and `xiyue.business` adapters support historical `xy-eval/1` and resident-service `xy-eval/2`; three explicitly labeled local mock adapters remain available.

The v2 path uses the normal resident product service, not a second model instance. Initial scope/identity setup is reusable; daily evaluation requires no manual window, question whitelist or manifest import. Busy handling, memory isolation and unknown-result reconciliation remain enforced. A playback-process receipt is not proof of physical audibility.

[Adapter contract](backend/app/adapters/contract.py) · [Resident protocol](docs/RESIDENT-EVAL/xy-eval-v2.md) · [Renewal candidate status](docs/CERTIFICATES.md)

<a id="scoring"></a>

## Hybrid evaluation

The project’s rule engine handles text, numeric, field and behavior checks. **DeepEval SDK 4.3.7** runs G-Eval in a separate Python process using approved materials. Missing authorization, evidence or a valid judgment stays distinct from a quality failure.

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

## Tracing

A session links turns; a trace records one request; spans describe observed steps. Drill down from the task to inspect inputs, outputs, parentage, duration and errors. Missing evidence is never synthesized as success.

<a id="experiments"></a>

## A/B experiments

Choose historical experiments or enqueue two arms atomically. The comparison checks dataset, metric revisions, judge settings and starting conditions against the declared variable. Only matched cases with two valid judgments enter the stable, fixed, regressed or still-failing groups; other outcomes stay separate.

<a id="regression"></a>

## Regression loop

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

A failure retains its original report, metric and trace. Publish a new regression version and fix the target outside the platform. Regression runs are manual; there is no deployment or scheduled replay.

<a id="quick-start"></a>

## Quick start

Verified path: Windows PowerShell, Python 3.13, Node.js 24 and a free local port. From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
Push-Location frontend
npm.cmd ci
npm.cmd run build
Pop-Location
.\scripts\start.ps1 -Port 8109
```

Open `http://127.0.0.1:8109/#projects` and choose **体验 A/B 对比与回归** to create an isolated demonstration project. An empty first launch is expected. Do not enter production credentials.

<a id="deployment"></a>

## Installation and deployment

The launcher migrates an isolated database, binds to loopback and disables external judging. Use `-Port` to select another unused port. Run tests in a separate checkout. With a locally installed Chromium/Edge, start with the UX-002 subset:

```powershell
$env:UX002_BROWSER='C:\Program Files\Google\Chrome\Application\chrome.exe'
.\.venv\Scripts\python.exe tools/run_ux002_offline_tests.py backend/tests/test_ux002.py backend/tests/test_ux002_browser.py
```

The full historical suite additionally needs the separate DeepEval environment; cross-end renewal tests require the frozen device candidate and its test dependencies. The subset above is not the full reported test count. Use SQLite’s online backup and restore to a new file before migration. Never overwrite an active database. See [operations and reproduction](docs/OPERATIONS.md).

<a id="stack"></a>

## Stack and repository

```text
backend/app/        FastAPI · SQLAlchemy · adapters · evaluation · worker
backend/migrations/ Alembic · SQLite
backend/tests/      HTTP, migration, protocol and browser tests
frontend/src/       React · TypeScript · Vite
scripts/            loopback launcher, SDK bridge, backup and test tools
docs/               OpenAPI, guide, assets, acceptance and notices
```

<a id="roadmap"></a>

## Roadmap

Delivered: separate model/business pages, web onboarding, hybrid scoring, trace drawers, multi-format imports, context-preserving regression, source-specific overview and comparable experiment charts.

Further validation: user-driven real-business workflows, physical audio/hardware behavior and judge calibration. Initial certificate-renewal migration remains separate and incomplete; publishing this source does not activate it or run model requests.

<a id="credits"></a>

## References and credits

[DeepEval](https://github.com/confident-ai/deepeval) · [Langfuse](https://github.com/langfuse/langfuse) · [Opik](https://github.com/comet-ml/opik) · [Promptfoo](https://github.com/promptfoo/promptfoo)

DeepEval is a runtime dependency of hybrid evaluation. Langfuse informed observability design; its SDK is neither deployed nor integrated. Opik and Promptfoo are product and evaluation design references, not services required by this release. See [third-party notices](docs/THIRD_PARTY.md). No open-source license is granted for this project.

[v0.9.5 acceptance results](docs/ACCEPTANCE_v0.9.5.md) · [Change notes](CODEX_CHANGELOG.md)
