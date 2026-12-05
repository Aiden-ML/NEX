'use client';

import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group, Stack } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import type { DataCenterPreviewState } from './useDataCenterPreview';
import styles from './centres.module.css';

/** Present the jobs preview using local state and callbacks only. */
export function DataCenterJobsPreview({
  failedJobsCount,
  jobFilter,
  jobs,
  retryJob,
  setInspectJob,
  setJobFilter,
  t,
  visibleJobs,
}: Pick<
  DataCenterPreviewState,
  | 'failedJobsCount'
  | 'jobFilter'
  | 'jobs'
  | 'retryJob'
  | 'setInspectJob'
  | 'setJobFilter'
  | 't'
  | 'visibleJobs'
>) {
  return (
    <Stack gap="md">
      <Group justify="space-between">
        <AppSegments
          aria-label={t('筛选任务状态')}
          value={jobFilter}
          onChange={setJobFilter}
          data={[
            { value: 'all', label: t('全部 ({v0})', { v0: jobs.length }) },
            { value: 'running', label: t('运行中') },
            { value: 'failed', label: t('失败 ({v0})', { v0: failedJobsCount }) },
            { value: 'succeeded', label: t('已完成') },
          ]}
        />
      </Group>
      <div className={styles.panel}>
        <div className={styles.panelBody}>
          <DataTable
            records={visibleJobs}
            highlightOnHover
            onRowClick={({ record }) => setInspectJob(record)}
            columns={[
              { accessor: 'id', title: t('任务 ID'), width: 100 },
              { accessor: 'assetName', title: t('目标资产') },
              { accessor: 'pipeline', title: t('执行管道') },
              {
                accessor: 'status',
                title: t('状态'),
                width: 96,
                render: (row) => (
                  <Badge
                    color={
                      row.status === 'succeeded' ? 'teal' : row.status === 'failed' ? 'red' : 'blue'
                    }
                    variant="light"
                  >
                    {row.status === 'succeeded'
                      ? t('已完成')
                      : row.status === 'failed'
                        ? t('失败')
                        : t('运行中')}
                  </Badge>
                ),
              },
              {
                accessor: 'chunksOut',
                title: t('保留 / 输入'),
                width: 110,
                render: (row) => `${row.chunksOut} / ${row.chunksIn}`,
              },
              {
                accessor: 'durationSec',
                title: t('耗时'),
                width: 80,
                render: (row) => `${row.durationSec}s`,
              },
              {
                accessor: 'actions',
                title: t('操作'),
                width: 120,
                render: (row) => (
                  <Group gap={4}>
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      onClick={(e) => {
                        e.stopPropagation();
                        setInspectJob(row);
                      }}
                    >
                      {t('日志')}
                    </Button>
                    {row.status === 'failed' && (
                      <Button
                        size="compact-xs"
                        variant="default"
                        onClick={(e) => {
                          e.stopPropagation();
                          retryJob(row);
                        }}
                      >
                        {t('重试')}
                      </Button>
                    )}
                  </Group>
                ),
              },
            ]}
          />
        </div>
      </div>
    </Stack>
  );
}
