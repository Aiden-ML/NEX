'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert } from '@/components/ui/AppSurface';
import {
  comparisonQualityMetrics,
  evaluationComparisonPath,
  type EvaluationRunComparison,
  type ComparisonRow,
} from '@/lib/evaluation-comparison';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import type { Dataset, Run } from './ConnectedEvaluation';

function signedValue(value: number, locale: string) {
  return new Intl.NumberFormat(locale, {
    maximumSignificantDigits: 4,
    signDisplay: 'exceptZero',
  }).format(value);
}
const alignmentLabels = {
  same_case_id: '同一用例',
  exact_reference: '参考内容完全一致',
  baseline_only: '仅基线参考',
  candidate_only: '仅候选参考',
  ambiguous_reference: '参考重复，未自动配对',
};

/** Compare server-owned run cohorts across dataset versions without inventing reference matches. */
export function EvaluationComparison({
  runs,
  datasets,
  onTrace,
}: {
  runs: Run[];
  datasets: Dataset[];
  onTrace: (run: Run, traceId: string) => void;
}) {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const [baselineId, setBaselineId] = useState('');
  const [candidateId, setCandidateId] = useState('');
  const [showRegressions, setShowRegressions] = useState(false);
  const baseline = runs.find(({ id }) => id === baselineId);
  const baselineDataset = datasets.find(({ id }) => id === baseline?.dataset_id);
  const candidates = runs.filter(
    (run) =>
      run.id !== baselineId &&
      (run.dataset_id === baseline?.dataset_id ||
        (baselineDataset &&
          datasets.find(({ id }) => id === run.dataset_id)?.name === baselineDataset.name))
  );
  const candidate = candidates.find(({ id }) => id === candidateId);
  const comparison = useBackendQuery<EvaluationRunComparison>(
    baseline && candidate ? evaluationComparisonPath(baseline.id, candidate.id) : null
  );
  const data = comparison.data;
  function runLabel(run: Run) {
    const dataset = datasets.find(({ id }) => id === run.dataset_id);
    return `${run.target_version} · ${dataset ? `${dataset.name} v${dataset.version}` : run.dataset_id} · ${run.id}`;
  }
  function reference(row: ComparisonRow) {
    const item = row.candidate_case ?? row.baseline_case;
    return (
      <Stack gap={4}>
        <Text>{item?.prompt ?? t('未找到参考用例')}</Text>
        {item && (
          <details>
            <summary>{t('查看参考数据')}</summary>
            <Text size="xs">
              {t('参考答案：')}
              {item.expected_answer || '—'}
            </Text>
            <Text size="xs">
              {t('预期状态：')}
              {item.expected_status}
            </Text>
            <Text size="xs">
              {t('预期证据：')}
              {item.expected_evidence_ids.join('、') || '—'}
            </Text>
          </details>
        )}
      </Stack>
    );
  }
  return (
    <Stack gap="md">
      <Text size="sm">
        {t(
          '同名数据集的运行可以跨版本对比。跨版本仅对齐问题、参考答案、预期证据和评分元数据完全一致且唯一的用例；修改、新增和重复参考不会被猜测配对。'
        )}
      </Text>
      <Group>
        <label>
          {t('基线运行')}{' '}
          <select
            value={baselineId}
            onChange={(event) => {
              setBaselineId(event.target.value);
              setCandidateId('');
            }}
          >
            <option value="">{t('选择基线运行')}</option>
            {runs.map((run) => (
              <option key={run.id} value={run.id}>
                {runLabel(run)}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t('候选运行')}{' '}
          <select
            value={candidateId}
            disabled={!candidates.length}
            onChange={(event) => setCandidateId(event.target.value)}
          >
            <option value="">{t('选择候选运行')}</option>
            {candidates.map((run) => (
              <option key={run.id} value={run.id}>
                {runLabel(run)}
              </option>
            ))}
          </select>
        </label>
      </Group>
      {baseline && !candidates.length && (
        <Text size="sm">{t('这个数据集系列需要至少两次运行才能对比。')}</Text>
      )}
      {comparison.error && (
        <Alert title={t('对比数据加载失败')} color="red">
          {t(comparison.error || '')}
        </Alert>
      )}
      {candidate && comparison.loading && (
        <Text role="status">{t('正在对齐两次运行的参考与结果…')}</Text>
      )}
      {baseline && candidate && data && (
        <>
          <Text>
            {t('基线 v')}
            {data.baseline.dataset_version}：{data.baseline.result_count}/{data.baseline.case_count}
            {t('条结果 · 候选 v')}
            {data.candidate.dataset_version}：{data.candidate.result_count}/
            {data.candidate.case_count}
            {t('条结果 · 已配对')} {data.matched_cases}
            {t('条 · 未配对')}
            {data.unpaired_rows}
            {t('行')}
          </Text>
          {!data.same_gate && (
            <Alert color="orange" title={t('门禁策略不同')}>
              {t('原门禁判定分别保留，不把不同阈值下的通过或失败当成质量变化。')}
            </Alert>
          )}
          {!data.score_snapshots_complete && (
            <Alert color="orange" title={t('历史逐例分数未固化')}>
              {t(
                '至少一次旧运行没有原始逐例评分快照。参考和执行状态仍可核对，旧逐例分数是当前计分代码的重建结果，不作为原始分数变化；整批和逐例质量分差值均不展示。请分别重新执行以产生新的独立快照，不覆盖旧运行。'
              )}
            </Alert>
          )}
          <Text component="h2" fw={600}>
            {t('运行指标')}
          </Text>
          {data.cohort_comparable && data.score_snapshots_complete ? (
            <>
              <Text size="xs">
                {t(
                  '参考集合完整一致。以下均值来自已保存逐例指标，仅比较贡献用例、计分方法和 k 一致的指标；没有重新计分。'
                )}
              </Text>
              <DataTable
                records={data.metrics.map((metric) => ({
                  ...metric,
                  id: JSON.stringify([metric.name, metric.method, metric.k]),
                }))}
                noRecordsText={t('两次运行没有可直接比较的指标')}
                columns={[
                  { accessor: 'name', title: t('指标') },
                  {
                    accessor: 'method',
                    title: t('计分方法'),
                    render: (item) => `${item.method}${item.k == null ? '' : ` · k=${item.k}`}`,
                  },
                  { accessor: 'sample_count', title: t('样本数') },
                  {
                    accessor: 'baseline',
                    title: t('基线'),
                    render: ({ baseline }) =>
                      new Intl.NumberFormat(locale, { maximumSignificantDigits: 5 }).format(
                        baseline
                      ),
                  },
                  {
                    accessor: 'candidate',
                    title: t('候选'),
                    render: ({ candidate }) =>
                      new Intl.NumberFormat(locale, { maximumSignificantDigits: 5 }).format(
                        candidate
                      ),
                  },
                  {
                    accessor: 'delta',
                    title: t('变化量'),
                    render: ({ delta }) => signedValue(delta, locale),
                  },
                ]}
              />
              {data.excluded_metrics.length > 0 && (
                <Text size="sm">
                  {t('以下指标的计分方法、参数或贡献样本不同，未计算差值：')}
                  {data.excluded_metrics
                    .map(
                      (item) =>
                        `${item.name} (${item.method}${item.k == null ? '' : `; k=${item.k}`})`
                    )
                    .join('、')}
                </Text>
              )}
            </>
          ) : (
            !data.cohort_comparable && (
              <Alert color="orange" title={t('整批指标不可直接比较')}>
                {t(
                  '参考集合不同、存在重复歧义或有用例未执行；不展示整批分数差值。下方仍可查看已配对样本及单侧内容。'
                )}
              </Alert>
            )
          )}
          <Group justify="space-between">
            <Text component="h2" fw={600}>
              {t('样本对齐')}
            </Text>
            <label>
              <input
                type="checkbox"
                checked={showRegressions}
                onChange={(event) => setShowRegressions(event.target.checked)}
              />{' '}
              {t('仅看退化')}
            </label>
          </Group>
          <DataTable
            records={showRegressions ? data.rows.filter(({ regressed }) => regressed) : data.rows}
            noRecordsText={
              showRegressions
                ? t('已对齐样本中未发现预期执行状态失配或质量分下降')
                : t('暂无样本结果')
            }
            columns={[
              { accessor: 'reference', title: t('用例'), render: reference },
              {
                accessor: 'alignment',
                title: t('对齐依据'),
                render: ({ alignment }) => t(alignmentLabels[alignment]),
              },
              {
                accessor: 'status',
                title: t('执行状态'),
                render: (row) =>
                  t('{v0} → {v1}', {
                    v0: row.baseline_result?.status ?? t('无结果'),
                    v1: row.candidate_result?.status ?? t('无结果'),
                  }),
              },
              {
                accessor: 'drops',
                title: t('质量分下降'),
                render: ({ changes }) =>
                  changes
                    .filter((item) => comparisonQualityMetrics.has(item.name) && item.delta < 0)
                    .map((item) => `${item.name} ${signedValue(item.delta, locale)}`)
                    .join('、') || '—',
              },
              {
                accessor: 'trace',
                title: 'Trace',
                render: ({ baseline_result: previous, candidate_result: next }) => (
                  <Group gap="xs">
                    {previous && (
                      <Button variant="subtle" onClick={() => onTrace(baseline, previous.trace_id)}>
                        {t('基线 Trace')}
                      </Button>
                    )}
                    {next && (
                      <Button variant="subtle" onClick={() => onTrace(candidate, next.trace_id)}>
                        {t('候选 Trace')}
                      </Button>
                    )}
                  </Group>
                ),
              },
            ]}
          />
        </>
      )}
    </Stack>
  );
}
