'use client';

import { useState, type FormEvent } from 'react';
import { Plus } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { NativeSelect as Select } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { evaluationPresetsPath, type EvaluationPreset } from '@/lib/evaluation-presets';
import { modelsPath, type ModelSelection } from '@/lib/models';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { ConnectedEvaluationTrace, type Trace } from './ConnectedEvaluationTrace';
import { EvaluationComparison } from './EvaluationComparison';
import { EvaluationDatasetEditor } from './EvaluationDatasetEditor';
import classes from '../platform/platform.module.css';
import workbench from './workbench.module.css';

const base = '/v1/evaluations';
export type Dataset = {
  id: string;
  name: string;
  version: number;
  description: string;
  revision?: number;
  frozen?: boolean;
  parent_id?: string | null;
};
export type Case = {
  id: string;
  prompt: string;
  expected_answer: string;
  expected_evidence_ids: string[];
};
type Metric = {
  name: string;
  value: number;
  method: string;
  metadata?: {
    k?: number;
    evaluator?: { id: string; name: string; version: number; payload: unknown };
  };
};
const metricLabel = (metric: Metric) =>
  metric.metadata?.evaluator
    ? `${metric.metadata.evaluator.name} v${metric.metadata.evaluator.version}`
    : metric.name;
type QualityGate = { name: string; minimums: Record<string, number> };
export type Run = {
  id: string;
  dataset_id: string;
  target_version: string;
  passed: boolean | null;
  gate: QualityGate | null;
  metrics: Metric[];
  created_at?: string;
  trace_ids?: string[];
};
type Overview = {
  dataset_count: number;
  run_count: number;
  failed_count: number;
  passed_count: number;
};
export type Result = {
  case_id: string;
  trace_id: string;
  status: string;
  error: string | null;
  metrics: Metric[];
  score_source?: 'stored_snapshot' | 'current_scorer_reconstruction';
};

function nonEmptyLines(text: string) {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

/** Read optional per-metric minimums. A named gate can also check case status alone. */
function parseGate(
  name: string,
  text: string,
  t: (key: string, values?: Record<string, string | number>) => string
): QualityGate | null | string {
  const lines = nonEmptyLines(text);
  const gateName = name.trim();
  if (!gateName) {
    return lines.length ? t('填写指标下限时，请同时填写门禁名称。') : null;
  }
  const minimums = new Map<string, number>();
  for (const line of lines) {
    const [metric, threshold, ...rest] = line.split('=').map((part) => part.trim());
    if (!metric || !threshold || rest.length || !Number.isFinite(Number(threshold))) {
      return t('无效的指标下限「{line}」，请使用 指标名=数值 格式。', { line });
    }
    if (minimums.has(metric)) {
      return t('指标「{metric}」的下限重复。', { metric });
    }
    minimums.set(metric, Number(threshold));
  }
  return { name: gateName, minimums: Object.fromEntries(minimums) };
}

function gateDecision(run: Run) {
  return run.passed === null ? (run.gate ? '未判定' : '未设置') : run.passed ? '通过' : '失败';
}

function datasetLabel(dataset: Dataset) {
  return `${dataset.name} · v${dataset.version}`;
}

/** Display stored runs and traces, and execute real evaluation cases under the current operator. */
export function ConnectedEvaluation({
  initialView = 'runs',
  initialRunId = '',
}: {
  initialView?: 'runs' | 'datasets' | 'compare';
  initialRunId?: string;
}) {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const { api, session } = useBackend();
  const [view, setView] = useState<string>(initialView);
  const modelSelection = useBackendQuery<ModelSelection>(`${modelsPath}/selection`);
  const prompts = useBackendQuery<EvaluationPreset[]>(`${evaluationPresetsPath}/prompt`);
  const gates = useBackendQuery<EvaluationPreset[]>(`${evaluationPresetsPath}/gate`);
  const [promptPreset, setPromptPreset] = useState('');
  const [gatePreset, setGatePreset] = useState('');
  const [gateFilter, setGateFilter] = useState('');
  const [showOnlyFailed, setShowOnlyFailed] = useState(false);
  const [name, setName] = useState('');
  const [version, setVersion] = useState('1');
  const [description, setDescription] = useState('');
  const [dataset, setDataset] = useState('');
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState('');
  const [expectedEvidence, setExpectedEvidence] = useState('');
  const [target, setTarget] = useState(session?.model_id ?? '');
  const [gateName, setGateName] = useState('');
  const [gateMinimums, setGateMinimums] = useState('');
  const [gateError, setGateError] = useState('');
  const [runId, setRunId] = useState(initialRunId);
  const [traceId, setTraceId] = useState('');
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  const [busy, setBusy] = useState(false);
  const overview = useBackendQuery<Overview>('/v1/workspace/admin/evaluations');
  const datasets = useBackendQuery<Dataset[]>(`${base}/datasets`);
  const runs = useBackendQuery<Run[]>(`${base}/runs`);
  const cases = useBackendQuery<Case[]>(dataset ? `${base}/datasets/${dataset}/cases` : null);
  const results = useBackendQuery<Result[]>(runId ? `${base}/runs/${runId}/results` : null);
  const trace = useBackendQuery<Trace>(traceId ? `${base}/traces/${traceId}` : null);
  const selectedDataset = datasets.data?.find(({ id }) => id === dataset);
  const selectedRun = runs.data?.find(({ id }) => id === runId);
  const resultCases = useBackendQuery<Case[]>(
    view === 'runs' && selectedRun && selectedRun.dataset_id !== dataset
      ? `${base}/datasets/${selectedRun.dataset_id}/cases`
      : null
  );
  const referenceCases = selectedRun?.dataset_id === dataset ? cases.data : resultCases.data;
  const reference = referenceCases?.find(({ id }) => id === trace.data?.case_id);
  const visibleRuns = (runs.data ?? []).filter(
    (run) => !gateFilter || gateDecision(run) === gateFilter
  );

  function openRun(id: string, trace = '') {
    setRunId(id);
    setTraceId(trace);
    setShowOnlyFailed(false);
    setView('runs');
  }

  function clearCase() {
    setQuestion('');
    setAnswer('');
    setExpectedEvidence('');
  }

  function selectDataset(id: string) {
    setDataset(id);
    clearCase();
  }

  async function submit(
    event: FormEvent,
    action: (client: NonNullable<typeof api>) => Promise<void>,
    message: string
  ) {
    event.preventDefault();
    if (busy || !api) {
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      await action(api);
      setFeedback({ text: message });
    } catch (error) {
      setFeedback({ text: describeBackendError(error), error: true });
    } finally {
      datasets.reload();
      cases.reload();
      runs.reload();
      overview.reload();
      setBusy(false);
    }
  }

  function executeDataset(event: FormEvent) {
    event.preventDefault();
    const gate = gatePreset ? null : parseGate(gateName, gateMinimums, t);
    if (typeof gate === 'string') {
      setGateError(gate);
      return;
    }
    setGateError('');
    void submit(
      event,
      async (client) => {
        const run = await client.post<Run>(`${base}/datasets/${dataset}/execute`, {
          target_version: target,
          ...(gate && { gate }),
          ...(promptPreset && { prompt_preset_id: promptPreset }),
          ...(gatePreset && { gate_preset_id: gatePreset }),
        });
        openRun(run.id);
      },
      t('评测执行已结束，请查看结果。')
    );
  }

  return (
    <div className={`${classes.page} ${workbench.page}`}>
      <PageHeading
        title={t('评测中台')}
        description={t('管理评测数据集，查看实际执行结果和 Trace。')}
      />
      <Stack gap="md">
        <div className={workbench.toolbar}>
          <AppSegments
            aria-label={t('评测中台视图')}
            value={view}
            onChange={setView}
            data={[
              { value: 'runs', label: t('评测运行') },
              { value: 'datasets', label: t('数据集') },
              { value: 'compare', label: t('版本对比') },
            ]}
          />
          {view === 'runs' && (
            <Button
              leftSection={<Plus size={16} strokeWidth={1.75} aria-hidden />}
              onClick={() => setView('datasets')}
            >
              {t('新建评测')}
            </Button>
          )}
        </div>
        {feedback && (
          <Alert
            title={feedback.error ? t('操作失败') : t('操作成功')}
            color={feedback.error ? 'red' : 'teal'}
          >
            {t(feedback.text || '')}
          </Alert>
        )}
        {(overview.error ||
          datasets.error ||
          runs.error ||
          cases.error ||
          resultCases.error ||
          results.error ||
          trace.error) && (
          <Alert title={t('加载失败')} color="red">
            {t(
              overview.error ||
                datasets.error ||
                runs.error ||
                cases.error ||
                resultCases.error ||
                results.error ||
                trace.error ||
                ''
            )}
          </Alert>
        )}
        {view === 'runs' && overview.data && (
          <dl className={workbench.overview}>
            {(
              [
                [t('数据集'), overview.data.dataset_count],
                [t('运行'), overview.data.run_count],
                [t('通过门禁'), overview.data.passed_count],
                [t('门禁失败'), overview.data.failed_count],
              ] as const
            ).map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        )}
        {view === 'datasets' && (
          <>
            <Paper p="md" withBorder>
              <form
                onSubmit={(event) =>
                  void submit(
                    event,
                    async (client) => {
                      const created = await client.post<Dataset>(`${base}/datasets`, {
                        name,
                        version: Number(version),
                        description,
                      });
                      selectDataset(created.id);
                      setName('');
                      setVersion('1');
                      setDescription('');
                    },
                    t('评测数据集已创建。')
                  )
                }
              >
                <Stack gap="sm">
                  <Group align="end">
                    <Input
                      label={t('数据集名称')}
                      value={name}
                      required
                      maxLength={200}
                      onChange={(event) => setName(event.target.value)}
                    />
                    <Input
                      label={t('数据集版本')}
                      type="number"
                      value={version}
                      min={1}
                      max={Number.MAX_SAFE_INTEGER}
                      step={1}
                      required
                      onChange={(event) => setVersion(event.target.value)}
                    />
                  </Group>
                  <Textarea
                    label={t('数据集描述')}
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                  />
                  <Button type="submit" loading={busy}>
                    {t('创建评测数据集')}
                  </Button>
                </Stack>
              </form>
            </Paper>
            <label>
              {t('当前数据集')}{' '}
              <select
                value={dataset}
                disabled={busy}
                onChange={(event) => selectDataset(event.target.value)}
              >
                <option value="">{t('选择数据集')}</option>
                {datasets.data?.map((item) => (
                  <option key={item.id} value={item.id}>
                    {datasetLabel(item)}
                  </option>
                ))}
              </select>
            </label>
            {dataset && (
              <>
                {selectedDataset && (
                  <EvaluationDatasetEditor
                    key={dataset}
                    dataset={selectedDataset}
                    datasets={datasets.data ?? []}
                    cases={cases.data ?? []}
                    onSaved={() => {
                      datasets.reload();
                      cases.reload();
                    }}
                    onFork={selectDataset}
                  />
                )}
                {selectedDataset?.description && (
                  <Text className="whitespace-pre-wrap wrap-anywhere">
                    {selectedDataset.description}
                  </Text>
                )}
                <Paper p="md" withBorder>
                  <form
                    onSubmit={(event) =>
                      void submit(
                        event,
                        async (client) => {
                          await client.post(`${base}/datasets/${dataset}/cases`, {
                            prompt: question,
                            expected_answer: answer,
                            expected_evidence_ids: [...new Set(nonEmptyLines(expectedEvidence))],
                          });
                          clearCase();
                        },
                        t('评测用例已保存。')
                      )
                    }
                  >
                    <Stack gap="sm">
                      <Textarea
                        label={t('评测问题')}
                        disabled={selectedDataset?.frozen}
                        value={question}
                        required
                        maxLength={20000}
                        onChange={(event) => setQuestion(event.target.value)}
                      />
                      <Textarea
                        label={t('标准答案')}
                        disabled={selectedDataset?.frozen}
                        value={answer}
                        onChange={(event) => setAnswer(event.target.value)}
                      />
                      <Textarea
                        label={t('预期证据 ID')}
                        disabled={selectedDataset?.frozen}
                        description={t('每行填写一个证据 ID。')}
                        value={expectedEvidence}
                        onChange={(event) => setExpectedEvidence(event.target.value)}
                      />
                      <Button type="submit" loading={busy} disabled={selectedDataset?.frozen}>
                        {t('添加评测用例')}
                      </Button>
                    </Stack>
                  </form>
                </Paper>
                <DataTable
                  records={cases.data ?? []}
                  columns={[
                    { accessor: 'prompt', title: t('问题') },
                    { accessor: 'expected_answer', title: t('标准答案') },
                    {
                      accessor: 'expected_evidence_ids',
                      title: t('预期证据 ID'),
                      render: (item) => item.expected_evidence_ids?.join('、') || '—',
                    },
                  ]}
                />
                <form onSubmit={executeDataset}>
                  <Stack gap="sm">
                    <Select
                      label={t('评测 Prompt 版本')}
                      placeholder={t('使用默认 Agent 指令')}
                      value={promptPreset}
                      onChange={(value) => setPromptPreset(value ?? '')}
                      data={[
                        { value: '', label: t('使用默认 Agent 指令') },
                        ...(prompts.data ?? [])
                          .filter((item) => item.enabled)
                          .map((item) => ({
                            value: item.id,
                            label: `${item.name} · v${item.version}`,
                          })),
                      ]}
                    />
                    <Select
                      label={t('已保存质量门禁')}
                      placeholder={t('使用下方临时门禁或不设置')}
                      value={gatePreset}
                      onChange={(value) => setGatePreset(value ?? '')}
                      data={[
                        { value: '', label: t('使用下方临时门禁或不设置') },
                        ...(gates.data ?? [])
                          .filter((item) => item.enabled)
                          .map((item) => ({
                            value: item.id,
                            label: `${item.name} · v${item.version}`,
                          })),
                      ]}
                    />
                    <Input
                      label={t('评测目标版本')}
                      value={target}
                      required
                      maxLength={200}
                      onChange={(event) => setTarget(event.target.value)}
                    />
                    {!gatePreset && (
                      <details>
                        <summary>{t('质量门禁（可选）')}</summary>
                        <Stack gap="sm" mt="xs">
                          <Input
                            label={t('门禁名称')}
                            description={t('填写名称后，门禁将检查所有用例是否达到预期状态。')}
                            value={gateName}
                            maxLength={200}
                            onChange={(event) => {
                              setGateName(event.target.value);
                              setGateError('');
                            }}
                          />
                          <Textarea
                            label={t('指标下限')}
                            description={t('每行填写一个下限，例如 correctness=0.8。')}
                            value={gateMinimums}
                            onChange={(event) => {
                              setGateMinimums(event.target.value);
                              setGateError('');
                            }}
                          />
                        </Stack>
                      </details>
                    )}
                    {gateError && (
                      <Alert title={t('质量门禁设置无效')} color="red">
                        {gateError}
                      </Alert>
                    )}
                    <Group>
                      <Button
                        type="submit"
                        loading={busy}
                        disabled={
                          !(modelSelection.data
                            ? modelSelection.data.selected_id
                            : session?.agent_available) ||
                          !cases.data?.length ||
                          cases.data.length > 5
                        }
                      >
                        {t('运行数据集评测')}
                      </Button>
                      {cases.data && cases.data.length > 5 && (
                        <Text size="sm">
                          {t(
                            '此处交互执行支持 1–5 个用例；6–50 个用例请在评测任务管理中创建后台任务。'
                          )}
                        </Text>
                      )}
                    </Group>
                  </Stack>
                </form>
              </>
            )}
          </>
        )}
        <div hidden={view !== 'compare'}>
          <EvaluationComparison
            runs={runs.data ?? []}
            datasets={datasets.data ?? []}
            onTrace={(run, trace) => openRun(run.id, trace)}
          />
        </div>
        {view === 'runs' && (
          <>
            <Group justify="space-between">
              <Text component="h2" fw={600} className={workbench.sectionHeader}>
                {t('运行记录')}
              </Text>
              <Group>
                <label>
                  {t('门禁结果')}{' '}
                  <select
                    value={gateFilter}
                    onChange={(event) => setGateFilter(event.target.value)}
                  >
                    <option value="">{t('全部')}</option>
                    {['通过', '失败', '未判定', '未设置'].map((label) => (
                      <option key={label} value={label}>
                        {t(label)}
                      </option>
                    ))}
                  </select>
                </label>
                <Button
                  variant="outline"
                  onClick={() => {
                    runs.reload();
                    overview.reload();
                  }}
                >
                  {t('刷新运行')}
                </Button>
              </Group>
            </Group>
            {runs.loading ? (
              <Text role="status">{t('正在读取评测运行…')}</Text>
            ) : (
              <DataTable
                records={visibleRuns}
                noRecordsText={t('当前筛选下没有评测运行')}
                columns={[
                  {
                    accessor: 'dataset_id',
                    title: t('数据集'),
                    render: (run) => {
                      const item = datasets.data?.find(({ id }) => id === run.dataset_id);
                      return item ? datasetLabel(item) : run.dataset_id;
                    },
                  },
                  { accessor: 'target_version', title: t('目标版本') },
                  {
                    accessor: 'created_at',
                    title: t('执行时间'),
                    render: (run) =>
                      run.created_at ? new Date(run.created_at).toLocaleString(locale) : '—',
                  },
                  {
                    accessor: 'trace_ids',
                    title: t('用例数'),
                    render: (run) => run.trace_ids?.length ?? '—',
                  },
                  {
                    accessor: 'passed',
                    title: t('门禁'),
                    render: (run) => (
                      <Badge color={run.passed == null ? 'gray' : run.passed ? 'teal' : 'red'}>
                        {t(gateDecision(run))}
                      </Badge>
                    ),
                  },
                  {
                    accessor: 'result',
                    title: t('结果'),
                    render: (run) => (
                      <Button
                        variant="subtle"
                        aria-pressed={run.id === runId}
                        onClick={() => openRun(run.id)}
                      >
                        {t('查看结果')}
                      </Button>
                    ),
                  },
                ]}
              />
            )}
            {runId && (
              <Paper p="md" withBorder>
                <Group justify="space-between">
                  <Text component="h2" fw={600}>
                    {t('用例与 Trace')}
                  </Text>
                  <label>
                    <input
                      type="checkbox"
                      checked={showOnlyFailed}
                      onChange={(event) => setShowOnlyFailed(event.target.checked)}
                    />{' '}
                    {t('仅看执行未成功')}
                  </label>
                </Group>
                {selectedRun?.gate && (
                  <Stack gap="xs" my="xs">
                    <Text size="sm" fw={600}>
                      {t('质量门禁 ·')} {selectedRun.gate.name} · {t(gateDecision(selectedRun))}
                    </Text>
                    {Object.entries(selectedRun.gate.minimums).map(([metric, minimum]) => (
                      <Text size="sm" key={metric}>
                        {metric} ≥ {minimum} {t('· 实际')}{' '}
                        {selectedRun.metrics.find(({ name }) => name === metric)?.value ??
                          t('无指标值')}
                      </Text>
                    ))}
                  </Stack>
                )}
                {!!selectedRun?.metrics.length && (
                  <details className="my-3">
                    <summary>
                      {t('运行指标（')}
                      {selectedRun.metrics.length}
                      {t('）')}
                    </summary>
                    <DataTable
                      records={selectedRun.metrics.map((metric) => ({
                        ...metric,
                        id: metric.name,
                        name: metricLabel(metric),
                      }))}
                      columns={[
                        { accessor: 'name', title: t('指标') },
                        {
                          accessor: 'value',
                          title: t('数值'),
                          render: ({ value }) => value.toPrecision(4),
                        },
                        { accessor: 'method', title: t('计分方法') },
                      ]}
                    />
                  </details>
                )}
                {results.loading && <Text role="status">{t('正在读取用例结果…')}</Text>}
                {results.data?.some(
                  (result) => result.score_source === 'current_scorer_reconstruction'
                ) && (
                  <Alert color="orange" title={t('历史逐例分数未固化')}>
                    {t(
                      '此旧运行的汇总分数保留原记录；下方逐例指标由当前计分代码重建，可能与原汇总不同。重新执行会产生独立的新运行和原始逐例快照，不覆盖旧记录。'
                    )}
                  </Alert>
                )}
                {results.data &&
                  !results.data.some(
                    (result) => !showOnlyFailed || result.status !== 'success'
                  ) && <Text size="sm">{t('当前筛选下没有用例结果')}</Text>}
                {results.data
                  ?.filter((result) => !showOnlyFailed || result.status !== 'success')
                  .map((result) => (
                    <div key={result.trace_id}>
                      <Group>
                        <Text size="sm">
                          {referenceCases?.find(({ id }) => id === result.case_id)?.prompt ??
                            result.case_id}{' '}
                          · {result.status}
                          {result.error ? ` · ${result.error}` : ''}
                        </Text>
                        <Button
                          variant="subtle"
                          aria-pressed={traceId === result.trace_id}
                          onClick={() => setTraceId(result.trace_id)}
                        >
                          {t('查看 Trace')}
                        </Button>
                      </Group>
                      {result.metrics.length > 0 && (
                        <details>
                          <summary>{t('用例指标')}</summary>
                          {result.metrics.map((metric) => (
                            <div key={metric.name}>
                              <Text size="sm">
                                {metricLabel(metric)} · {metric.value} · {metric.method}
                              </Text>
                              {metric.metadata?.evaluator && (
                                <details>
                                  <summary>{t('查看原始计分规则')}</summary>
                                  <pre>{JSON.stringify(metric.metadata.evaluator, null, 2)}</pre>
                                </details>
                              )}
                            </div>
                          ))}
                        </details>
                      )}
                    </div>
                  ))}
              </Paper>
            )}
            {trace.loading && <Text role="status">{t('正在加载 Trace…')}</Text>}
            {trace.data && (
              <ConnectedEvaluationTrace key={traceId} trace={trace.data} reference={reference} />
            )}
          </>
        )}
      </Stack>
    </div>
  );
}
