# 最小知识库示例

本示例验证真实 HTTP 的组织注册、密码登录、资料入库、发布、检索和正文预览。
示例使用合成文字，不需要模型或付费 API，也不测试答案生成质量。

先按[安装说明](../docs/reproducibility.md#从公开源码安装)完成 `uv sync --locked --no-dev`。
在仓库根目录打开 PowerShell，启动一个专用本地数据库：

```powershell
$env:AGENTIC_RAG_ENV = 'development'
$env:AGENTIC_RAG_DATABASE_PATH = 'data/examples/knowledge.db'
$env:AGENTIC_RAG_AUTH_MODE = 'bearer'
$env:AGENTIC_RAG_AUTH_SECRET = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
.\.venv\Scripts\python.exe -m agentic_rag.api --host 127.0.0.1 --port 8010
```

使用新终端和无供应商配置的专用环境。此例要求本地发布/检索路径；不要继承
LLM、PipesHub、Qdrant、采集、队列或其他生产集成配置。
在另一个终端运行：

```powershell
python examples/knowledge_roundtrip.py --base-url http://127.0.0.1:8010
```

脚本只依赖 Python 标准库。每次创建随机组织、临时账号凭据和一份合成制度资料。
凭据只在进程内使用，不写入输出或配置文件；输出包含 `result: passed`、
source/version/evidence ID 和 `model_calls: 0`。失败时以非零状态退出。
这些记录留在专用示例数据库中。退出 API 后，可保留该数据库用于检查；不要对生产运行此例。

演示修改的是后端真实状态；它不替代双账号权限、浏览器上传或真实模型的验收。
真实财报操作步骤见[面试演示](../docs/interview-demo-runbook.md)。
