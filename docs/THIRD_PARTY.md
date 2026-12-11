# 第三方资产及来源

本项目没有声明开源许可证。依赖及工具的许可证只适用于各自的资产，不能据此推断项目源码允许再分发。

| 内容 | 来源与处理 |
|---|---|
| 离线 API 文档界面 | `swagger-ui-dist@5.25.3`。内置 JS/CSS 和许可证与该版本 npm 包核对；[Apache License](../backend/app/api/swagger/LICENSE)、[NOTICE](../backend/app/api/swagger/NOTICE) 和[打包组件声明](../backend/app/api/swagger/swagger-ui-bundle.js.LICENSE.txt)随源码保留。 |
| 后端、裁判环境、前端工具链 | 分别使用三个锁文件安装；虚拟环境、node_modules 和前端构建产物不在发行源码中。逐包名称、版本及声明见[依赖清单](DEPENDENCIES.md)。分发二进制或另行部署时，需针对实际构建内容另行核对许可证与通知。 |
| 项目标识与演示图 | 本次制作的矢量标识、徽章及基于本项目合成环境实拍的横幅。截图呈现实际界面，所用图标等仍受相应依赖声明约束。 |
| 设计参考 | Opik、Promptfoo 的评测产品设计及 Langfuse 的可观测性概念。未复制其宣传素材；不代表合作、认证或部署 Langfuse。DeepEval 是实际 SDK 依赖，不是设计参考。 |

工程来源核对与内容检查见[发布前审查](SECURITY_REVIEW.md)。来源可追溯不等同于权利人已授权。
## UI fonts

Inter and Noto Sans SC are bundled locally at build time using the locked Fontsource packages. Both are distributed under the SIL Open Font License 1.1. Original notices: [Inter](../frontend/public/licenses/Inter-OFL.txt), [Noto Sans SC](../frontend/public/licenses/NotoSansSC-OFL.txt). No fonts from the Codex app package are redistributed.
