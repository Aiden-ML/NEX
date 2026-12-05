# 数据源采集与远程 OCR

平台编辑者可对已配置的数据源调用 `POST /v1/data/sources/{source_id}/collect`。接口拉取一个原始文件快照，返回 `202`、文档版本和处理任务 ID。随后沿用已有队列、解析、清洗、发布、重试和血缘。完全一致的快照复用最新版本和任务。源读取或校验失败时不创建新版本。

## 绑定采集源

通过数据中台创建数据源并取得源 ID。由部署方在仓库外维护 JSON 数组，通过 `AGENTIC_RAG_SOURCE_COLLECTION_BINDINGS_FILE` 加载。生产 Compose 加载 `deploy/compose/production.yml` 和 `deploy/compose/production.collection.yml`，绑定以只读 secret 挂载。每条绑定必须与平台的租户、源 ID 和源类型一致。API 请求只选择已授权的源 ID。

Web 或企业系统静态导出的配置示例：

```json
{
  "tenant_id": "tenant-id",
  "source_id": "registered-source-id",
  "kind": "enterprise_system",
  "name": "quarterly.csv",
  "http": {
    "url": "https://exports.example.invalid/quarterly.csv",
    "content_type": "text/csv",
    "timeout_seconds": 15,
    "max_bytes": 2097152,
    "enable_conditional_get": true
  }
}
```

`kind` 可为 `web` 或 `enterprise_system`。`http.token` 可配置用于导出接口的 Bearer 令牌。连接不跟随重定向，响应需要与事先指定的类型一致。HTML 快照保留原始字节，解析时去掉脚本、表单和导航等内容，引用可定位到 HTML 源码行。支持静态页面、文件和单 URL 导出。需执行 JavaScript、登录交互或使用供应商专属协议的来源，需要单独适配。

`enable_conditional_get` 默认关闭。可在受信任且支持强 ETag 的 HTTPS 源上启用。首轮完整下载并保存原件，后续用 `If-None-Match` 校验。上游返回 `304` 且响应中的强 ETag 与请求完全一致时，平台重新检查源与文档的权限、最新版本和原件记录。全部通过后复用版本和任务，上游无需再传文件。缺少有效 ETag、绑定发生变化或本地记录已失效时，平台完整下载并按原有规则去重。条件响应无法确认时，平台再发一次无条件请求。[RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8.3)

条件采集状态随 SQLite/PostgreSQL schema 8 迁移持久化，按租户和源隔离。实机覆盖服务重启、内容变更、绑定切换、撤权与删除期间收到 `304`，以及弱 ETag 回退。[HTTP 条件采集实机记录](evidence/http-conditional-collection-2026-11-28.json)

PostgreSQL 绑定使用 `kind: "database"` 和 `postgres` 对象，字段包括 `dsn`、`schema`、`relation`、`columns`、`order_by`。例如把 `columns` 设为 `["period", "net revenue"]`，把 `order_by` 设为 `["period"]`。部署方应授予账号目标关系的 `SELECT`，按需配置行级权限。排序字段必须在输出列内，且在结果中唯一、非空。超时或超过行数、单元格、字节预算时拒绝整批。空结果保留表头，CSV 引用定位到记录行。导出中的公式样式单元格在平台按文本处理。

实测覆盖实际 HTTP 页面、受令牌保护的导出请求、禁止重定向，以及 PostgreSQL 16 只读账号从采集接口到 CSV 行引用。PostgreSQL 越权读取、超量拒绝、空结果和重复快照均已验证。复验由 `scripts/verify_postgres_collection.py` 接收隔离测试库的 `database_url` JSON。[实机记录](evidence/postgres-collection-2026-11-28.json)

## 企业 CSV 分页导出

企业 HTTPS 导出服务可使用固定端点的快照游标协议。配置 `kind: "enterprise_system"`、`http.content_type: "text/csv"` 和 `http.pagination`，例如 `{"cursor_parameter":"cursor","max_pages":16}`。建议将 `name` 的后缀设为 `.zip`。同一分页绑定应关闭 `enable_conditional_get`。

首次请求直接访问配置的 URL。每页响应必须返回同一个 `X-Snapshot-Id`，地址保持固定。存在 `X-Next-Cursor` 时，平台对游标编码后放入配置的查询参数，并在后续请求中发送 `X-Snapshot-Id` 固定上游快照。缺少 `X-Next-Cursor` 表示最后一页。分页默认最多 16 页，上限 32 页。`timeout_seconds` 和 `max_bytes` 约束整个抓取，ZIP 原件另受平台文件大小上限约束。重复游标、快照变化、响应不完整或超限会使整次采集失败。

全部响应到齐后，平台按页将原始 CSV 字节写入同一个 ZIP。归档不保存游标、快照 ID 或认证凭据。同内容复用已有版本和任务。解析要求每页使用相同的表头和列数，引用保留 ZIP 成员名、页序号、记录行号和物理行范围。解析失败保留原件和失败任务，文档不会发布。[分页采集验收](evidence/paginated-collection-2026-11-28.json)

## 定时采集

启用 Compose 的 `scheduled-collection` profile 可以启动独立采集进程。它复用后端镜像、采集绑定、PostgreSQL、Redis 流和原件存储。无须配置 API 签名密钥、模型或向量库。API、Worker 和采集进程需要使用同一版本的镜像，以支持 PostgreSQL schema 9。

配置通过部署方的数据库管理入口完成。将以下 JSON 交给 `python -m agentic_rag.runtime.collection_scheduler set` 的标准输入。CLI 从环境读取数据库地址和绑定文件路径。`actor_id` 使用租户内对该源具备编辑权限的专用账号。新文档的所有者由数据源策略确定。采用受管 PipesHub 时，为数据源所有者配置对应的原生账号绑定。

```json
{
  "tenant_id": "tenant-id",
  "source_id": "registered-source-id",
  "actor_id": "collector-user-id",
  "interval_seconds": 900
}
```

`status` 和 `pause` 只读入 `tenant_id` 和 `source_id`。`status` 返回下次采集时间、最近成功的任务 ID 和安全错误码。`pause` 保留记录，重复操作可安全重试。同一源正在采集时，修改或暂停返回忙，待采集结束后再执行。需要某份采集文档持续保持删除时，先暂停其源或撤销采集账号的权限。`once` 扫描一次到期任务，便于联调。

多个副本以 PostgreSQL 会话锁互斥采集。连接失效时，旧进程无法使用新连接继续写入，待采集项可由其他副本接管。采集成功后从完成时间计算下一次运行。若入库已提交但调度进度未保存，后续会再次采集，一致快照复用已有文档版本和任务。Redis 短时不可用时，已提交的投递记录由现有 Worker 补投。[定时采集实机记录](evidence/collection-scheduler-2026-11-28.json)

## 远程 OCR

API 与 Worker 使用同一套 `AGENTIC_RAG_OCR_URL`、`AGENTIC_RAG_OCR_API_KEY` 配置。端点走 HTTPS，路径选择 OCR 协议。`AGENTIC_RAG_OCR_TIMEOUT_SECONDS` 控制单次独立 OCR 的总期限，默认 60 秒。密钥由部署环境注入。使用获准处理项目数据的端点。

| 路径 | 配置 |
| --- | --- |
| `/v1/ocr` | Mistral 兼容端点。用 `AGENTIC_RAG_OCR_MODEL` 配置模型，默认 `mistral-ocr-latest`。[Mistral OCR API](https://docs.mistral.ai/api/endpoint/ocr) |
| `/v1/tools/ocr` | DeepSeek 兼容端点。官方地址为 `https://api.deepseek.com/v1/tools/ocr`，使用文档识别接口的 `text_recognition` 模式。[DeepSeek OCR API](https://api-docs.deepseek.com/api/ocr/) |

PNG 和 JPEG 送入远程 OCR。含无文本页的 PDF 整份送入 OCR，平台独立核对完整物理页数。对于 Word 和 Excel，平台提取正文、表格和经典图表，按原位置识别支持的内嵌图片。所有识别结果进入现有清洗与脱敏链路。截断、缺页、错误位置和识别失败拒绝发布。[Office 解析范围](office-cleaning.md)

使用 DeepSeek 官方端点实测两页扫描 PDF、独立 PNG、DOCX 嵌入 PNG、XLSX 嵌入 JPEG。四类文件均成功发布到测试索引，识别数字保留，合成邮箱脱敏，原件逐字节保留。引用分别检查物理页号、图像序号、Word 段落和 Excel 单元格锚点。可用 `scripts/verify_remote_ocr.py --url https://api.deepseek.com/v1/tools/ocr` 配合 Pillow 复验，脚本使用合成资料。[实机记录](evidence/deepseek-ocr-2026-11-28.json)
