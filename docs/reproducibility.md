# 可复现运行与验证边界

本说明用于从源码安装并启动 NEX。使用本地 SQLite 完成组织登录和基础知识库流程。模型、搜索、MCP、远端索引和业务数据服务按功能配置。

## 从公开源码安装

准备 Python 3.12、Git 和 uv 0.11.15。在源码根目录运行以下命令。

```sh
uv sync --locked --no-dev
uv pip check
uv run --no-sync nex-rag-api --help
```

首次安装需要访问 PyPI 和 GitHub。Git 获取固定的 FinRobot 子项目。后端使用根目录的 `uv.lock`，可安装到本项目虚拟环境。标准 pip 安装也使用 `pyproject.toml` 内的依赖来源。需要固定传递依赖时使用 uv 锁文件。

| 依赖 | 上游来源 | 版本 |
| --- | --- | --- |
| Fast Agent | PyPI `fast-agent-mcp` | `0.10.66` |
| FinRobot | 上游 FinRobot 仓库的 `finrobot_desktop` 子目录 | `6950e9a712ec76f382b7bc34c017077a742b6fad` |
| SEC 适配器 | PyPI `edgartools` | `5.31.5` |

FinRobot 的 URL 和子目录见 [pyproject.toml](../pyproject.toml)。前端使用 Node.js 24.20.0、pnpm 12.23.0 和 `frontend/pnpm-lock.yaml`。许可证和上游通知见[第三方声明](../THIRD_PARTY_NOTICES.md)。

## 本地连接模式

在源码根目录设置后端变量并启动服务。Windows 命令见 [README](../README.md#本地启动)。在 macOS 或 Linux 上使用下列命令。

```sh
export AGENTIC_RAG_ENV=development
export AGENTIC_RAG_AUTH_MODE=bearer
export AGENTIC_RAG_DATABASE_PATH=data/local-workbench.db
if [ -z "${AGENTIC_RAG_AUTH_SECRET:-}" ]; then
  AGENTIC_RAG_AUTH_SECRET=$(uv run --no-sync python -c 'import secrets; print(secrets.token_hex(32))')
fi
export AGENTIC_RAG_AUTH_SECRET
uv run --no-sync nex-rag-api --host 127.0.0.1 --port 8000
```

在第二个终端进入 `frontend`。设置本机后端地址，然后启动前端。

```sh
pnpm install --frozen-lockfile
export NEX_RAG_API_URL=http://127.0.0.1:8000
pnpm dev
```

访问 <http://127.0.0.1:3002>。首次可注册组织及首位管理员，然后使用组织代码、账号和密码登录。新密码至少 12 个字符。管理员可从成员管理创建普通账号。前端通过同源代理和 HttpOnly Cookie 与 API 通信。

健康检查见 <http://127.0.0.1:8000/health/ready>。基础环境返回 `status: ready` 和 `storage: ok`。使用[最小知识库示例](../examples/README.md)验证零模型调用的注册、入库、发布、检索和预览。

应用读取进程环境变量。`.env.example` 提供变量名和样例。重启时复用原签名密钥可以保留现有登录会话。SQLite 文件保留组织及资料。用部署密钥管理保存生产密钥。

Windows 启动脚本 `frontend/scripts/start.ps1` 可用 `-SkipTaskboard` 跳过选配的独立大事报服务。切换已有 3002 端口的连接地址时，先重启前端进程。[前端连接与预览说明](../frontend/README.md)

## 个人空间的两条路径

连接模式的个人空间保存目录和原件，由后端按租户和账号授权。绑定本地目录时，浏览器访问用户选中的目录。浏览器将句柄保存在当前页面，刷新后需重新选择目录。磁盘文件继续保留。

MCP 写入本地目录时，给实际的 MCP 服务分配同一目录的访问权限。写入后刷新工作台目录。个人空间文件需要经知识库流程发布后才能检索。

## 本地检查

[开发维护指南](development.md#修改与检查)列出格式、lint、后端和前端检查。Windows 开发环境可在保留 Git 元数据的工作区运行下列命令。源码归档使用开发指南中的单项命令。

```powershell
.\scripts\check_project.ps1 -BackendPython .\.venv\Scripts\python.exe -RunChecks
```

脚本报告当前提交、工作区状态和源码指纹，执行后端测试、前端检查与构建。依赖安装及业务启动按上面的命令独立执行。

## 生产部署边界

`Dockerfile` 使用本仓库根目录作为构建上下文，从 `uv.lock` 安装依赖。镜像运行用户为非 root。需要镜像时，在已启动的 Docker 环境中运行下列命令。

```sh
docker build -t nex-rag-backend:validation .
```

[生产编排](../deploy/compose/README.md)使用真实 PostgreSQL、Redis、远端索引、TLS 证书及监控凭据。生产模式要求 Bearer、显式 CORS 来源、长度不少于 32 的签名密钥和关闭 API 文档。使用提供的 Nginx 模板时，指标在服务网络内抓取。根据部署拓扑核对 TLS、转发头和授权策略。

构建、依赖就绪和真实生产验收各有独立证据。历史镜像、供应商和数据恢复结果见[生产验收](production-acceptance.md)。

## 安装证据

2026-12-05 的[空缓存安装记录](evidence/cache-free-install-2026-12-05.json)使用源码归档和两个新的依赖缓存目录。后端共安装 200 个包，其中 NEX 来自源码归档，依赖来自 PyPI 和固定 Git 提交。前端从 npm 下载了 1,144 个包。Windows 已安装的 Python、Node.js 和 Git 提供运行环境。记录包含实际启动结果及 PyPI 和 npm 的公开安全公告查询范围。

复验时将源码解压到新目录。后端执行安装命令时，用 `--cache-dir` 指向新的空目录。前端执行 `pnpm install --frozen-lockfile` 时，用 `--store-dir` 指向另一个空目录。随后按[本地连接模式](#本地连接模式)启动并运行合成知识库示例。

2026-12-03 的[公开安装证据](evidence/public-install-2026-12-03.json)记录固定公开依赖、非 editable 安装、SQLite 冷启动、真实 HTTP 注册/登录和测试。依赖扫描当时查了 198 个可识别包，FinRobot Git 包及 NEX 自身需另行核对。

较早的[隔离安装证据](evidence/isolated-install-2026-12-03.json)保留迁移前本机上游提交和环境信息。当前用户从公开锁文件安装，无需同级源码或共享虚拟环境。

[源码预览验收](open-source-readiness.md#已验证的源码预览版)记录已验证的提交、源码包及跳过项。
