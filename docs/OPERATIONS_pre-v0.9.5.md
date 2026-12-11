> **历史阶段记录**：本文保留当时的配置、人工窗口或部署状态，不作为 v0.9.5 日常操作要求。当前以仓库 README、`docs/GUIDE_v0.9.5.md`、`docs/OPERATIONS.md` 和 `docs/CERTIFICATES.md` 为准。

# 2026-12-10 日常 8112 运维入口

PRE-002B-UI-IMP 使用原日常数据库与独占调度器。当前启动、正常关闭、加密凭据备份及不丢数据的回退边界见 [部署备份与回退](PRE-002B-UI-IMP/02-部署备份与回退.md)。旧阶段实例配置保留作为历史资料；不得把 8126 查阅实例当日常产品，也不得并行启动第二个原库调度器。

# 安装、运行及恢复

本版验收环境为 Windows、PowerShell 和本地 Edge。用 [README 快速入门](../README.md#quick-start) 安装锁定依赖；使用单独的 Python 环境运行 DeepEval 4.3.7，而不是把两个环境装在一起。`.env.example` 是配置说明，不是密钥文件，也不是自动加载的运行配置。

## 本机运行

从仓库根执行 `./scripts/start.ps1 -Port 8109`。脚本对独立的 `artifacts/runtime/platform.sqlite` 应用 Alembic 迁移，启动单进程服务；端口被占用时会退出，而不会停止旧进程。本版不是对公网开放的部署方案。`/api/v1/health` 用于检查进程；`/#projects` 是入口；`/docs` 提供本地交互式 API 文档，`/openapi.json` 是运行时契约。仓内[契约快照](openapi.json)的 `info.version` 是 API 版本，不是产品发布标签。

关闭实例时只停止本次启动的 Uvicorn 进程：先检查端口的监听 PID、进程命令行及可执行路径是否属于本副本，再停止该 PID；不要按 python 或端口批量终止进程。运行日志在 `artifacts/runtime/`，不随源码发布。

## 首次使用与授权

第一次启动为空库。创建项目后安全保管令牌，勿放入 URL、截图、Git 或聊天。刷新页面后需重新授权。先按[中文手册](GUIDE_ZH.md)选模拟对象建立基线。模拟业务对象不是生产连接器。裁判默认不授权外发；即使本机安装了 SDK，也不表示存在获授权的模型。真实端点需要管理员白名单与项目授权；公网材料还需逐包审核。端点或配置变动后应重新核验。裁判凭据只在进程内保存，重启后重新配置。

执行成功不代表评分通过。没有授权、缺失材料、请求结果未知等状态都不能当作质量失败。不自动重放可能已发送的请求；补评读取保存的材料，不重新调目标。

## 在线备份与恢复演练

**接入真实小夜灯的实例不能只恢复主库。** 下列单库示例不覆盖派发回执账本。请在同一静止点备份、核验并成对恢复主库与 `<主库文件名>.xiyue-ledger.sqlite3`；只恢复其中之一，或从运行中的裸文件复制，都不能作为恢复完成的依据。未决请求先只读对账，勿通过删账本解锁。详见[小夜灯联调与回退](DEV-004B/01-联调说明.md)。

从根目录运行下列示例，两个目标文件名都必须尚不存在。备份包含项目数据，应隔离保管，不提交仓库。

```powershell
.\.venv\Scripts\python.exe scripts/sqlite-copy.py artifacts/runtime/platform.sqlite artifacts/runtime/backup-001.sqlite
.\.venv\Scripts\python.exe scripts/sqlite-copy.py artifacts/runtime/backup-001.sqlite artifacts/runtime/restored-001.sqlite
$env:AI_EVAL_DB = (Resolve-Path artifacts/runtime/restored-001.sqlite).Path
$env:PYTHONPATH = (Resolve-Path backend).Path
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
```

工具使用 SQLite 备份 API，检查数据库完整性、外键和版本。不要直接复制活动库、覆盖运行库或把备份作为发行附件。上面的恢复文件不会替换启动脚本使用的数据库。

## 通用模型连接与本机确认

启动 `./scripts/start.ps1 -Port 8112`，只监听回环。实例数据库、日志、精确地址名单分端口隔离。默认没有任何真实端点获准。无须先选厂商或重启。启动用户和能读取其本机确认文件的人应当被视为此独立本机实例的管理员；不要把实例共享给不受信任的操作系统用户，不要代理暴露到外网。

- 推荐在页面「首次使用新地址」完成确认。确认文件位于启动用户的 LocalAppData，不在静态资源、数据库或日志中；页面只收到路径。确认码绑定项目及**完整基础地址**，三分钟有效、使用一次作废。完成后精确地址对此实例可用，不授予其他项目评分授权，不自动连接服务。
- 管理员也可在该实例的 `artifacts/runtime-端口/approved-api-addresses.txt` 逐行维护精确地址（8109 对应 `artifacts/runtime/`），保存即生效，删除一行可撤销该来源授予的权限。也支持启动参数 `-ApprovedJudgeOrigins`（公网 HTTPS 或回环）和 `-ApprovedLanOrigins`（RFC1918 IPv4 字面值）。启动参数的授权需改启动配置撤销。公网 DNS 始终校验并固定 TCP 目标，不跟随重定向；根地址批准不批准同主机所有其他路径。HTTP 局域网会明文传输凭据，优先 HTTPS。
- 根地址通常对应 `/v1`；自定义多级前缀原样保留。兼容旧版：智谱标准根地址对应 `/api/paas/v4`，不涵盖其他产品路径。连接目标是否接受套餐 Key 或指定模型、是否提供 `/models`，均取决于服务实际行为。
- `GET/PUT /judge-settings` 读取/保存连接、显示信息、模型列表和默认模型。`POST /judge-settings/models` 只读取模型 ID；`/judge-settings/check` 查找已保存模型；`/judge-settings/fixed-probe` 仅手动发送固定测试消息，可能计费。`/judge-settings/address-request` 和 `/judge-settings/address-confirm` 需要本机访问、项目写权限；确认还需独立本机证明。以上路径相对于 `/api/v1/projects/{项目ID}`。接口契约见 [OpenAPI](openapi.json)。
- 项目凭据只保存在服务进程内；复用须明确提供同一项目、原地址和配置版本。重新启动后需要重新输入。手动试发不会携带项目内容；非本机正式评分及报告摘要仍须 `-ApprovedMaterialHashes` 逐包批准。不支持直接转发原生 Anthropic Messages、Gemini 或仅 Responses 协议。为每个实际账号做一次显式测试，不能把兼容协议测试当成真实评分质量结论。
