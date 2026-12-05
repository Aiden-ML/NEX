# 开发维护指南

本指南面向维护 NEX 的开发者。先按[安装说明](reproducibility.md#从公开源码安装)
安装固定依赖，再阅读[贡献约定](../CONTRIBUTING.md)。

## 目录与职责

| 目录 | 内容 |
| --- | --- |
| `src/agentic_rag/api` | HTTP 契约、身份依赖、应用组合与错误响应 |
| `src/agentic_rag/runtime` | 工作空间、账号、服务和业务流程 |
| `src/agentic_rag/data_platform` | 资料接入、处理、授权、版本与发布 |
| `src/agentic_rag/persistence` | SQLite/PostgreSQL 等存储适配 |
| `src/agentic_rag/agent`、`capabilities`、`providers` | Agent 循环、能力契约与外部供应商适配 |
| `src/agentic_rag/evaluation`、`retrieval` | 评测和检索 |
| `frontend/app`、`components`、`lib` | 路由、界面与客户端契约 |
| `tests`、`frontend/tests` | 后端、前端自动测试 |
| `examples` | 可运行的基础使用示例 |
| `evals` | 业务评测题集与协议 |
| `scripts`、`deploy` | 维护、原生验收和部署程序 |
| `docs` | 当前说明、许可和带版本的验收记录 |

运行数据、凭据、缓存、构建产物和临时日志不提交。默认 `data/`、`.venv/`、
`.next/`、`.runtime/` 等目录的忽略规则分别由根目录与前端 `.gitignore` 管理。
历史证据属于评审材料；删除前先检查文档引用和复现用途。

API 的 `app.py` 负责应用组合与路由；`platform_requests.py` 定义中台输入契约，
`responses.py` 转换公开响应，`errors.py` 注册异常处理。
前端中台页面按连接模式入口、预览状态和功能面板组织；`*PreviewData` 仅提供合成预览资料。
`usePersonalFileManager` 管理个人空间文件操作，`ModelSetupModal` 只编辑受控模型草稿。
Subagent 配置入口位于工作空间工具页。

## 修改与检查

先读实现、调用方和测试。身份由可信依赖提供，资源操作在服务层检查当前角色和资源授权。
不要依赖按钮隐藏来授权，也不要用模型提示词代替确定性的写入或访问控制。
API 行为变化需同步调用方、错误说明和相关回归。
路由或前端调用路径变化后，运行 `python scripts/export_api_inventory.py` 更新
[接口清单](api-endpoints.csv)，再使用 `--check` 确认与源码一致。
静态依赖提示不能代替角色、资源、租户及真实调用方审查，见 [API 说明](api.md)。

从仓库根目录运行后端检查：

```powershell
uv run --no-sync python -m unittest discover -s tests -v
uv tool run --from ruff==0.17.6 ruff check src tests scripts examples
uv tool run --from ruff==0.17.6 ruff format --check src tests scripts examples
```

前端在 `frontend` 目录运行 `pnpm test` 和 `pnpm build`。
使用已安装的本机环境时，可运行：

```powershell
.\scripts\check_project.ps1 -BackendPython .\.venv\Scripts\python.exe -RunChecks
```

该脚本记录候选指纹并检查验证期间源码是否变化，不负责安装依赖或启动服务。
需要复验真实外部服务或故障恢复时，按[原生验收脚本索引](../scripts/README.md)准备独立环境。

测试数、跳过数、命令、提交或源码指纹应同时记录。模型效果、外部服务、浏览器流程、
容器部署和单元测试分别验收。安全审计的攻击验证必须满足其独立隔离要求；普通回归通过
不能替代漏洞验证或独立安全评审。

## 排查和维护

1. 确认前端配置的后端地址和当前组织/账号；独立预览不访问后端。
2. 检查 `/health/live` 与 `/health/ready`，区分进程存活和依赖就绪。
3. 按请求 ID 查后端错误；按资源、版本、任务或运行 ID 查对应执行记录。
4. 授权问题同时核对租户、所有者、角色、直接授权和继承来源。
5. 外部调用结果未知时先确认目标状态，再决定是否重试。

生产要求 Bearer、明确 CORS、足够长度的密钥、PostgreSQL 与关闭 API 文档。
生产配置不满足时启动失败，不回落到 SQLite。部署前另行验证 TLS、网络访问、
服务 ACL、数据备份与恢复，见[生产编排](../deploy/compose/README.md)。

当前接口文档开关同时控制 Swagger、ReDoc 和 OpenAPI JSON。
开发环境可开启文档；关闭时三者均不可访问。
扩展 API 时保留必要匿名健康和登录入口，其他接口继续使用身份依赖及资源级授权。
