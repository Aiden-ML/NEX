'use client';

import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group, Stack } from '@/components/ui/AppLayout';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import { leaderboardRows } from './evaluationCenterPreviewData';
import { EvaluationScoreBadge as ScoreBadge } from './EvaluationScoreBadge';
import type { EvaluationCenterPreviewState } from './useEvaluationCenterPreview';
import styles from './centres.module.css';

/** Present the compare preview using local state and callbacks only. */
export function EvaluationCenterComparePreview({
  baselineId,
  baselineRun,
  candidateId,
  candidateRun,
  compareRows,
  onlyRegressed,
  setBaselineId,
  setCandidateId,
  setOnlyRegressed,
  t,
}: Pick<
  EvaluationCenterPreviewState,
  | 'baselineId'
  | 'baselineRun'
  | 'candidateId'
  | 'candidateRun'
  | 'compareRows'
  | 'onlyRegressed'
  | 'setBaselineId'
  | 'setCandidateId'
  | 'setOnlyRegressed'
  | 't'
>) {
  return (
    <Stack gap="md">
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>{t('选择对比版本')}</h2>
          <Group gap="xs">
            <Switch
              aria-label={t('仅看退化指标')}
              label={t('仅看退化项')}
              checked={onlyRegressed}
              onCheckedChange={setOnlyRegressed}
            />
          </Group>
        </div>
        <div className={styles.panelBody}>
          <Group gap="md" wrap="wrap">
            <div style={{ minWidth: 260, flex: 1 }}>
              <Select
                label={t('基线版本 (Baseline)')}
                value={baselineId}
                onChange={(v) => v && setBaselineId(v)}
                data={leaderboardRows.map((row) => ({ value: row.id, label: row.version }))}
              />
            </div>
            <div style={{ minWidth: 260, flex: 1 }}>
              <Select
                label={t('候选版本 (Candidate)')}
                value={candidateId}
                onChange={(v) => v && setCandidateId(v)}
                data={leaderboardRows.map((row) => ({ value: row.id, label: row.version }))}
              />
            </div>
          </Group>
        </div>
      </div>

      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>{t('全链路指标 Δ 变化对照')}</h2>
        </div>
        <div className={styles.panelBody}>
          <DataTable
            records={onlyRegressed ? compareRows.filter((row) => row.delta < 0) : compareRows}
            noRecordsText={t('候选版本在所有指标上均无退化')}
            columns={[
              { accessor: 'label', title: t('评测维度') },
              {
                accessor: 'baseline',
                title: t('基线 ({v0})', { v0: baselineRun.version }),
                render: (row) => <ScoreBadge value={row.baseline} />,
              },
              {
                accessor: 'candidate',
                title: t('候选 ({v0})', { v0: candidateRun.version }),
                render: (row) => <ScoreBadge value={row.candidate} />,
              },
              {
                accessor: 'delta',
                title: t('变化量 (Δ)'),
                render: (row) => (
                  <Badge
                    color={row.delta > 0 ? 'teal' : row.delta < 0 ? 'red' : 'gray'}
                    variant="light"
                  >
                    {row.delta > 0 ? `+${row.delta.toFixed(2)}` : row.delta.toFixed(2)}
                  </Badge>
                ),
              },
            ]}
          />
        </div>
      </div>
    </Stack>
  );
}
