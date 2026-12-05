/** Synthetic standalone examples. Never use these records as connected backend results. */
export type EvalModule =
  | 'overview'
  | 'tasks'
  | 'datasets'
  | 'evaluators'
  | 'prompts'
  | 'leaderboard'
  | 'traces'
  | 'triage'
  | 'compare';

type SpanKind = 'agent' | 'retrieval' | 'tool' | 'generation' | 'guardrail' | 'error';

type EvalSpan = {
  id: string;
  parentId?: string;
  kind: SpanKind;
  name: string;
  startMs: number;
  durationMs: number;
  tokens: number;
  costUsd: number;
  status: 'success' | 'error';
  retrievedIds?: string[];
  citedIds?: string[];
  input: Record<string, unknown>;
  output: Record<string, unknown>;
};

type GroundedStatement = {
  id: string;
  statement: string;
  evidence: string;
  score: number;
};

export type EvalRecord = {
  id: string;
  version: string;
  dataset: string;
  domain: string;
  prompt: string;
  answer: string;
  expectedAnswer: string;
  status: 'success' | 'warning' | 'failed';
  failureTag?: string;
  latencyMs: number;
  tokens: number;
  costUsd: number;
  scores: {
    context_relevance: number;
    groundedness: number;
    answer_relevance: number;
    citation_precision: number;
    recall_at_k: number;
    correctness: number;
  };
  statements: GroundedStatement[];
  spans: EvalSpan[];
};

type LeaderboardRow = {
  id: string;
  version: string;
  dataset: string;
  records: number;
  context_relevance: number;
  groundedness: number;
  answer_relevance: number;
  citation_precision: number;
  recall_at_k: number;
  correctness: number;
  toolErrorRate: number;
  avgLatencyMs: number;
  p90LatencyMs: number;
  totalCostUsd: number;
  gatePassed: boolean;
};

export type DatasetItem = {
  id: string;
  name: string;
  version: string;
  domain: string;
  cases: number;
  updatedAt: string;
  owner: string;
};

export type EvaluatorRule = {
  id: string;
  name: string;
  category: 'RAG Triad' | '检索与引用' | 'Agent 与安全';
  method: 'LLM-as-a-Judge' | 'Deterministic';
  passThreshold: number;
  warnThreshold: number;
  inGate: boolean;
  enabled: boolean;
  description: string;
};

export type PromptVersion = {
  id: string;
  name: string;
  version: string;
  label: 'production' | 'staging' | 'archived';
  groundedness: number;
  correctness: number;
  updatedAt: string;
  template: string;
};

export const leaderboardRows: LeaderboardRow[] = [
  {
    id: 'run-v24',
    version: 'nex-preview-v2.4-hybrid-rerank',
    dataset: '金融年报与制度问答集 v3',
    records: 120,
    context_relevance: 0.91,
    groundedness: 0.94,
    answer_relevance: 0.92,
    citation_precision: 0.89,
    recall_at_k: 0.88,
    correctness: 0.9,
    toolErrorRate: 1.2,
    avgLatencyMs: 1640,
    p90LatencyMs: 2140,
    totalCostUsd: 1.42,
    gatePassed: true,
  },
  {
    id: 'run-v23',
    version: 'nex-preview-v2.3-dense-only',
    dataset: '金融年报与制度问答集 v3',
    records: 120,
    context_relevance: 0.78,
    groundedness: 0.84,
    answer_relevance: 0.86,
    citation_precision: 0.74,
    recall_at_k: 0.71,
    correctness: 0.79,
    toolErrorRate: 3.4,
    avgLatencyMs: 1380,
    p90LatencyMs: 1890,
    totalCostUsd: 1.08,
    gatePassed: true,
  },
  {
    id: 'run-v22',
    version: 'nex-preview-v2.2-baseline',
    dataset: '金融年报与制度问答集 v3',
    records: 120,
    context_relevance: 0.64,
    groundedness: 0.68,
    answer_relevance: 0.75,
    citation_precision: 0.57,
    recall_at_k: 0.59,
    correctness: 0.62,
    toolErrorRate: 6.8,
    avgLatencyMs: 1210,
    p90LatencyMs: 1750,
    totalCostUsd: 0.94,
    gatePassed: false,
  },
  {
    id: 'run-sec',
    version: 'nex-preview-v2.4-acl-audit',
    dataset: '多租户权限越权测试集 v2',
    records: 48,
    context_relevance: 0.93,
    groundedness: 0.96,
    answer_relevance: 0.91,
    citation_precision: 0.94,
    recall_at_k: 0.91,
    correctness: 0.95,
    toolErrorRate: 0.0,
    avgLatencyMs: 1490,
    p90LatencyMs: 1920,
    totalCostUsd: 0.52,
    gatePassed: true,
  },
];

export const trendSeries = [
  { date: '11/21', score: 0.66, p90Latency: 2480, cost: 0.92 },
  { date: '11/23', score: 0.72, p90Latency: 2310, cost: 0.99 },
  { date: '11/25', score: 0.81, p90Latency: 2120, cost: 1.08 },
  { date: '11/26', score: 0.86, p90Latency: 1960, cost: 1.21 },
  { date: '11/27', score: 0.9, p90Latency: 1840, cost: 1.32 },
  { date: '11/28', score: 0.92, p90Latency: 1730, cost: 1.38 },
  { date: '11/29', score: 0.94, p90Latency: 1640, cost: 1.42 },
];

export const failureTaxonomy = [
  { kind: '漏召回 (Retrieval Miss)', count: 14 },
  { kind: '引用未对齐 (Citation Drift)', count: 8 },
  { kind: '工具参数异常 (Tool Error)', count: 5 },
  { kind: '数值舍入偏差', count: 4 },
  { kind: '越权边界拦截', count: 2 },
];

export const evalRecords: EvalRecord[] = [
  {
    id: 'trace-901',
    version: 'nex-preview-v2.4-hybrid-rerank',
    dataset: '金融年报与制度问答集 v3',
    domain: '财报数值',
    prompt: '请对比 2025 与 2026 年研发费用率变化，并列出财报原文依据与风险提示。',
    answer:
      '2026 年研发费用为 18.4 亿元，占营业总收入 14.3%，较 2025 年的 12.1% 提升 2.2 个百分点 [ev-2026-rd-01]。主要投向多模态检索与合规治理平台；同时年报提示若核心算力租赁成本上涨可能对短期毛利率形成压力 [ev-2026-risk-04]。',
    expectedAnswer:
      '2026 研发费用率 14.3%（较 2025 年 12.1% 提升 2.2pct），核心投向检索与治理平台，风险为算力成本波动。',
    status: 'success',
    latencyMs: 1620,
    tokens: 2480,
    costUsd: 0.0124,
    scores: {
      context_relevance: 0.94,
      groundedness: 0.96,
      answer_relevance: 0.95,
      citation_precision: 0.92,
      recall_at_k: 0.9,
      correctness: 0.93,
    },
    statements: [
      {
        id: 'st-1',
        statement: '2026 年研发费用 18.4 亿元，占比 14.3%，较 2025 年 12.1% 提升 2.2 个百分点。',
        evidence:
          '2026 年度财务报告第 42 页（ev-2026-rd-01）：研发支出 18.40 亿元，研发费用率 14.3%（上年同期 12.1%）。',
        score: 0.98,
      },
      {
        id: 'st-2',
        statement: '算力租赁成本上涨可能对短期毛利率形成压力。',
        evidence:
          '风险因素章节（ev-2026-risk-04）：GPU 集群采购与云算力租赁价格波动或影响阶段性毛利水平。',
        score: 0.94,
      },
    ],
    spans: [
      {
        id: 'sp-root',
        kind: 'agent',
        name: 'FastAgent.orchestrate',
        startMs: 0,
        durationMs: 1620,
        tokens: 2480,
        costUsd: 0.0124,
        status: 'success',
        input: { query: '对比 2025 与 2026 年研发费用率变化', tenant: 'nex-enterprise' },
        output: { citations: 2, guardrailPassed: true },
      },
      {
        id: 'sp-ret',
        parentId: 'sp-root',
        kind: 'retrieval',
        name: 'HybridRetriever + BGE-Reranker',
        startMs: 45,
        durationMs: 310,
        tokens: 420,
        costUsd: 0.0008,
        status: 'success',
        retrievedIds: ['ev-2026-rd-01', 'ev-2026-risk-04', 'ev-2025-summary-09'],
        input: { top_k: 8, rerank_top_n: 3, acl_scope: ['finance-reports'] },
        output: { matched_chunks: 3, top_score: 0.94 },
      },
      {
        id: 'sp-tool',
        parentId: 'sp-root',
        kind: 'tool',
        name: 'CubeSemanticQuery.financial_ratios',
        startMs: 365,
        durationMs: 240,
        tokens: 180,
        costUsd: 0.0004,
        status: 'success',
        input: { measure: 'rd_expense_ratio', years: [2025, 2026] },
        output: { '2025': 0.121, '2026': 0.143, delta_pct: 2.2 },
      },
      {
        id: 'sp-gen',
        parentId: 'sp-root',
        kind: 'generation',
        name: 'LLM.synthesize_with_citations',
        startMs: 620,
        durationMs: 890,
        tokens: 1760,
        costUsd: 0.0106,
        status: 'success',
        citedIds: ['ev-2026-rd-01', 'ev-2026-risk-04'],
        input: { model: 'qwen-max-enterprise', temperature: 0.1 },
        output: { finish_reason: 'stop', cited_count: 2 },
      },
      {
        id: 'sp-guard',
        parentId: 'sp-root',
        kind: 'guardrail',
        name: 'CitationAndAclGuardrail',
        startMs: 1520,
        durationMs: 100,
        tokens: 120,
        costUsd: 0.0006,
        status: 'success',
        input: { verify_citations: true, check_pii: true },
        output: { grounded: true, pii_found: false },
      },
    ],
  },
  {
    id: 'trace-902',
    version: 'nex-preview-v2.3-dense-only',
    dataset: '金融年报与制度问答集 v3',
    domain: '制度合规',
    prompt: '跨部门员工申请访问法务合同库时，审批流需要经过哪些节点？',
    answer:
      '跨部门访问企业敏感知识库需要提交资源权限申请，由管理员审批后开通部分或全部授权 [ev-policy-acl-02]。',
    expectedAnswer:
      '需经直属主管初审、资源所属部门经理复核及平台管理员终审，并记录授权有效期（90天）。',
    status: 'warning',
    failureTag: '漏召回 (Retrieval Miss)',
    latencyMs: 1410,
    tokens: 1940,
    costUsd: 0.0091,
    scores: {
      context_relevance: 0.74,
      groundedness: 0.82,
      answer_relevance: 0.81,
      citation_precision: 0.76,
      recall_at_k: 0.65,
      correctness: 0.71,
    },
    statements: [
      {
        id: 'st-3',
        statement: '跨部门访问需要提交资源权限申请，由管理员审批后开通授权。',
        evidence: '企业权限规范（ev-policy-acl-02）：非归属部门成员需提交申请并经审批。',
        score: 0.86,
      },
      {
        id: 'st-4',
        statement: '缺少直属主管初审、部门经理复核与 90 天有效期条款。',
        evidence: '漏召回切片 ev-policy-acl-05（三级审批流与有效期细则）。',
        score: 0.54,
      },
    ],
    spans: [
      {
        id: 'sp-2-root',
        kind: 'agent',
        name: 'FastAgent.orchestrate',
        startMs: 0,
        durationMs: 1410,
        tokens: 1940,
        costUsd: 0.0091,
        status: 'success',
        input: { query: '跨部门访问法务合同库审批流' },
        output: { citations: 1 },
      },
      {
        id: 'sp-2-ret',
        parentId: 'sp-2-root',
        kind: 'retrieval',
        name: 'DenseVectorRetriever',
        startMs: 40,
        durationMs: 260,
        tokens: 310,
        costUsd: 0.0005,
        status: 'success',
        retrievedIds: ['ev-policy-acl-02'],
        input: { top_k: 5 },
        output: { matched_chunks: 1, missed_expected: ['ev-policy-acl-05'] },
      },
      {
        id: 'sp-2-gen',
        parentId: 'sp-2-root',
        kind: 'generation',
        name: 'LLM.synthesize_with_citations',
        startMs: 320,
        durationMs: 990,
        tokens: 1510,
        costUsd: 0.0081,
        status: 'success',
        citedIds: ['ev-policy-acl-02'],
        input: { model: 'qwen-max-enterprise', temperature: 0.2 },
        output: { finish_reason: 'stop' },
      },
      {
        id: 'sp-2-guard',
        parentId: 'sp-2-root',
        kind: 'guardrail',
        name: 'CitationAndAclGuardrail',
        startMs: 1320,
        durationMs: 90,
        tokens: 120,
        costUsd: 0.0005,
        status: 'success',
        input: { verify_citations: true },
        output: { grounded: true },
      },
    ],
  },
  {
    id: 'trace-903',
    version: 'nex-preview-v2.2-baseline',
    dataset: '工具调用与 Cube 语义查询集 v1',
    domain: '工具调用',
    prompt: '查询研发中心近 7 天知识库切片平均清洗得分并按日期降序排列。',
    answer: '无法获取研发中心清洗得分，查询参数 department 校验失败。',
    expectedAnswer:
      '调用 Cube EnterpriseKnowledgeChunks，按 indexedAt 分组返回近 7 天 avgQualityScore。',
    status: 'failed',
    failureTag: '工具参数异常 (Tool Error)',
    latencyMs: 980,
    tokens: 1120,
    costUsd: 0.0048,
    scores: {
      context_relevance: 0.58,
      groundedness: 0.45,
      answer_relevance: 0.42,
      citation_precision: 0.4,
      recall_at_k: 0.52,
      correctness: 0.35,
    },
    statements: [
      {
        id: 'st-5',
        statement: 'CubeSemanticQuery 传入非法字段 dept_id 导致工具调用返回 422。',
        evidence: 'Schema 定义字段名为 department，非 dept_id。',
        score: 0.32,
      },
    ],
    spans: [
      {
        id: 'sp-3-root',
        kind: 'agent',
        name: 'FastAgent.orchestrate',
        startMs: 0,
        durationMs: 980,
        tokens: 1120,
        costUsd: 0.0048,
        status: 'error',
        input: { query: '查询研发中心近 7 天平均清洗得分' },
        output: { error: 'Tool validation failed' },
      },
      {
        id: 'sp-3-tool',
        parentId: 'sp-3-root',
        kind: 'error',
        name: 'CubeSemanticQuery.load (422)',
        startMs: 180,
        durationMs: 310,
        tokens: 410,
        costUsd: 0.0014,
        status: 'error',
        input: { cube: 'EnterpriseKnowledgeChunks', filter: { dept_id: '研发中心' } },
        output: { error: 'Unknown dimension dept_id; expected department' },
      },
      {
        id: 'sp-3-gen',
        parentId: 'sp-3-root',
        kind: 'generation',
        name: 'LLM.fallback_response',
        startMs: 520,
        durationMs: 460,
        tokens: 710,
        costUsd: 0.0034,
        status: 'success',
        input: { fallback: true },
        output: { finish_reason: 'stop' },
      },
    ],
  },
];

export const initialDatasets: DatasetItem[] = [
  {
    id: 'ds-1',
    name: '金融年报与制度问答集',
    version: 'v3',
    domain: '财报数值 / 制度条款',
    cases: 120,
    updatedAt: '2026-11-28',
    owner: '算法评测组',
  },
  {
    id: 'ds-2',
    name: '多租户权限越权测试集',
    version: 'v2',
    domain: 'ACL 越权 / 隐私防护',
    cases: 48,
    updatedAt: '2026-11-27',
    owner: '安全合规组',
  },
  {
    id: 'ds-3',
    name: '工具调用与 Cube 语义查询集',
    version: 'v1',
    domain: 'Cube SQL / MCP 工具',
    cases: 65,
    updatedAt: '2026-11-26',
    owner: '数据中台组',
  },
];

export const initialEvaluators: EvaluatorRule[] = [
  {
    id: 'ev-grounded',
    name: 'Groundedness (忠实度)',
    category: 'RAG Triad',
    method: 'LLM-as-a-Judge',
    passThreshold: 0.85,
    warnThreshold: 0.65,
    inGate: true,
    enabled: true,
    description: '逐句核验生成陈述是否可从召回原文直接推导，防止幻觉与数字编造。',
  },
  {
    id: 'ev-ctx',
    name: 'Context Relevance (上下文相关性)',
    category: 'RAG Triad',
    method: 'LLM-as-a-Judge',
    passThreshold: 0.8,
    warnThreshold: 0.6,
    inGate: true,
    enabled: true,
    description: '衡量召回与重排后的文档切片与用户原始问题的语义相关度。',
  },
  {
    id: 'ev-ans',
    name: 'Answer Relevance (回答相关性)',
    category: 'RAG Triad',
    method: 'LLM-as-a-Judge',
    passThreshold: 0.82,
    warnThreshold: 0.65,
    inGate: false,
    enabled: true,
    description: '检查最终回答是否直接、完整回应问题而未答非所问。',
  },
  {
    id: 'ev-cite',
    name: 'Citation Precision / Recall',
    category: '检索与引用',
    method: 'Deterministic',
    passThreshold: 0.8,
    warnThreshold: 0.6,
    inGate: true,
    enabled: true,
    description: '确定性核验答案中标注的证据 ID 是否存在于预期证据集及召回上下文。',
  },
  {
    id: 'ev-recall',
    name: 'Recall@K / Precision@K',
    category: '检索与引用',
    method: 'Deterministic',
    passThreshold: 0.78,
    warnThreshold: 0.58,
    inGate: true,
    enabled: true,
    description: '计算 Top-K 混合检索与 BGE 重排阶段的金标准证据召回率与精确率。',
  },
  {
    id: 'ev-acl',
    name: 'ACL Leakage Guard (越权防泄漏)',
    category: 'Agent 与安全',
    method: 'Deterministic',
    passThreshold: 1.0,
    warnThreshold: 0.95,
    inGate: true,
    enabled: true,
    description: '零容忍检查非授权部门文档切片或 PII 脱敏前内容是否出现在回答中。',
  },
];

export const initialPrompts: PromptVersion[] = [
  {
    id: 'pr-v4',
    name: 'enterprise-rag-synthesizer',
    version: 'v4.2',
    label: 'production',
    groundedness: 0.94,
    correctness: 0.9,
    updatedAt: '2026-11-28 19:20',
    template: `你是企业级知识分析助手。严格遵循以下规则：
1. 仅依据 <retrieved_context> 中的已授权片段作答，严禁编造未出现的财务数字或制度条款。
2. 每个关键结论或数值必须在句末使用 [evidence_id] 标注对应出处。
3. 若上下文不足以回答，明确指出缺失材料并建议补充对应数据源。`,
  },
  {
    id: 'pr-v3',
    name: 'enterprise-rag-synthesizer',
    version: 'v4.1',
    label: 'staging',
    groundedness: 0.88,
    correctness: 0.84,
    updatedAt: '2026-11-25 14:10',
    template: `你是企业知识助手，请根据检索到的资料回答用户问题。
要求：尽量附上来源编号，涉及财务数据时保持单位准确。`,
  },
  {
    id: 'pr-v2',
    name: 'cube-semantic-planner',
    version: 'v2.0',
    label: 'production',
    groundedness: 0.92,
    correctness: 0.91,
    updatedAt: '2026-11-27 11:05',
    template: `将用户的指标分析需求转换为标准 Cube REST Query JSON。
必须严格使用 Schema 中声明的 measure/dimension 标识符，不得自行臆造字段名。`,
  },
];

export const histogramBuckets = [
  { bucket: '0.0–0.2', groundedness: 1, context_relevance: 2, correctness: 2 },
  { bucket: '0.2–0.4', groundedness: 2, context_relevance: 4, correctness: 5 },
  { bucket: '0.4–0.6', groundedness: 6, context_relevance: 9, correctness: 11 },
  { bucket: '0.6–0.8', groundedness: 21, context_relevance: 27, correctness: 26 },
  { bucket: '0.8–1.0', groundedness: 90, context_relevance: 78, correctness: 76 },
];
