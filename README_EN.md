<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg"><img src="docs/assets/wordmark-light.svg" width="208" alt="AI Eval"></picture></p>

<h2 align="center">AI Eval: Evaluation and observability for AI applications</h2>

<p align="center">Evaluate LLMs, agents, and AI applications with rules and model judges. Trace each response, compare experiments and prompt versions, and turn failures into regression tests.</p>

<p align="center"><img src="docs/assets/badge-version.svg" alt="Version: v0.9.0"> <img src="docs/assets/badge-python.svg" alt="Python: 3.13"> <img src="docs/assets/badge-backend.svg" alt="FastAPI: Backend"> <img src="docs/assets/badge-frontend.svg" alt="React: Frontend"> <img src="docs/assets/badge-deepeval.svg" alt="DeepEval: 4.3.7"></p>

<p align="center"><a href="README.md">中文文档</a> · <a href="README_EN.md">English</a> · <a href="#quick-start">Quick start</a> · <a href="docs/openapi.json">API docs</a></p>

---

<p align="center"><a href="#intro">Introduction</a> · <a href="#features">Features</a> · <a href="#screens">Product gallery</a> · <a href="#architecture">Architecture</a> · <a href="#deployment">Deployment</a> · <a href="#roadmap">Roadmap</a></p>

![Experiment comparison: baseline and candidate results on the same dataset](docs/assets/screens/04-experiments.png)

<a id="intro"></a>

## Why this platform?

When a reply regresses, was it a model change, a different prompt, or missing judge evidence? Follow the report back to the reply, score rationale and trace, then preserve the failing input in a new regression dataset.

**Acceptance boundary:** verified locally with synthetic targets, including a 200-case batch totaling 209 turns. This is execution coverage, not throughput or model accuracy. Real-product onboarding, judge calibration and production deployment remain unverified.

[![Local acceptance: 78 tests + 3 subtests passed](docs/assets/tests.svg)](docs/ACCEPTANCE.md)

<a id="features"></a>

## Nine core pages

Five centers, nine pages. Prompt management lives in project configuration; failures and reports share an entry point.

| Page | What you can do |
|---|---|
| Overview | Inspect pass rate alongside coverage; incompatible observations stay separate. |
| Workbench | Debug or score a conversation, continue its session, then save it as a case. |
| Tasks | Queue published versions, pause at case boundaries and retry eligible errors. |
| Experiments | Pair experiments, switch baseline and inspect case-level changes. |
| Datasets | Review candidates, edit preconditions and turn references, publish a new version. |
| Metrics | Trial a rule or rubric; keep drafts separate from published versions. |
| Traces | Follow a task to its reply and inspect only the spans actually captured. |
| Reports and failures | Export PDF, Excel or JSON; separate hypotheses from verified causes and rerun manually. |
| Projects and models | Set project defaults, version test prompts and explicitly authorize judge use. |

<a id="screens"></a>

## Product gallery

**Two-turn evaluation**

![Two-turn evaluation](docs/assets/screens/02-bench.png)

**Baseline and candidate on the same dataset**

![Baseline and candidate on the same dataset](docs/assets/screens/04-experiments.png)

**Per-turn evidence**

![Per-turn evidence](docs/assets/screens/07-traces.png)

**Verified fix with original failure retained**

![Verified fix with original failure retained](docs/assets/screens/08b-fixed.png)

[All screenshots](docs/assets/screens/) · [Illustrated user guide (Chinese)](docs/GUIDE_ZH.md)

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

`get_capabilities()` declares mode, session, reset and tracing support; `execute()` consumes a normalized request. Direct-model targets may accept supported prompts and inference settings; business targets reject overrides. Three local mock adapters ship here. An adapter contract is not a production integration.

[Adapter contract](backend/app/adapters/contract.py)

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

The launcher migrates an isolated database, binds to loopback and disables external judging. Use `-Port` to select another unused port. For the full protocol/browser suite install the isolated judge environment and Chromium/Edge; set `AI_EVAL_BROWSER` to its executable if necessary:

```powershell
python -m venv artifacts/judge-env
.\artifacts\judge-env\Scripts\python.exe -m pip install -r docs/deepeval.lock
.\scripts\test.ps1
```

Use SQLite’s online backup and restore to a new file before migration. Never overwrite an active database. See [operations and API](docs/OPERATIONS.md).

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

Delivered: local five-center workspace, nine pages, hybrid scoring, case-level comparison, manual regression and version protection.

Validation backlog, not release commitments: isolated real targets, judge agreement against human labels, and server deployment/operations.

<a id="credits"></a>

## References and credits

[DeepEval](https://github.com/confident-ai/deepeval) · [Langfuse](https://github.com/langfuse/langfuse) · [Opik](https://github.com/comet-ml/opik) · [Promptfoo](https://github.com/promptfoo/promptfoo)

DeepEval is a runtime dependency of hybrid evaluation. Langfuse informed observability design; its SDK is neither deployed nor integrated. Opik and Promptfoo are product and evaluation design references, not services required by this release. See [third-party notices](docs/THIRD_PARTY.md). No open-source license is granted for this project.

[Acceptance results](docs/ACCEPTANCE.md)
