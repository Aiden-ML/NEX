# Office 解析与远端 Data-Juicer 清洗

本模块将 Office/CSV 解析放在限时子进程，将 Data-Juicer 放在独立服务中。
API 和 Worker 复用原有身份、原件存储、任务、版本、租约、清洗门禁与发布链，不导入 Data-Juicer 或本地模型。
本批没有改动上游源码、前端或评测中台。

## 文件入口与来源

继续使用认证 `POST /v1/data/documents/file`，query 提供 `source_id`、`document_key` 和 `name`，
body 为原始文件字节，`Content-Type` 使用下表 MIME。接入成功返回 202，解析随后在处理任务中执行。
原件及 SHA256 保留；损坏或不支持完整提取的内容保留失败任务，不会静默发布部分文本。

| 格式 | MIME | 提取与引用 |
| --- | --- | --- |
| DOCX | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` | 正文段落/表格顺序、嵌套表格、已有页眉页脚和经典图表。引用记录文档部件、段落、表格或图表位置 |
| XLSX | `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` | 工作表、行、单元格范围、隐藏行/表、合并区域、页眉页脚和经典图表。保留 XML 数字表示、空值与数字格式 |
| CSV | `text/csv` | UTF-8 逗号分隔，支持 BOM、引号内逗号/换行；记录逻辑行、物理起止行及列数，不猜测表头或分隔符 |

表格文本使用带列/单元格标签的 `|` 分隔表示，并用 JSON 引号转义单元格内容，
不依赖空格或 tab 保持列边界。空单元格显式保留；重复金额和行不因默认清洗被删除。
XLSX 不执行公式；保留公式文本，并将存在的缓存值标为 `cache_unverified`、`not_calculated`，
不会将缓存视为重新计算结果。日期使用 ISO 表示并保留 number format。

分块 metadata 的 `source_locator` 保留上述位置，`offset_basis=cleaned_section`。
DOCX/XLSX 没有渲染得到的物理页码，系统不会推测页码；PDF 原有物理页号规则保持不变。
清洗拒绝报告也保留失败段的 locator。工作表名称、显示名等来源标识仍是文件提供者填写的元数据。

经典 OOXML 图表提取标题、系列、分类和已保存的数据点。引用保留图表部件、系列与原始点索引，以及 Word 段落、表格或页眉页脚位置，或 Excel 工作表及图表锚点。数据点保留原 XML 数字表示，并标记为 `cache_unverified`。解析器使用图表 XML，嵌入的图表数据工作簿保持原样。图表提取也计入现有行、列、单元格与文本限制。

配置远程 OCR 后，Word 和 Excel 中受支持的内嵌 PNG、JPEG 会按对应位置插入识别正文。Word 记录段落、表格单元格或页眉页脚位置。Excel 记录工作表及绘图锚点。默认限制为 16 个图片部件、16 次放置、4 MiB 解包图片，Office 解包及图片识别共用 30 秒期限。同一图片部件在同一文件中只识别一次。仅受支持的内嵌图片发送到配置的 OCR 服务。[远程 OCR 配置](source-collection.md#远程-ocr)

遇到未配置 OCR 的图片文件、缺少已保存数据的图表、外部数据链接、无法识别的图片、其他嵌入对象、旧二进制 `.doc/.xls`、宏或加密文件，整份文件需人工复核。无法完整表示的修订、域、数学公式、脚注、尾注及批注也会使解析失败。外部超链接仅保留文本。

## 解析边界

| 限制 | 默认值 |
| --- | --- |
| 原文件 | 8 MiB |
| 提取文本总量 | 2,000,000 字符 |
| Office/CSV 子进程期限 | 30 秒，超时终止并回收 |
| ZIP 条目/展开总量 | 2048 / 32 MiB |
| 单份 XML 大小/节点 | 8 MiB / 200,000 |
| 输出段/记录行/列/总单元格 | 20,000 / 10,000 / 256 / 100,000 |

ZIP 不解压到文件系统；检查重复、路径别名/穿越、加密和压缩方式。
XML 用 defusedxml 禁止 DTD、实体和外部实体。DOCX 在展开每行前核对逻辑列宽和累计单元格数。
纵向合并逐行复用源单元格。XLSX 在加载工作簿前检查实际引用的工作表，并累计行数、单元格数、
合并范围和超链接引用。工作簿和工作表的结构以相同的名称空间规则预检，避免加载器读取未计量的记录。
CSV、XLSX 和 DOCX 表格按片段核对剩余字符限额。超限后停止组装当前行，嵌套 DOCX 表格也应用同一检查。
单个片段的生成和解析库的峰值内存仍需单独验证。
这些是字节、结构与期限限制，不是解析子进程的操作系统内存沙箱。
解析失败消息仅含固定安全类别，不包含源文件正文或第三方库异常文本。

## Data-Juicer 固定能力

服务复用本地基座的干净固定提交 `2ee5b0f6b71105ffa4fe19c8604fae254cc4d44f`，版本 `1.6.2`。
直接实例化并调用真实 Mapper 的 `process()`，没有复制或改写算子，也不执行通用 recipe/Executor：

| 固定算子 | 参数及用途 |
| --- | --- |
| `fix_unicode_mapper` | `normalization=NFKC`，修复乱码及归一化字符 |
| `whitespace_normalization_mapper` | 使用上游特殊空白字符集，归一化空白并裁剪首尾 |

固定 profile 为 `unicode-whitespace-v1`。上游内部换行会保留，tab 会被转换；
平台先将表格列转为显式标签/引号/分隔符，因此不依赖 tab 表示表格结构。
Data-Juicer 不替代平台的脱敏与质量检查：远端预处理成功后仍执行本地 `StandardTextCleaner`。
因此原始提取文本会发送给配置的服务；应将该服务部署在允许处理这些数据的服务器/网络范围内。

API/Worker 配置：

| 环境变量 | 含义 |
| --- | --- |
| `AGENTIC_RAG_CLEANING_URL` | 完整 `/v1/clean` URL，可为内网 HTTP 或验证证书的 HTTPS |
| `AGENTIC_RAG_CLEANING_TOKEN` | 部署密钥提供的 Bearer Token，排除在配置 repr 之外 |
| `AGENTIC_RAG_CLEANING_ENGINE_VERSION` | 预期引擎版本，默认 `1.6.2` |
| `AGENTIC_RAG_CLEANING_TIMEOUT_SECONDS` | 每次调用 socket 超时，默认 30 秒，有限且不超过 300 秒 |

URL 与 Token 同时提供才启用；均为空时使用既有本地清洗。部分配置拒绝启动。
API 与 Worker 的生产 Compose 已包含相同变量。客户端禁止 URL 凭据、query、fragment、重定向和自动重试，
默认最多读取 16 MiB 响应，并核验 JSON 字段、profile、算子、引擎版本、字符数及输入/输出 SHA256。
协议错误或服务不可用中止处理，原件保留，任务按现有重试规则恢复；不会静默切回本地处理。
同步处理接口返回安全 503；基础设施失败与内容质量拒绝分开，不写入虚假的质量拒绝报告。

成功清洗报告增加 `preprocessors`，保留版本、算子、上游 revision、长度和摘要，
本地质量拒绝时仍保留已验证的预处理来源。摘要绑定本次请求与响应，不构成独立服务执行证明；
实际算子执行证据来自下述固定源码服务联调。

## 独立服务部署

服务入口为 `agentic_rag.integrations.data_juicer_service:create_juicer_app`。
用独立 Python 环境安装 [CPU 服务依赖](../deploy/data-juicer/requirements.txt)，
把干净固定版 Data-Juicer checkout 作为服务端源码提供，不把其依赖安装到业务后端。
服务启动验证提交、工作区状态、包来源和版本。缺少依赖将失败，运行时不自动安装。

从 `backend` 目录启动 Windows 示例：

```powershell
uv venv .venv-data-juicer
uv pip install --python .venv-data-juicer/Scripts/python.exe -r deploy/data-juicer/requirements.txt
$env:PYTHONPATH = (Resolve-Path src).Path
$env:AGENTIC_RAG_DJ_SOURCE_ROOT = (Resolve-Path ../data-juicer).Path
# AGENTIC_RAG_DJ_SERVICE_TOKEN 由部署密钥注入，至少 32 个可打印 ASCII 字符
.venv-data-juicer/Scripts/python.exe -m uvicorn `
  agentic_rag.integrations.data_juicer_service:create_juicer_app --factory `
  --host 127.0.0.1 --port 8001 --no-access-log --limit-concurrency 4
```

Linux 使用独立环境的 `bin/python` 及等价环境变量。远端访问须由部署方配置监听、TLS、
网络访问范围及进程/容器内存上限；示例不创建公网入口。
服务 `POST /v1/clean` 要求 Bearer，JSON body 严格为 `{"text":"..."}`，
不接受操作名、recipe、文件路径或下载地址。请求最多 16 MiB/2,000,000 字符；
无认证 401，格式 415，超限 413，非法请求/算子失败安全返回 422。
`GET /health/ready` 不返回密钥或正文，报告固定能力及是否加载模型/启动 Ray 集群。

上游包装器会导入 Ray，服务依赖中保留固定 CPU Ray 包，但不启动集群、actors 或模型。
服务进程的 Python audit hook 拒绝模型导入、出站连接、子进程与运行时安装；
这不是对恶意依赖的操作系统沙箱。该进程不得嵌入需要联网的 API/Worker。
认证字段和文本均不进入 URL，服务和反向代理应保持正文/认证日志关闭。

## 实测范围

本批实际生成 DOCX/XLSX/CSV 并运行原生解析库，覆盖表格、精度、空值、隐藏表、公式缓存、
页眉页脚、来源定位、损坏/DTD/穿越/展开与结构超限、超时及原件重建。
独立服务在不继承后端 site-packages 的全新环境中安装 78 项 CPU 依赖，
执行真实固定算子，通过 TCP 提供预处理，后端 ASGI 文件上传、PostgreSQL、Redis Worker、
SQL 索引、重启重建及真实停服无降级验证通过。测试没有把 MockTransport 当作该实测。

最终批次服务受 Windows Job 512 MiB 提交内存上限约束，观测峰值提交内存 161763328 bytes（约 154 MiB）；
前一批观测为 232374272 bytes（约 222 MiB）。这不是 RSS、长时间/并发压力或整个平台容量验收。
两批均没有加载模型、启动 Ray 集群或新建镜像；临时服务/容器已清理，保留原有 Qdrant/Cassandra/Bookie。
源码与安装 wheel 的 590 项测试通过；完整证据见
[Office 与远端清洗验收](evidence/office-remote-cleaning-2026-11-28.json)。

独立 OCR 批次验证了 Word、Excel 内嵌图片识别和位置保留。PostgreSQL 采集与 PipesHub 发布闭环见生产组合验收。[远程 OCR 验收](evidence/deepseek-ocr-2026-11-28.json) · [生产组合验收](evidence/data-production-combined-2026-11-28.json)
