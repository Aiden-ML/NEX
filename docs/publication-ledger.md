# 原生索引发布台账

`IndexPublication` 保存一个本地版本到原生索引的发布意图。内存、SQLite 和 PostgreSQL
共用状态校验；SQL 表 `index_publications` 通过增量 schema 7 迁移创建，保留已有数据。
本批只提供持久存储边界；发布编排、权限同步和检索过滤继续接入。

## 身份与状态

主键为 `(store_id, version_id)`。`store_id` 必须由部署绑定到明确的原生服务，不能由 Agent 参数指定。
租户、数据源、逻辑文档、平台 owner、上游用户、目标、KB 名称、外部记录 ID、
请求 SHA256 和有序 chunk ID 都不能覆盖。保存时核对版本归属及已配置文档 owner。
台账不存储 Token、正文或提供方错误正文；错误字段仅接受有界安全代码。

```text
planned → creating → kb_ready → pushing → submitted → indexed
             ↓           ↑
       create_rejected → creating

各非终态 → deleting → deleted
```

`creating` 表示创建 KB 的结果可能未知，重启后必须对账，不自动重发创建请求。
`create_rejected` 专用于已明确拒绝的创建请求；编排层负责确定是否可安全重试。
`submitted` 只表示原生推送已接收，`indexed` 需要原生就绪检查；都不能代替本地发布状态或 ACL。
KB/record ID 和原生 `contentRev` 一次绑定后不能改变。原生 `contentRev` 是 16 位十六进制，
独立的本地请求 SHA256 是 64 位十六进制。不同本地版本不能绑定同一目标的同一 record。
删除意图先持久化，`deleted` 只能重复保存，不能恢复为发布状态。

`save_publication` 加入现有短事务，不进行 HTTP。`get_publication` 和 `get_record_publication`
只返回指定租户与目标的数据。外层事务或嵌套 savepoint 回滚会恢复台账。

## 验证

39 项台账测试覆盖内存、SQLite 和 PG SQL 契约，包含身份不可变、跨租户隐藏、回滚、
重启、非法状态、原生记录冲突，以及 schema 7 DDL/版本标记失败回滚。

真实 PostgreSQL 16 验证使用四个连接并发提交冲突意图，只有一个获胜；
外层事务回滚、连接重启后回执保留、跨租户/目标隔离和删除后禁止恢复均通过。
复用现有 `postgres:16-alpine` 镜像，临时容器限制 256 MiB，未 OOM，已删除；没有删除数据卷。
结果见 [台账实库验收](evidence/publication-storage-2026-11-28.json)。

复验脚本 `scripts/verify_publication_storage.py` 从 stdin 接收 `{"database_url":"<隔离验收库连接>"}`，
仅创建随机验收租户并清理其行，不启动容器或调用模型。退出 0 表示通过；输出不含连接凭据。
这项验证不覆盖原生发布、分布式网络分区、权限同步或 `rag_search` 闭环。
