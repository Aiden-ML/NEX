# 数据中台实现与验收边界

数据中台负责原始数据、解析、清洗、版本、任务与索引发布；业务 Agent 通过业务能力接口取证据。
存储和模型连接沿用现有配置，可连接远程 PostgreSQL、Redis、Qdrant 和 Embedding API。
## 项目基础用法

日常开发可以使用单个 API 进程、SQLite 和内置解析清洗。上传的原件、版本、任务与血缘均可持久保存。工作台按本地 Bearer 模式启动。单独调试 HTTP 接口时，可绑定 `127.0.0.1` 并使用本地 Header 身份模式，请求提供 `X-Tenant-ID` 和 `X-User-ID`。[本地启动](../README.md#本地启动) · [身份配置](api.md#连接与身份)

1. 调用 `POST /v1/data/sources` 注册文件数据源。
2. 调用 `POST /v1/data/documents/file` 上传文件，取得文档版本与任务 ID。
3. 在未配置队列的本地模式下，调用 `POST /v1/data/documents/{version_id}/process`，在 JSON 中提供 `job_id`。成功处理后可查看文档目录、任务状态和血缘。
4. 通过文档接口重建版本或软删除。重建复用原件，软删除保留原件。

SQLite 参考索引支持本地入库与发布。Agent 的 `rag_search` 可使用外部 PipesHub。PostgreSQL、Redis、S3、供应商连接器及生产压测按部署需求补充。项目基础流程可独立使用。[PipesHub 接入](managed-pipeshub.md)

## 已有实现与扩展验收

下表记录已实现的模块和扩展验收范围。日常开发按项目基础流程验证当前改动。

| 阶段 | 交付 | 主要验收 |
| --- | --- | --- |
| 1. 生命周期可靠性 | 原子入库/版本分配、消息交付、任务租约恢复、幂等、删除与发布屏障 | 并发入库、故障回滚、崩溃重领、重复投递、删除后消费与处理中删除 |
| 2. 管理、权限与存储 | 数据目录、状态、重建/删除接口、资源操作授权、远程对象存储 | 同租户资源隔离、操作权限、重启、原件校验与保留/清除规则 |
| 3. 清洗与解析扩展 | 去重、噪声过滤、质量门禁、Data-Juicer 算子、Word/Excel/表格、远程 OCR | 真实资料正反样本、脱敏报告、格式/位置保留、失败和资源边界 |
| 4. 采集与检索贯通 | 企业系统/数据库/Web 接入，PipesHub 发布同步与权限映射 | 上传/采集→解析→清洗→发布→真实 `rag_search`，更新与删除可验证 |
| 5. 企业级验收 | 全链路状态、引用、血缘、审计、恢复及资源证据 | 按相同候选验证失败、未测和权限边界，模型经 API，可连接远程存储 |

阶段 1 已具备原子入库、版本分配、租约恢复、删除保护及 Outbox 补投，
阶段 2 已接通资源授权、远程原件事务、数据目录和版本导航，见后续真实服务验收批次。
清洗已补精确字符占比、显式行规则及持久拒绝报告，Data-Juicer 的固定文本算子已通过独立服务接入。
DOCX/XLSX、结构化 CSV 和同文档原件精确去重已接入。PostgreSQL、自有系统 HTTP 导出和静态 Web 已通过采集验收。配置见 [数据源采集与远程 OCR](source-collection.md)。
文件上传到 PipesHub 检索已实机通过。PostgreSQL 采集、S3 原件、Redis、Data-Juicer 和 PipesHub 的生产组合已通过 Redis 分区恢复验收。远程 OCR 已通过扫描 PDF、独立图片和 Office 内嵌图片实机验收。PostgreSQL 会话、S3 上传和 PipesHub connector 的独立断连恢复，以及 S3 和 Redis 同时中断均已实测。更广的故障组合与部署容量仍待验收。

## 文件处理链

```text
认证文件上传 → 检查数据源归属和大小/类型 → 保存原始 bytes、SHA256、版本、任务
  → 现有 Worker 或处理接口
  → DocumentParser 提取原文及物理页码
  → TextCleaner 逐页清洗/脱敏和质量检查
  → TextChunker 逐页切分
  → 已配置的 IndexPublisher
  → 版本、任务状态与处理血缘
```

`data_platform/parsing.py` 定义 `DocumentParser`、解析结果和默认限制。
`pdf_worker.py` 在单独、限时的 Python 子进程提取 PDF 文本；没有 OCR、LLM 或 Embedding 模型。
`preparation.py` 组合解析、清洗和分块。`service.py` 协调原件、任务和发布。
`api/data_files.py` 单独提供文件接入与状态查询路由。

该链使用轻量成熟解析库 pypdf，不启动完整 PipesHub 解析容器。
PipesHub 已有解析能力，但此前原生 PDF 低内存路径发生 OOM，不能当作已完成的平台文件入口。
文件中台默认使用 SQLite/PostgreSQL 参考索引，也可配置 Qdrant。
受管 PipesHub 模式提供独立的发布器和权限检索路径。配置和验收边界见 [受管 PipesHub 发布与检索](managed-pipeshub.md)。
真实实例已验证原生分块写入、索引完成，以及 `rag_search` 的页码引用、授权、撤权和删除。[实机记录](evidence/pipeshub-managed-e2e-2026-11-28.json)

## 文件范围与资源限制

支持 UTF-8 的 `text/plain`、`text/markdown`、`text/csv`（允许 BOM）、`application/pdf`，
以及 DOCX/XLSX 的标准 OOXML MIME。CSV 现在按记录和列解析，不再作为一段无结构文本。
PDF 页码为原文件中的物理页序。配置远程 OCR 后支持 PNG、JPEG、含无文本页的 PDF 及 Word、Excel 内嵌的 PNG/JPEG。
加密或损坏 PDF 进入失败任务。未配置 OCR 时，PDF 中存在无文本页会拒绝发布并提示页面复核。

| 限制 | 默认值 | 行为 |
| --- | --- | --- |
| 原文件大小 | 8 MiB | 接口流式计数；超过限制返回 413 |
| 提取文本总量 | 2,000,000 字符 | 超限则处理失败 |
| PDF 页数 | 250 | 超限则处理失败 |
| PDF 单流展开量 | 4 MiB | 配置解析库相关解压限制并检查内容流 |
| PDF 子进程等待 | 30 秒 | 超时终止并回收该子进程，任务失败 |

这些是文件、解析输出和等待边界，不是操作系统级内存隔离，也不保证任意恶意 PDF 的最大内存。
文件最多在内存持有限定大小的 bytes；未配置远程原件时使用数据库 BLOB/BYTEA。
远程原件配置、事务和验收见后文。流式对象上传和更强的解析进程资源隔离尚待补齐。
解析失败保留原件和失败任务，错误消息不包含 PDF 内容、口令或解析器原始异常。

默认清洗按页应用已有策略，质量失败即停止该版本发布。
PDF 分块不跨页，metadata 包含 `page_number`、`page_reference_source=pdf_parser`、
`offset_basis=cleaned_page`，字符偏移相对于清洗后的本页文本。
文档 metadata 中的 `parsing` 由处理程序覆盖，含解析器、段数和原件 SHA256；不信任上传者填写的解析声明。
清洗报告与处理血缘同时保留解析来源；原始 bytes 不因清洗被覆盖。

## HTTP 接口

这些接口使用现有认证及租户隔离。部署使用签名 Bearer Token；header 模式仅供本地联调。

| 方法与路径 | 参数/响应 | 行为 |
| --- | --- | --- |
| `POST /v1/data/documents/file` | query：`source_id`、`document_key`、`name`；body：原文件 bytes；`Content-Type`：实际 MIME | 202，返回 `version` 和 `job_id`；不在上传期间解析 |
| `GET /v1/data/documents/{version_id}` | 版本、解析元数据、清洗报告和状态 | 不返回 `cleaned_text` 或原件 bytes |
| `GET /v1/data/documents/{version_id}/lineage` | 此版本的处理血缘列表 | 先验证版本归属 |
| `GET /v1/data/jobs/{job_id}` | 任务状态、重试次数和安全失败原因 | 查询没有状态变更副作用 |
| `POST /v1/data/documents/{version_id}/process` | 既有 JSON：`{"job_id":"..."}` | 执行解析、清洗与发布；配置队列时由现有 Worker 消费 |

文件上传不是 multipart，也不是 base64 JSON。显示名只存为元数据，不作为磁盘路径使用。
未知类型、空文件和 PDF 签名不匹配返回 400，不创建原件或任务；超量文件返回 413。
非法/过长 query 参数返回 422，未认证返回 401，跨租户返回 403，不存在资源返回 404。
通过格式初检的损坏、加密和无文本 PDF 会保留原件，在处理阶段记为失败。
重试继续使用既有接口与上限，不会自动修复需要 OCR 的文件。
上传默认创建新版本。文件接口可传 `?deduplicate=true`，文本接口可在 JSON 中传 `"deduplicate": true`。
平台仅复用同租户、同数据源、同逻辑文档的最新未删除版本。文件名、类型、原件 SHA256 与入库元数据必须相同。
命中会返回已有版本和原处理任务 ID。失败任务可通过既有重试接口恢复。传入 `false` 或省略选项会创建新版本。
远程对象存储在保留或上传新原件前核对既有已提交引用。删除后再次上传会创建新版本。
这项去重比较精确内容，适用于重复上传。重建保留显式新版本语义。

真实 PostgreSQL 16 上，四个独立连接并发提交同一内容，只产生一条原件、版本、任务和入库血缘。
发布后跨连接复用与删除后创建新版本均通过。使用已有镜像，256 MiB 临时容器已移除。
可使用 `scripts/verify_intake_dedup.py` 复验，标准输入为含 `database_url` 的 JSON，目标为隔离测试数据库。

```powershell
curl.exe -X POST "http://localhost:8000/v1/data/documents/file?source_id=<source-id>&document_key=annual-2024&name=annual.pdf" `
  -H "Authorization: Bearer <通过部署密钥提供>" `
  -H "Content-Type: application/pdf" --data-binary "@annual.pdf"
```

## 文件接入批次验证（2026-11-27）

136 项测试通过，全仓 lint 和 108 个 Python 文件格式检查通过。
新增测试使用实际生成的 PDF，覆盖分页、加密、无文本、损坏、超限、超时路径、
原件保留、脱敏、SQLite 重启后重建、认证、跨租户和状态查询。

另用已有巨潮资讯茅台 2024 年年报原文件验证真实资料路径：143 页，3,626,217 字节，
解析出 167,168 字符。认证 ASGI 上传、实际解析、清洗及 SQLite 参考索引发布成功，
生成 200 个分块，第 5 页金额正控制通过，原文件与 SHA256 保持不变。
观测见 [文件接入验证](evidence/data-file-ingestion-2026-11-27.json)。

从仓库根目录复验：

```powershell
uv run --no-sync python scripts/verify_data_file_pipeline.py `
  --pdf <本地年报.pdf> --expected-text "170,899,152,276.34" --expected-page 5
```

脚本创建临时 SQLite 和合成认证身份，使用实际文件与解析代码，不调用模型或启动容器。
输出只含检查、标识和计数；通过退出 0，失败退出 1。临时数据库在关闭连接后清除。
该验证不代表远程索引、PipesHub 知识库同步、部署网络或笔记本内存上限验收。

## 后续优先级

2026-11-28 队列交付修复：`receive()` 每次只重领一条，避免重领整批却只交付首条；
公开 `reclaim_idle()` 继续支持批量。非正超时省略 Redis `BLOCK`，避免 `BLOCK 0` 无限等待。
查询超时待处理消息时由 Redis 先按 IDLE 筛选，避免队首活跃消息挡住后面的超时消息。
12 项队列测试、151 项全量测试、lint 与格式检查通过。
Docker 引擎尚不可用，真实 Redis 验证没有通过声明；此修复不等于 RUNNING 业务任务恢复。
记录见 [队列交付](evidence/data-queue-delivery-2026-11-28.json)。

### 原子入库与版本分配

同一天后续 Docker 恢复后，已完成真实 PostgreSQL 和 Redis 验证，补充此前未运行的验收。
原件、文档版本、初始任务和入库血缘现在在一个短事务中提交。
SQLite 在读取最大版本号前获取写锁；PostgreSQL 在事务内按租户与文档键获取 advisory lock。
分配采用 `max(version)+1`，支持已有版本序列缺口，避免并发重复编号。
入库与重建只读取最新版本的完整记录。历史版本的来源一致性使用存在性查询，远程原件提交也只查询匹配版本是否存在。
更新同 ID 文档只更新可变字段，冲突的新 ID 不再用 `INSERT OR REPLACE` 覆盖已有版本。
文档身份字段不能通过同 ID 更新改变。

事务内不做解析、外部索引或队列 I/O。提交后才投递消息；投递失败保留已提交记录并将任务记为 FAILED。
入库及重建必须自己持有最外层事务，嵌套调用在写入及投递前拒绝，避免只释放 savepoint 就发出消息。
普通存储嵌套事务仍可使用 savepoint；内存参考 store 的读写共享同一把锁，以避免回滚覆盖并发成功写入。

真实 PostgreSQL 使用 4 个连接并发入库与重建 33 个版本，编号连续、ID 唯一，每版本均有任务和血缘。
插入重复主键触发真实数据库错误后，原件、版本、任务、血缘计数均回到故障前，失败入库不占用版本号。
嵌套入库拒绝与冲突时保留旧版本也通过。真实 Redis 通过活跃队首绕过、单次只重领一条、后续待处理消息交付、
ACK 和空队列非阻塞读取检查。此次只复用已有 PostgreSQL/Redis 镜像，两个临时容器已删除，没有拉取或构建镜像。

最终源码及安装 wheel 的 157 项测试通过，111 个 Python 文件格式检查和 lint 通过，源码包/wheel 构建通过。
新增回归还覆盖内存 store 并发注册不被另一事务回滚删除、读隔离、嵌套入库拒绝、嵌套回滚和取消后的锁释放。
完整观测见 [原子入库与真实服务验证](evidence/data-intake-reliability-2026-11-28.json)。

复验脚本为 `scripts/verify_data_intake_reliability.py`，stdin 提供一次性验收服务的
`database_url`、`redis_url` JSON。脚本会创建唯一测试租户和 stream，仅清理这些测试记录，
不启动容器、不调用模型。通过退出 0，失败退出 1，不输出连接凭据。
应使用一次性测试库，不要将生产 DSN 交给该验收程序。

同一脚本还验证 PostgreSQL 会话恢复。主动终止 API 的数据库会话后，第一次就绪探针返回 503，下一次探针通过新会话返回 200。事务或文档 advisory lock 作用域内的断线会中止当前操作，未提交的写入回滚。独立操作可重新连接，失败或结果未知的语句由调用方按原有流程处理。实测同时通过 33 个并发版本及 Redis 交付复验。[会话恢复记录](evidence/postgres-session-recovery-2026-11-28.json)

该批证明原子入库与队列交付边界，不代表已解决业务 RUNNING 租约恢复、重复处理副作用、
提交到投递之间的 outbox 可靠性、删除/发布竞争或整体数据中台生产验收。

### 执行租约与删除保护

2026-11-28 后续实现将处理和删除移入独立 `DocumentLifecycle`，入库服务保留接入、版本分配与编排职责。
任务领取在文档锁和短事务内完成，生成独立 `ExecutionLease`，不改变已有 `ProcessingJob` 字段。
活跃租约拒绝重复执行；过期 RUNNING 任务按重试预算恢复并更换执行令牌。
成功或取消任务再次交付时直接返回。旧解析任务在发布前失去令牌或超过租期，不能继续写索引或覆盖新结果。

`AGENTIC_RAG_PROCESSING_LEASE_SECONDS` 默认 120 秒，必须是有限正数。
当前没有定时续租；解析超过租期会失去发布权，需按实际解析时限配置。
SQLite 用原生文件锁，PostgreSQL 用会话 advisory lock，在远程发布与删除期间持锁，期间不持有 SQL 事务。
短事务可以在锁内独立提交。单连接会在远程操作期间占用该连接的互斥锁；此设计尚未完成高并发容量验收。
SQLite 原生锁的跨进程互斥和进程被终止后的释放已验证；部署必须让进程访问同一数据库与锁目录。
锁目录由适配器按数据库路径派生，运行期间不要主动删除锁文件。

删除先提交 DELETED 墓碑，再清理远程索引。清理失败保留墓碑和可重试删除任务，原始文件继续保留。
发布与删除共用文档锁；解析时删除会取消旧处理，发布时删除会等待发布结束后清理索引。
分块 ID 按租户、版本与序号稳定生成，数据库分块、发布状态、任务结果和血缘在一个短事务内提交。
远程索引仍属于至少一次副作用；索引写入后、数据库提交前崩溃，可能短暂存在未完成状态对应的索引记录。
恢复会替换该版本的索引切片。这不是跨数据库和向量库的分布式事务，也不保证任意网络分区下的外部写入隔离。

Worker 遇到忙租约或失去执行权时保留 Redis pending；重试投递失败且未确认终态时也不 ACK。
只有成功、取消、耗尽重试预算的持久失败，或已成功安排重试的消息可以 ACK。
处理和删除任务按 `operation` 分派，错误状态与日志仅记录安全摘要和异常类型。

新增管理接口沿用 Bearer 身份与租户隔离：

| 接口 | 行为 | 成功响应 |
| --- | --- | --- |
| `POST /v1/data/documents/{version_id}/rebuild` | 从保留原件创建新版本和处理任务，包括显式重建已删除版本 | 202，`version` 与 `job_id` |
| `DELETE /v1/data/documents/{version_id}` | 墓碑、清理索引并保留原件 | 204，无响应体 |

上述接口不需要请求体。缺少认证返回 401，跨租户返回 403，不存在返回 404。
处理接口遇到忙租约、过期执行令牌或耗尽恢复预算返回 409。
重复删除可再次执行安全清理，但会创建新的删除任务；重建每次创建新版本，不提供请求幂等键。
删除清理失败时使用现有血缘/任务查询定位删除任务，再调用 `POST /v1/data/jobs/{job_id}/retry`。
有队列时由 Worker 执行该删除任务；无队列时可再次调用 DELETE 执行清理。

```powershell
curl.exe -X POST "http://localhost:8000/v1/data/documents/<version_id>/rebuild" `
  -H "Authorization: Bearer <通过部署密钥提供>"
```

该批 219 项测试通过，117 个 Python 文件的 lint/格式检查和源码包/wheel 构建通过。
真实 PostgreSQL/Redis/Qdrant 与已配置的 Cloudflare 1024 维远程 Embedding 通过 7 项检查：
v1→v2 保留已有任务、活跃执行不误 ACK、过期恢复并 ACK、成功消息重复交付不增添分块、
删除后旧消息不能重新发布、两个 PG 连接中旧执行者失权，以及解析期间删除取消处理。
首次临时 Qdrant 的 64 MiB 存储配置出现 HTTP 500，调至 256 MiB 后完成验证。
这不是笔记本资源容量上限测试。仅复用现有镜像，三个临时容器均已删除。
详细记录见 [生命周期验收](evidence/data-lifecycle-2026-11-28.json)。

复验程序为 `scripts/verify_data_lifecycle.py`。stdin JSON 包含一次性测试服务的
`database_url`、`redis_url`、`qdrant_url` 与 `embedding`（`endpoint`、`model`、`dimension`、`api_key`）。
程序使用合成文本和唯一租户/stream/collection，验证后清理自身记录，不输出密钥。
程序会恢复测试库的 v1 布局验证迁移，仅允许用于隔离的一次性测试库。
远程 Embedding 会调用配置的 API；此程序不启动容器、不下载本地模型。

### Outbox 可靠投递

启用 `AGENTIC_RAG_QUEUE_URL` 时，入库、重建和失败任务重试将处理任务与 `OutboxMessage`
保存在同一个数据库事务中。新删除任务也在提交墓碑前记录投递意图，使删除过程中断可以恢复。
没有配置队列时继续使用手动处理模式，不产生待投递意图。

`OutboxRelay` 独立负责投递，数据库适配器只负责保存和扫描意图。
SQLite 与 PostgreSQL 共用 SQL 映射；PostgreSQL schema 3 增量创建 `processing_outbox`，
保留已有任务和租约。每个任务执行 attempt 只有一个意图，身份字段不可修改。
意图与任务共享事务连接，保存意图失败时，原件、版本、任务和血缘一起回滚。

提交后先尝试投递，Worker 每次消费前再扫描最多 32 条到期意图。
扫描跨租户，仅供受信任 Worker 调用，没有全局 HTTP 投递入口。
多个 Worker 在文档锁内重新读取状态，正常并发投递只会有一个发送者。
Redis 接受消息后才标记 DELIVERED。此时进程终止可能导致重复发送，处理租约和终态幂等负责消化重复消息。
DELIVERED 仅表示队列已接受消息，不表示文档处理成功。

Redis 投递失败会保留 PENDING，按 2、4、8、16、32、60 秒退避，之后最多 60 秒。
传输失败次数与业务任务 attempt 分开计数，不消耗解析/发布重试预算。
一次补投批次遇到运输失败即停止，避免将网络超时乘以整批条数。
默认 Redis 客户端连接超时为 5 秒，socket 超时为 30 秒，不在客户端内部自动重试；
注入自定义客户端时，其网络期限由调用方负责。消费者组延迟到消费时初始化。
常驻 Worker 遇到 Redis 连接中断或超时后等待 1 秒重试，保留同一 Worker 实例。
数据库连接失败等其他错误继续交由进程监督器恢复。此行为与待投递记录的持久化分别验证。

与此前行为相比，已提交入库不会因 Redis 投递失败返回上传失败；HTTP 仍返回 202 和任务 ID，
任务保持 QUEUED，可查询自动补投状态。失败任务重试也在持久化新的 attempt 和意图后返回，
Worker 因此可以 ACK 旧消息，即使新消息尚未进入 Redis。
处理已删除文档、过时 attempt 或终态任务的待投递意图会取消，不再重新发布内容。

`GET /v1/data/jobs/{job_id}/delivery` 返回 `{"delivery": ...}`，展示最近记录的
投递状态、运输次数、下次可投时间、接受时间和安全错误摘要，不返回执行令牌或原始文件。
手动任务返回 `{"delivery": null}`。缺少认证为 401，跨租户为 403，不存在的任务为 404。
租约恢复可能沿用上一次队列消息，返回记录中的 `job_attempt` 表示该消息最初对应的 attempt。
查询没有补投副作用。前端删除接口的 CORS 预检已允许 DELETE。
就绪检查仍将 Redis 不可用判为 503；部署入口若根据 readiness 拒绝流量，仍可能暂停接收请求。

`POST /v1/data/jobs/{job_id}/delivery` 可恢复缺少投递记录的历史任务。调用者须有文档编辑权限，任务须处于 `queued`、对应草稿且操作为 `process_document`。启用队列后，接口以 202 返回已提交的投递意图，由 Worker 交付。重复请求沿用同一执行次数的意图及退避时间。首次补建会写入请求者和执行次数的血缘。无队列、已处理或已删除任务返回 400。

数据源管理员可调用 `GET /v1/data/sources/{source_id}/delivery-backlog` 查看其可读文档的 Outbox 投递积压。返回 `pending`、`ready`、`retrying`、最早创建时间和最近的可投时间。统计当前执行次数仍可重放的记录，退避中的记录计入 `pending`，到期后同时计入 `ready`。真实 PostgreSQL 和 Redis 验收覆盖了只读用户拒绝、私有文档的授权范围、退避计数及 Worker 完成后积压归零。[积压接口验收](evidence/outbox-backlog-2026-11-28.json)

```powershell
curl.exe "http://localhost:8000/v1/data/jobs/<job_id>/delivery" `
  -H "Authorization: Bearer <通过部署密钥提供>"
```

本批源码与安装 wheel 的 282 项测试通过，124 个 Python 文件的 lint/格式检查、源码包/wheel 构建、
生产 Compose 配置解析通过。验证包含意图保存失败的真实 SQLite 回滚、提交后中断恢复、
重复消息、并发补投、运输退避、删除中断，以及认证接口的待投递状态检查。
构建和检查记录见 [Outbox 验收](evidence/data-outbox-2026-11-28.json)。

真实 PostgreSQL/Redis 验收包含 schema 2→3 保留任务与租约、强制终止已提交但未发送的子进程后补投、
Redis 已接受但数据库标记回滚后重复消费、两个连接并行只发送一次，以及数据库意图写入失败整体回滚。
受控 enqueue 异常单独验证退避；另外将隔离 Redis 服务实际暂停 500 ms，使用 100 ms socket 期限触发真实超时，
同一个常驻 Worker 在服务恢复后自动完成处理和 ACK，未重启 Worker。
验收最后清理测试 schema/stream，再通过原有 33 个并发版本和 Redis 消息回归。
两个临时容器已删除，没有拉取或构建镜像。本批不调用模型，索引使用实际 PostgreSQL 参考索引。

`scripts/verify_data_outbox.py` 从 stdin 接收一次性服务的 `database_url` 与 `redis_url` JSON，
通过退出 0，失败退出 1，输出仅含检查与计数。脚本拒绝非空 PostgreSQL 测试库，并清理自建 schema 和 stream。
该脚本会暂停整个测试 Redis 服务，两个地址都必须指向隔离的一次性服务；不要用于共享或生产服务。

补投依赖已提交的数据库意图、可恢复的数据库以及最终恢复的 Redis/Worker。没有意图的历史 `QUEUED` 草稿可按任务补建，旧 `FAILED` 任务沿用显式重试。数据库和 Redis 各自的持久化及备份恢复仍是部署前提。

真实 PostgreSQL 和 Redis 已验证历史草稿由编辑权限发起补投。只读用户请求被拒绝。重复请求只生成一条意图和一条血缘，Worker 用原执行次数处理并 ACK。验收同时复跑了 schema 迁移、崩溃恢复、重复交付和 Redis 短暂停服。[历史任务补投验收](evidence/legacy-outbox-recovery-2026-11-28.json)

### Redis 队列历史保留

默认 `AGENTIC_RAG_QUEUE_DELETE_AFTER_ACK=false`。使用专用 Redis Stream 和单一消费组的部署，可将其设为 `true`，让 Worker 原子确认并移除成功 ACK 的消息。每个 Worker 使用独立的 consumer 名称。Redis 账号需具备 `EVAL`、`EXISTS`、`XINFO`、`XPENDING`、`XACK`、`XDEL` 和正常收发操作权限。

开启后，已有多个消费组的流仍保留消息供其他组消费。待处理消息和已被另一 consumer 接管的消息由其当前拥有者继续处理。上线前的历史记录按部署的既有保留规则管理，Outbox 投递审计保存在数据库。Redis 7.4 实测覆盖默认保留、接管后旧 consumer 的 ACK、共享消费组、连续 128 条独占流确认清理，以及生产 Worker 启用配置后的自动清理。[Redis 保留验收](evidence/redis-history-retention-2026-11-28.json)
本批不保证跨数据库和向量库的事务一致性，不代表完整数据中台企业级验收完成。

### 投递审计归档

运行 `python scripts/export_data_outbox_audit.py`，通过 stdin 提供一行 JSON，字段为 `tenant_id`、`output_path`，以及 `database_url` 或 `database_path` 二者之一。可选 `batch_size` 控制每次读取的行数，`max_data_bytes` 限制两个数据条目的总字节数。使用只读数据库凭据和已有的受限目录。输出路径必须为新文件，文件系统需支持硬链接。

导出按租户从同一个数据库快照读取在线投递表、已部署的归档投递表和 `lineage_events`。PostgreSQL 的导出账号须拥有相应表的 `SELECT` 权限。ZIP 内有两份 NDJSON 及 `manifest.json`。脚本写出并复核行数、字节数和 SHA256 后才发布归档文件，命令输出只包含结果和计数。[审计导出实机记录](evidence/outbox-audit-export-2026-11-28.json)

### 迁移历史投递记录

`python scripts/archive_data_outbox.py` 接收一行 JSON，包含 `tenant_id`、带时区的截止时间 `before`、`database_url` 或 `database_path`，以及可选的 `limit`。默认预览一批，输出符合条件的数量。确认范围后，在 JSON 中设定 `apply: true` 执行迁移。每批默认 32 条，最多 256 条。运行前将 API 和 Worker 升级到支持 SQLite schema 9 或 PostgreSQL schema 10 的版本。

迁移只适用于截止时间之前已投递、任务已终结、且有更新投递记录的历史尝试。处于待投递或投递取消状态的记录、任务仍有租约或可重试的记录，以及每个任务最近一条投递继续留在在线表。迁移逐条复制原记录并在同一事务内移出在线表，已归档 ID 仍可查询，Redis 流和血缘保持原样。批次若中途报错，可用同一截止时间继续执行。归档表与在线表使用同一个数据库，保留期限及后续清理由部署方决定。[历史投递迁移验收](evidence/outbox-retention-2026-11-28.json)

### 数据源与文档的资源权限

数据中台在租户边界内增加默认拒绝的资源授权。每个新数据源以创建者为 owner；
新文档的 owner 固定为数据源 owner，避免编辑者上传后保留不可撤销的个人所有权。
文档策略绑定逻辑 `document_key` 与所属数据源，对所有版本生效，不能通过换数据源复用文档键改变权限。
普通用户只能看到可读数据源，并按文档策略访问版本、任务、血缘及投递状态。

| 角色 | 允许的操作 |
| --- | --- |
| reader | 读取已授权资源及其文档、任务、血缘、投递状态 |
| editor | reader 能力，以及接入、处理、重建、重试和删除；新文件接入还需要数据源 editor |
| manager | editor 能力，以及查看和修改显式授权、文档继承规则 |

owner 始终持有 manager 权限，不能通过 grant API 改写或删除 owner。
文档默认动态继承数据源授权；关闭继承可收紧权限，但 owner 保留访问权。
显式文档授权与继承授权取较高权限，删除显式授权不等于取消继承。
只有文档 editor 的用户可以从保留原件重建该文档，不能借此向未授权数据源添加其他文件。

授权在业务操作入口检查，入库事务内再次核对；用户同步处理文档时，发布前再检查当前权限。
解析期间撤销编辑权可以阻止该用户继续发布。已经开始的远程索引调用仍可能完成，本批不宣称即时撤回外部写入。
已获授权并入队的任务由内部 Worker 身份执行，撤销提交者授权不自动取消已接受的任务；用户撤权后不能读取结果。
Worker 使用服务器内部 `Principal.is_system` 标记，仍受租户隔离约束。
Bearer 解析和本地请求头都不能设置该标记；签发器拒绝给内部身份签发用户 Token，`worker:` 用户名前缀也没有特权。

权限与审计存储为独立 SQL mixin。PostgreSQL schema 4 增量创建策略、授权与权限审计表；
SQLite 用原子迁移与 `user_version=4` 标记。已有原件、版本、任务、租约和 Outbox 保留。
新资源及其初始权限共同提交；授权变更、撤销、继承调整与审计共同提交，审计写入失败会回滚变更。
审计只记录资源/主体/操作者标识、动作、角色和时间，不包含原文、Token 或存储凭据；应用没有修改或删除审计的接口。

接口均要求现有 Bearer 身份；读取权限清单和审计、变更授权都要求 manager：

| 接口 | 参数/结果 |
| --- | --- |
| `GET /v1/data/sources/{source_id}/permissions` | 返回 policy、grants 与最近 100 条 audit |
| `GET /v1/data/documents/{version_id}/permissions` | 返回该逻辑文档共享的权限和审计 |
| `PUT /v1/data/{sources或documents}/{id}/permissions/{user_id}` | 请求体 `{"role":"reader"}`，角色也可为 editor、manager；成功 204 |
| `DELETE /v1/data/{sources或documents}/{id}/permissions/{user_id}` | 撤销显式授权；成功 204 |
| `PATCH /v1/data/documents/{version_id}/permissions` | 请求体 `{"inherit_from_source":false}`；成功 204 |

缺少认证返回 401，无权限或跨租户返回 403，不存在返回 404；非法角色、额外 owner 字段或非布尔继承字段返回 422。
部署 CORS 已允许这些 PUT/PATCH/DELETE 请求。以下示例只授予一个数据源的只读权限：

```powershell
curl.exe -X PUT "http://localhost:8000/v1/data/sources/<source_id>/permissions/<user_id>" `
  -H "Authorization: Bearer <通过部署密钥提供>" -H "Content-Type: application/json" `
  --data '{"role":"reader"}'
```

#### 旧资源初始化

没有策略的旧资源默认拒绝，不能在 HTTP 请求中认领。操作员通过 `scripts/bootstrap_data_access.py`
从 stdin 提供本地私密 JSON：`database_url` 或 `database_path` 二选一，以及 `tenant_id`、`source_id`、
`owner_id`、`operator_id` 和明确的 `document_keys` 列表。默认 `apply:false` 仅规划策略变更；
确认同一配置后设置 `apply:true`，初始化缺少的权限并记录真实 operator 与所选 owner。
建立数据库连接可能初始化或升级表结构，dry-run 不变更资源权限。
脚本只作用于所选资源，不替换已有 owner；不同来源或不完整的文档选择会拒绝。
数据库操作权限是该离线工具的信任边界，不能把它封装为公开 HTTP 认领入口。

### 远程原件存储

`ObjectStore`、`S3ObjectStore` 和内存参考实现已独立封装，按租户及原件 ID 生成哈希路径，
校验真实字节的 SHA256，并对读取大小和 SDK 网络期限设限。SDK 配置不加载本地模型，凭据不进入 repr 或错误正文。
配置远程存储后，业务入库将原件放入对象服务，数据库仅保留空字节元数据和上传台账。
Worker 从该服务读取原件，并按台账限制大小、检查长度及 SHA256 后解析。
未配置时保留数据库内联原件；旧内联原件在启用远程模式后仍可读取。
已存在远程引用但未配置对应服务时会失败，不回退到空字节。

#### 配置与身份

API 和 Worker 必须使用相同配置。`.env.example` 和生产 Compose 已包含：

| 配置 | 作用 |
| --- | --- |
| `AGENTIC_RAG_ORIGINAL_S3_ENDPOINT` | 外部或内网 S3 API 地址，HTTPS 校验证书 |
| `AGENTIC_RAG_ORIGINAL_S3_BUCKET` | 操作员预先创建的 bucket |
| `AGENTIC_RAG_ORIGINAL_S3_REGION` | 服务签名使用的 region |
| `AGENTIC_RAG_ORIGINAL_S3_ACCESS_KEY_ID`、`AGENTIC_RAG_ORIGINAL_S3_SECRET_ACCESS_KEY` | 从部署密钥注入，不提交配置值 |
| `AGENTIC_RAG_ORIGINAL_S3_STORE_ID` | 持久逻辑服务标识，默认 `s3` |
| `AGENTIC_RAG_ORIGINAL_S3_PREFIX` | 专用键前缀，默认 `agentic-rag/originals` |
| `AGENTIC_RAG_ORIGINAL_GRACE_SECONDS` | 未提交上传的回收宽限，默认 3600 秒 |
| `AGENTIC_RAG_ORIGINAL_RECHECK_SECONDS` | 清理墓碑的复查周期，默认 86400 秒 |

前五项同时提供；只填部分配置将拒绝启动。宽限与复查周期必须为有限正数。
`STORE_ID`、前缀与已有引用绑定；更换 endpoint 或 bucket 时，操作员必须确认同一服务的数据已迁移，
不能将同一标识指向无关服务。当前没有跨 bucket 迁移工具。
应用启动先执行条件写探测，通过后才创建数据库/队列依赖；失败释放自建 SDK 连接。
工厂注入的测试后端由调用方关闭，应用拥有的后端随 lifespan 关闭。

#### 上传与恢复

`OriginalRepository` 管理原件传输，独立于解析、清洗和索引发布。上传流程为：

1. 在短事务内复查编辑权限，写入 `PENDING` 台账。
2. 在 SQL 事务外上传原件；文档 guard 持续保护该上传，连接/进程终止会释放 guard。
3. 在一个事务内保存原件元数据、版本、任务、Outbox、血缘，并把台账改为 `COMMITTED`。
4. 提交后才确认接入成功和投递任务。上传期间撤权会阻止第 3 步，留下可回收台账。

SQLite 与 PostgreSQL schema 5 增量建立 `original_uploads` 和到期索引，保留已有业务表及字节。
后端不会在远程 PUT/GET/DELETE 期间保持 SQL 事务。
这不是对象服务与数据库之间的分布式事务。最终目录提交前中断的上传没有被接受，客户端需要重新提交原文件。
对象服务错误返回安全 503，并提供不透明 `upload_id`；未返回错误原文或凭据。
其他事务错误按现有接口规则处理，不保证所有故障响应都带上传标识。

`GET /v1/data/uploads/{raw_object_id}` 只允许所属数据源 manager 查看上传状态，
不返回对象键或原文字节；跨租户与不存在的台账都返回 404，非 manager 返回 403。
重建复用已提交原件；软删除文档保留原件，不触发原件物理删除。

每轮 Worker 处理前检查少量到期 `PENDING`/`RETIRED` 台账。回收先在文档 guard 下复查所有原件/版本引用，
再持久化 `RETIRED` 删除意图，随后在事务外删除对象。任何引用或查询错误都不能授权删除。
删除失败保留安全错误类型并延迟 60 秒；成功记录 `cleaned_at`，但不移除墓碑，按复查周期再次删除迟到的 PUT。
`COMMITTED` 不进入回收，也不能转为其他状态。回收依赖 Worker、数据库和对象服务最终恢复；
不能保证永久分区下的即时清理，当前未提供手动原件硬删除或墓碑保留期裁剪。

真实 Garage 2.3.0 测试发现条件写被静默忽略，冲突测试写入覆盖了合成测试对象。
该服务不能按当前不可变原件要求直接接入。`verify_conditional_writes()` 已在首次原件 PUT 前自动执行：
只写随机合成 probe，必须观察到第二次条件写返回 412、原字节不变且 probe 清理成功，才允许写原件。
不支持的服务抛出安全 `ObjectStoreUnsupportedError`，不会创建真实原件键。
门禁失败会缓存并释放自建 SDK 连接，恢复后须重新创建适配器；注入的客户端由调用方管理。
这是一项服务兼容性实测，不构成任意网络故障下存储服务正确性的证明。
S3 兼容不等于支持所有原子写入语义，其他服务也需要相同实测。
Garage 验收仅复用已有镜像并使用一次性服务；该验证不代表笔记本容量或多副本存储验收。

前一批真实 PostgreSQL/Redis 权限验收通过 90 项 HTTP 断言，覆盖同租户资源隔离、伪造内部身份拒绝、
只读/编辑/管理分工、显式文档授权、继承关闭与撤权在重启后生效、旧资源显式初始化，
以及真实数据库 CHECK 错误使授权和审计一起回滚。原 Outbox 和 33 个并发版本回归也通过。
完整记录见 [资源权限验收](evidence/data-access-2026-11-28.json)。
该批源码和安装 wheel 的 417 项测试通过，139 个 Python 文件的 lint/格式检查、源码包和 wheel 构建通过。
依赖兼容性检查通过，`filelock` 范围已与 Fast Agent 的 4.2.11 要求对齐。
Garage 上的原件存储验收仍为未通过；补门禁后另实测确认服务被安全拒绝、真实原件键没有创建。
负向记录见 [对象存储兼容性](evidence/object-storage-compatibility-2026-11-28.json)，不能把拒绝验证当作远程入库完成。

原件适配器复验脚本 `scripts/verify_object_storage.py` 从 stdin 接收 endpoint、bucket、access_key_id、
secret_access_key、region。只允许使用独立测试 bucket；成功退出 0，不兼容或失败退出 1，输出不包含凭据。
该脚本只验证存储端口，不操作入库事务。Garage 临时配置参考其
[官方单节点说明](https://github.com/deuxfleurs-org/garage/blob/main-v2/doc/book/quick-start/_index.md)，本次仅作隔离测试。

#### 远程原件验收

本批使用官方固定版 [SeaweedFS 4.55](https://github.com/seaweedfs/seaweedfs/releases/tag/4.55)
原生 Windows 程序，通过实际 S3 条件写门禁的 10 项检查。
同一进程配合真实 PostgreSQL 16、Redis 7.4，验证认证文件上传、数据库空字节元数据、
Worker 远程读取与解析清洗、真实 SQL 索引发布、重启后原件复用重建和软删除保留原件。
另外用真实数据库 CHECK 触发上传后目录回滚，用子进程 `os._exit` 验证 PUT 后崩溃，
检查持久待处理台账、实际孤儿删除及迟到 PUT 的重复清理。API 共通过 18 项 HTTP 断言。
HTTP 使用真实 ASGI 应用和认证；本批没有验证公网 TCP、代理或 TLS 链路。

`scripts/verify_remote_originals.py` 从 stdin 接收 `database_url`、`redis_url` 及上述五项 S3 参数，
地址必须指向空的一次性 PostgreSQL、隔离 Redis 和预建的未启用版本管理的专用测试 bucket。
脚本创建随机 schema、stream、对象前缀，在失败时也定向清理；不删除 bucket 或创建服务。
`scripts/remote_original_faults.py` 仅承担故障注入和受限子进程边界，凭据走 stdin，日志不输出提供方原文。
GC 使用显式未来时间验证宽限与复查路径，未等待真实一天，也未模拟主机断电或任意网络分区。

本批源码及安装 wheel 的 498 项测试通过，149 个 Python 文件的 lint/格式、构建、
195 项已安装依赖兼容性、部署 Compose 配置及已配置密钥排除检查通过。
同一临时 PostgreSQL/Redis 上的资源权限、Outbox 和 33 个并发版本回归均通过。
S3 进程有 Windows Job 256 MiB 提交内存上限，最终批次峰值提交内存为 186839040 bytes（约 178 MiB）；
这不是进程 RSS、整个后端峰值或生产负载验收。PostgreSQL/Redis 分别限制为 256/64 MiB。
本批不调用模型 API、不加载模型，不拉取或构建镜像；两个测试容器和原生进程已清理。
完整证据见 [远程原件验收](evidence/remote-originals-2026-11-28.json)。

索引使用实际 PostgreSQL 参考索引。本批通过不代表 PipesHub 发布/`rag_search` 权限同步、
真实远端服务器网络、生产吞吐、备份恢复、存储多副本或完整数据中台验收通过。

### 数据目录与版本导航

`DataCatalog` 只读取授权文档的元数据投影，不读取原件/清洗正文，不返回上传者任意 metadata、
完整清洗报告或对象键。目录每个逻辑文档只返回最新版本；最新版本删除后保留墓碑，
按 `published` 筛选不会退回旧的已发布版本。重建、删除和任务操作沿用已有接口。

| 接口 | 参数与结果 |
| --- | --- |
| `GET /v1/data/documents` | 可选 `source_id`、`status`、`job_status`、`query`、`after_key`、`limit`；返回 `items`、`next_after_key` |
| `GET /v1/data/documents/{version_id}/versions` | 可选 `before_version`、`limit`；返回倒序修订 `items`、`next_before_version`，包括已删除版本 |

单页默认 50、最多 100 项。`query` 是区分大小写的字面子串，匹配最新版本名称或文档键；
`%`、`_` 不作通配符。目录按文档键的二进制顺序升序，使用上一页的 `next_after_key` 继续；
历史按版本号降序，使用上一页的 `next_before_version` 继续。没有下一页时游标为 null。
这是实时 keyset 分页，不提供跨请求快照，也不返回全租户计数。

SQL 在 `LIMIT` 前检查同一租户内的文档 owner、直接授权和动态数据源继承，缺少策略默认拒绝。
显式文档只读授权允许用户导航该文档，不要求同时浏览父数据源；筛选未授权数据源不会授予权限。
目录响应的游标来自已返回的可读项，无权项不占页容量；隐藏、跨租户或不存在的历史入口均返回 404。
原有单版本读取接口的行为保持不变。目录项含版本状态、最新任务状态、原件摘要/长度/存储类型和质量状态；
详细错误、清洗报告、血缘和投递状态仍通过各自的授权接口查看。

内存参考实现沿用 `ResourceAccessControl` 判定；SQLite/PostgreSQL 在单条查询中完成权限和元数据投影。
SQL 仅提取清洗报告的状态标量，原件只计算长度或读取远程台账长度。
schema 6 原子建立目录筛选与任务查找索引，保留 schema 5 的原件、版本、任务和权限。

### 清洗规则与拒绝证据

默认清洗策略升级为 `standard-text-v2`。`redacted_chars` 记录实际替换字符长度，PII 规则的
`finding.count` 保留匹配次数；门禁用被替换字符数与初始输入字符数比较，修复旧版把匹配次数当字符数的问题。
旧版报告保留原策略版本。已有合法脱敏标记保持不变；源文件不能通过伪造带手机号/身份证号的标记逃过脱敏。
宽泛自定义规则只能作用于合法标记之间的文本，不能因跨过标记而跳过周围文本。

`CleaningPolicy` 由可信 Worker/服务构造，不接受文件 metadata 覆盖。以下选项默认关闭，
保留财务报表中的重复金额、空白和分隔符含义；可以通过现有 `cleaner` 注入端口显式选择：

| 选项 | 行为 |
| --- | --- |
| `deduplicate_lines` | 每个解析段内按完整行精确去重，不做相似度或跨文档去重 |
| `remove_blank_lines` | 移除空白行 |
| `remove_punctuation_lines` | 移除仅由 Unicode 标点构成的行，不把金额、数值、符号和币种推断成噪声 |
| `max_duplicate_line_ratio` | 在规则输入上计算重复行 / 非空行，超限拒绝，默认不设阈值 |
| `max_noise_line_ratio` | 在规则输入上计算空白/纯标点行 / 全部行，超限拒绝，默认不设阈值 |

行规则先于 PII 替换，避免不同敏感值变成同一占位符后误判重复。开关、长度、有限比例、
自定义规则数量/标识和正则语法在构造时校验。策略仍保留 Unicode、空白、控制字符、PII 和最小内容门禁。
自定义规则只允许可信部署配置；本批没有提供用户提交任意正则的接口或正则执行时限沙箱。

清洗拒绝会持久化安全报告，记录失败段/物理页、规则与计数，不保存部分清洗正文或敏感匹配值。
`cleaning_rejected` 血缘、版本报告和任务最终失败在现有租约 fencing 事务中提交；
报告/血缘写入失败会回滚这次最终提交，保留可恢复执行状态。
过期执行不能覆盖新执行，删除墓碑与先前已发布结果保留原报告；默认质量门禁拒绝的内容不会进入索引。

本批源码与安装 wheel 的 547 项测试、158 个 Python 文件的 lint/格式和构建检查通过。
真实 PostgreSQL/Redis 验证包含 15 项 HTTP 断言、权限先于分页、二进制排序、重启撤权、
旧版本不复活、真实 Worker 拒绝且不索引敏感内容，以及真实 CHECK 使报告/血缘/任务最终提交一起回滚。
同一临时服务上的权限、Outbox 和 33 个并发版本回归均通过。真实 143 页茅台年报仍通过
认证上传、解析、清洗、200 分块和第 5 页金额引用验证，原件 SHA256 不变。
见 [目录与清洗验收](evidence/catalog-cleaning-2026-11-28.json)。

本批复用已有 PostgreSQL/Redis 镜像，未调用模型，临时容器已清理。
索引仍为实际 SQL 参考索引；没有把本批结果视作 PipesHub 发布/业务检索、跨文档去重或 Data-Juicer 真实集成通过。

PipesHub 上游知识库/上传/reader 授权客户端现已通过真实双账号验证，
包含授权前拒绝、授权后可读、撤权后拒绝及定向删除。
受管发布器已接入本地 `IndexPublisher`、持久台账和权限检索。平台授权由本地目录统一检查，原生 KB 保持所有者私有。真实索引与引用验收范围见 [受管 PipesHub 发布与检索](managed-pipeshub.md)。

1. 数据库投递及血缘支持按租户导出快照。符合条件的旧投递可按显式截止时间迁入归档表，保留期限和清理规则由部署方决定。Redis 专用消费流可在 ACK 后清理，数据源积压按文档权限可见。
2. 回执丢失后已验证用同一原生记录补存 `submitted` 回执。完整索引与语义检索恢复、更广的依赖中断组合仍待验收。
3. Web 和企业 HTTP 导出源已支持强 ETag 条件采集。已注册的 HTTP 和 PostgreSQL 数据源可启用定时采集。企业 CSV 支持固定端点上的快照游标分页，专用供应商协议仍待适配。远端 PipesHub 实例就绪后验证笔记本容量。[采集配置与实测](source-collection.md)

### 生产组合与 Redis 分区验收

使用生产配置启动独立 API 和 Worker 进程。通过只读 PostgreSQL 账号采集固定关系，应用将 CSV 原件存入 SeaweedFS S3。测试切断 API 和 Worker 到 Redis 的 TCP 连接，确认任务与待投递记录已持久化，草稿无检索结果。恢复连接后，同一个 Worker 自动补投，经真实 Data-Juicer 清洗后发布到 PipesHub，约 60 秒内完成原生索引和本地发布。检索返回原始 CSV 行号。重复采集、授权、撤权、删除后停止检索及保留原件均通过。[组合验收记录](evidence/data-production-combined-2026-11-28.json)

用 `scripts/verify_data_production.py` 复验。通过 stdin 提供隔离测试 PostgreSQL 的 `database_url`、仅用于测试的本地 Redis `redis_url`、空 S3 桶的 `s3_endpoint`、`s3_bucket`、`s3_region`、`s3_access_key_id`、`s3_secret_access_key`、清洗服务的 `cleaning_url` 和 `cleaning_token`、PipesHub 的 `api_url`、`connector_url`、`owner_token`、`upstream_user_id`。PipesHub 测试实例需启用分块写入并配置远程 Embedding。验收结束后销毁测试库、Redis 和对象存储桶。

本次复用 Docker 镜像，全部 11 个临时容器已清理。所有 10 个服务容器同时运行时，Docker 采样合计最高约 4.29 GiB，测试期间 Windows 可用物理内存最低约 305 MiB。容器采样范围包含 PipesHub 和中台的 PostgreSQL、Redis，API、Worker、Data-Juicer 和 SeaweedFS 作为 Windows 进程运行。该次验收覆盖单份采集快照，笔记本部署仍需按外置依赖拓扑实测负载。生产 Compose 的基础配置与两个叠加配置已联合通过配置检查。

后续在相同笔记本执行 PipesHub connector 独立断连验收时，整机可用物理内存有一次读数为 40 MiB。该读数包含当时所有主机负载。笔记本部署按外置 PipesHub 和存储的拓扑验收。[断连验收记录](evidence/pipeshub-connector-outage-2026-11-28.json)

### 笔记本容量验收入口

外置测试依赖就绪后，使用同一组 stdin 配置运行 `python scripts/verify_data_production.py --capacity-profile`。该模式直连配置中的 Redis、PostgreSQL、S3、Data-Juicer 和 PipesHub。采集发布完成后，以 3 路并发发送 12 个授权检索请求，逐条验证原始 CSV 行引用，记录中位延迟、最大延迟及失败计数。还记录本机 API 和 Worker 各自的当前常驻内存和自启动以来的峰值。Windows 采样实际 Python 子进程的工作集，Linux 读取 `VmRSS` 和 `VmHWM`。[Windows 工作集口径](https://learn.microsoft.com/en-us/windows/win32/psapi/process-memory-usage-information)

本机已用真实 PostgreSQL、Redis 和一项 SQL 索引任务验证进程采样及回收。API 峰值常驻内存约 141 MiB，Worker 约 138 MiB。远端 PipesHub 的并发检索容量仍待实测。[进程实测记录](evidence/local-api-worker-memory-2026-11-28.json)

### S3 原件连接中断恢复

单独中断 SeaweedFS 的 TCP 连接时，上传返回 503，仅保留待核查的上传预留记录。恢复连接后，同一个 API 实例重新上传并获得第 1 版。Worker 正常消费，远端原件逐字节核对通过。[S3 连接中断验收](evidence/s3-partition-2026-11-28.json)

`scripts/verify_remote_originals.py --network-partition` 还实测了应用与 S3、Redis 同时断连。双断连期间没有新文档或处理任务。先恢复 S3，原件上传成功，任务和投递意图一起持久化，文档保持草稿。再恢复 Redis，就绪探针恢复 200，Worker 仅投递并确认一次，用原执行次数写入 PostgreSQL 参考索引。测试使用隔离的原件桶、schema 和流，临时容器已清理。[双连接中断验收](evidence/s3-redis-dual-partition-2026-11-28.json)

参考 [pypdf 文本提取与资源说明](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)。
