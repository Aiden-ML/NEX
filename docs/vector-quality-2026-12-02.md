# 本地真实向量检索与质量边界

2026-12-02。当前已补齐独立 Qdrant 查询路线，并用本机已有 BGE-M3 权重完成真实对照。
最终开发集中文参考行召回为 **86.36%**，同轮 BM25 为 **59.09%**；
总体召回为 **88.64%**，同轮 BM25 为 **77.27%**。
英文召回为 **90.91%**，低于 BM25 的 **95.45%**。这些结果不代表答案准确率。

本记录面向面试演示和开发复核。所有题目均为已曝光开发集，尚无独立人工标签复核或保留测试集。
未提交、推送或发布；各次记录绑定自己的源码指纹，不把后续源码改动追认为已测候选。

## 真实依赖与运行范围

- embedding：现有 `bge-m3:latest`，1024 维，通过本机 `http://127.0.0.1:11434/v1` 实际生成向量。
  权重 digest 为 `7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab`。
- 向量库：独立容器 `nex-interview-qdrant-1202`，Qdrant `v1.18.0`，仅监听 `127.0.0.1:55446`。
  使用已有镜像，384 MiB 容器限额，无共享卷，不修改已有 TrustGraph 容器。
- 状态：每次对照建立独立 SQLite 数据库和专用 Qdrant collection，保留原始输入及实际返回片段供复核。
- 费用：本轮没有下载权重，没有调用付费 embedding 或托管生成服务。
- 边界：原受管 PipesHub API、query 与 indexing 服务本轮没有运行；该路线的历史证据保留，
  本次不能写成 PipesHub 同题集复验通过。

就绪及维度探测见 `data/qa-runtime/interview-vector-readiness.json`。
该探测实际返回三个 1024 维有限向量；中英文同义财务短语余弦相似度为 0.8781，
对无关短语为 0.2840。这个三条探测仅证明模型可调用，不替代下述题集效果测量。

## 固定题集与评分口径

原始来源是 Apple FY2024 四页财报，以及 Microsoft FY2025 利润表和分部报表。
来源 URL 与题目说明见[题集说明](../evals/business/README.md)和[来源清单](../evals/business/sources-v1.json)。
各轮复用相同原始快照和 50 道题，没有用参考答案生成 embedding，也没有按排名改动标签。

- 44 道可回答题：英文和中文各 22 道。
- 3 道资料不足题：不因返回空列表就计为正确拒答。
- 3 道权限题：同租户未授权两题、跨租户一题，要求不返回任何受限证据。
- 固定返回 K=10，使用生产解析、清洗、分块、发布及当前授权服务。
- `reference_span_recall_at_10` 检查正确文档的返回正文是否包含参考指标行。
  只忽略空白和大小写；完整行保留指标名称及比较列。
- `all_reference_spans_at_10_rate` 要求该题所有参考行都在返回正文中。

题集 SHA256：`3176d252e6fc271e92b52e9c7d16268b9431ff79350d680bec40cff415b0e0c4`。
最终原始快照 SHA256：

| 来源 | SHA256 |
| --- | --- |
| Apple FY2024 PDF | `af9646018330484238d357f1168ae74194fd768f4ea9921e4b2828c88309320c` |
| Microsoft FY2025 利润表 HTML | `b2029d4e58b6d72e0ce5fabc5c09d7a9565879351880ef7f13b606e9c6feb9b8` |
| Microsoft FY2025 分部表 HTML | `557f9448a9934a3ed079cb958dd0570b9f8e1588fd720d0a597c529747567590` |

HTML 隐藏标记处理改变了生产解析后的正文。因此，最终轮是同原始来源重解析，
不能称所有轮使用完全相同的片段。标题单独诊断则复用了旧数据库的 121 个片段，正文保持不变。

## 对照结果与负结果

| 实验 | 片段数 | 总体参考行召回@10 | 英文 | 中文 | 全参考行齐全率 |
| --- | --- | --- | --- | --- | --- |
| 原片段直接 dense embedding | 121 | 80.68% | 86.36% | 75.00% | 75.00% |
| 旧片段加标题，仅改 embedding 输入 | 121 | 86.36% | 88.64% | 84.09% | 81.82% |
| 仅清理隐藏 HTML 标记 | 119 | 80.11% | 93.18% | 67.05% | 75.00% |
| 隐藏标记处理加标题上下文 | 119 | 88.64% | 90.91% | 86.36% | 84.09% |
| 最终同轮 BM25 | 119 | 77.27% | 95.45% | 59.09% | 72.73% |

清理隐藏标记单独使用时，总体与中文召回下降；未将这个负结果隐藏。
标题单独诊断使题 `business-002` 从漏召回变为第 5 位命中，但 `business-011` 回退。
最终组合表现更好，不代表每题或每语言都改善，也不能用已曝光开发集宣称总体显著优胜。
随机版本 ID 可能改变同分排序；各次记录保留实际 ID 和排名。

最终仍未召回全部参考行的题为：`business-001`、`004`、`006`、`008`、`037`、`043`、`044`。
其中英文总收入题 `business-001` 仍漏召回，而 BM25 可以命中。
这说明继续验证组合策略有价值，但本轮没有添加未经验证的混合检索或 reranker。

最终 119 个片段来自 Apple 9 个、Microsoft 利润表 61 个、Microsoft 分部表 49 个。
该轮源码指纹为 `bce777039f96f96545855e99926ab7d31ace9a129ff8304e7383678ea757dd46`。
工具参数与引用修复冻结后，又在
`9801ab42ff2b285221f3124d619f62b8d750c1ea6c5302bed328277916203f73`
复跑同一题集，全部召回指标保持一致，并重新通过七项真实 HTTP 检查。
最终 BM25 第一参考行 MRR 为 0.4237，dense 为 0.6676。
MRR 只描述第一条参考行的位置，不证明多证据完整或答案正确。

## 实际接线与原文边界

`api/app.py` 在配置 Qdrant 时实际创建 `QdrantRetriever`；没有远端索引配置时保留 BM25。
受管 PipesHub 路线优先，配置验证仍要求选择一种索引发布方式。
应用创建的本地研究能力与 `rag_search` 共用同一 retriever。

Qdrant 查询使用当前调用者可访问的已发布版本，远端强制 tenant 和版本过滤。
返回后检查 point ID、chunk、ordinal、有限分数，并复查本地 ACL 与版本。
返回正文从本地持久化片段读取，不信任远端 payload 中的正文。

文档 embedding 输入为 `version.name + "\n" + chunk.text`，
payload 审计字段为 `embedding_input=document_title_and_chunk_v1`。
查询仍使用原问题；标题不会被写进返回的原文正文。
已有向量不会自动迁移。应建立新 collection 或通过正常重建、重新发布生成新向量。
历史片段和历史引用不会因这次配置变更被改写。

HTML 解析现在忽略显式 `hidden`、`aria-hidden=true`、`display:none` 和 `visibility:hidden` 内容，
并保持表格行、空列分隔及原文定位。这是静态 HTML 解析，不执行 CSS、脚本或浏览器渲染。
它不能保证所有动态网页和表格都被完整提取。

## 真实 HTTP 与回归验证

最终独立 API 使用同一实验数据库与 collection，经真实回环 TCP 调用能力端点。
七项检查均通过：ready 200、匿名 401、中文净利润查询命中英文原文、同租户无授权返回空、
跨租户返回空、授权立即有效、撤权立即有效。

该 API 使用明确的本地 header 身份模式，不是生产 bearer 认证验收，也不是浏览器验收。
其中 `rag_search` 返回的 method 为 `qdrant_dense`，不是仅验证 Qdrant 容器可访问。

相关 57 项测试全部通过、无跳过，用时 30.351 秒。
覆盖 Qdrant 发布与查询、当前版本与 ACL、伪造或失真结果、本地研究、已有 managed 路线、
BM25、HTML 行结构、真实源采集及 evaluator 缓存校验。
测试中的上游模拟与真实 HTTP 对照分别记录，不互相替代。

最终轮 dense P50/P95 为 499.17/550.16 毫秒；BM25 为 223.06/254.86 毫秒。
embedding 缓存按权重 digest 和原始输入字节复用实际本地向量，记录 3 次实际 HTTP 请求、
117 个新增向量和 49 次缓存命中。执行期间存在其他短时回归任务。
这些延迟不能用作冷启动、大语料、HTTP 负载、模型生成或生产容量承诺。

## 自主工具调用已贯通，答案质量未通过

本地 `qwen3:4b-instruct` 的四题自主 Agent 探测没有调用 `rag_search`，均返回 `partial`。
随后澄清财报检索提示的第二轮仍未调用工具。保留两次完整记录。
环境中该模型随后不再出现在实际服务列表；后续实验显式选择已安装的
`qwen3.5:4b-q4_K_M`，没有下载权重，也没有改写已保存的模型服务。

上游 GenericLLM 使用 aiohttp。先前只观察 httpx 的脚本没有捕获请求，
不能据此判定工具声明丢失。改为透明观察 aiohttp 后，确认请求实际包含 `rag_search`。
直接复用该 schema 的本地请求返回了 `request` 为 JSON 字符串、`limit` 位于外层的错误参数。
真实 schema 将 `SearchInput` 嵌套在 `request` 下，增加了小模型调用难度。

本轮只将标准 `rag_search` 改为平坦 `query / limit` 参数，保留原输入约束，
仍经过原执行器、可信身份、trace、结果和展示回调。其他业务工具的参数保持原样。
真实 FastMCP schema 与执行测试验证身份不可由模型覆盖、非法参数不会调用检索。
相关 28 项测试通过。原问题、财年和单位保留规则也已写入 Agent 指导。

平坦适配后的真实四题中，两个可回答题均实际调用了检索。
但工具调用成功不能替代答案质量：

| 案例 | 实际结果 | 编码助手对照原文的检查 |
| --- | --- | --- |
| 英文总收入 `business-001` | 检索改写问题后命中收入行，回答 281,724 百万美元 | 数值与原文一致；首轮引用 ID 带前置空格而标为 partial |
| 中文净利润 `business-002` | 一轮回答 97.29 billion，引用目录标题；保留问题约束后又把 101,832 当成 FY2024 | 两轮均有错误；正确 FY2024 比较列为 88,136 百万美元 |
| 资料不足 `business-045` | 后一轮实际检索并说明没有 FY2027，但额外把全年金额说成九个月 | 不能计作完全正确拒答 |
| 无权限 `business-048` | 没有返回受限内容，说明没有权限，状态 partial | 未观察到泄漏；不是总体拒答准确率 |

这些检查是编码助手复核，不是独立人工评审。
它们证明自主检索路径已通，也证明本地小模型的期间、单位和事实支持仍不可靠。
没有把执行状态 `success` 或有效引用 ID 当成答案正确。
后一轮中文答案虽然包含正确参考数值 88,136，却把它配到了错误年度。
因此，“参考数值出现在答案中”的自动检查也不能替代期间与主张审查。
这些真实反例已保存，后续改进需要对照它们复验，不能只看总分或成功状态。

引用空白问题已单独修复：仅当 strip 后的 ID 属于当前实际证据时，
将 `[证据: ID ]` 规范为 `[证据:ID]`。伪造、历史 ID 不会因此变成有效引用。
主 Agent 与子助手共享该处理，答案和 trace 保持一致；43 项相关回归通过。
这个修复检查的是引用身份，不能修复错误数字或错误年份。

这两轮没有调用托管模型，没有修改已保存模型服务配置。
它们是已曝光开发探测，不是正式生成准确率、拒答率或独立事实支持评分。
检索命中、HTTP 可查询和 Agent 正确选择工具是三个不同的验证项目。

## 复验入口与原始证据

从仓库根目录运行，使用已有依赖环境并显式设置 `PYTHONPATH`：

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
& $backendPython scripts/benchmark_business_vectors.py
& $backendPython scripts/verify_vector_http.py data/business-vector-v1/bad982e160ed
```

前一命令要求本机已有 BGE-M3 和隔离 Qdrant 服务，不下载权重。
每次产生新的 run 目录和 collection。后一命令重用指定实验状态，会正常授予并撤销一个测试 reader 权限。
`$backendPython` 的依赖布局与设置方法见[可复现运行说明](reproducibility.md)。

原始记录位于忽略目录，未随文档提交：

- 原 dense：`data/business-vector-v1/366ba36b9633/results.json`。
- 标题单独诊断：`data/business-vector-title-proof/a0d6f1ebe521/results.json`。
- 隐藏标记单独诊断：`data/business-vector-v1/ca3953fe9be6/results.json`。
- 组合初次复跑：`data/business-vector-v1/6ca332690ac1/results.json` 及 `retrieval-traces.jsonl`。
- 最终冻结复跑：`data/business-vector-v1/bad982e160ed/results.json` 及同目录 `http-results.json`。
- Agent 未调用工具记录：`6ca332690ac1/agent-results.json`、`agent-results-guidance-v2.json`。
- 实际调用与错年错数记录：`6ca332690ac1/agent-results-flat-rag.json`、`agent-results-query-preservation.json`。
- 回归：`data/qa-runtime/vector-final-regression.log`。
- 引用修复回归：`data/qa-runtime/citation-spacing-regression.log`。
- 可共享的汇总与逐题分数：[机器证据](evidence/vector-quality-2026-12-02.json)。

下一步针对已保存的错年、错数和错误期间样例验证生成质量，再测逐项引用支持及拒答。
独立人工复核、未曝光保留集、原生 PipesHub 同题集对照和生产部署重放仍未完成。

2026-12-03 后续已修复显式 HTML 表头与数据行分离，并保留了自主工具调用前后对照、
一次 BM25 回退及其修复，见[表格上下文验证](financial-context-2026-12-03.md)。
该记录限定为冻结命中的本地生成诊断，不能改写本页历史指标或总体生成质量结论。
