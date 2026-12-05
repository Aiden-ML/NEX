'use client';

import { useMemo, useState, type FormEvent } from 'react';
import {
  Activity,
  AlertOctagon,
  BarChart3,
  BookOpenCheck,
  CalendarClock,
  FileCode2,
  GitCompare,
  ListTree,
  SlidersHorizontal,
} from 'lucide-react';
import { notifications } from '@/lib/notifications';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import { usePlatform } from '../platform/PlatformProvider';
import {
  type EvalModule,
  type EvalRecord,
  type DatasetItem,
  type EvaluatorRule,
  type PromptVersion,
  leaderboardRows,
  evalRecords,
  initialDatasets,
  initialEvaluators,
  initialPrompts,
} from './evaluationCenterPreviewData';

/** Own local-only console drafts and calculations; no server operations run here. */
export function useEvaluationCenterPreview() {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const { state } = usePlatform();
  const { session } = useBackend();
  const isAdmin = session ? session.role === 'admin' : state.profile.role === 'admin';

  const [activeModule, setActiveModule] = useState<EvalModule>(session ? 'datasets' : 'overview');

  // Leaderboard & Histogram
  const [histMetric, setHistMetric] = useState<
    'groundedness' | 'context_relevance' | 'correctness'
  >('groundedness');

  // Traces & Spans
  const [traceQuery, setTraceQuery] = useState('');
  const [traceStatusFilter, setTraceStatusFilter] = useState('all');
  const [selectedRecordId, setSelectedRecordId] = useState(evalRecords[0].id);
  const [traceViewMode, setTraceViewMode] = useState<'timeline' | 'tree'>('timeline');
  const [selectedSpanId, setSelectedSpanId] = useState(evalRecords[0].spans[0].id);
  const [detailTab, setDetailTab] = useState<'details' | 'groundedness' | 'raw' | 'review'>(
    'details'
  );
  const [reviewLabel, setReviewLabel] = useState('');
  const [reviewComment, setReviewComment] = useState('');
  const [reviews, setReviews] = useState<
    { id: string; recordId: string; label: string; comment: string; time: string }[]
  >([
    {
      id: 'rev-1',
      recordId: 'trace-901',
      label: t('通过（引用准确）'),
      comment: '数值与年报第 42 页完全一致，风险提示引用准确无幻觉。',
      time: '2026-11-29 16:40',
    },
  ]);

  // Compare
  const [baselineId, setBaselineId] = useState(leaderboardRows[1].id);
  const [candidateId, setCandidateId] = useState(leaderboardRows[0].id);
  const [onlyRegressed, setOnlyRegressed] = useState(false);

  // Datasets CRUD
  const [datasets, setDatasets] = useState<DatasetItem[]>(initialDatasets);
  const [createDsOpen, setCreateDsOpen] = useState(false);
  const [newDs, setNewDs] = useState({ name: '', domain: '财报数值 / 制度条款' });
  const [manageDataset, setManageDataset] = useState<DatasetItem | null>(null);

  // Evaluators & Gates
  const [evaluators, setEvaluators] = useState<EvaluatorRule[]>(initialEvaluators);
  const [createEvalOpen, setCreateEvalOpen] = useState(false);
  const [newEval, setNewEval] = useState({
    name: '',
    category: 'RAG Triad' as EvaluatorRule['category'],
    method: 'LLM-as-a-Judge' as EvaluatorRule['method'],
    description: '',
  });

  // Prompts Registry
  const [prompts, setPrompts] = useState<PromptVersion[]>(initialPrompts);
  const [selectedPromptId, setSelectedPromptId] = useState(initialPrompts[0].id);
  const [createPromptOpen, setCreatePromptOpen] = useState(false);
  const [newPrompt, setNewPrompt] = useState({ name: 'rag-grounded', version: 'v5', template: '' });

  // Trigger Run Modal
  const [runModalOpen, setRunModalOpen] = useState(false);
  const [runTargetVersion, setRunTargetVersion] = useState('nex-preview-v2.5-rc1');
  const [runDatasetId, setRunDatasetId] = useState(initialDatasets[0].id);
  const [runningEval, setRunningEval] = useState(false);

  const selectedRecord = useMemo(
    () => evalRecords.find((r) => r.id === selectedRecordId) ?? evalRecords[0],
    [selectedRecordId]
  );

  const selectedSpan = useMemo(
    () => selectedRecord.spans.find((s) => s.id === selectedSpanId) ?? selectedRecord.spans[0],
    [selectedRecord, selectedSpanId]
  );

  const baselineRun = useMemo(
    () => leaderboardRows.find((r) => r.id === baselineId) ?? leaderboardRows[1],
    [baselineId]
  );
  const candidateRun = useMemo(
    () => leaderboardRows.find((r) => r.id === candidateId) ?? leaderboardRows[0],
    [candidateId]
  );

  const compareRows = useMemo(() => {
    const keys: { key: keyof EvalRecord['scores']; label: string }[] = [
      { key: 'context_relevance', label: t('上下文相关性 (Context Relevance)') },
      { key: 'groundedness', label: t('忠实度 (Groundedness)') },
      { key: 'answer_relevance', label: t('回答相关性 (Answer Relevance)') },
      { key: 'citation_precision', label: t('引用精度 (Citation Precision)') },
      { key: 'recall_at_k', label: t('检索召回 (Recall@K)') },
      { key: 'correctness', label: t('综合正确性 (Correctness)') },
    ];
    return keys.map(({ key, label }) => {
      const base = baselineRun[key];
      const cand = candidateRun[key];
      const delta = Number((cand - base).toFixed(3));
      return { id: key, label, baseline: base, candidate: cand, delta };
    });
  }, [baselineRun, candidateRun]);

  const activePrompt = useMemo(
    () => prompts.find((p) => p.id === selectedPromptId) ?? prompts[0],
    [prompts, selectedPromptId]
  );

  const failingRecords = evalRecords.filter((r) => r.status !== 'success');

  const navGroups: {
    title: string;
    items: { id: EvalModule; label: string; icon: typeof Activity; count?: string }[];
  }[] = [
    {
      title: t('评测任务与资产管理'),
      items: [
        { id: 'tasks', label: t('评测任务与门禁管理'), icon: CalendarClock },
        {
          id: 'datasets',
          label: t('评测数据集与样本管理'),
          icon: BookOpenCheck,
          count: String(datasets.length),
        },
        {
          id: 'evaluators',
          label: t('评估器与质量门禁'),
          icon: SlidersHorizontal,
          count: String(evaluators.filter((e) => e.enabled).length),
        },
        {
          id: 'prompts',
          label: t('Prompt 版本管理'),
          icon: FileCode2,
          count: String(prompts.length),
        },
      ],
    },
    {
      title: t('质量观测与诊断'),
      items: [
        { id: 'overview', label: t('观测总览与告警'), icon: Activity },
        {
          id: 'leaderboard',
          label: t('版本榜单 (Leaderboard)'),
          icon: BarChart3,
          count: String(leaderboardRows.length),
        },
        {
          id: 'traces',
          label: t('全链路 Trace 诊断台'),
          icon: ListTree,
          count: String(evalRecords.length),
        },
        {
          id: 'triage',
          label: t('异常归因与退化队列'),
          icon: AlertOctagon,
          count: String(failingRecords.length),
        },
        { id: 'compare', label: t('多版本 A/B 对比'), icon: GitCompare },
      ],
    },
  ];

  const topTabs: { id: EvalModule; label: string }[] = [
    { id: 'overview', label: t('总览') },
    { id: 'tasks', label: t('评测任务管理') },
    { id: 'datasets', label: t('数据集管理') },
    { id: 'evaluators', label: t('评估器与门禁') },
    { id: 'prompts', label: t('Prompt 管理') },
    { id: 'leaderboard', label: t('版本榜单') },
    { id: 'traces', label: t('Trace 诊断') },
    { id: 'triage', label: t('异常归因') },
    { id: 'compare', label: t('A/B 对比') },
  ];

  const moduleMeta: Record<EvalModule, { title: string; sub: string }> = {
    overview: {
      title: t('评测中台控制台'),
      sub: t('集评测任务调度管理、金标准数据集维护、质量门禁治理与全链路 Trace 观测于一体。'),
    },
    tasks: {
      title: t('评测任务与定时门禁管理'),
      sub: t('创建、执行、暂停、重跑与归档离线回归任务及发布前 CI/CD 质量门禁。'),
    },
    leaderboard: {
      title: t('应用版本质量榜单 (TruLens Leaderboard)'),
      sub: t('按版本横向对比 RAG Triad、引用精度、检索召回、工具错误率、耗时与单次成本。'),
    },
    traces: {
      title: t('全链路 Trace 诊断与人工复核'),
      sub: t(
        '复刻 TruLens 双栏分析：甘特瀑布流 Timeline ↔ 调用树 Tree、逐句 Groundedness 证据核验与人工复核。'
      ),
    },
    triage: {
      title: t('失败归因与退化问题队列'),
      sub: t('按漏召回、引用漂移、工具参数异常与越权防护分类聚合问题样本，一键定位根因 Trace。'),
    },
    compare: {
      title: t('多版本 A/B 回归对比'),
      sub: t('对比基线与候选版本在相同金标准集上的指标增量与样本级退化明细。'),
    },
    datasets: {
      title: t('评测数据集与金标准样本管理'),
      sub: t('新建、维护、删除评测数据集，并在样本抽屉中增删改查 Query、期望证据与 Ground Truth。'),
    },
    evaluators: {
      title: t('评估器配置与发布质量门禁'),
      sub: t('统一管理确定性指标与 LLM-as-a-Judge 裁判规则，支持新建自定义评估器与阻断门禁。'),
    },
    prompts: {
      title: t('Prompt 版本注册与发布管理'),
      sub: t('新建与编辑系统提示词版本，一键发布至 production 并关联回归得分。'),
    },
  };

  const openTraceRecord = (record: EvalRecord) => {
    setSelectedRecordId(record.id);
    setSelectedSpanId(record.spans[0].id);
    setActiveModule('traces');
  };

  const submitReview = (event: FormEvent) => {
    event.preventDefault();
    if (!reviewLabel.trim()) {
      return;
    }
    setReviews((cur) => [
      {
        id: crypto.randomUUID(),
        recordId: selectedRecord.id,
        label: reviewLabel.trim(),
        comment: reviewComment.trim(),
        time: new Date().toLocaleString(locale, { hour12: false }),
      },
      ...cur,
    ]);
    setReviewLabel('');
    setReviewComment('');
    notifications.show({ message: t('人工复核记录已写入该 Trace') });
  };

  const createDataset = (event: FormEvent) => {
    event.preventDefault();
    if (!newDs.name.trim()) {
      return;
    }
    setDatasets((cur) => [
      {
        id: `ds-${crypto.randomUUID().slice(0, 6)}`,
        name: newDs.name.trim(),
        version: 'v1',
        domain: newDs.domain,
        cases: 0,
        updatedAt: new Date().toISOString().slice(0, 10),
        owner: state.profile.name,
      },
      ...cur,
    ]);
    setNewDs({ name: '', domain: '财报数值 / 制度条款' });
    setCreateDsOpen(false);
    notifications.show({ message: t('新评测数据集已创建') });
  };

  const triggerEvaluation = (event: FormEvent) => {
    event.preventDefault();
    setRunningEval(true);
    setTimeout(() => {
      setRunningEval(false);
      setRunModalOpen(false);
      notifications.show({
        message: t('已完成版本 {v0} 全链路回归评测，质量门禁通过（Groundedness 0.94）', {
          v0: runTargetVersion,
        }),
      });
    }, 520);
  };

  const visibleTraces = evalRecords.filter(
    (r) =>
      (traceStatusFilter === 'all' || r.status === traceStatusFilter) &&
      `${r.prompt} ${r.version} ${r.domain}`.toLowerCase().includes(traceQuery.trim().toLowerCase())
  );

  return {
    activeModule,
    activePrompt,
    baselineId,
    baselineRun,
    candidateId,
    candidateRun,
    compareRows,
    createDataset,
    createDsOpen,
    createEvalOpen,
    createPromptOpen,
    datasets,
    detailTab,
    evaluators,
    failingRecords,
    histMetric,
    isAdmin,
    manageDataset,
    moduleMeta,
    navGroups,
    newDs,
    newEval,
    newPrompt,
    onlyRegressed,
    openTraceRecord,
    prompts,
    reviewComment,
    reviewLabel,
    reviews,
    runDatasetId,
    runModalOpen,
    runTargetVersion,
    runningEval,
    selectedRecord,
    selectedSpan,
    session,
    setActiveModule,
    setBaselineId,
    setCandidateId,
    setCreateDsOpen,
    setCreateEvalOpen,
    setCreatePromptOpen,
    setDatasets,
    setDetailTab,
    setEvaluators,
    setHistMetric,
    setManageDataset,
    setNewDs,
    setNewEval,
    setNewPrompt,
    setOnlyRegressed,
    setPrompts,
    setReviewComment,
    setReviewLabel,
    setRunDatasetId,
    setRunModalOpen,
    setRunTargetVersion,
    setSelectedPromptId,
    setSelectedRecordId,
    setSelectedSpanId,
    setTraceQuery,
    setTraceStatusFilter,
    setTraceViewMode,
    submitReview,
    t,
    topTabs,
    traceQuery,
    traceStatusFilter,
    traceViewMode,
    triggerEvaluation,
    visibleTraces,
  };
}

/** Typed view contract inferred from the preview state and callbacks. */
export type EvaluationCenterPreviewState = ReturnType<typeof useEvaluationCenterPreview>;
