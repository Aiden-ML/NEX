'use client';

import { Activity, Timer } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppChart } from '@/components/ui/AppChart';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { trendSeries } from './evaluationCenterPreviewData';
import type { EvaluationCenterPreviewState } from './useEvaluationCenterPreview';
import styles from './centres.module.css';

/** Present the overview preview using local state and callbacks only. */
export function EvaluationCenterOverviewPreview({
  datasets,
  failingRecords,
  t,
}: Pick<EvaluationCenterPreviewState, 'datasets' | 'failingRecords' | 't'>) {
  return (
    <Stack gap="md">
      <div className={styles.healthStrip}>
        {[
          {
            name: t('主线质量门禁'),
            detail: t('NEX 示例 v2.4 通过全部 5 项门禁'),
            status: 'ok',
          },
          {
            name: t('RAG Triad 忠实度'),
            detail: t('Groundedness 0.94 (目标 ≥ 0.85)'),
            status: 'ok',
          },
          { name: t('越权防护检查'), detail: t('48/48 越权样本零泄漏'), status: 'ok' },
          {
            name: t('待排查退化样本'),
            detail: t('{v0} 条异常需人工归因', { v0: failingRecords.length }),
            status: 'warn',
          },
        ].map((node) => (
          <div key={node.name} className={styles.healthNode}>
            <div style={{ minWidth: 0 }}>
              <Text size="xs" fw={600} truncate>
                {node.name}
              </Text>
              <Text size="xs" c="dimmed" truncate mt={2}>
                {node.detail}
              </Text>
            </div>
            <span className={styles.healthDot} data-status={node.status} />
          </div>
        ))}
      </div>

      <div className={styles.kpiGrid}>
        <div className={styles.kpiCard}>
          <div className={styles.kpiLabel}>{t('主线忠实度 (Groundedness)')}</div>
          <div className={styles.kpiValue}>0.94</div>
          <div className={styles.kpiHint}>{t('较 v2.3 提升 +0.10')}</div>
        </div>
        <div className={styles.kpiCard}>
          <div className={styles.kpiLabel}>{t('引用精度 / 检索 Recall@K')}</div>
          <div className={styles.kpiValue}>0.89 / 0.88</div>
          <div className={styles.kpiHint}>{t('混合重排收益显著')}</div>
        </div>
        <div className={styles.kpiCard}>
          <div className={styles.kpiLabel}>{t('端到端平均 / P90 耗时')}</div>
          <div className={styles.kpiValue}>1.64s</div>
          <div className={styles.kpiHint}>{t('P90 2.14s / 单次 \\$0.0118')}</div>
        </div>
        <div className={styles.kpiCard}>
          <div className={styles.kpiLabel}>{t('金标准覆盖用例')}</div>
          <div className={styles.kpiValue}>{datasets.reduce((sum, d) => sum + d.cases, 0)}</div>
          <div className={styles.kpiHint}>
            {t('横跨')}
            {datasets.length}
            {t('个业务领域集')}
          </div>
        </div>
      </div>

      <div className={styles.chartGrid}>
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <Group gap={6}>
              <Activity size={14} />
              <h2 className={styles.panelTitle}>{t('全链路 RAG 综合得分演进')}</h2>
            </Group>
            <Badge size="xs" color="teal" variant="light">
              {t('近 7 日 +0.28')}
            </Badge>
          </div>
          <div className={styles.panelBody}>
            <AppChart
              data={trendSeries}
              dataKey="date"
              metric="score"
              label={t('综合得分')}
              variant="area"
            />
          </div>
        </div>
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <Group gap={6}>
              <Timer size={14} />
              <h2 className={styles.panelTitle}>{t('端到端 P90 延迟趋势 (ms)')}</h2>
            </Group>
            <Badge size="xs" color="blue" variant="light">
              {t('目标 < 2200 ms')}
            </Badge>
          </div>
          <div className={styles.panelBody}>
            <AppChart
              data={trendSeries}
              dataKey="date"
              metric="p90Latency"
              label={t('P90 延迟 (ms)')}
              variant="bar"
            />
          </div>
        </div>
      </div>
    </Stack>
  );
}
