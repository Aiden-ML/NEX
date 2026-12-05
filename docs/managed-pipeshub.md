# 受管 PipesHub 发布与检索

受管模式把数据中台的已清洗分块写入独立的 PipesHub 知识库（KB）。每个文档版本对应一个 KB 和一条分块记录。平台保留原件、清洗报告、分块坐标、发布回执和任务血缘。

## 部署

在部署环境设置以下四项。API 与 connector 两个地址必须属于同一 PipesHub 实例。通过内网或 HTTPS 连接远端服务。

| 环境变量 | 用途 |
| --- | --- |
| `AGENTIC_RAG_PIPESHUB_PUBLICATION_API_URL` | PipesHub Node API origin |
| `AGENTIC_RAG_PIPESHUB_PUBLICATION_CONNECTOR_URL` | PipesHub connector API origin |
| `AGENTIC_RAG_PIPESHUB_PUBLICATION_BINDINGS_FILE` | 部署方管理的账号绑定 JSON 文件路径 |
| `AGENTIC_RAG_PIPESHUB_PUBLICATION_STORE_ID` | 实例的稳定标识，用于恢复台账和检索 |

每个绑定项包含 `tenant_id`、`user_id`、`upstream_user_id` 和 `token`。前两项是平台租户和文档所有者，第三项是对应的 PipesHub 用户 ID。使用独立的原生账号管理这些 KB，由平台统一检查其他用户的访问权。把绑定文件置于仓库之外，轮换凭据时保留账号 ID 和存储标识。已有非受管 PipesHub 业务能力应使用不同的账号凭据。

在 PipesHub 侧启用 blocks push，部署 connector、索引与查询服务，并将 Embedding 配置指向外部或内网 API。平台只向这些服务发 HTTP 请求。启用受管模式时留空 `AGENTIC_RAG_QDRANT_URL`。生产 Compose 同时加载 `deploy/compose/production.yml` 与 `deploy/compose/production.pipeshub.yml`，向 API 和 Worker 挂载同一个绑定文件。

## 发布与查询行为

1. 任务在远程写入前保存发布意图。创建 KB 后检查原生创建者、角色及完整授权列表，只接受唯一的直接用户 OWNER 授权。
2. KB 创建回执丢失时，按稳定名称和原生所有者对账。找不到唯一且通过权限校验的 KB 时保留待处理状态。
3. 发送的块引用包含 PDF 页码、Word 段落或表格行等已知位置。推送回执持久化后，重新读取原生记录。只有原生记录与回执和版本一致，且状态为 `COMPLETED`，才提交本地发布。
4. 进度见 `GET /v1/data/documents/{version_id}/publication`。接口沿用文档读取权限，只返回状态、更新时间和安全错误代码。未达到索引就绪时，本地版本保持未发布，任务沿用既有重试流程。
5. 受管 `rag_search` 只查询当前调用者可见、已发布且已完成索引的最新版本。请求发出前按所有者分组并限制 KB 范围，返回前再检查本地权限、状态和版本。用 `recordId` 和 `blockIndex` 定位本地片段。缺少 `blockIndex` 时，在该回执的本地分块中按全文精确匹配，忽略空白差异。只有唯一匹配才能返回，正文和引用位置均从本地读取。
6. 删除先提交本地墓碑，再清理已知的原生 KB。对账失败期间本地检索已经停止返回该版本。原件仍按数据中台保留策略处理。

每次受管检索最多检查 100 个当前文档、发起 8 次所有者范围查询。截断和部分上游失败会返回 `partial`。受管模式中的 `rag_search` 查询平台管理的文档。

## 验收范围

原生 API 先验证了私有权限、分页、带页码的分块写入、等内容重投、版本冲突和墓碑。该批记录的索引状态为 `QUEUED`。[原生块 API 验收](evidence/pipeshub-blocks-2026-11-28.json)

后续实机验收通过认证接口上传两页 PDF，保留原件，调用远程 Embedding（1024 维），等待原生记录达到 `COMPLETED` 后发布。`rag_search` 返回脱敏正文和精确页码。未授权用户与其他租户均无结果，授权后读者获得同一引用，撤权后引用不可见。删除后所有者也无法检索，原件保留，PipesHub 测试 KB 已删除。[实机端到端验收](evidence/pipeshub-managed-e2e-2026-11-28.json)

实机验收复用已有镜像，恢复测试配置并清理全部 9 个临时容器。connector、indexing 和 query 的单容器上限均为 1536 MiB。整套笔记本容量仍需负载验收。784 项源码回归、37 项安装包定向测试及生产 Compose 配置检查通过。

断连验收通过 `scripts/verify_managed_pipeshub.py --connector-outage` 切断应用到本地验收 connector 的 TCP 连接。首次处理返回 503，发布意图保持 `pushing`，草稿不可检索。恢复连接后，经任务重试接口复用原 KB、外部记录标识和分块摘要，原生索引进入 `COMPLETED`。页码、授权、撤权、删除和清理均通过。该次验收覆盖提交前断连。[断连验收记录](evidence/pipeshub-connector-outage-2026-11-28.json)

回执丢失验收在确认原生写入成功后截断响应。原生记录可查，本地意图仍为 `pushing`，草稿不可检索。重试发送相同负载，确认原生端返回同一记录和 `unchanged`，本地保存 `submitted` 回执。精简环境仅运行 API、connector 和存储，索引状态为 `QUEUED`。验收回收了测试 KB 和全部 7 个临时容器。用 `scripts/verify_managed_pipeshub.py --accepted-write-lost-reply --receipt-only` 复验此范围。在索引和查询服务就绪的实例中，`--accepted-write-lost-reply` 可继续验证语义检索。[回执丢失验收](evidence/pipeshub-receipt-loss-2026-11-28.json)

完整恢复验收支持独立测试实例的 HTTPS connector。转发器只接受本轮测试所有者的凭据，并校验证书。已用本机 TLS 服务验证可信证书上的回执重放和不受信证书的拒绝。笔记本原生验证在 connector 启动阶段触发内存保护，试验结束时回收了 7 个临时容器。完整原生索引和语义检索恢复仍待具备索引与查询服务的实例。[本机 TLS 与容量记录](evidence/pipeshub-receipt-staged-2026-11-28.json)
