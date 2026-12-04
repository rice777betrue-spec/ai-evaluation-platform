# 安装、运行及恢复

本版验收环境为 Windows、PowerShell 和本地 Edge。用 [README 快速入门](../README.md#quick-start) 安装锁定依赖；使用单独的 Python 环境运行 DeepEval 4.3.7，而不是把两个环境装在一起。`.env.example` 是配置说明，不是密钥文件，也不是自动加载的运行配置。

## 本机运行

从仓库根执行 `./scripts/start.ps1 -Port 8109`。脚本对独立的 `artifacts/runtime/platform.sqlite` 应用 Alembic 迁移，启动单进程服务；端口被占用时会退出，而不会停止旧进程。本版不是对公网开放的部署方案。`/api/v1/health` 用于检查进程；`/#projects` 是入口；`/docs` 提供本地交互式 API 文档，`/openapi.json` 是运行时契约。仓内[契约快照](openapi.json)的 `info.version` 是 API 版本，不是产品发布标签。

关闭实例时只停止本次启动的 Uvicorn 进程：先检查端口的监听 PID、进程命令行及可执行路径是否属于本副本，再停止该 PID；不要按 python 或端口批量终止进程。运行日志在 `artifacts/runtime/`，不随源码发布。

## 首次使用与授权

第一次启动为空库。创建项目后安全保管令牌，勿放入 URL、截图、Git 或聊天。刷新页面后需重新授权。先按[中文手册](GUIDE_ZH.md)选模拟对象建立基线。模拟业务对象不是生产连接器。裁判默认不授权外发；即使本机安装了 SDK，也不表示存在获授权的模型。真实端点需要管理员白名单与项目授权；公网材料还需逐包审核。端点或配置变动后应重新核验。裁判凭据只在进程内保存，重启后重新配置。

执行成功不代表评分通过。没有授权、缺失材料、请求结果未知等状态都不能当作质量失败。不自动重放可能已发送的请求；补评读取保存的材料，不重新调目标。

## 在线备份与恢复演练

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
