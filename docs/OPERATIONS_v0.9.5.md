# v0.9.5 安装、日常运行与恢复

本版发布源码、迁移与工具，不携带现役配置、数据库或认证材料。已部署的 8112 不因下载此仓库自动升级；不要在多个副本对同一数据库启动调度器。

## 1. 独立安装与构建

已验证环境为 Windows PowerShell、Python 3.13、Node.js 24 与本机 Chromium。后端和前端依赖按锁文件安装，DeepEval 使用独立环境。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
Push-Location frontend
npm.cmd ci
npm.cmd run build
Pop-Location
.\scripts\start.ps1 -Port 8109
```

打开 `http://127.0.0.1:8109/#projects`。此示例启动独立回环实例，默认没有设备或外部裁判授权。首次为空库是正常状态；不会自动生成真实产品报告或发题。`.env.example` 仅解释环境变量，不自动加载。

## 2. 日常 8112

完成备份与迁移审核后，在实际部署目录使用：

```powershell
.\scripts\start-daily.ps1
# 仅在需要正常维护关闭时执行：
.\scripts\stop-daily.ps1
```

启动前检查 8112 空闲，默认使用 `frontend/dist`、`artifacts/runtime-8112/platform.sqlite` 和一个调度器。已有自定义构建目录可通过 `-FrontendDist` 指定。正常关闭校验实例 PID 和 generation，等待工作线程退出；失败时不强杀、不双开、不换库掩盖问题。

`/api/v1/health` 是平台健康入口，`/docs` 与 `/openapi.json` 提供本地 API。FastAPI/OpenAPI 产品版本元数据为 `0.9.5`，与冻结设备 wire version 分开。

## 3. 身份与连接

- 项目创建、切换及连接保存不要求设备在线。浏览器同来源的 HttpOnly 会话恢复项目选择，授权撤销／过期后重新授权；不把令牌写入浏览器本地存储。
- 被测产品在「接入管理」，AI 裁判在「模型配置」，两套权限与凭据不得混用。
- 常驻 `xy-eval/2` 连接复用首次配置的身份与证书，按用户操作验证或评测；不要求人工测试窗口、预先登记问题或导入运行清单。
- 旧 v1 的人工窗口、PB-01 运维工具及历史记录仅保留兼容用途，不是当前日常流程。不得将旧授权映射成新范围。
- mTLS 私钥加密保存且无回显接口。私有 vault 默认在主库旁的 `.credentials` 目录，必须与加密数据配套备份并保持 ACL。
- 裁判仍按既有精确地址、项目与材料权限控制外发；没有授权时可用规则评分。产品证书不授予裁判权限。
- 证书自动续期候选没有完成首次迁移，见 [CERTIFICATES.md](CERTIFICATES.md)。不要仅凭存在源码就设置真实续期环境变量。

## 4. 备份、迁移和回退

1. 先确认在途请求、未知结果及任务状态；必要时完成原 ID 对账。不要删除账本或改身份解锁。
2. 在一致静止点保全主库、`<主库>.xiyue-ledger.sqlite3`、凭据 vault、服务配置，以及已安装时的证书生命周期存储／签发配置。SQLite 用备份 API，不复制活动库裸文件。
3. 在独立文件验证 SQLite integrity、外键及迁移版本。相对 v0.9.0 增量迁移到 `0013`；不重写原项目、数据集版本及报告。
4. 唯一原服务正常退出、端口及原库锁释放后再部署；验证失败只按已核对的备份集回退。
5. 已产生新接入数据时，`0013` 的 downgrade 会拒绝删表。不要强制绕过，也不要用旧源码直接读不兼容的新库。若升级后已有新数据，先保全再评估回退，不能静默覆盖。

单库备份示例（不替代以上完整备份集）：

```powershell
.\.venv\Scripts\python.exe scripts/sqlite-copy.py artifacts/runtime/platform.sqlite artifacts/runtime/backup-001.sqlite
```

备份含用户资料和密钥材料，禁止提交 Git、作为 Release 附件或放入公开静态目录。

## 5. 离线测试

在独立检出目录安装锁定依赖和本机浏览器。完整历史测试还需独立 DeepEval 环境：

```powershell
python -m venv artifacts/judge-env
.\artifacts\judge-env\Scripts\python.exe -m pip install -r docs/deepeval.lock
$env:UX002_BROWSER='C:\Program Files\Google\Chrome\Application\chrome.exe'
$env:UX002_RUN_LABEL='release-recheck'
.\.venv\Scripts\python.exe tools/run_ux002_offline_tests.py
```

该 runner 清理继承的评测环境，使用临时数据库并限制 Python 网络为 loopback，输出原字节日志与 JUnit 到检出父目录的 `evidence`。跨端证书专项另需 `CERT_DEVICE_SOURCE` 指向设备冻结候选及对应 aiohttp 测试依赖；缺少它们不能声称全量验证通过。只验证 UX 可追加 `backend/tests/test_ux002.py backend/tests/test_ux002_browser.py`。

历史安装说明仍保留在 [早期运维记录](OPERATIONS_pre-v0.9.5.md)，其人工窗口和旧部署状态不覆盖本版日常路径。
