'use client';

import { Sparkles } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppChart } from '@/components/ui/AppChart';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import { leaderboardRows, histogramBuckets } from './evaluationCenterPreviewData';
import { EvaluationScoreBadge as ScoreBadge } from './EvaluationScoreBadge';
import type { EvaluationCenterPreviewState } from './useEvaluationCenterPreview';
import styles from './centres.module.css';

/** Present the leaderboard preview using local state and callbacks only. */
export function EvaluationCenterLeaderboardPreview({
  histMetric,
  setHistMetric,
  t,
}: Pick<EvaluationCenterPreviewState, 'histMetric' | 'setHistMetric' | 't'>) {
  return (
    <Stack gap="md">
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <Group gap={6}>
            <Sparkles size={14} />
            <h2 className={styles.panelTitle}>
              {t('版本质量榜单（阈值：≥0.80 通过 / 0.60–0.79 预警 / <0.60 失败）')}
            </h2>
          </Group>
        </div>
        <div className={styles.panelBody}>
          <DataTable
            records={leaderboardRows}
            columns={[
              {
                accessor: 'version',
                title: t('应用版本'),
                render: (row) => (
                  <Stack gap={2}>
                    <Text size="sm" fw={600}>
                      {row.version}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {row.dataset}（{row.records}
                      {t('条）')}
                    </Text>
                  </Stack>
                ),
              },
              {
                accessor: 'context_relevance',
                title: t('上下文相关'),
                render: (row) => <ScoreBadge value={row.context_relevance} />,
              },
              {
                accessor: 'groundedness',
                title: t('忠实度'),
                render: (row) => <ScoreBadge value={row.groundedness} />,
              },
              {
                accessor: 'answer_relevance',
                title: t('回答相关'),
                render: (row) => <ScoreBadge value={row.answer_relevance} />,
              },
              {
                accessor: 'citation_precision',
                title: t('引用精度'),
                render: (row) => <ScoreBadge value={row.citation_precision} />,
              },
              {
                accessor: 'recall_at_k',
                title: 'Recall@K',
                render: (row) => <ScoreBadge value={row.recall_at_k} />,
              },
              {
                accessor: 'toolErrorRate',
                title: t('工具错误率'),
                render: (row) => `${row.toolErrorRate}%`,
              },
              {
                accessor: 'avgLatencyMs',
                title: t('均值 / P90'),
                render: (row) => `${row.avgLatencyMs} / ${row.p90LatencyMs} ms`,
              },
              {
                accessor: 'gatePassed',
                title: t('门禁结论'),
                render: (row) => (
                  <Badge color={row.gatePassed ? 'teal' : 'red'} variant="light">
                    {row.gatePassed ? t('通过门禁') : t('未达标')}
                  </Badge>
                ),
              },
            ]}
          />
        </div>
      </div>

      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>{t('分数区间直方图分布')}</h2>
          <AppSegments
            aria-label={t('直方图指标')}
            value={histMetric}
            onChange={(v) => setHistMetric(v as typeof histMetric)}
            data={[
              { value: 'groundedness', label: 'Groundedness' },
              { value: 'context_relevance', label: 'Context Relevance' },
              { value: 'correctness', label: 'Correctness' },
            ]}
          />
        </div>
        <div className={styles.panelBody}>
          <AppChart
            data={histogramBuckets}
            dataKey="bucket"
            metric={histMetric}
            label={t('样本数')}
            variant="bar"
          />
        </div>
      </div>
    </Stack>
  );
}
