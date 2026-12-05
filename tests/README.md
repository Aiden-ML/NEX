# 后端测试

`tests/test_*.py` 是后端自动回归的统一入口，使用标准库 `unittest`。
测试按模块或边界命名，例如账号、资源授权、检索、文档解析和写入审批。

在仓库根目录执行：

```powershell
uv sync --locked
uv run --no-sync python -m unittest discover -s tests -v
```

只检查 API 配置与相关行为：

```powershell
uv run --no-sync python -m unittest discover -s tests -p test_production_backend.py -v
```

默认回归使用合成数据、临时目录、SQLite 和明确的模拟依赖。
部分 PostgreSQL、Redis 原生集成用例在缺少专用测试配置时跳过；报告时列出跳过数量，
不要将其记为通过。按对应测试模块的说明提供空的、可丢弃的专用服务。
不要复用生产数据库、用户目录或真实凭据。

后端 CI 在运行器上启动临时 PostgreSQL 16 和 Redis 7.4。原生测试覆盖数据库连接与语义查询、
定时采集、HTTP 检查点、分页快照、投递归档及一致性审计。各用例创建并清理独立的 PostgreSQL
schema。定时采集用例另建独立 Redis 流，并在临时目录启动本机采集进程。

本地需要运行这些用例时，用下表中的变量接入专用测试服务。审计用例需要在该数据库实例中创建临时角色。

| 测试文件 | 测试服务变量 |
| --- | --- |
| `test_database_connections.py` | `NEX_DATABASE_TEST_DSN` |
| `test_organization_accounts.py` 的 PostgreSQL 会话用例 | `NEX_DATABASE_TEST_DSN` |
| `test_collection_scheduler_native.py` | `TEST_COLLECTION_SCHEDULE_POSTGRES_DSN`、`TEST_COLLECTION_SCHEDULE_REDIS_URL` |
| `test_http_collection_checkpoint.py` | `TEST_HTTP_COLLECTION_POSTGRES_DSN` |
| `test_outbox_archive_operator.py` | `TEST_OUTBOX_RETENTION_POSTGRES_DSN` |
| `test_outbox_audit_native.py` | `TEST_OUTBOX_AUDIT_POSTGRES_DSN` |
| `test_paginated_collection.py` | `TEST_PAGINATED_COLLECTION_POSTGRES_DSN` |

独立任务看板的 HTTP 集成测试需要 Node.js 和本地 Taskboard 源码。通过
`NEX_TASKBOARD_TEST_ROOT` 指定已准备好的目录，测试会使用单独的临时数据库。

按[原生验收脚本索引](../scripts/README.md)选择独立验收入口，并核对所需服务、数据和写入范围。
默认测试发现只运行 `tests/` 下的自动回归。
前端测试与命令见 [前端测试说明](../frontend/tests/README.md)。
