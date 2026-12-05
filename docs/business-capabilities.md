# 业务能力接口与集成边界

本接口供前端、其他应用和 Fast Agent 调用。业务 API 和 Agent 工具共用
`CapabilityExecutor`，由同一份目录提供输入 Schema、业务执行、证据和 Trace。
本轮实现不改变数据中台的索引发布链路，也不新增评测中台功能。

## 模块与依赖

```text
api/business.py ──→ CapabilityExecutor ←── tools/business.py ←── AgentService
                         │
                 capabilities/{search,research,finance}.py
                         │
                 检索/调研接口与 FinRobot 适配
                         │
                 providers/：HTTP、账户绑定、原生依赖与模型 API
```

`runtime/business.py` 组装配置、客户端和服务。它负责关闭 HTTP 连接。
业务输入不接收租户、用户或密钥。认证模块提供 `Principal`，工具构造时绑定该身份。
`contracts.py` 和 `capabilities/contracts.py` 定义平台契约。

PipesHub 的检索和研究通过 HTTP 调用独立服务。FinRobot 使用原生 Python
流水线、数据提供方和子 Agent，不启动桌面服务。两者都不修改上游源码。
模型通过 API 连接；平台不会加载本地语言模型或 Embedding 模型。

## 能力目录

仅注册已经配置的上游能力。完整配置时包含以下入口。

| 能力 | 必填参数 | 执行路径 |
| --- | --- | --- |
| `rag_search` | `query` | PipesHub `/api/v1/retrieve` |
| `deep_search` | `query` | PipesHub 原生 Agent；按 scope 设置搜索工具与 deepSearch 开关 |
| `research` | `topic` | 原生研究；可指定 `questions` |
| `industry_research` | `industry`、`region`、`period` | 有地域、期间边界的行业研究 |
| `annual_report_analysis` | `company`、`year` | 内部资料分析；可限定 `record_ids` |
| `competitor_analysis` | `company`、`competitors` | 按 `dimensions` 比较业务与财务 |
| `financial_analysis` | `ticker` | A 股走人民币财务三表分析；其他市场按 `analysis` 调用原生方法 |

调研能力的 `scope` 为 `internal`、`web` 或 `all`，默认 `all`。年报仅使用内部资料。
`record_ids` 优先使用知识库返回的文档 UUID，通过 `filters.recordsExact` 限定资料。
原有 24 位十六进制存储 ID 仍通过旧 `recordIds` 字段传递。报告年度范围为 1900 至 2100。
来源标题不能确认公司与指定年度、没有正文来源，或任一正文引用没有有效页码时，年报结果为 `partial`。
上游 `blockType=listed_facts` 是文件目录信息（例如上传时间），保留为引用但不要求 PDF 页码。
目录信息不能替代年报正文。
指定 `record_ids` 时，提示原生研究按文件分段读取，避免枚举范围外的子节点。
标题与页码检查不代表数值正确性审计。

PipesHub 引用的原生页码优先保留。文本适配器可在每段原文中写入
`[[PDF_PAGE:N]]`；原生页码缺失时，封装读取该标记并设置
`metadata.page_reference_source=content_marker`。这只是文档声明的位置，不能作为独立核验页码。
封装不会根据字符偏移推算页码，也不会用正文标记覆盖有效的原生页码。

财务方法也可独立调用：`equity_research_report`、`valuation_analysis`、
`peer_comparison`、`earnings_analysis`、`investment_committee_memo`、
`buyout_analysis` 和 `dividend_valuation`。`financial_analysis.analysis` 默认
`auto`：A 股默认 `financial_statements`，其他市场保持 `equity_research_report` 默认行为。
中国报表分析可指定 `market=CN` 和 `report_date`；可用 `include_market_data=true`
与独立的 `market_date` 获取行情、已披露股本与中国国债利率。
中国同行报表比较使用 `financial_analysis`，选择 `analysis=peer_comparison`，
提供 `peers` 和 `report_date`；不执行同行估值，也不自动选择候选公司。
配置、来源与日期边界见 [中国财务能力](china-finance.md)。
FMP、SEC 是美股选配，不是中国市场前置条件。平台目录中的 `competitor_analysis` 是业务竞品研究，
`peer_comparison` 是财务同行比较。旧 FinRobot 服务的同名 alias 保持兼容。

原生 `peer_comparison` 和非中国市场的 `financial_analysis(analysis=peer_comparison)`
支持可选 `peers`。提供 3–10 个同上市市场的、互不重复且不含目标公司的代码，
可绕过上游自动候选选择，复用原生取数和估值倍数计算。省略时保留自动选择行为。
上游实际保留的同行最多为 6 家；其他方法拒绝 `peers`，不会静默忽略。
代码规范化复用 FinRobot 的 share-class 规则，例如 `BRK.B` 转为 `BRK-B`。
市场后缀检查不代表已核实上市状态或行业可比性。
中国入口继续使用 1–5 家显式 A 股同行和指定报告期，进行报表比较。

```json
{"arguments": {"ticker": "KO", "peers": ["PEP", "MNST", "KDP"]}}
```

以上请求发送至 `/v1/capabilities/peer_comparison/execute`。

## 配置

进程通过部署环境读取配置；复制 `.env.example` 不会自动设置环境变量。

Fast Agent 与 FinRobot 共用以下显式模型连接，三个字段必须一起配置：

```dotenv
AGENTIC_RAG_LLM_BASE_URL=https://api.deepseek.com
AGENTIC_RAG_LLM_MODEL=deepseek-flash
AGENTIC_RAG_LLM_API_KEY=<通过部署密钥注入>
```

也可使用内网的 OpenAI 兼容 API。更换模型通过配置完成。模型必须支持工具调用。
API Key 不进入临时 Agent 配置文件或保存的 FinRobot 模型配置。

`AGENTIC_RAG_LLM_EXTRA_BODY` 接收可选的模型 API JSON 参数，默认 `{}`。
参数会同时传入 Fast Agent、FinRobot 子 Agent 和 FinRobot 内部辅助 Agent。
它不能覆盖模型、消息、工具、认证或输出 Token 上限。
DeepSeek 的思考模式拒绝结构化输出使用的 required/named `tool_choice`。
使用该模型运行财务研究时配置以下选项；更换其他服务时按其接口要求调整。
参见 [DeepSeek Chat Completions 接口](https://api-docs.deepseek.com/api/create-chat-completion/)。

```dotenv
AGENTIC_RAG_LLM_EXTRA_BODY={"thinking":{"type":"disabled"}}
```

`AGENTIC_RAG_FINROBOT_ENABLED=false` 关闭原生 FinRobot 流水线，中国财务 HTTP 适配器独立配置。可选美股数据配置包括
`AGENTIC_RAG_FINROBOT_FMP_API_KEY`、`FINNHUB_API_KEY`、`ALPHA_VANTAGE_API_KEY`、
`ADANOS_API_KEY` 和 `SEC_USER_AGENT`，后四项同样带 `AGENTIC_RAG_FINROBOT_` 前缀。
SEC 联系方式必须由运营者提供。缺少 FMP 时上游使用 yfinance，部分分析精度或数据覆盖会下降。
财务缓存位于 `AGENTIC_RAG_FINROBOT_CACHE_ROOT`，按认证租户的哈希隔离目录。

平台在原生数据链末尾追加仅支持 `EARNINGS` 的 Yahoo EPS 后备提供方。
当原生提供方缺失或取数失败时，复用 yfinance 的 `get_earnings_history(methodology="normalized")`，
无需新增 Key。原生提供方成功返回空历史时仍保留空结果，不会强制覆盖为 Yahoo 数据。
后备入口仅支持不带市场后缀的美股代码；它不扩展中国财务入口，也不转换 EPS 货币单位。

Yahoo 返回的是 normalized/non-GAAP EPS 与预期，日期为财报期末，不是公告时间。
历史营收实际值和预期均保留缺失。数据只覆盖来源实际返回的期间，不保证完整历史或连续季度。
平台复用 FinRobot 的超预期公式，替换请求独占流水线的首个数据步骤：
缺乏有效样本的 EPS/营收平均值及比率返回 `null`，有样本的真实零值仍保留。
来源、时间、口径与告警同时进入后续模型上下文、结构化输出和计算证据，结果保持 `partial`。
其余财务上下文、分析、展望和产物步骤沿用原生流水线，不修改上游源码。
参考 [yfinance 官方接口](https://ranaroussi.github.io/yfinance/reference/api/yfinance.Ticker.get_earnings_history.html)。

该 HTTP SDK 在工作线程执行；应用没有增加自动重试，取消请求不能强制中止尚未返回的 SDK 线程。

PipesHub 使用独立配置：

```dotenv
AGENTIC_RAG_PIPESHUB_URL=https://your-pipeshub-service.example
AGENTIC_RAG_PIPESHUB_BINDINGS_FILE=/run/secrets/pipeshub-bindings.json
```

账户绑定文件格式如下，实际文件必须保存在版本控制之外：

```json
[
  {"tenant_id": "tenant-a", "user_id": "user-a", "token": "<该用户的 PipesHub Token>"}
]
```

Token 必须属于所绑定的上游用户。未知租户或用户在发送网络请求前被拒绝。
平台 HMAC Token 不作为 PipesHub Token。平台不会根据 `X-Tenant-ID` 请求头推断上游权限。

PipesHub 原生 Agent 使用其服务端配置的模型。平台的 LLM 环境变量不会覆盖该模型。
在 PipesHub 服务端配置模型 API、Embedding API 和 Web 搜索提供方。
`scope=web/all` 的外部调研依赖其 Web 搜索配置。

## HTTP 接口

三个接口使用现有后端认证。生产部署使用签名 bearer Token；header 身份模式仅用于本地联调。

| 方法与路径 | 请求 | 响应 |
| --- | --- | --- |
| `GET /v1/capabilities` | 无 | 已配置能力的名称、说明与 `input_schema` |
| `POST /v1/capabilities/{name}/execute` | `{"arguments": {...}}` | `run_id`、`capability`、`output`、`trace` |
| `POST /v1/agent/chat` | `{"message": "..."}` | `run_id`、`response`、`status`、Token 用量与 warnings |

检索调用示例：

```json
{"arguments": {"query": "差旅报销制度", "limit": 5}}
```

财务调用示例：

```json
{"arguments": {"ticker": "AAPL", "analysis": "valuation_analysis"}}
```

`output` 包含 `summary`、`evidence`、`structured_data`、`warnings` 和 `status`。
`success` 表示实现正常返回且没有识别出的缺口，不等于独立业务正确性评审通过。
检索或调研缺少证据、研究未完成或财务流水线带有告警时，返回 `partial`。
上游数值模型转换为平台 JSON 数据，不向调用方暴露 FinRobot Python 对象。

业务错误响应包含 `error`、`code`、`retryable`、`run_id`、`request_id` 和可用的 `trace`。
未知能力返回 404，业务参数错误返回 422，账户映射拒绝返回 403，未配置模型返回 503，
执行超时返回 504，其他上游失败返回 502。请求体结构错误采用 FastAPI 的 422 响应。

## 执行限制与副作用

默认能力并发上限为 4，排队与执行共用 120 秒预算。
Agent 默认最多 8 轮、每次模型推理最多 4096 个输出 Token、180 秒总预算。
轮数与每次输出 Token 上限通过 Python 服务构造参数调整。
执行预算可通过部署环境变量调整，单位为有限正数秒；格式错误会在组装客户端前终止启动：

| 环境变量 | 默认值 | 作用 |
| --- | --- | --- |
| `AGENTIC_RAG_CAPABILITY_TIMEOUT_SECONDS` | 120 | 排队与单次业务能力执行总预算 |
| `AGENTIC_RAG_AGENT_TIMEOUT_SECONDS` | 180 | Fast Agent 整轮任务的总预算 |
| `AGENTIC_RAG_PIPESHUB_TIMEOUT_SECONDS` | 110 | PipesHub HTTP 请求的连接、读取等超时 |

完整长报告可按部署预算设置为 300、420、290 秒，分别对应上表三项。
Agent 需要为工具执行后生成答案留出时间；多个工具组合还需考虑累计执行时间。
HTTP 读取超时与业务总预算语义不同，调用方与反向代理也应配置匹配的等待期限。
增加预算不会提高模型输出 Token 上限，也不能保证远端任务随本地超时停止。
调用不自动重试，避免重复创建研究会话或重复消费模型 Token。

PipesHub 研究创建独立会话，保留策略由 PipesHub 管理。
平台超时可以取消本地等待，不能保证远端会话停止。
FinRobot 调用关闭原生数据依赖；其原生清理会操作进程级单例，因此财务运行在本进程中串行。

Fast Agent 当前版本会设置进程级上下文。本版串行运行 Agent 生命周期，
并为每次请求创建新实例，关闭历史、技能、插件、MCP 服务和文件日志。
并发扩展需要独立进程，并重新验证上游上下文隔离。
无工具结果、引用无法匹配实际证据或达到循环上限时，Agent 返回 `partial` 和原因。

Trace 包含工具输入、状态、证据 ID、延迟、运行关联与生成结果。
生成 Trace 的延迟标记为 `agent_turn_including_tools`，统计时不能再次累加工具延迟。
未知 Token 或成本保留为 null。PipesHub 内部步骤和 FinRobot 内部推理 Token 本版不作虚构填充。
本接口返回的 Trace 尚未自动写入评测存储。

PipesHub 返回的原生工具状态保存在 `structured_data.upstream_tools`：
包含工具名、状态和可用的原生 run_id、tool_call_id，不透传工具参数或原始错误内容。
任一工具未完成或失败时，整体结果为 `partial`，保留已获得的答案和证据。

财务能力返回 `metadata.kind=computed_result` 的计算快照作为可引用证据。
快照保留原生输出值，包含可用的来源、获取时间和财报期间元数据；完整计算仍在结构化结果中。
计算快照不代表原始年报引用。未取得计算结果或没有观测季度时，不生成对应数值证据。

财务输出还检查必需的结构化结果、业绩季度样本、同行样本和嵌套告警。
业绩历史为空时，上游生成的默认零值不代表观测到的 0% 超预期率，结果会标为 `partial`。
负 IRR 可以是有效计算结果；未定义的 IRR/MOIC 则会标为不完整。

## 验证证据

2026-11-27 已执行真实 DeepSeek `deepseek-flash` 调用。
`scripts/verify_business_agent.py` 使用明确标注的检索测试资料，验证随机暗号、
真实工具调用、证据引用和 Token 观测。一次通过记录为 1 次工具调用、1476 个输入 Token、
258 个输出 Token。该测试不代表真实 PipesHub 检索验收。
同一脚本带 `--api` 已通过签名认证和 ASGI 接口验证 `/v1/agent/chat`，
观测为 1 次工具调用、1454 个输入 Token、96 个输出 Token。
该结果覆盖请求和响应序列化，不代表已部署服务器的网络验收。

`scripts/verify_finrobot_runtime.py` 已验证五个原生子 Agent 的组装，并通过其中一个子 Agent
完成真实模型推理。AAPL 的原生 DCF 运行已返回计算数据和报告。
七条财务流水线与能力组合的扩展结果见下文。
该次测试未覆盖真实 PipesHub；后续内部资料与 ACL 验证见下文。
机器可读的观测摘要见 [`evidence/business-smoke-2026-11-27.json`](evidence/business-smoke-2026-11-27.json)。
AAPL DCF 已通过四项数值字段的有限性及正值检查，来源标记为 yfinance。
这项单流水线检查不代表财务结论正确性审计。

### 后续真实财务验收

配置 DeepSeek API 选项后，七条财务流水线已通过统一执行器逐项运行。
候选 `7ba02c6` 使用 KO、真实 yfinance 数据和真实模型 API；未配置 FMP 或 SEC 联系方式。

| 能力 | 实际状态 | 输出检查 |
| --- | --- | --- |
| 股票研究 | partial | 财务快照和投资论点存在；同行、SEC 等资料缺失 |
| DCF | success | 四项关键数值字段有限 |
| 同行比较 | partial | 缺少同行候选，未生成比较结果 |
| 业绩分析 | partial | 季度样本缺失，默认零值不作为有效统计 |
| 投资委员会备忘录 | success | 财务数据、DCF、LBO 结果存在 |
| LBO | success | IRR、MOIC、进入和退出企业价值字段有限 |
| DDM | success | 股权成本、每股价值和股利现值字段有限 |

矩阵整体未通过完整数据验收。详见
[`financial-matrix-2026-11-27.json`](evidence/financial-matrix-2026-11-27.json)。
完整股票研究、同行和业绩分析需要可提供相应数据的真实数据源；SEC 接入还需要运营者的真实联系方式。

候选 `7ee0066` 的真实 Agent 已组合调用 DCF 和 DDM，两个工具正常返回，
共用 run_id，生成两份计算快照，最终回答引用了两份快照。
该测试通过编排和引用身份检查，不代表独立财务正确性评审。
详见 [`financial-composition-2026-11-27.json`](evidence/financial-composition-2026-11-27.json)。

### Cloudflare Embedding 接入选择

可通过 Cloudflare Workers AI 的 OpenAI 兼容接口调用 `@cf/baai/bge-m3`：

```text
Base URL: https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1
Embedding URL: https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1/embeddings
Model: @cf/baai/bge-m3
Authorization: Bearer <Workers AI API Token>
```

接口和模型由配置选择，服务端确认实际向量维度后再创建索引。
2026-11-27 已使用实际账户 Token 调用该接口，通过 3 条中英文输入的批量测试。
实际返回维度为 1024；有限值、非零、不同输入区分和重复输入一致性检查全部通过。
该结果仅覆盖 Embedding API，不代表 PipesHub 文档入库、授权检索或整体资源验收。
观测记录见 [`cloudflare-embedding-2026-11-27.json`](evidence/cloudflare-embedding-2026-11-27.json)。

本机连接保存在 Git 忽略的 `.env.cloudflare.local.json`，文件只授予当前用户访问。
该 JSON 不会被应用自动加载；启动程序应将对应字段注入既有 Embedding 环境变量，
或将同一连接填写到 PipesHub 的模型配置。
连接字段为 `endpoint`（上面的 Base URL）、`model`、`dimension` 和 `api_key`。
从仓库根目录验证连接。输出省略密钥和向量内容。

```powershell
uv run --no-sync python scripts/verify_embedding_api.py --config .env.cloudflare.local.json
```

后续已通过 PipesHub 原生 API 保存并检查这份 Embedding 配置。
完整业务验收仍受下文列出的搜索与模型兼容问题影响。
参考 [OpenAI 兼容接口](https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/)、
[模型说明](https://developers.cloudflare.com/workers-ai/models/bge-m3/)。

验证脚本从 stdin 读取 `ModelConnection` JSON。使用部署密钥管理器提供输入；
不要把真实 Key 写入命令示例、配置样例、Git 提交或日志。

### PipesHub 真实内部资料验证

候选 `05d5fd6` 已使用真实 PipesHub 服务、Cloudflare Embedding 和 DeepSeek，
验证两个普通用户各自上传的私有测试文档。文档内容明确为虚构验收资料。
测试经过实际解析、向量入库、HTTP 检索和原生研究，未使用检索响应替身。

| 入口 | 实际返回 | 已验证范围 |
| --- | --- | --- |
| `rag_search` | success | 返回私有文档暗号、来源和文档身份 |
| `deep_search` | success | 内部多步检索，返回暗号与报销条件的证据 |
| `research` | success | 内部主题研究与来源 |
| `industry_research` | success | 内部行业资料调用与来源 |
| `competitor_analysis` | success | 虚构企业的部署与客户定位比较 |
| `annual_report_analysis` | partial | UUID 精确文档筛选生效；标题不足以确认指定年报时提示缺口 |

两个用户均能检索自己的文档。另一用户查询原用户暗号不会获得原用户文档；
直接指定无权访问的 UUID 返回 404。调用方附带其他用户 Token 也不能覆盖服务端绑定。
这些结果覆盖本次私有文档场景，不代表所有组织、分享、撤权组合已验收。

真实 Fast Agent 通过带 HMAC 认证的 `/v1/agent/chat` ASGI 请求，组合调用
`rag_search` 与 `competitor_analysis`。两个工具均返回成功、共用 run_id，
最终回答包含随机暗号并引用每个工具的证据。
记录见 [`pipeshub-business-2026-11-27.json`](evidence/pipeshub-business-2026-11-27.json)。

`scripts/verify_pipeshub_business.py` 可在已有两个测试用户和已索引私有文档的实例上复验。
stdin 为一行 JSON：`base_url`、`tenant_id`、`query`、`other_query`、`owner` 和 `other`。
每个用户对象包含 `user_id`、`token`、`record_id`、`expected_text`。
`expected_text` 使用各自私有文档中的不同随机暗号。配置文件属于密钥材料，必须排除 Git。
带 `--agent` 时还需 `model_connection`、`agent_message` 和 `agent_expected_tools`；
至少要求 `rag_search` 和一个研究工具。该选项会创建上游会话并使用真实模型 Token。

```powershell
Get-Content -Raw .env.pipeshub-probe.json |
    ConvertFrom-Json | ConvertTo-Json -Compress -Depth 20 |
    uv run --no-sync python scripts/verify_pipeshub_business.py --agent
```

本轮仍有以下缺口：

- 原生分类阶段向 DeepSeek 请求 `response_format=json_schema` 被拒绝，分类失败。
  同一文档的解析和向量索引已完成；不能据此宣称文档全部处理阶段通过。
- 原生关键词表达式生成也记录了模型 400 错误。语义检索可用不代表完整关键词检索质量通过。
- 免费 DuckDuckGo 健康检查失败：当前 DNS 返回 `198.18.*`，被 URL 安全检查拒绝。
  临时使用公共 DNS 结果后，搜索仍被反爬拦截；临时映射已移除，未保存不可用提供方。
  后续 Tavily 接入结果见下文。
- 本次 ASGI 和调用链检查不代表独立内容正确性评审、部署网络验收或完整笔记本资源验收。

### Tavily 公网搜索配置与验证

本机私密配置为 `.env.tavily.local.json`，字段为 `api_key`，已排除 Git 并限制文件权限。
该文件不会被运行时自动加载；本轮已将密钥通过 PipesHub 原生管理接口保存为默认搜索提供方：
`POST /api/v1/configurationManager/web-search/providers`，`provider=tavily`，
`configuration.apiKey` 为密钥，`isDefault=true`。原生真实搜索健康检查已通过。

真实 `deep_search(scope=web)` 已调用 Tavily 并返回 Cloudflare 官方页面等 12 份网页证据。
该次原生会话中有 16 次工具调用，其中 5 次网页抓取失败。
当前网络将正文站点解析到 `198.18.*`，PipesHub 的 URL 安全检查拒绝这些地址。
搜索 API 可用，网页正文抓取尚未通过；未关闭 URL 安全检查。

旧封装漏掉了原生工具失败状态，本轮已修复。对捕获的真实会话重新归一化后返回 `partial`，
并保留网页证据和原生工具状态。重放验证与新发起的模型调用在证据文件中分别标明。
详见 [`pipeshub-web-2026-11-27.json`](evidence/pipeshub-web-2026-11-27.json)。

后续在隔离 query 容器中使用临时 DNS 转发复验，原生 URL 安全检查保持开启。
原生会话完成 9 次网页正文抓取，仍有 1 次抓取失败，结果保留为 `partial`。
此次仅验证隔离网络路径；没有修改宿主机 DNS，也不代表部署网络验收通过。
观测见 [`pipeshub-web-dns-2026-11-27.json`](evidence/pipeshub-web-dns-2026-11-27.json)。

后续只读查询该次会话的原生持久化记录，确认唯一失败的抓取 URL 为 Cloudflare 文档的
`/ai-search/reference/supported-models/index.md`。原生结果为 `upstream_error`、不可重试，
错误文本包含 HTTP 404；不是该次抓取触发私网 URL 拒绝的证据。
平台保留 `partial` 符合实际工具状态。该诊断没有新建模型会话，也没有将旧结果改为成功。
记录见 [失败原因诊断](evidence/pipeshub-web-failure-diagnosis-2026-11-27.json)。
读取结束后已删除 10 个停止的专用验收容器，保留 5 个持久卷和可复用基础镜像；未操作其他项目容器。

### 运行时跨模块组合验证

候选 `01295d2` 通过部署入口 `build_business_runtime()` 组装 PipesHub 和中国财务能力，
再通过带 HMAC 认证的 `/v1/agent/chat` 发起一次真实模型请求。
Agent 调用了 `rag_search` 和 `financial_analysis`，取得 9 条证据。
检索命中绑定用户的私有文档暗号；财务调用保留指定证券、市场和报告期。
两个工具均成功、共用平台 run_id，最终答案引用了每个工具的实际证据。
该次组装关闭美股 FinRobot 流水线，目录包含 7 个业务入口。

复验使用 `scripts/verify_runtime_composition.py`。进程先提供上文模型、PipesHub 账户绑定和
[中国财务接口](china-finance.md) 环境变量，再通过 stdin 输入一行 JSON：
`tenant_id`、`user_id`、`message`、`expected_text`、`expected_record_id`、`financial_input`。
`financial_input` 是需要逐项核对的财务参数；`expected_text` 是已索引私有文档中的测试暗号。
验证会请求真实模型与数据 API，消耗配额。成功退出码为 0；检查失败或异常为 1。
输出只含检查结果、执行标识和用量，不含密钥、文档正文或暗号。

```powershell
Get-Content -Raw .env.composition-probe.local.json |
    ConvertFrom-Json | ConvertTo-Json -Compress -Depth 20 |
    uv run --no-sync python scripts/verify_runtime_composition.py
```

该验证覆盖真实运行时组装和 ASGI API，不覆盖部署网络与独立内容评审。
本次全量 111 项测试通过，新增脚本 lint、格式检查通过。
全仓检查仍有 39 个 lint 问题（28 个文件），28 个文件需要格式化；本轮没有修改这些旧代码。
记录见 [`runtime-composition-2026-11-27.json`](evidence/runtime-composition-2026-11-27.json)。

### 封装集成验收对照

下表核对本次业务模块目标。真实调用返回的 `partial` 保持原状态，未作为完整业务质量通过。

| 要求 | 实现与验证 | 证据 |
| --- | --- | --- |
| 企业检索、深度搜索、通用/行业调研、竞品分析 | 独立输入契约，共用执行器；真实私有文档调用通过 | [PipesHub 业务验证](evidence/pipeshub-business-2026-11-27.json) |
| 年报分析 | 限定文档、公司、年度与正文页码；真实中国年报调用通过 | [年报验证](evidence/china-annual-report-2026-11-27.json) |
| 中国财务分析 | 人民币三表、增长、行情上下文、显式同行报表比较；真实 API 与 Agent 调用通过 | [增长](evidence/china-financial-comparisons-2026-11-27.json)、[行情](evidence/china-market-business-2026-11-27.json)、[同行](evidence/china-peer-comparison-2026-11-27.json) |
| FinRobot 原生流水线 | 7 条流水线均实际执行；4 条 success，3 条因数据不足 partial | [财务矩阵](evidence/financial-matrix-2026-11-27.json) |
| 统一 API 与 Agent 工具 | 同一注册目录、Schema 和执行器；运行时组合实际调用通过 | [跨模块组合](evidence/runtime-composition-2026-11-27.json) |
| 身份与数据范围 | 服务端绑定 Principal；真实双用户私有文档隔离，以及拒绝身份覆盖测试 | [PipesHub 业务验证](evidence/pipeshub-business-2026-11-27.json)、`test_business_api.py` |
| 证据、状态、错误与 Trace | 保留引用、原生工具状态、共享 run_id；超时、空证据、非法引用、错误脱敏测试通过 | `test_capability_executor.py`、`test_agent_service.py`、`test_research_capabilities.py` |
| 组合执行与模型可替换 | 外部 API 配置；真实知识检索与财务组合，及原生财务工具组合通过 | [跨模块组合](evidence/runtime-composition-2026-11-27.json)、[原生财务组合](evidence/financial-composition-2026-11-27.json) |

封装和接入验证已有上述证据；完整生产业务验收仍有明确缺口：公网正文抓取存在失败，
3 条原生美股流水线缺少完整数据，中国 DCF/LBO/DDM 与完整投研尚未适配。
数据中台、评测中台、部署网络及笔记本资源验收不在本次目标内。

### 全仓代码检查收尾

运行时组合验证之后，已整理既有代码的导入、格式、UTC 写法和导出列表。
保留 `processing.StandardTextCleaner` 及该模块既有公开名称，避免导入整理破坏调用方。
测试替身的可变字典改为每个实例独立持有；未使用的测试绑定改用下划线前缀。
此次只整理既有实现，没有增加数据中台或评测中台功能。

Ruff 0.17.6 检查 `src tests scripts` 全部通过，97 个 Python 文件格式检查通过，
全量 111 项测试通过。先前验收记录中的 39 个 lint 问题和格式失败属于对应历史候选，
当前代码已修复。记录见 [代码检查](evidence/code-quality-2026-11-27.json)。

候选 `3ae3130` 还通过 `uv build` 构建源码包和 wheel。产物包含运行时、能力、工具与 API 模块，
未包含私密配置或验收数据目录。将 wheel 以 `--no-deps` 安装到独立目标目录后，
使用现有 Fast Agent 环境的依赖运行全量 111 项测试，全部通过。
该检查不代表从零安装依赖或部署验收；详见 [打包验证](evidence/business-package-2026-11-27.json)。

### 原生显式同行参数补齐

后续补齐原生同行参数透传，并修复校验模块引入的循环依赖。
独立校验模块按需导入上游 ticker 规则，中国路径不依赖原生 FinRobot 模块。
122 项全量测试通过，覆盖两种 API/工具入口、自动候选绕过、旧 runner 兼容、
非法参数在网络调用前拒绝、告警保留和不同导入顺序。全仓 lint 和 99 个文件格式检查通过。

真实单路径调用 `peer_comparison(ticker=KO, peers=[PEP,MNST,KDP])` 返回三家指定同行，
实际计算数据和请求成员检查通过。状态仍为 `partial`：上游缺少目标有效税率，
核心 P/E 使用 21% 替代税率。此记录证明参数与实际流水线贯通，不代表替代假设已获独立财务评审。
此前矩阵中的自动候选失败属于对应历史请求，不能写成这次显式同行仍无结果。
观测见 [原生显式同行](evidence/native-explicit-peers-2026-11-27.json)。

定向复验可从 stdin 提供 `ModelConnection`，运行
`scripts/verify_finrobot_runtime.py --pipeline peer_comparison --ticker KO --peers PEP MNST KDP --timeout 180`。
脚本遇到 `partial` 仍退出 1，同时保留已通过的输出契约检查；不要将非零退出码改写为成功。

### 免费 EPS 后备来源验证

后续真实执行 `earnings_analysis(ticker=KO)`，原生完整流水线返回 4 个观测财报期。
实际来源为 `platform_yahoo_earnings`，normalized/non-GAAP 口径保留；营收超预期均值为 `null`。
另一次不调用模型的实际取数与原生计算检查，确认 EPS 均值可由返回的 actual/estimate 重算，
且与完整流水线观测一致。该结果补齐此前的空季度路径，但不代表获得营收预期或完整业绩覆盖。

全量 129 项测试、全仓 lint 和 101 个文件格式检查通过。
定向测试覆盖来源顺序、失败后备、空主源不覆盖、真实零、零预期、缺失值、日期与口径冲突，
以及原生步骤、后续步骤保留、API 执行器和计算证据中的 `partial/null` 行为。
记录见 [业绩后备来源](evidence/native-earnings-2026-11-27.json)。
可复验 `scripts/verify_finrobot_runtime.py --pipeline earnings_analysis --ticker KO --timeout 180`；
stdin 配置和非零退出规则与上述原生验证一致。

新增路径随后通过正常 `build_business_runtime()`、HMAC 认证的业务 API 和真实 Agent 复验。
API 与 Agent 的工具状态均为 `partial`，共用各自请求的 run_id，计算证据保留营收 `null` 和 EPS 口径。
Agent 引用了实际证据，并明确表达营收数据缺失及 normalized/non-GAAP 口径；10 项机器契约检查通过。
该次验证不包含独立答案正确性评审。

复验使用 `scripts/verify_earnings_agent.py`：由部署环境提供模型、原生财务和预算配置，
stdin 为一行 `tenant_id`、`user_id`、可选 `ticker`（默认 KO）的 JSON。
它会真实执行业务 API 和 Agent 请求，消费模型与数据 API 配额；不使用检索或财务替身。
该脚本以正确保留 EPS-only `partial` 为通过条件，成功退出 0；不是要求完整业务返回 success。
当前候选源码包、wheel 构建及安装产物的 129 项测试也通过。
记录见 [认证运行时和 Agent 验证](evidence/earnings-agent-runtime-2026-11-27.json)。

## 本次封装集成目标收尾

企业检索、深度搜索、通用研究、行业研究、财务分析、年报分析和业务竞品分析，
均已通过模块化契约接入统一执行器、后端 API 和 Fast Agent。
真实提供方调用、身份隔离、引用、状态、错误、Trace 和组合调用已有对应证据。
八项需求对照及具体代码、测试和证据位置见
[集成审查记录](evidence/business-integration-audit-2026-11-27.json)。

当前运行时代码与测试相对已打包验证的 `32ea506` 没有变化；后续提交新增复验脚本和文档。
源码和安装 wheel 的 129 项测试通过，全仓 lint 和 102 个 Python 文件格式检查通过。
旧验收中的失败与 `partial` 保留原状，后续修复通过独立记录补充，不覆盖历史事实。

本次完成的是业务能力封装集成。全数据覆盖、真实行业/竞品内容的独立评审、
CI、PR 合并和上线均未在这里宣称完成。
完整投研的缺少资料、显式同行的税率假设、EPS 的营收共识缺失、网页 404 等仍按实际缺口返回。
数据中台、评测中台扩展和部署优化继续保持本次目标之外的范围。
