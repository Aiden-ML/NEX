# 公开财报开发题集

这套开发集检查真实公开财报的解析和检索。50 题由编码助手依据三份官方资料编写，
尚无独立人工复核，也不是保留测试集。答案不参与检索排序或模型输入。

题目包含英文 24 题、中文 26 题；44 题可回答，3 题资料不足，3 题检查权限边界。
部分题需要计算、选择财年与季度、区分 GAAP 和非 GAAP，或比较不同公司的报告期间。
公司财报的具体来源和期间见 `sources-v1.json` 与每题的 `note`。

## 零付费检索

从仓库根目录执行，使用已安装依赖的 Python：

```powershell
$backendPython = 'C:\path\to\workspace\fast-agent\.venv\Scripts\python.exe'
$env:PYTHONPATH = (Resolve-Path .\src).Path
& $backendPython scripts/benchmark_business_retrieval.py --download
```

首次运行从官方 HTTPS 地址下载原始 PDF/HTML 到忽略目录
`data/business-statements-v1`。快照保存 SHA256 和字节数。
随后省略 `--download`，正常复跑不访问网络。
同一缓存中的原始字节改变时，命令拒绝运行；需要更新资料时使用新的 `--cache` 目录。

脚本在临时 SQLite 数据库中使用实际解析、清洗、分块、发布和权限服务。
两个检索臂使用相同资料、生产默认分块和 K=10：当前 BM25 与唯一词重叠诊断基线。
词重叠基线共用 `_terms`；修改分词会影响两个臂，因此前后收益属于分词修改，不能全部归因于 BM25。
本脚本不替代受管 PipesHub 向量检索，不会调用 embedding、搜索或模型。

可用 `--capacity-requests 100` 分别测并发 1、5、10；每组最多允许 1000 次请求。
这是同进程服务调用，未经过 HTTP，也不包含模型生成。延迟计时从获得并发许可后开始，
不包含等待并发许可的时间。常驻开发服务、操作系统和机器负载都会影响结果。

## 评分边界

`reference_span_recall_at_10` 检查原始参考行是否出现在正确文档的返回片段中，
只忽略空白和大小写。参考行保留指标名称与完整比较列，不使用裸数字作为支持依据。
`all_reference_spans_at_10` 要求该题全部参考行命中。
`reciprocal_first_reference_rank` 只描述第一条参考行的位置，不代表多证据齐全。

资料不足题不因检索为空而获得“拒答正确”分数。权限题要求没有任何证据返回。
命中参考行仍不能证明选对列、读对单位、计算正确或每项陈述都有支持。
这些答案质量项目在零付费报告中明确标为 `NOT_RUN`。

报告保存候选 HEAD、当前源码逐文件 SHA256、题集与原始资料 SHA256。
开始与结束源码不同则拒绝产出成功报告。
生产片段 ID 使用正常随机分配；相同得分下的 ID 顺序可能跨重新入库运行变化，
因此保存实际返回片段和排名，不能承诺逐位相同的排序或延迟。

## 付费生成试跑

付费调用使用 `scripts/pilot_business_generation.py`，需要已有费用预留与输入冻结凭据。
模型连接通过标准输入提供，不从仓库中搜索密钥，不向日志写入密钥。
它复用生产 `evidence_synthesis_message` 和 `AgentService.synthesize`，
只测证据综合，不测自主工具选择、浏览器端到端或完整聊天流程。

固定协议、失败记录、停止条件与下一步决定见
[面试补强记录](../../docs/interview-readiness.md)。
自动数值检查只验证符号和数量级出现，不代表单位、期间、推理或逐项事实正确。
