# NexRAG 源码答辩与业务证据

核对日期：2026-12-02。对象：当前集成工作区。本文帮助演示者解释代码、复验记录和已知限制，不把功能贯通写成答案质量或生产容量通过。

证据分为三类：**源码**表示本次读过实现；**测试**表示找到对应断言，不表示本文重新执行了测试；**实测**表示已有记录中的真实调用。历史实测绑定各自的日期与候选，不能直接充当当前未提交工作区的同版本复验。

## 1. 项目介绍与贡献边界

可按下面的事实介绍项目：

> NexRAG 用 FastAgent 执行模型与工具循环，用平台层绑定企业身份、权限、文档版本、数据处理任务和证据。业务能力通过统一执行器接入聊天及 HTTP API。已配置时复用 PipesHub 的检索与研究能力，以及 FinRobot 的财务流水线。平台提供个人与企业资源管理、可确认的写入和评测记录。

| 层 | 实际承担的职责 | 源码入口 |
| --- | --- | --- |
| FastAgent | 模型连接、生成和工具调用循环；平台调用其公开注册、生命周期及 LLM 附着接口 | `src/agentic_rag/agent/service.py`：`AgentService.run_window`、`_run`；`agent/native.py`：`NativeAgent` |
| PipesHub | 已配置的语义检索、原生研究调用和索引服务 | `retrieval/pipeshub.py`：`PipesHubRetriever`；`providers/pipeshub.py`；`capabilities/research.py` |
| FinRobot | 原生流水线注册、数据提供方和财务分析/计算能力 | `capabilities/finrobot.py`：`FinRobotPipelineRunner`、`FinRobotCapabilityService`；`providers/finrobot.py` |
| 本项目平台层 | 调用者身份与授权、统一输入/输出契约、当前版本选择、持久化与处理恢复、证据映射、聊天资源和评测 | `api/app.py`、`capabilities/executor.py`、`data_platform/`、`runtime/`、`evaluation/` |

表中除首行的完整路径外，Python 路径均相对 `src/agentic_rag/`。这里描述仓库职责，不据此推定某位开发者独立编写了全部代码。

**追问：这是不是重新写了一套 Agent 框架？**

没有。`AgentService._run` 注册本轮工具，在 `fast.run()` 生命周期中执行 `agent.generate()`。平台负责循环外的资源、权限、预算和证据约束。`agent/fast_agent.py` 还有较小的 `build_fast_agent` 适配入口；介绍当前聊天时应继续追踪 `AgentService`，不要只展示这个较早的入口。

**追问：Subagent 是否只是再发一条提示词？**

`NativeAgent.register` 在父级 FastAgent 生命周期内注册子助手，`bind` 用上游模型工厂和 `attach_llm` 绑定子模型。`invoke` 记录实际工具、证据及本轮用量。它不会在父锁内嵌套另一个 `FastAgent.run()`。是否能调用某模型或业务资源仍由平台按当前调用者检查；下发子助手定义不会同时授予模型权限。

**追问：并发怎么做？**

当前 `AgentService` 用共享 `asyncio.Lock` 串行化同进程内的 FastAgent 生命周期，因为上游启动过程涉及进程级上下文。这是有意保留的隔离边界。`CapabilityExecutor` 的信号量控制能力调用并发，不能等同于聊天吞吐量。多进程扩容需要另行验证，不应宣称单进程可无限并发。

对应测试：`tests/test_agent_service.py`、`tests/test_native_usage.py`、`tests/test_workspace_tools.py`。历史浏览器实测见 [完整功能验收](full-functional-acceptance.md) 和 [逐项记录](acceptance/2026-11-30-progress.md)。

## 2. 检索的真实路径

**追问：你现在用 BM25 还是向量检索？**

需要说明启动配置，不能统一回答成“混合检索”：

1. `api/app.py` 配置了受管 PipesHub 发布时，创建 `ManagedPipesHubRetriever`。它通过 `PipesHubRetriever` 调用 `/api/v1/retrieve`，再把命中映射回本地持久化片段。
2. 配置独立 Qdrant 索引时，应用注入 `QdrantRetriever`。`QdrantIndexPublisher.query` 使用发布时的 embedding 服务查询真实 Qdrant；查询过滤器由宿主从当前授权版本构造。
3. 无上述远端索引配置时，应用注入 `PublishedRetriever`，检索本地已发布片段。应用创建的本地研究能力与 `rag_search` 共用同一个 retriever，不会在研究内部静默回到另一条路线。
4. 单独构建业务运行时且没有注入 retriever 时，配置了 PipesHub 的运行时可以用 `PipesHubGateway` 注册 `rag_search`。研究能力也通过该网关注册。

独立 Qdrant 查询接线和本机真实 BGE-M3 对照已补齐，见[向量质量记录](vector-quality-2026-12-02.md)。这次不是受管 PipesHub 对照，也没有把 BM25 与向量结果融合成混合检索。

`QdrantRetriever` 先按当前有权的已发布版本限定远端 tenant/version 范围；返回后校验 point ID、chunk ID、ordinal、有限分数，再复查本地版本及 ACL。返回正文只取本地持久化片段。远端返回的正文不能替代本地原文，调用者 filters 不能扩大权限。

生产向量输入为 `version.name + "\n" + chunk.text`，审计标识为 `document_title_and_chunk_v1`。标题只增加 embedding 上下文，payload 正文和返回证据仍是原始片段。已有索引需要新 collection 或正常重建/重新发布，配置变更不会自动重写旧向量或历史版本。

`PublishedRetriever` 对英文/数字分词及中文重叠二元词计算 BM25。它按请求扫描当前有权访问的片段，不加载常驻 embedding 模型。实现限制为最多 100 份文档、2000 个片段、8 MiB 扫描正文，查询最多取前 128 个词，单条返回正文最多 8000 字符。达到扫描限制或检测到资源变化会返回 `partial`。

**追问：为什么先保留 BM25？**

它使未配置外部检索服务的已发布文档也能真实查询，并保留现有权限和版本约束。它对词面变化、语义改写和大语料的效果需要实测。当前代码存在这一实现，不等于它已经优于向量路径。决定是否加混合检索或 reranker，应使用同语料、同返回单元、同 K 的配对题集，而非凭功能数量选择。

源码：`api/app.py:create_app`、`runtime/business.py:build_business_runtime`、`retrieval/published.py:PublishedRetriever`、`retrieval/qdrant.py:QdrantRetriever`、`data_platform/qdrant.py:QdrantIndexPublisher.query`、`retrieval/managed_pipeshub.py:ManagedPipesHubRetriever`。测试：`tests/test_published_retrieval.py`、`tests/test_qdrant_index.py`、`tests/test_qdrant_retrieval.py`、`tests/test_managed_pipeshub.py`。

历史真实向量链路证据：[受管 PipesHub 端到端记录](evidence/pipeshub-managed-e2e-2026-11-28.json)。该记录验证远程 query embedding 为 1024 维、真实 owner 登录、发布/检索/授权/撤销/删除。它是集成证据，不是当前业务题集的 Recall 或答案准确率结果。

## 3. 权限为什么要在检索前后检查

**追问：模型能不能传另一个人的 user_id 绕过权限？**

`CapabilityExecutor.execute` 接收宿主认证后的 `Principal`，再创建 `ExecutionContext`。模型提交的是能力输入，不负责选取调用者身份。权限检查仍需要落实在能力对应的资源服务中；统一执行器本身不是每类数据的授权器。

**追问：先向量召回，再过滤，不就可以了吗？**

受管路径先用有权限的当前版本目录构造 owner/KB 范围。每个 owner 请求前，`_dispatch_scope` 再检查授权、发布账本和绑定。远程调用结束后，`_local_evidence` 重新检查当前目录、owner 绑定及发布账本，并从本地保存的片段构造返回证据。返回内容以本地持久化片段为准，不直接信任上游返回的正文、片段编号或引用。

本地 BM25 路径在读候选和返回排名结果时都调用 `get_chat_reference`。`DataPlatformService.published_chunks` 在读片段前后也检查引用权限。这样能覆盖撤销与检索重叠的常见情况；它不是跨系统的线性一致事务，也不能保证已发给用户的数据可被追回。

重点测试：

- `test_managed_pipeshub.py:test_revoke_source_in_flight_discards_owner_ranked_evidence`。
- `test_managed_pipeshub.py:test_changed_binding_in_flight_drops_hits_even_if_user_id_unchanged`。
- `test_managed_pipeshub.py:test_revocation_during_later_call_invalidates_earlier_hits`。
- `test_published_retrieval.py:test_revocation_after_candidate_read_prevents_returning_ranked_evidence`。
- `test_data_catalog.py:test_hidden_rows_never_affect_page_size_or_cursor`。

真实双用户与撤销证据见上述 2026-11-28 受管记录。早期 [业务集成记录](evidence/pipeshub-business-2026-11-27.json) 用的是合成私有资料，证明身份隔离与调用贯通，不能作为公开公司知识准确率。

## 4. 文档版本、索引与历史引用

**追问：上传了新版本，旧版本会不会因为更匹配而继续被搜出来？**

`DataCatalog.documents` 读取每个逻辑文档的最新修订，再按当前条件筛选。受管检索的 `_current_entries` 同样使用 latest-only 目录；新草稿或墓碑不会使旧的已发布版本重新进入当前检索。

版本历史是另一条接口。`DataCatalog.versions` 在授权范围内保留包括删除版本在内的历史元数据。`DataPlatformService.get_chat_reference` 要求指定版本当前可作为发布引用。历史列表可见、旧聊天保存过某个引用 ID、该引用此刻仍可读取，是三个分别检查的问题。

**追问：引用定位靠模型写的页码吗？**

平台证据包含片段 ID、文档版本 ID、来源 ID 和片段元数据。受管检索校验上游命中能否对应本地片段；无法唯一映射的命中被丢弃并标记不完整。年报的 PDF 页标记来源于提取流程，页码存在不等于表格结构或每项财务结论已正确。

测试：`test_data_catalog.py:test_latest_revision_before_filters_never_resurrects_old_match`、`test_managed_pipeshub.py:test_newer_draft_in_flight_hides_indexed_revision`、`test_newest_tombstone_hides_all_earlier_versions`、`test_citation_requires_exact_persisted_chunk_id_at_ordinal`。处理生命周期测试见 `tests/test_document_lifecycle.py`。

## 5. 写入、重试和结果未知

**追问：只读/确认写入/自动写入是否只是按钮状态？**

`runtime/write_operations.py:WriteOperations.submit` 在服务端拒绝只读写入。确认模式保存待审批的原始参数；自动模式进入同一执行回执流程。`_claim` 在数据库文档锁下领取 pending 操作，重复决定只返回既有回执。审批不能修改原始参数，也不能扩大调用者权限；真正调用前仍检查资源和服务 revision。

**追问：MCP 超时后重试会不会写两次？**

不能证明“没回执”就等于“没执行”。MCP 连接错误、取消或执行租约过期会保留 `unknown`，不会自动重放。相同 run 中的相同效果会复用既有操作记录，包括已成功或未知的操作。pending 操作 15 分钟过期。用户应先检查目标，再决定是否提出新请求。

这个保证限定为平台记录中的领取与执行流程。外部系统若不支持幂等键，平台无法声称端到端 exactly-once，也不能阻止用户在另一个 run 中主动提交相同业务效果。

**追问：为什么后台任务可以重试，而外部写入不自动重试？**

后台处理通过 `data_platform/outbox.py:OutboxRelay` 记录与 job 同事务提交的投递意图。Redis 接受消息后、标记投递前仍有崩溃窗口，所以采用 at-least-once 投递，并用执行租约、attempt 和终态检查处理重复。外部 MCP 写入可能已产生无法识别的副作用，采用保留未知回执的策略。两者不是一个重试规则。

测试：`test_write_operations.py` 覆盖只读无副作用、并发审批只执行一次、未知调用不自动重放、相同效果去重和不可替换审批参数。`test_outbox_delivery.py` 覆盖投递结果不确定、提交后中断和重放。真实模型写入同一本地目录并由前端读回，见 [逐项记录](acceptance/2026-11-30-progress.md) 的 2026-12-02 本地目录闭环，run `run_e79953adcb834d1aa3ce2c134987f066`；这是合成文件的真实工具链验证。

## 6. 评测分数究竟证明什么

**追问：groundedness=1，就能保证回答正确吗？**

不能。`evaluation/metrics.py:score_trace` 当前的 `groundedness` 是 `citation_support_proxy`：引用 ID 是否存在于检索或工具返回的可用证据集合。它没有逐项检查答案中的陈述是否被正文支持。

| 指标 | 当前算法 | 可说明的事实及限制 |
| --- | --- | --- |
| `recall_at_k`、`precision_at_k` | 期望证据 ID 与实际召回 ID 的集合重叠 | 依赖正确标注和相同片段粒度；不是自动识别语义相关性 |
| `context_relevance` | 同一证据重叠的代理指标 | 不是独立的相关性判断 |
| `citation_precision`、`groundedness` | 引用 ID 是否在可用证据中 | 有引用入口，不保证引用内容支持结论 |
| `answer_relevance` | 问题与答案的词集合重叠 | 同义改写可能低分；照抄问题可能得分 |
| `correctness` | 有符号数值包含检查加 token F1 | 能发现部分数字错误，不能验证期间、币种、单位、合并口径和推理 |
| 延迟、token、费用 | 实际 trace 观测存在时才记录 | 缺失保留未知；不能补成零 |

`AgentService` 的 success/partial 也主要检查停止原因、工具状态和引用 ID。success 表示本次执行满足这些契约，不是“所有事实正确”的结论。

需要的质量证据是预先标注的业务问题、原文依据、答案/拒答标准、固定检索 K 与返回粒度，以及独立内容复核。财务题要单独检查期间、币种、单位、合并口径、公式和数值来源。仅有简单算术或格式断言通过，不能发布业务 RAG 准确率。

测试：`tests/test_evaluation_platform.py`、`tests/test_evaluation_rules.py`。本节没有声称已完成 claim-level judge 校准或业务题集质量评审。

## 7. 三个可追踪的真实业务实例

以下是已有实测的回放索引。演示前应核对相同依赖与权限，重新运行会消耗模型/数据服务配额。历史 run 的结果不得当成刚刚复验。

### 实例 A：贵州茅台 2024 年报

- 来源：`https://static.cninfo.com.cn/finalpage/2025-04-03/1222993920.PDF`。历史记录保存 PDF SHA256 `5299f4940e2ce4e91084b73dc457d558b9d335fa76fbfee6227e4254eb7f4a30`，143 页。
- 路径：真实 PDF 提取 → 带页标记的正文 → PipesHub 私有索引 → 认证 ASGI 年报能力 → 实际远程模型。
- 最终复验：候选 `9c5da3cac6b6ee102527145d943c4774872edd71`；run `run_67a4b6d48a8544b5812a2cb44133ce69`；`final_live_probe.status=success`，4 条证据，精确 record、页引用和共享 trace 检查通过。
- 失败与修正：原始 PDF 在 1024/2048 MiB 限制下解析失败；Cloudflare 转换仅返回元数据而未采用。提取文本可用，但没有 OCR 或表格结构保证。早期请求为 `partial`，后续独立真实请求才取得最终通过记录。
- 边界：300 秒能力预算和 290 秒 HTTP 预算是该复验配置，不是观察延迟或服务 SLA。没有完整结论的独立内容评审。
- 证据：[年报记录](evidence/china-annual-report-2026-11-27.json)，尤其查看 `final_live_probe`，不要只取文件前面的首次失败。

### 实例 B：600519.SH 三表与增长分析

- 问题范围：2024-12-31，CNY，中国 A 股三表与可追踪增长计算。
- 路径：真实中国财务数据服务 → `china_finance` 业务能力 → 认证 API 与真实 FastAgent。
- 历史结果：能力 run `run_8f4784f8a9c84edc900196ea2561362a`；Agent run `run_1f6b4a7720de46c980c622608a16ff00`；三份原始来源、两份比较来源、期间和负债比率检查通过。
- 保存的计算结果：营收同比 `0.15711951294790794`、净利润同比 `0.15238682640365275`、同期间三年营收 CAGR `0.17188560107883522`。这些是历史返回快照的比值，应在展示时说明百分比换算。
- 边界：记录证明可由返回快照重算，尚未独立审计发行人原始报表；Agent 答案标记为 `unreviewed_acceptance_artifact`。不能据此宣称财务分析正确率 100%。
- 证据：[中国财务比较](evidence/china-financial-comparisons-2026-11-27.json)，复验入口 `scripts/verify_china_financial_business.py`。

### 实例 C：KO EPS 分析与明确的数据缺口

- 路径：正常运行时组装 → 原生财务能力 → FinRobot 流水线及真实提供方 → 认证 API 与真实 FastAgent。
- 历史结果：能力 run `run_9daaf141be814aef9ab8a4f4c526b6c6`；Agent run `run_aa21726cb5114ff3add6bf75a38f3448`；4 个 EPS 财报期、来源方法和引用检查通过。工具和 Agent 均为 `partial`。
- 正确的展示重点：保留 normalized/non-GAAP 口径；缺少营收共识时保存 `null`；答案明确说明营收缺口。集成检查通过所验证的是保留缺口的行为。
- 不能宣称：完整业绩覆盖或独立答案质量通过。已有记录明确写 `machine_contract_checks_only`。
- 证据：[认证 EPS 运行时与 Agent](evidence/earnings-agent-runtime-2026-11-27.json)；复验入口 `scripts/verify_earnings_agent.py`。

另有 KO 对 PEP/MNST/KDP 的 [真实显式同行调用](evidence/native-explicit-peers-2026-11-27.json)。它返回指定同行，但缺少目标有效税率，使用 21% 替代值，仍是 `partial`，适合作为假设披露示例。

**行业/竞品案例的缺口：** 当前已核对的 `pipeshub-business-2026-11-27.json` 用合成私有文档验证 `industry_research` 和 `competitor_analysis` 的贯通；记录同时声明 `public_company_facts_verified=false`。因此本文不把它们凑成真实公开业务内容样例。需要另外准备公开资料、逐项依据和内容复核。

## 8. 面试前的演示边界

推荐按一个短流程演示：展示依赖及版本 → 上传并发布资料 → 普通账号检索与引用 → 撤销授权后复查 → 展示一条真实财务分析及其缺口 → 展示评测失败样例和可重现命令。权限演示使用隔离账号与合成数据；业务质量展示使用注明来源的公开材料。

需要主动说明的限制：同进程聊天生命周期串行；BM25 有扫描上限；原文提取不能保证表格语义；引用 ID 校验不是事实审查；外部写入未知时不自动重放；本地目录句柄整页刷新后需要重新授权。以上限制比没有证据的吞吐量、准确率或“生产可用”口号更容易解释和复核。

本文本次验证仅包含源码、测试断言和已有证据核对，以及文档路径检查。当前候选的完整测试、性能数据和新业务题集结果应引用它们各自的报告，不能由本文替代。
