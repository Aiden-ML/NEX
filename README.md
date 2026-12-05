# NEX

NEX 将 Fast Agent 的工具循环、企业知识和业务能力接入同一工作台。它支持组织登录、资源授权、对话、资料处理、协作和评测。

源码预览可在本机启动。已验证的范围包括组织登录、资料入库、检索、正文预览和群聊历史。生产部署、外部服务和财务答案质量各有验收条件。详见[开源准备清单](docs/open-source-readiness.md)与[财报实测](docs/interview-closure-2026-12-03.md)。

## 本地启动

准备 Python 3.12、Git、uv 0.11.15、Node.js 24.20.0 和 pnpm 12.23.0。从源码根目录在 PowerShell 启动后端。

```powershell
uv sync --locked --no-dev
$env:AGENTIC_RAG_ENV = 'development'
$env:AGENTIC_RAG_AUTH_MODE = 'bearer'
$env:AGENTIC_RAG_DATABASE_PATH = 'data/local-workbench.db'
if (-not $env:AGENTIC_RAG_AUTH_SECRET) {
    $env:AGENTIC_RAG_AUTH_SECRET = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
}
uv run --no-sync nex-rag-api --host 127.0.0.1 --port 8000
```

在第二个终端进入 `frontend`，启动工作台。

```powershell
pnpm install --frozen-lockfile
$env:NEX_RAG_API_URL = 'http://127.0.0.1:8000'
pnpm dev
```

访问 <http://127.0.0.1:3002>，注册组织并使用组织代码、账号和密码登录。macOS 和 Linux 环境变量示例、依赖来源和生产配置见[安装与运行](docs/reproducibility.md)。

[最小知识库示例](examples/README.md)可以在独立本地数据库完成 HTTP 注册、入库、发布、检索和预览，模型调用数为 0。

## 模块与能力

| 模块 | 主要职责 |
| --- | --- |
| 工作台 | 组织登录、持久对话、个人空间、频道协作和计划任务。[用户指南](docs/user-guide.md) |
| 数据中台 | 原件、解析清洗、版本、权限、处理任务和发布。默认对有权读取的已发布分块做本地 BM25 检索。[数据中台](docs/data-platform.md) |
| Agent 与业务 | Fast Agent 工具调用、调研和财务分析。PipesHub 和 FinRobot 的适配保留原生能力与证据。[业务能力](docs/business-capabilities.md) |
| 长程任务与评测 | 长程任务保留台账、归档和验收条件。评测保留运行记录、评分、Trace 和人工复核。[长程模式](docs/long-horizon-validation.md) · [评测 API](docs/api.md#评测中台和数据治理) |

未设置 `NEX_RAG_API_URL` 时，前端显示合成资料的独立预览。接入真实模型、Qdrant、PipesHub 或独立大事报按[前端说明](frontend/README.md)及[生产编排](deploy/compose/README.md)配置。

后端 Python 包为 `nex-rag-backend`，入口为 `nex-rag-api`，兼容入口为 `agentic-rag-api`。HTTP 用途、授权和调用方见[接口指南](docs/api.md)。

## 开发与交付

- 按 [开发维护指南](docs/development.md) 运行格式、lint、后端测试和前端构建。
- 按 [开源准备清单](docs/open-source-readiness.md#生成独立源码快照) 打包并验证待分发的源码。
- 通过 [文档导航](docs/index.md) 查找部署、架构、API、测试和验收资料。
- 原创代码采用 [Apache-2.0](LICENSE)。保留[第三方许可和署名](THIRD_PARTY_NOTICES.md)，并按[贡献约定](CONTRIBUTING.md)和[安全报告流程](SECURITY.md)提交问题。
