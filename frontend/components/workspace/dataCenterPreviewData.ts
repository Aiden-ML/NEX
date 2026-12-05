/** Synthetic standalone examples. Never use these records as connected backend results. */
export type DataModule =
  | 'overview'
  | 'knowledge'
  | 'databases'
  | 'cleaning'
  | 'jobs'
  | 'catalog'
  | 'connectors'
  | 'models'
  | 'explore'
  | 'governance';

type CubeMember = {
  id: string;
  label: string;
  sql: string;
  kind: 'measure' | 'dimension' | 'time';
  valueType: string;
};

type CubeModel = {
  id: string;
  name: string;
  table: string;
  description: string;
  preAggregation: string;
  refreshEvery: string;
  cacheState: '已命中' | '构建中' | '待刷新';
  lastBuilt: string;
  sdl: string;
  members: CubeMember[];
  rows: Record<string, string | number>[];
};

export type CatalogAsset = {
  id: string;
  name: string;
  source: string;
  category: '文档知识库' | '关系数据库' | '网页抓取' | '企业系统';
  version: string;
  chunks: number;
  qualityScore: number;
  status: 'published' | 'processing' | 'failed';
  aclScope: string;
  updatedAt: string;
};

export type IngestionJob = {
  id: string;
  assetName: string;
  source: string;
  pipeline: string;
  status: 'succeeded' | 'running' | 'failed' | 'queued';
  chunksIn: number;
  chunksOut: number;
  durationSec: number;
  startedAt: string;
  logs: string[];
};

export type Connector = {
  id: string;
  name: string;
  engine: string;
  endpoint: string;
  tables: number;
  syncMode: string;
  status: 'connected' | 'syncing' | 'error';
  scope: string;
  lastSync: string;
};

export type CleaningOperator = {
  id: string;
  name: string;
  stage: 'mapper' | 'filter' | 'deduplicator';
  description: string;
  paramLabel: string;
  paramValue: string;
  dropRate: number;
  enabled: boolean;
};

export const cubeModels: CubeModel[] = [
  {
    id: 'EnterpriseKnowledgeChunks',
    name: 'EnterpriseKnowledgeChunks',
    table: 'rag_warehouse.knowledge_chunks',
    description: '企业知识库切片规模、清洗质量分与向量化覆盖率语义模型',
    preAggregation: 'chunks_by_source_daily',
    refreshEvery: '15 minute',
    cacheState: '已命中',
    lastBuilt: '2026-11-29 18:45',
    sdl: `cubes:
  - name: EnterpriseKnowledgeChunks
    sql_table: rag_warehouse.knowledge_chunks
    data_source: default
    measures:
      - name: chunkCount
        type: count
      - name: avgQualityScore
        sql: quality_score
        type: avg
      - name: tokenVolume
        sql: "token_count / 1000.0"
        type: sum
    dimensions:
      - name: sourceName
        sql: source_name
        type: string
      - name: department
        sql: department
        type: string
      - name: indexedAt
        sql: indexed_at
        type: time
    pre_aggregations:
      - name: chunks_by_source_daily
        measures: [chunkCount, avgQualityScore, tokenVolume]
        dimensions: [sourceName, department]
        time_dimension: indexedAt
        granularity: day
        refresh_key:
          every: 15 minute`,
    members: [
      { id: 'chunkCount', label: '切片总数', sql: 'COUNT(*)', kind: 'measure', valueType: 'count' },
      {
        id: 'avgQualityScore',
        label: '平均清洗分',
        sql: 'AVG(quality_score)',
        kind: 'measure',
        valueType: 'avg',
      },
      {
        id: 'tokenVolume',
        label: '索引 Token (K)',
        sql: 'SUM(token_count) / 1000',
        kind: 'measure',
        valueType: 'sum',
      },
      {
        id: 'sourceName',
        label: '知识源名称',
        sql: 'source_name',
        kind: 'dimension',
        valueType: 'string',
      },
      {
        id: 'department',
        label: '归属部门',
        sql: 'department',
        kind: 'dimension',
        valueType: 'string',
      },
      { id: 'indexedAt', label: '入库日期', sql: 'indexed_at', kind: 'time', valueType: 'time' },
    ],
    rows: [
      {
        id: 'r1',
        sourceName: '产品研发规范库',
        department: '研发中心',
        indexedAt: '2026-11-24',
        chunkCount: 14820,
        avgQualityScore: 94.6,
        tokenVolume: 6420,
      },
      {
        id: 'r2',
        sourceName: '2025-2026 财报年报库',
        department: '财务投研',
        indexedAt: '2026-11-25',
        chunkCount: 22410,
        avgQualityScore: 96.2,
        tokenVolume: 11280,
      },
      {
        id: 'r3',
        sourceName: '制度流程与法务条款',
        department: '法务合规',
        indexedAt: '2026-11-26',
        chunkCount: 8940,
        avgQualityScore: 91.8,
        tokenVolume: 3890,
      },
      {
        id: 'r4',
        sourceName: '客户工单与故障知识',
        department: '技术支持',
        indexedAt: '2026-11-27',
        chunkCount: 19350,
        avgQualityScore: 88.4,
        tokenVolume: 7920,
      },
      {
        id: 'r5',
        sourceName: '行业研报与竞品库',
        department: '战略分析',
        indexedAt: '2026-11-28',
        chunkCount: 16120,
        avgQualityScore: 93.1,
        tokenVolume: 8510,
      },
    ],
  },
  {
    id: 'FinancialAnnualReports',
    name: 'FinancialAnnualReports',
    table: 'rag_warehouse.financial_metrics_fact',
    description: '上市公司年报财务科目、研发费用率与现金流语义指标层',
    preAggregation: 'financial_yearly_rollup',
    refreshEvery: '1 hour',
    cacheState: '已命中',
    lastBuilt: '2026-11-29 18:00',
    sdl: `cubes:
  - name: FinancialAnnualReports
    sql_table: rag_warehouse.financial_metrics_fact
    measures:
      - name: revenueBillion
        sql: revenue_cny_billion
        type: sum
      - name: rdRatioPct
        sql: rd_ratio_pct
        type: avg
      - name: grossMarginPct
        sql: gross_margin_pct
        type: avg
    dimensions:
      - name: companyName
        sql: company_name
        type: string
      - name: fiscalYear
        sql: fiscal_year
        type: string`,
    members: [
      {
        id: 'revenueBillion',
        label: '营业总收入 (亿元)',
        sql: 'SUM(revenue_cny_billion)',
        kind: 'measure',
        valueType: 'sum',
      },
      {
        id: 'rdRatioPct',
        label: '研发费用率 (%)',
        sql: 'AVG(rd_ratio_pct)',
        kind: 'measure',
        valueType: 'avg',
      },
      {
        id: 'grossMarginPct',
        label: '综合毛利率 (%)',
        sql: 'AVG(gross_margin_pct)',
        kind: 'measure',
        valueType: 'avg',
      },
      {
        id: 'companyName',
        label: '标的公司',
        sql: 'company_name',
        kind: 'dimension',
        valueType: 'string',
      },
      {
        id: 'fiscalYear',
        label: '财报年度',
        sql: 'fiscal_year',
        kind: 'dimension',
        valueType: 'string',
      },
    ],
    rows: [
      {
        id: 'f1',
        companyName: '星辰智算 2026',
        fiscalYear: '2026',
        revenueBillion: 128.6,
        rdRatioPct: 14.3,
        grossMarginPct: 46.8,
      },
      {
        id: 'f2',
        companyName: '华域云服 2026',
        fiscalYear: '2026',
        revenueBillion: 94.2,
        rdRatioPct: 11.8,
        grossMarginPct: 41.2,
      },
      {
        id: 'f3',
        companyName: '远景数科 2026',
        fiscalYear: '2026',
        revenueBillion: 76.5,
        rdRatioPct: 16.5,
        grossMarginPct: 52.4,
      },
    ],
  },
  {
    id: 'RetrievalTelemetry',
    name: 'RetrievalTelemetry',
    table: 'rag_warehouse.retrieval_events',
    description: '全链路混合检索命中率、重排耗时与权限裁剪监控模型',
    preAggregation: 'retrieval_hourly_rollup',
    refreshEvery: '5 minute',
    cacheState: '已命中',
    lastBuilt: '2026-11-29 18:50',
    sdl: `cubes:
  - name: RetrievalTelemetry
    sql_table: rag_warehouse.retrieval_events
    measures:
      - name: queryCount
        type: count
      - name: hitRate
        sql: "hit_at_3 * 100"
        type: avg
      - name: p95Latency
        sql: latency_ms
        type: number
    dimensions:
      - name: sourceName
        sql: collection_name
        type: string`,
    members: [
      { id: 'queryCount', label: '检索次数', sql: 'COUNT(*)', kind: 'measure', valueType: 'count' },
      {
        id: 'hitRate',
        label: 'Top-3 命中率 (%)',
        sql: 'AVG(hit_at_3) * 100',
        kind: 'measure',
        valueType: 'avg',
      },
      {
        id: 'p95Latency',
        label: 'P95 检索耗时 (ms)',
        sql: 'PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms)',
        kind: 'measure',
        valueType: 'number',
      },
      {
        id: 'sourceName',
        label: '目标集合',
        sql: 'collection_name',
        kind: 'dimension',
        valueType: 'string',
      },
    ],
    rows: [
      { id: 't1', sourceName: '财务年报库', queryCount: 3420, hitRate: 92.4, p95Latency: 148 },
      { id: 't2', sourceName: '产品研发规范库', queryCount: 4180, hitRate: 89.7, p95Latency: 132 },
      { id: 't3', sourceName: '客户工单库', queryCount: 2890, hitRate: 84.5, p95Latency: 176 },
      { id: 't4', sourceName: '法务合规库', queryCount: 1650, hitRate: 95.1, p95Latency: 118 },
    ],
  },
];

export const initialCatalogAssets: CatalogAsset[] = [
  {
    id: 'doc-101',
    name: '2026 年度合并财务报告（审计版）.pdf',
    source: 'PipesHub 企业文档源',
    category: '文档知识库',
    version: 'v4',
    chunks: 1420,
    qualityScore: 96.4,
    status: 'published',
    aclScope: '财务投研 / 高管层',
    updatedAt: '2026-11-29 16:20',
  },
  {
    id: 'doc-102',
    name: '企业多租户权限与数据分级管理办法.docx',
    source: 'PipesHub 企业文档源',
    category: '文档知识库',
    version: 'v2',
    chunks: 386,
    qualityScore: 93.8,
    status: 'published',
    aclScope: '全体员工（只读）',
    updatedAt: '2026-11-29 14:15',
  },
  {
    id: 'doc-103',
    name: 'erp_orders_financial_ledger（同步视图）',
    source: 'PostgreSQL 业务数仓',
    category: '关系数据库',
    version: 'v12',
    chunks: 9840,
    qualityScore: 98.1,
    status: 'published',
    aclScope: '财务投研 / 管理员',
    updatedAt: '2026-11-29 18:30',
  },
  {
    id: 'doc-104',
    name: 'Q4 竞品价格与渠道调研汇总.xlsx',
    source: '对象存储原始归档桶',
    category: '文档知识库',
    version: 'v1',
    chunks: 512,
    qualityScore: 81.2,
    status: 'processing',
    aclScope: '战略分析',
    updatedAt: '2026-11-29 18:48',
  },
  {
    id: 'doc-105',
    name: '历史扫描合同合集_2022.pdf',
    source: 'PipesHub 企业文档源',
    category: '文档知识库',
    version: 'v1',
    chunks: 0,
    qualityScore: 42.0,
    status: 'failed',
    aclScope: '法务合规',
    updatedAt: '2026-11-29 11:05',
  },
];

export const initialJobs: IngestionJob[] = [
  {
    id: 'job-8821',
    assetName: '2026 年度合并财务报告（审计版）.pdf',
    source: 'PipesHub 企业文档源',
    pipeline: 'ocr-layout -> dj-unicode-v1 -> hybrid-index',
    status: 'succeeded',
    chunksIn: 1580,
    chunksOut: 1420,
    durationSec: 42,
    startedAt: '2026-11-29 16:19:18',
    logs: [
      '[16:19:18] Intake received raw object s3://nex-raw/2026-annual-report.pdf (14.2 MB)',
      '[16:19:27] PDF layout parser extracted 184 pages, 62 tables, 1,580 candidate chunks',
      '[16:19:35] Data-Juicer service (unicode-whitespace-v1) retained 1,420 chunks (89.9%)',
      '[16:19:54] Embeddings generated (bge-m3 1024d) + BM25 inverted index committed',
      '[16:20:00] Version v4 published to collection finance-reports; outbox ACKed',
    ],
  },
  {
    id: 'job-8822',
    assetName: 'Q4 竞品价格与渠道调研汇总.xlsx',
    source: '对象存储原始归档桶',
    pipeline: 'xlsx-table -> dj-unicode-v1 -> hybrid-index',
    status: 'running',
    chunksIn: 610,
    chunksOut: 512,
    durationSec: 18,
    startedAt: '2026-11-29 18:48:02',
    logs: [
      '[18:48:02] Spreadsheet parser extracted 14 worksheets (4,820 rows)',
      '[18:48:11] Data-Juicer deduplicator removed 98 duplicate header blocks',
      '[18:48:18] Writing dense vectors to collection strategy-research (84%)...',
    ],
  },
  {
    id: 'job-8819',
    assetName: '历史扫描合同合集_2022.pdf',
    source: 'PipesHub 企业文档源',
    pipeline: 'remote-ocr -> dj-alphanumeric-filter',
    status: 'failed',
    chunksIn: 412,
    chunksOut: 0,
    durationSec: 29,
    startedAt: '2026-11-29 11:04:31',
    logs: [
      '[11:04:31] Remote OCR engine processed 48 low-DPI scanned pages',
      '[11:04:55] Data-Juicer alphanumeric_filter rejected 91.4% chunks (avg ratio 0.21 < 0.45)',
      '[11:05:00] ERROR: Quality gate failed — document held in draft, requires re-scan or threshold override',
    ],
  },
  {
    id: 'job-8818',
    assetName: 'erp_orders_financial_ledger（同步视图）',
    source: 'PostgreSQL 业务数仓',
    pipeline: 'pg-incremental-cdc -> cube-rollup-refresh',
    status: 'succeeded',
    chunksIn: 9840,
    chunksOut: 9840,
    durationSec: 11,
    startedAt: '2026-11-29 18:30:00',
    logs: [
      '[18:30:00] Postgres CDC pulled 312 delta rows since cursor 2026-11-29T18:15:00Z',
      '[18:30:08] Cube Store refreshed pre-aggregation financial_yearly_rollup',
      '[18:30:11] Sync completed with 0 schema drift errors',
    ],
  },
];

export const initialConnectors: Connector[] = [
  {
    id: 'conn-pg',
    name: 'PostgreSQL 业务数仓',
    engine: 'Cube SQL / Postgres 16',
    endpoint: 'postgres://warehouse.internal:5432/nex_rag',
    tables: 24,
    syncMode: '增量 CDC（每 15 分钟）',
    status: 'connected',
    scope: '财务投研 / 研发中心',
    lastSync: '2 分钟前',
  },
  {
    id: 'conn-pipeshub',
    name: 'PipesHub 企业文档源',
    engine: 'PipesHub Enterprise',
    endpoint: 'http://pipeshub.internal:8090/v1',
    tables: 18,
    syncMode: 'Webhook 实时入库',
    status: 'connected',
    scope: '全员受控目录',
    lastSync: '5 分钟前',
  },
  {
    id: 'conn-dj',
    name: 'Data-Juicer 清洗微服务',
    engine: 'Data-Juicer Sandbox v1.6.2',
    endpoint: 'http://data-juicer.internal:8095/v1/clean',
    tables: 7,
    syncMode: '入库流水线同步调用',
    status: 'connected',
    scope: '全部文本与 Office 文档',
    lastSync: '实时在线',
  },
  {
    id: 'conn-s3',
    name: '对象存储原始归档桶',
    engine: 'S3 / MinIO Cluster',
    endpoint: 's3://nex-preview-originals',
    tables: 6,
    syncMode: '保留宽限期 3600s',
    status: 'connected',
    scope: '原始文件留存与回溯',
    lastSync: '10 分钟前',
  },
];

export const initialOperators: CleaningOperator[] = [
  {
    id: 'fix_unicode_mapper',
    name: 'fix_unicode_mapper',
    stage: 'mapper',
    description: 'NFKC Unicode 规范化，修复 PDF/OCR 提取乱码与全角字符异常',
    paramLabel: 'normalization',
    paramValue: 'NFKC',
    dropRate: 0,
    enabled: true,
  },
  {
    id: 'whitespace_normalization_mapper',
    name: 'whitespace_normalization_mapper',
    stage: 'mapper',
    description: '折叠异常空白与断行，保留段落结构与 Markdown 表格边界',
    paramLabel: 'collapse_lines',
    paramValue: 'true',
    dropRate: 0,
    enabled: true,
  },
  {
    id: 'clean_html_mapper',
    name: 'clean_html_mapper',
    stage: 'mapper',
    description: '剥离网页采集残留脚本、导航栏噪声与无效样式标签',
    paramLabel: 'strip_boilerplates',
    paramValue: 'strict',
    dropRate: 1.4,
    enabled: true,
  },
  {
    id: 'text_length_filter',
    name: 'text_length_filter',
    stage: 'filter',
    description: '过滤过短页眉页脚与超长异常块，提高检索上下文信噪比',
    paramLabel: 'min_len',
    paramValue: '80',
    dropRate: 6.2,
    enabled: true,
  },
  {
    id: 'alphanumeric_filter',
    name: 'alphanumeric_filter',
    stage: 'filter',
    description: '拦截低信噪比扫描水印页与高符号乱码片段',
    paramLabel: 'min_ratio',
    paramValue: '0.45',
    dropRate: 3.1,
    enabled: true,
  },
  {
    id: 'document_minhash_deduplicator',
    name: 'document_minhash_deduplicator',
    stage: 'deduplicator',
    description: '基于 MinHash + LSH 消除跨数据源重复年报与相似段落',
    paramLabel: 'jaccard_threshold',
    paramValue: '0.82',
    dropRate: 8.5,
    enabled: true,
  },
  {
    id: 'pii_redaction_mapper',
    name: 'pii_redaction_mapper',
    stage: 'mapper',
    description: '入库前脱敏手机号、身份证号、邮箱与内部密钥串',
    paramLabel: 'mask_mode',
    paramValue: 'token_placeholder',
    dropRate: 0,
    enabled: true,
  },
];

export const throughputTrend = [
  { date: '11/23', chunks: 8420, passRate: 87.2 },
  { date: '11/24', chunks: 11250, passRate: 89.1 },
  { date: '11/25', chunks: 14680, passRate: 90.4 },
  { date: '11/26', chunks: 12940, passRate: 91.0 },
  { date: '11/27', chunks: 16320, passRate: 91.8 },
  { date: '11/28', chunks: 18490, passRate: 92.6 },
  { date: '11/29', chunks: 19840, passRate: 93.4 },
];

export const auditEvents = [
  {
    id: 'aud-1',
    time: '2026-11-29 18:42',
    actor: '管理员',
    action: '更新行级隔离策略',
    target: 'EnterpriseKnowledgeChunks',
    detail: '为财务投研角色启用 department = 财务投研 强制谓词',
  },
  {
    id: 'aud-2',
    time: '2026-11-29 16:20',
    actor: 'PipesHub Sync',
    action: '发布文档版本 v4',
    target: '2026 年度合并财务报告（审计版）.pdf',
    detail: 'Data-Juicer 清洗通过 1,420 切片，写入 finance-reports',
  },
  {
    id: 'aud-3',
    time: '2026-11-29 11:05',
    actor: 'Data-Juicer Gate',
    action: '拦截低质量入库',
    target: '历史扫描合同合集_2022.pdf',
    detail: 'alphanumeric_filter 通过率低于 45%，已挂起至人工复核',
  },
];
