# 中国市场财务能力

平台以中国市场分析为主。FMP 与 SEC 为美股数据选配，不是中国市场的配置前提。
中国数据层通过独立 HTTP 适配器连接 AKTools，API 进程只使用现有 httpx，
不导入 AKShare、pandas 或本地模型。AKTools 可放在其他服务器上运行。

## 已实现的数据边界

`providers/china_finance.py` 的报表入口读取 `stock_financial_report_sina` 的三种报表。
每次批次依次请求利润表、资产负债表和现金流量表，不自动重试。
可通过部署方提供的 Bearer Token 连接启用了访问令牌的 AKTools。
凭据不进入 Agent 工具参数、证据或公开错误。

`financial_data/china.py` 处理 A 股代码和报表口径：

- 接受 `600519`、`sh600519`、`600519.SH` 等形式，保留深市代码前导零。
- 校验交易所与代码一致，只使用人民币合并报表。
- 保留源数值、公告日期、修订时间和原始行；同报告期优先使用较新的修订。
- 区分全年、年初至今累计流量和期末资产负债存量。
- 缺失值保留为 null，零值保持为零；不把三季累计值当作单季或全年。

`capabilities/china_finance.py` 已将三表和计算快照接入 `financial_analysis`。
支持同口径同比、毛利率、净利率、资产负债率、流动比率、经营现金流/净利润、
经营现金流减购建长期资产现金支出，并复用 FinRobot 计算三年同期间营收 CAGR。
年初至今累计值只与上年同期比较，不拼造单季或 TTM 数据。

## 业务调用与配置

```dotenv
AGENTIC_RAG_CHINA_FINANCE_URL=http://your-private-data-server:8080
AGENTIC_RAG_CHINA_FINANCE_TOKEN=
```

`URL` 为 AKTools 服务地址；启用共享访问令牌时再设置 `TOKEN`。
仅执行中国报表分析不要求模型 Key、FMP 或 SEC。Fast Agent 的最终回答仍使用已配置的模型 API。
API 进程不自动加载 `.env` 文件，部署程序需要注入环境变量。

统一接口为 `POST /v1/capabilities/financial_analysis/execute`，需要平台认证：

```json
{"arguments":{"ticker":"600519.SH","market":"CN","analysis":"financial_statements","report_date":"2024-12-31"}}
```

`market` 和 `analysis` 默认 `auto`：六位 A 股代码自动走中国财务报表分析，
非中国代码保持原生股票研究默认行为。`report_date` 可省略，省略时选择三表共同的最新期末。
指定期间没有同口径三表时返回 404，不自动替换成最新报告。
来源金额缺失保留 null，零分母与非正增长基期不生成比例或增长率。

返回当期三份 `source_data` 证据和一份 `computed_result` 快照；证据包含原始来源链接、
字段映射、公告日期、修订时间和 run_id。计算值不冒充原始披露数据。
同比和三年 CAGR 有计算结果时，另返回相应比较期的利润表证据。
`comparison_income_statements` 保存这些比较期快照；计算证据中的
`metric_source_evidence_ids` 将每项指标关联到其实际使用的来源 ID。
同比引用当期和上年同期，三年 CAGR 引用当期和三年前同期。
缺少比较数据时不生成虚构的历史来源，该项指标为 null，来源 ID 列表为空。
核心来源字段或上年同期利润表缺失时返回 `partial`；其他缺失指标保留 null。
查询和计算不自动重试。

A 股 DCF、LBO、DDM、同行估值和完整股票研究尚未适配。
请求这些原生方法分析 A 股会明确拒绝，避免沿用未配置的美国市场假设。

## 指定同行的财务报表比较

统一入口使用 `analysis=peer_comparison`，必须给出 `peers` 和精确的 `report_date`。
`peers` 为 1 至 5 家明确的 A 股公司代码；不能包含目标公司，规范化后不能重复。
混合中美市场、缺少期间、非季末期间、同行代码不合法或同时开启市场数据时，在请求数据前拒绝。
这一入口执行报表指标比较；原生独立 `peer_comparison` 工具仍保持原来的非 A 股行为。

```json
{"arguments":{"ticker":"600519.SH","market":"CN","analysis":"peer_comparison","peers":["000858.SZ","000568.SZ"],"report_date":"2024-12-31"}}
```

`capabilities/china_peers.py` 复用已有三表分析服务，不重复实现报表清洗和增长计算。
它依次查询各家公司，相同报告期、人民币合并口径一致；不自动选股，不用其他报告期补缺。
目标公司的数据查询失败会终止调用。同行失败则保留其代码和安全错误码，整体返回 `partial`。

返回 `companies` 对齐营业收入、合并净利润、归母净利润、总资产、经营现金流和已计算指标。
每家公司保留自身 `evidence_ids`，所有来源和计算证据共用本次 run_id。
`benchmarks` 返回各指标的同行中位数、样本数、实际参与的公司，以及目标值减同行中位数的差额。
目标公司不参与同行中位数；缺失值不按零处理，样本减少会附带告警。
比率及其差额为小数，经营现金流减资本支出的金额及其差额为人民币元。
没有可用同行样本时，中位数与差额保留 null。

同行集合由调用方选择，返回 `peer_selection=caller_selected`。
本接口不独立验证行业相似性，不产生 P/E、目标价或投资建议。
2026-11-27 使用茅台、五粮液、泸州老窖的 2024 年报三表完成真实接口与 Agent 验证，
返回 19 份证据，来源数值、中位数、三家公司与比较快照的引用检查通过。
111 项本地测试通过；来源内容未经过独立财务审计。
观测见 [`china-peer-comparison-2026-11-27.json`](evidence/china-peer-comparison-2026-11-27.json)。

复验脚本 `scripts/verify_china_peer_comparison.py` 从 stdin 接收 AKTools 的 `base_url`
和可选 `token`；带 `--agent` 时增加 `model_connection`，会消费真实模型额度。
脚本的样本公司和报告期固定为本节用例，输出不含凭据或报告正文。

## 可选市场数据

`financial_analysis` 支持 `include_market_data=true`，为 A 股三表分析附带三个独立来源：

| 字段 | 来源 | 返回单位 |
| --- | --- | --- |
| `market_context.quote` | 腾讯 `stock_zh_a_hist_tx` 未复权收盘价 | 元/股 |
| `market_context.capital` | 巨潮 `stock_share_change_cninfo` 已公告股本 | 股，保留源万股值 |
| `market_context.treasury` | 中债 `bond_china_yield` 的国债十年期曲线 | 小数，保留源百分数 |

```json
{"arguments":{"ticker":"600519.SH","report_date":"2024-12-31","include_market_data":true,"market_date":"2026-11-27"}}
```

`market_date` 与财务报告期独立，不能把两者当作同一天的快照。
不传时使用服务器的中国日历日期；显式传入时必须同时开启 `include_market_data`，且日期不早于 1990 年。
行情和利率请求窗口为该日前 14 个自然日，只选择不晚于该日的收盘价。
股本的生效日、公告日和利率日期不能晚于实际收盘价日期。
缺少公告日期的股本记录不参与选择；同一最新日期出现冲突值时拒绝结果。
历史供应商记录仍可能被修订，本接口不提供不可变的历史回测档案。

默认调用不请求市场数据。开启后额外返回三份 `source_data`，
`metadata.purpose=market_context`，包含原始来源链接、获取时间和关联 run_id。
请求的市场数据不可用时，三表和已计算指标仍返回，`market_context=null`，整体状态为 `partial`。
平台不会因此自动换数据源或重试。该部分不导入 AKShare、pandas 或模型权重。

分层职责为 `providers/china_finance.py`（HTTP 与边界）、
`financial_data/china_market.py`（日期、单位和来源选择）、
`capabilities/china_market.py`（结构化结果与证据）。未使用美国利率、美元转换或隐含风险溢价。
中国国债收益率是观测数据，不能直接等同于已完成 WACC 或 DCF 估值。

2026-11-27 真实 API 与 Agent 复验通过。105 项本地测试通过。
验证脚本增加 `--market-date 2026-11-27`，检查单位换算、日期约束、证据和真实工具调用。
结果见 [`china-market-business-2026-11-27.json`](evidence/china-market-business-2026-11-27.json)。
免费接口存在限流和授权差异；本轮东方财富返回 429 后未重试，雪球返回 502 后未采用。
最终配置使用上表三个来源，不依赖这两个失败接口。

## 真实连接复验

先准备可用 AKTools 服务。在仓库根目录运行：

```powershell
'{"base_url":"http://127.0.0.1:8098"}' |
    uv run --no-sync python scripts/verify_china_financial_data.py --ticker 600519.SH
```

启用访问令牌时，使用部署密钥管理器在 stdin JSON 中提供 `token`，不要写入命令示例或 Git。
实测使用 AKTools 0.1.13、AKShare 1.20.70，三表共同报告期为 2026-09-30，
利润与现金流按年初至今累计口径返回。该检查不代表独立财务正确性审计。
见[三表来源与标准化回执](evidence/china-financial-data-2026-11-27.json)。

`scripts/verify_china_financial_business.py` 进一步验证真实来源经过认证 ASGI 业务接口。
同样从 stdin 读取 `base_url` 和可选 `token`。带 `--agent` 时增加 `model_connection`，
验证真实模型调用统一财务工具、来源引用和共享 run_id。
2026-11-27 对 600519.SH 的 2024-12-31 合并三表验证通过，模型调用 1 次财务工具，
返回 4 份证据。自动检查覆盖执行、来源、计算一致性和引用身份，不代替独立内容评审。
观测结果见 [`china-financial-business-2026-11-27.json`](evidence/china-financial-business-2026-11-27.json)。
后续已补齐上年同期和三年前同期利润表的证据链。
真实 600519.SH、2024-12-31 复验返回 5 份来源与 1 份计算证据，
同比和三年 CAGR 均可从引用的来源金额重算。真实 Agent 调用和引用检查通过。
结果见 [`china-financial-comparisons-2026-11-27.json`](evidence/china-financial-comparisons-2026-11-27.json)。

## 真实年报资料验证

2026-11-27 使用巨潮资讯的贵州茅台 2024 年年度报告验证内部年报分析。
原 PDF 共 143 页、3,626,217 字节。原生 PDF 解析在 1GB 和 2GB 服务限制下均出现 OOM；
本轮没有将这条路径标为通过。Cloudflare 文档转换只返回元数据与空页标题，也未采用。

验收准备程序用 pypdf 7.2.0 提取完整文本，在每行添加原 PDF 页序标记，
保留来源链接和原文件 SHA256。该准备程序是本地验收辅助，不是平台已上线的自动转换功能。
文本随后通过 PipesHub 的真实上传、解析、远程 Embedding 和向量索引。
该路径的解析与索引完成；分类因模型不支持 `response_format=json_schema` 未完成。

Cloudflare Embedding 在原批次大小下曾拒绝超限请求。
在隔离验收服务中设置 `PIPESHUB_EMBED_TOKEN_LIMIT=512`、
`EMBEDDING_BATCH_CONCURRENCY=2` 后，完整文本入库完成，索引服务限制保持 1GB。
这是本轮资料的观测结果，不是所有文档的资源保证，也不证明该分段配置的检索质量最优。

`scripts/verify_pipeshub_annual_report.py` 从 stdin 接收已有索引文档的配置：
`base_url`、`tenant_id`、`user_id`、`token`、`record_id`、`company`、`year`、
`expected_texts`。使用普通用户 Token，已知原文片段作为检索正控制。
脚本验证精确文档范围、原文命中、业务状态、页码和 Trace；它会创建研究会话并消费模型额度。
使用部署密钥管理器提供 stdin，不能将实际 Token 写入 Git。

完整观测与失败项见
[`china-annual-report-2026-11-27.json`](evidence/china-annual-report-2026-11-27.json)。
首次年报研究误将精确限定的文件当目录导航，结果为 `partial`。
补充按文件读取的提示后，后续原生会话的 28 次工具调用均完成，没有再调用导航工具。
但是该次分析超过平台默认 120 秒能力预算，认证接口返回 504。
随后读取原生会话确认它已完成，不代表平台接口验收通过。
随后使用可配置预算重新发起真实认证 ASGI 请求：能力预算 300 秒，PipesHub 请求超时 290 秒。
新请求返回 `success`，精确文档范围、已知原文、正文页码、共享 Trace 均通过，返回 4 份证据。
该结果覆盖已经提取并入库的真实年报文本；不包含原生 PDF 低内存解析、模型分类或独立内容评审。
普通请求仍保持原来的默认预算，部署方应为长报告配置相应等待期限。

公开免费来源用于当前开发验收；企业使用和数据转发需匹配数据源授权，
数据适配层可替换为有授权的服务。
参考 [AKTools 调用规则](https://aktools.akfamily.xyz/guide/usage/)、
[AKShare 财报接口](https://akshare.akfamily.xyz/data/stock/stock_finance.html)。

## 原始年报金额抽核

已渲染并查看上述原 PDF 第 5 页，核对人民币元单位、2024/2023 年列和原始金额。
现有 Sina 合并报表快照经平台标准化后的营业收入、归母净利润、经营现金净额、总资产和基本 EPS，
两个年度共 10 个值均与该页一致；4 项可由金额直接重算的同比与披露百分比一致。
EPS 的披露增幅保留为原值，本次没有用已四舍五入的 EPS 反推其计算基础。

该检查只覆盖一家公司、两个年度和五个字段，是 AI 辅助抽核。
它没有覆盖合并净利润、全部报表、三年 CAGR、最终答案或全部引用，也不等于独立人工财务评审。
记录见 [原始年报抽核](evidence/china-source-spotcheck-2026-11-27.json)。
