'use client';

import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppChart } from '@/components/ui/AppChart';
import { DataTable } from '@/components/ui/AppDataTable';
import { Stack } from '@/components/ui/AppLayout';
import { failureTaxonomy } from './evaluationCenterPreviewData';
import { EvaluationScoreBadge as ScoreBadge } from './EvaluationScoreBadge';
import type { EvaluationCenterPreviewState } from './useEvaluationCenterPreview';
import styles from './centres.module.css';

/** Present the triage preview using local state and callbacks only. */
export function EvaluationCenterTriagePreview({
  failingRecords,
  openTraceRecord,
  t,
}: Pick<EvaluationCenterPreviewState, 'failingRecords' | 'openTraceRecord' | 't'>) {
  return (
    <Stack gap="md">
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>{t('全链路失败根因分类分布')}</h2>
        </div>
        <div className={styles.panelBody}>
          <AppChart
            data={failureTaxonomy}
            dataKey="kind"
            metric="count"
            label={t('异常样本数')}
            variant="bar"
          />
        </div>
      </div>

      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>{t('待处理异常与低分样本队列')}</h2>
        </div>
        <div className={styles.panelBody}>
          <DataTable
            records={failingRecords}
            columns={[
              { accessor: 'id', title: 'Trace ID', width: 100 },
              { accessor: 'prompt', title: t('问题样本') },
              {
                accessor: 'failureTag',
                title: t('归因分类'),
                width: 170,
                render: (row) => (
                  <Badge color="red" variant="light">
                    {row.failureTag ?? t('低分预警')}
                  </Badge>
                ),
              },
              {
                accessor: 'correctness',
                title: t('正确性'),
                width: 96,
                render: (row) => <ScoreBadge value={row.scores.correctness} />,
              },
              {
                accessor: 'action',
                title: t('诊断'),
                width: 110,
                render: (row) => (
                  <Button size="compact-xs" variant="default" onClick={() => openTraceRecord(row)}>
                    {t('打开 Trace')}
                  </Button>
                ),
              },
            ]}
          />
        </div>
      </div>
    </Stack>
  );
}
