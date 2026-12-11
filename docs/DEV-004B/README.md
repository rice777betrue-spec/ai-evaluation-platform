> 历史阶段文档；当前发布状态以 [v0.9.5 说明](../RELEASE_v0.9.5.md) 为准。

# DEV-004B｜小夜灯真实产品适配器（中台侧）

> 历史阶段记录。2026-12-10 已在正常 8112 集成网页配置与认证管理，旧文中“仅后台预绑定／浏览器不展示地址”的限制不再代表当前产品；请看 [日常中台交付说明](../PRE-002B-UI-IMP/00-交付说明.md)。下文保留当时交付事实，不回写成已完成真机验收。

交付日：2026-12-09。基线：`judge-setup` / `0ef828111a7ec60139f8e67e402676f84101fb79` 的本地工作区。**已实现并通过离线验证；尚未进行设备联调，不是产品上线或模型质量验收。** 没有修改小夜灯源码、连接现有体验实例或采集用户记忆。本轮没有发布新服务。

- **准备联调：**[联调说明](01-联调说明.md) 含双方准备清单、可复制的双绑定配置、首轮验收步骤和异常对账命令。
- **核验交付：**[离线测试报告](02-离线测试报告.md) 区分已运行的代码、合成的输入/回执和必须上专板确认的项目。
- **双方协议锚点：**[原版 JSON Schema](../../backend/app/adapters/xiyue/xy-eval-v1.schema.json) 和 [原版样例](../../backend/tests/fixtures/xiyue/examples.json)。两者与 DEV-004A 同名文件逐字节一致；中台私有的绑定、快照及账本字段不是灯端协议的新字段。

## 可以做什么

| 用户任务 | 中台本轮实现 | 边界 |
|---|---|---|
| 评测整个小夜灯 | `xiyue.business` 将合成文本送到已批准的业务入口，收实际终态、回复及可用证据 | 不改产品 Prompt/推理设置；灯控证据到哪一层，结论只到哪一层 |
| 单独比较模型回答 | `xiyue.model` 走独立模型入口，校验支持的 Prompt、调参及本轮有效配置 | 不走业务路由、记忆或灯控；不能凭模型自述补业务证据 |
| 连接和授权 | 项目管理只列本项目预绑定目标；注册及“检查连接与版本”仅读设备能力、健康和清单 | 项目令牌、设备双向 TLS 身份和裁判密钥是三类不同凭据；浏览器看不到设备地址或私钥 |
| 即时／批量评测 | 同一即时对话续用同一设备会话、同一代际；批量每用例隔离。产品旧 `/runs` 入口需幂等键，也走受控 worker | 失去会话不重放聊天历史；结果不明不重发；不改变其他目标的全局超时 |
| 查看证据、规则及 AI 评分 | 走原有 `collect_evidence → persist_turn → freeze → evaluate`；回执与运行、用例、轮、会话和清单逐一核对 | `skipped`、未观测、资源过期和技术失败不是同一结论。补评分只用已冻结材料，不叫灯再做一次 |
| 追溯与对比换模 | 运行快照留业务提交、权重/worker/运行库/Prompt/profile 摘要、固定种子和硬件；轮级留生效配置。报告可展开模型制品信息 | 不用目标名或模型别名代替实装制品；控制项不一致或缺实际推理观测时不给换模归因。总览的质量指标分开显示业务、模型、模拟，项目工作量仍合计 |

**使用入口：**项目管理 → 小夜灯真实产品 → 验证并接入 → 用此对象评测。未配置时只显示如何申请测试环境，没有默认设备。原有 `mock.llm`、`mock.business`、`mock.agent` 及其界面保留；无需改填“裁判模型配置”来接入被测设备。

## 修改记录 / 源码地图

| 范围 | 代码位置（源码包内） | 变更 |
|---|---|---|
| 协议与传输 | `backend/app/adapters/xiyue/{protocol,transport}.py` | 双向 TLS、有限预算、大小限制、本地校验、严格关联与 Span 树；不跟随重定向、不使用代理、不自动重发 |
| 目标绑定与回执 | `backend/app/adapters/xiyue/{bindings,ledger,adapter,ops}.py`、`backend/app/adapters/registry.py` | 项目＋目标＋模式租用；核验当前及历史清单；会话控制、设备请求、只读对账与异常隔离 |
| API / 调度 | `backend/app/{api/routes.py,schemas/__init__.py,main.py,services/tasks.py,services/runs.py,workers/serial.py}`、`docs/openapi.json` | 目标注册、会话结束、前置校验、真实会话生命周期及补评保护；保留已有 mock 路径 |
| 报告 / 对比 | `backend/app/{services/reports.py,api/experiments.py,adapters/xiyue/provenance.py}` | 实装指纹写入报告、对照实际配置及观测证据；沿用原规则/DeepEval 引擎与统计口径 |
| 界面 | `frontend/src/components/{ProductTargets,Simulation,OverviewActions}.tsx`、`frontend/src/pages/{Projects,Bench,Tasks,Overview,Reports}.tsx` | 本项目选择已批准目标、真实目标预算和会话操作、来源区分、报告版本详情。不重构导航/评测工作台 |
| 运行 / 验证 | `.env.example`、`requirements.lock`、`docs/DEPENDENCIES.md`、`scripts/test-xiyue-offline.ps1`、`backend/tests/test_dev004b_*.py`、`backend/tests/xiyue_fixture.py` | 默认不配置灯端；锁定 Schema 校验依赖；新增线协议、mTLS、应用和浏览器验证。原 A/B 浏览器回归显式等待项目授权完成再点击下一步 |

原有工作区的项目列表、样式、UX 审查与开发进度内容随完整源码保留，不计为本轮业务改动。查看实际测试计数以本目录的本轮报告为准，不以平台首页历史徽章为准。
