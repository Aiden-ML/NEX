'use client';

import { useMemo, useState, type FormEvent } from 'react';
import {
  Activity,
  BookOpen,
  Boxes,
  Database,
  Filter,
  GitBranch,
  HardDrive,
  ShieldCheck,
  Sparkles,
  Terminal,
} from 'lucide-react';
import { notifications } from '@/lib/notifications';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import { usePlatform } from '../platform/PlatformProvider';
import {
  type DataModule,
  type CatalogAsset,
  type IngestionJob,
  type Connector,
  type CleaningOperator,
  cubeModels,
  initialCatalogAssets,
  initialJobs,
  initialConnectors,
  initialOperators,
} from './dataCenterPreviewData';

/** Own local-only console drafts and calculations; no server operations run here. */
export function useDataCenterPreview() {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const { state } = usePlatform();
  const { session } = useBackend();
  const isAdmin = session ? session.role === 'admin' : state.profile.role === 'admin';

  const [activeModule, setActiveModule] = useState<DataModule>(session ? 'catalog' : 'overview');

  // Catalog & Lineage state
  const [assets, setAssets] = useState<CatalogAsset[]>(initialCatalogAssets);
  const [assetQuery, setAssetQuery] = useState('');
  const [assetStatusFilter, setAssetStatusFilter] = useState('all');
  const [inspectAsset, setInspectAsset] = useState<CatalogAsset | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [newAssetName, setNewAssetName] = useState('');
  const [newAssetSource, setNewAssetSource] = useState('PipesHub 企业文档源');

  // Connectors state
  const [connectors, setConnectors] = useState<Connector[]>(initialConnectors);
  const [connectorModalOpen, setConnectorModalOpen] = useState(false);
  const [newConn, setNewConn] = useState({
    name: '',
    engine: 'PostgreSQL / Cube SQL',
    endpoint: '',
    scope: '全员受控目录',
  });
  const [testingConnId, setTestingConnId] = useState<string | null>(null);

  // Jobs state
  const [jobs, setJobs] = useState<IngestionJob[]>(initialJobs);
  const [jobFilter, setJobFilter] = useState('all');
  const [inspectJob, setInspectJob] = useState<IngestionJob | null>(null);

  // Data-Juicer state
  const [operators, setOperators] = useState<CleaningOperator[]>(initialOperators);
  const [sampleKind, setSampleKind] = useState<'finance' | 'web' | 'pii'>('finance');
  const [recipeRunning, setRecipeRunning] = useState(false);

  // Cube Models & Explore state
  const [selectedCubeId, setSelectedCubeId] = useState(cubeModels[0].id);
  const [modelEdits, setModelEdits] = useState<Record<string, string>>(() =>
    Object.fromEntries(cubeModels.map((m) => [m.id, m.sdl]))
  );
  const [schemaQuery, setSchemaQuery] = useState('');
  const [selectedMeasures, setSelectedMeasures] = useState<string[]>(['chunkCount']);
  const [selectedDimensions, setSelectedDimensions] = useState<string[]>(['sourceName']);
  const [granularity, setGranularity] = useState('day');
  const [chartType, setChartType] = useState<'bar' | 'area'>('bar');
  const [resultTab, setResultTab] = useState<'chart' | 'table' | 'sql' | 'rest' | 'rollup'>(
    'chart'
  );
  const [securityTenant, setSecurityTenant] = useState('nex-enterprise');
  const [securityDept, setSecurityDept] = useState('全部部门（管理员）');
  const [copiedKey, setCopiedKey] = useState('');

  // Governance switches
  const [piiPolicies, setPiiPolicies] = useState({
    phone: true,
    idCard: true,
    email: false,
    apiSecret: true,
    rowLevelAcl: true,
  });

  const activeCube = useMemo(
    () => cubeModels.find((c) => c.id === selectedCubeId) ?? cubeModels[0],
    [selectedCubeId]
  );

  const primaryMeasure = useMemo(() => {
    const valid = selectedMeasures.find((id) =>
      activeCube.members.some((m) => m.id === id && m.kind === 'measure')
    );
    return (
      activeCube.members.find((m) => m.id === valid) ??
      activeCube.members.find((m) => m.kind === 'measure')!
    );
  }, [activeCube, selectedMeasures]);

  const primaryDimension = useMemo(() => {
    const valid = selectedDimensions.find((id) =>
      activeCube.members.some((m) => m.id === id && m.kind !== 'measure')
    );
    return (
      activeCube.members.find((m) => m.id === valid) ??
      activeCube.members.find((m) => m.kind === 'dimension')!
    );
  }, [activeCube, selectedDimensions]);

  const filteredCubeRows = useMemo(() => {
    if (securityDept === '全部部门（管理员）') {
      return activeCube.rows;
    }
    const matched = activeCube.rows.filter((row) => row.department === securityDept);
    return matched.length ? matched : activeCube.rows;
  }, [activeCube, securityDept]);

  const generatedSql = useMemo(() => {
    const dimSql = `  ${primaryDimension.sql} AS "${activeCube.id}.${primaryDimension.id}"`;
    const measureSqls = activeCube.members
      .filter((m) => m.kind === 'measure' && selectedMeasures.includes(m.id))
      .map((m) => `  ${m.sql} AS "${activeCube.id}.${m.id}"`);
    const selectCols = [
      dimSql,
      ...(measureSqls.length
        ? measureSqls
        : [`  ${primaryMeasure.sql} AS "${activeCube.id}.${primaryMeasure.id}"`]),
    ];
    const whereClauses = [`  tenant_id = '${securityTenant}'`];
    if (securityDept !== '全部部门（管理员）') {
      whereClauses.push(`  department = '${securityDept}'`);
    }
    return [
      'SELECT',
      selectCols.join(',\n'),
      `FROM ${activeCube.table}`,
      'WHERE',
      whereClauses.join('\n  AND '),
      'GROUP BY 1',
      'ORDER BY 2 DESC',
      'LIMIT 1000;',
    ].join('\n');
  }, [
    activeCube,
    primaryDimension,
    primaryMeasure,
    securityDept,
    securityTenant,
    selectedMeasures,
  ]);

  const restPayload = useMemo(
    () =>
      JSON.stringify(
        {
          query: {
            measures: (selectedMeasures.length ? selectedMeasures : [primaryMeasure.id]).map(
              (id) => `${activeCube.id}.${id}`
            ),
            dimensions: [primaryDimension.id].map((id) => `${activeCube.id}.${id}`),
            timeDimensions: [{ dimension: `${activeCube.id}.indexedAt`, granularity }],
            limit: 1000,
          },
          securityContext: {
            tenant_id: securityTenant,
            department: securityDept === '全部部门（管理员）' ? '*' : securityDept,
          },
        },
        null,
        2
      ),
    [
      activeCube.id,
      granularity,
      primaryDimension.id,
      primaryMeasure.id,
      securityDept,
      securityTenant,
      selectedMeasures,
    ]
  );

  const totalDropRate = useMemo(
    () =>
      Number(
        operators
          .filter((op) => op.enabled)
          .reduce((acc, op) => acc + op.dropRate, 0)
          .toFixed(1)
      ),
    [operators]
  );
  const retainedRate = Math.max(0, Number((100 - totalDropRate).toFixed(1)));
  const rawDocs = 81640;
  const retainedDocs = Math.round((rawDocs * retainedRate) / 100);

  const cleaningFunnel = useMemo(
    () => [
      { stage: '原始文档块', count: rawDocs },
      {
        stage: '格式规范化',
        count: Math.round(
          rawDocs * (1 - (operators.find((o) => o.id === 'clean_html_mapper')?.enabled ? 0.014 : 0))
        ),
      },
      {
        stage: '质量过滤后',
        count: Math.round(
          rawDocs *
            (1 -
              operators
                .filter((o) => o.enabled && (o.stage === 'mapper' || o.stage === 'filter'))
                .reduce((sum, o) => sum + o.dropRate, 0) /
                100)
        ),
      },
      { stage: '去重入库', count: retainedDocs },
    ],
    [operators, retainedDocs]
  );

  const recipeYaml = useMemo(
    () =>
      [
        'project_name: nex-preview-enterprise-clean',
        'dataset_path: s3://nex-preview-raw/enterprise-docs.jsonl',
        'np: 8',
        'process:',
        ...operators
          .filter((op) => op.enabled)
          .map((op) => `  - ${op.name}:\n      ${op.paramLabel}: ${op.paramValue}`),
      ].join('\n'),
    [operators]
  );

  const failedJobsCount = jobs.filter((j) => j.status === 'failed').length;

  const navGroups: {
    title: string;
    items: { id: DataModule; label: string; icon: typeof Activity; count?: string }[];
  }[] = [
    {
      title: t('总览与资产管理'),
      items: [
        { id: 'overview', label: t('控制台总览'), icon: Activity },
        { id: 'knowledge', label: t('知识库管理'), icon: BookOpen },
        { id: 'databases', label: t('数据库管理'), icon: Database },
        {
          id: 'catalog',
          label: t('资产目录与血缘'),
          icon: GitBranch,
          count: String(assets.length),
        },
      ],
    },
    {
      title: t('清洗与入库管道'),
      items: [
        {
          id: 'cleaning',
          label: t('Data-Juicer 清洗工坊'),
          icon: Filter,
          count: String(operators.filter((o) => o.enabled).length),
        },
        {
          id: 'jobs',
          label: t('入库任务与队列'),
          icon: Terminal,
          count: failedJobsCount ? `${failedJobsCount} 异常` : String(jobs.length),
        },
        {
          id: 'connectors',
          label: t('同步连接器'),
          icon: HardDrive,
          count: String(connectors.length),
        },
      ],
    },
    {
      title: t('Cube 语义层'),
      items: [
        {
          id: 'models',
          label: t('Cube 模型与预聚合'),
          icon: Boxes,
          count: String(cubeModels.length),
        },
        { id: 'explore', label: t('交互查询与 SQL 台'), icon: Sparkles },
      ],
    },
    {
      title: t('安全与合规'),
      items: [{ id: 'governance', label: t('权限边界与脱敏审计'), icon: ShieldCheck }],
    },
  ];

  const topTabs: { id: DataModule; label: string }[] = [
    { id: 'overview', label: t('总览') },
    { id: 'knowledge', label: t('知识库管理') },
    { id: 'databases', label: t('数据库管理') },
    { id: 'cleaning', label: t('数据清洗') },
    { id: 'jobs', label: t('入库任务') },
    { id: 'catalog', label: t('血缘目录') },
    { id: 'models', label: t('Cube 建模') },
    { id: 'explore', label: t('Cube 查询') },
    { id: 'governance', label: t('治理与权限') },
  ];

  const moduleMeta: Record<DataModule, { title: string; sub: string }> = {
    overview: {
      title: t('数据中台控制台'),
      sub: t('按知识库、数据库、数据清洗、Cube 语义层与安全治理五大域进行集中管理与监控。'),
    },
    knowledge: {
      title: t('企业知识库管理'),
      sub: t(
        '独立管理企业知识库的分块策略、向量模型、角色访问控制、文档导入、索引重建与召回验证。'
      ),
    },
    databases: {
      title: t('企业数据库与只读表授权管理'),
      sub: t('独立管理 PostgreSQL / ClickHouse / MySQL 连接、表级只读授权与敏感字段脱敏策略。'),
    },
    catalog: {
      title: t('数据资产目录与血缘'),
      sub: t('检索企业文档与表级资产，查看从原始文件到清洗切片、向量发布的端到端血缘。'),
    },
    connectors: {
      title: t('数据源与同步连接器'),
      sub: t('管理 PostgreSQL 数仓、PipesHub 文档源、Data-Juicer 清洗网关与对象存储。'),
    },
    cleaning: {
      title: t('Data-Juicer 清洗流水线工坊'),
      sub: t('编排 Mapper / Filter / MinHash 去重与 PII 脱敏算子，实时预览质量漏斗与样本对照。'),
    },
    jobs: {
      title: t('入库任务调度与投递日志'),
      sub: t('跟踪解析、清洗、索引与 Outbox 投递状态，支持失败重试与日志排障。'),
    },
    models: {
      title: t('Cube 语义模型与预聚合 (Rollups)'),
      sub: t('管理企业级 Cube SDL 模型定义、度量维度口径与 Cube Store 预聚合刷新策略。'),
    },
    explore: {
      title: t('Cube 交互查询与 SQL 工作台'),
      sub: t('可视化组合度量、维度与行级安全上下文，实时生成图表、透视表、SQL 与 REST 载荷。'),
    },
    governance: {
      title: t('数据权限边界与脱敏审计'),
      sub: t('配置租户与部门行级隔离策略、入库 PII 脱敏规则并审计关键数据操作。'),
    },
  };

  const copySnippet = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      notifications.show({ message: t('已复制到剪贴板') });
      setTimeout(() => setCopiedKey(''), 1600);
    } catch {
      notifications.show({ color: 'red', message: t('无法写入剪贴板') });
    }
  };

  const createConnector = (event: FormEvent) => {
    event.preventDefault();
    if (!newConn.name.trim() || !newConn.endpoint.trim()) {
      return;
    }
    setConnectors((current) => [
      {
        id: `conn-${crypto.randomUUID().slice(0, 6)}`,
        name: newConn.name.trim(),
        engine: newConn.engine,
        endpoint: newConn.endpoint.trim(),
        tables: 1,
        syncMode: '增量同步（每 30 分钟）',
        status: 'connected',
        scope: newConn.scope,
        lastSync: '刚刚建立',
      },
      ...current,
    ]);
    setNewConn({ name: '', engine: 'PostgreSQL / Cube SQL', endpoint: '', scope: '全员受控目录' });
    setConnectorModalOpen(false);
    notifications.show({ message: t('数据源连接器已添加并测试通过') });
  };

  const registerAsset = (event: FormEvent) => {
    event.preventDefault();
    if (!newAssetName.trim()) {
      return;
    }
    const id = `doc-${Math.floor(200 + Math.random() * 800)}`;
    const now = new Date().toLocaleString(locale, { hour12: false });
    setAssets((current) => [
      {
        id,
        name: newAssetName.trim(),
        source: newAssetSource,
        category: '文档知识库',
        version: 'v1',
        chunks: 248,
        qualityScore: 94.2,
        status: 'published',
        aclScope: '管理员 / 默认受控组',
        updatedAt: now,
      },
      ...current,
    ]);
    setJobs((current) => [
      {
        id: `job-${Math.floor(9000 + Math.random() * 900)}`,
        assetName: newAssetName.trim(),
        source: newAssetSource,
        pipeline: 'parser -> dj-unicode-v1 -> hybrid-index',
        status: 'succeeded',
        chunksIn: 274,
        chunksOut: 248,
        durationSec: 12,
        startedAt: now,
        logs: [
          `[${now}] Document registered via Data Center console`,
          `[${now}] Data-Juicer retained 248/274 chunks (90.5%)`,
          `[${now}] Published to vector index and Cube catalog`,
        ],
      },
      ...current,
    ]);
    setNewAssetName('');
    setUploadOpen(false);
    notifications.show({ message: t('文档已提交清洗并发布至数据资产目录') });
  };

  const retryJob = (job: IngestionJob) => {
    setJobs((current) =>
      current.map((item) =>
        item.id === job.id
          ? {
              ...item,
              status: 'succeeded',
              chunksOut: Math.max(120, Math.round(item.chunksIn * 0.86)),
              logs: [
                ...item.logs,
                `[${new Date().toLocaleTimeString('zh-CN', { hour12: false })}] Manual retry with OCR fallback succeeded; chunks published.`,
              ],
            }
          : item
      )
    );
    setAssets((current) =>
      current.map((asset) =>
        asset.name === job.assetName
          ? { ...asset, status: 'published', chunks: 354, qualityScore: 89.5 }
          : asset
      )
    );
    notifications.show({ message: t('任务 {v0} 重试成功并已发布', { v0: job.id }) });
  };

  const visibleAssets = assets.filter(
    (item) =>
      (assetStatusFilter === 'all' || item.status === assetStatusFilter) &&
      `${item.name} ${item.source} ${item.aclScope}`
        .toLowerCase()
        .includes(assetQuery.trim().toLowerCase())
  );

  const visibleJobs = jobs.filter((job) => jobFilter === 'all' || job.status === jobFilter);

  const sampleDiffs = {
    finance: {
      raw: `【2026  年报摘要】   营业总收入达到   １２８.６  亿元，\n\n\n同比增长   14.2％。\n<div>页眉 | 内部审阅稿</div>\n核心研发投入占比 14.3％。`,
      clean: `【2026 年报摘要】营业总收入达到 128.6 亿元，同比增长 14.2%。\n核心研发投入占比 14.3%。`,
    },
    web: {
      raw: `<nav>首页 / 行业动态 / 登录</nav>\n<article>2026 年企业级 RAG 平台在混合检索与语义层融合上成为标配...</article>\n<footer>Copyright 2026 | 隐私声明 | 回到顶部</footer>`,
      clean: `2026 年企业级 RAG 平台在混合检索与语义层融合上成为标配...`,
    },
    pii: {
      raw: `合同签署对接人：陈明（手机 138-0013-8000，身份证 310101199001011234），接口密钥 sk-live-99482abcf01。`,
      clean: operators.find((o) => o.id === 'pii_redaction_mapper')?.enabled
        ? `合同签署对接人：陈明（手机 [PHONE_REDACTED]，身份证 [ID_REDACTED]），接口密钥 [SECRET_REDACTED]。`
        : `合同签署对接人：陈明（手机 138-0013-8000，身份证 310101199001011234），接口密钥 sk-live-99482abcf01。`,
    },
  };

  return {
    activeCube,
    activeModule,
    assetQuery,
    assetStatusFilter,
    assets,
    chartType,
    cleaningFunnel,
    connectorModalOpen,
    connectors,
    copiedKey,
    copySnippet,
    createConnector,
    failedJobsCount,
    filteredCubeRows,
    generatedSql,
    granularity,
    inspectAsset,
    inspectJob,
    isAdmin,
    jobFilter,
    jobs,
    locale,
    modelEdits,
    moduleMeta,
    navGroups,
    newAssetName,
    newAssetSource,
    newConn,
    operators,
    piiPolicies,
    primaryDimension,
    primaryMeasure,
    recipeRunning,
    recipeYaml,
    registerAsset,
    restPayload,
    resultTab,
    retainedDocs,
    retainedRate,
    retryJob,
    sampleDiffs,
    sampleKind,
    schemaQuery,
    securityDept,
    securityTenant,
    selectedMeasures,
    session,
    setActiveModule,
    setAssetQuery,
    setAssetStatusFilter,
    setChartType,
    setConnectorModalOpen,
    setConnectors,
    setGranularity,
    setInspectAsset,
    setInspectJob,
    setJobFilter,
    setModelEdits,
    setNewAssetName,
    setNewAssetSource,
    setNewConn,
    setOperators,
    setPiiPolicies,
    setRecipeRunning,
    setResultTab,
    setSampleKind,
    setSchemaQuery,
    setSecurityDept,
    setSecurityTenant,
    setSelectedCubeId,
    setSelectedDimensions,
    setSelectedMeasures,
    setTestingConnId,
    setUploadOpen,
    t,
    testingConnId,
    topTabs,
    uploadOpen,
    visibleAssets,
    visibleJobs,
  };
}

/** Typed view contract inferred from the preview state and callbacks. */
export type DataCenterPreviewState = ReturnType<typeof useDataCenterPreview>;
