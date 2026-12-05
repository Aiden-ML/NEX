'use client';

import { AlertTriangle } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppChart } from '@/components/ui/AppChart';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { throughputTrend } from './dataCenterPreviewData';
import type { DataCenterPreviewState } from './useDataCenterPreview';
import styles from './centres.module.css';

/** Present the overview preview using local state and callbacks only. */
export function DataCenterOverviewPreview({
  assets,
  failedJobsCount,
  jobs,
  locale,
  operators,
  retainedDocs,
  retainedRate,
  retryJob,
  setActiveModule,
  setInspectJob,
  t,
}: Pick<
  DataCenterPreviewState,
  | 'assets'
  | 'failedJobsCount'
  | 'jobs'
  | 'locale'
  | 'operators'
  | 'retainedDocs'
  | 'retainedRate'
  | 'retryJob'
  | 'setActiveModule'
  | 'setInspectJob'
  | 't'
>) {
  return (
    <Stack gap="md">
      <div className={styles.healthStrip}>
        {[
          {
            name: t('Cube 语义查询引擎'),
            detail: t('3 Cubes / 命中率 96.4%'),
            status: 'ok',
          },
          {
            name: t('Data-Juicer 清洗网关'),
            detail: t('v1.6.2 沙箱在线 / 8 Workers'),
            status: 'ok',
          },
          { name: t('PipesHub 企业同步'), detail: t('Webhook 实时监听中'), status: 'ok' },
          {
            name: t('入库任务队列'),
            detail: failedJobsCount
              ? t('{v0} 条失败待重试', { v0: failedJobsCount })
              : t('全部投递正常'),
            status: failedJobsCount ? 'warn' : 'ok',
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
          <div className={styles.kpiLabel}>{t('已发布可用切片')}</div>
          <div className={styles.kpiValue}>{retainedDocs.toLocaleString(locale)}</div>
          <div className={styles.kpiHint}>
            {t('覆盖')}
            {assets.length}
            {t('个核心企业数据资产')}
          </div>
        </div>
        <div className={styles.kpiCard}>
          <div className={styles.kpiLabel}>{t('Data-Juicer 清洗留存率')}</div>
          <div className={styles.kpiValue}>{retainedRate}%</div>
          <div className={styles.kpiHint}>
            {t('已启用')}
            {operators.filter((o) => o.enabled).length}
            {t('个算子')}
          </div>
        </div>
        <div className={styles.kpiCard}>
          <div className={styles.kpiLabel}>{t('Cube 预聚合命中率')}</div>
          <div className={styles.kpiValue}>96.4%</div>
          <div className={styles.kpiHint}>{t('平均语义查询响应 38 ms')}</div>
        </div>
        <div className={styles.kpiCard}>
          <div className={styles.kpiLabel}>{t('待处理异常任务')}</div>
          <div className={styles.kpiValue}>{failedJobsCount}</div>
          <div className={styles.kpiHint}>{t('Outbox 积压 0 条，SLA 99.9%')}</div>
        </div>
      </div>

      <div className={styles.chartGrid}>
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <h2 className={styles.panelTitle}>{t('近 7 日切片入库吞吐量')}</h2>
            <Badge size="xs" color="blue" variant="light">
              {t('日均 14.5K 切片')}
            </Badge>
          </div>
          <div className={styles.panelBody}>
            <AppChart
              data={throughputTrend}
              dataKey="date"
              metric="chunks"
              label={t('入库切片数')}
              variant="area"
            />
          </div>
        </div>
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <h2 className={styles.panelTitle}>{t('Data-Juicer 清洗质量通过率 (%)')}</h2>
            <Badge size="xs" color="teal" variant="light">
              {t('当前 93.4%')}
            </Badge>
          </div>
          <div className={styles.panelBody}>
            <AppChart
              data={throughputTrend}
              dataKey="date"
              metric="passRate"
              label={t('通过率 (%)')}
              variant="bar"
            />
          </div>
        </div>
      </div>

      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <Group gap={6}>
            <AlertTriangle size={14} />
            <h2 className={styles.panelTitle}>{t('最近入库作业与治理动态')}</h2>
          </Group>
          <Button size="compact-xs" variant="subtle" onClick={() => setActiveModule('jobs')}>
            {t('查看全部作业')}
          </Button>
        </div>
        <div className={styles.panelBody}>
          <DataTable
            records={jobs}
            columns={[
              { accessor: 'assetName', title: t('目标资产') },
              { accessor: 'pipeline', title: t('执行流水线') },
              {
                accessor: 'status',
                title: t('状态'),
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
                        : row.status === 'running'
                          ? t('运行中')
                          : t('排队中')}
                  </Badge>
                ),
              },
              {
                accessor: 'chunksOut',
                title: t('保留 / 输入切片'),
                render: (row) => `${row.chunksOut} / ${row.chunksIn}`,
              },
              {
                accessor: 'actions',
                title: t('操作'),
                render: (row) => (
                  <Group gap={4}>
                    <Button size="compact-xs" variant="subtle" onClick={() => setInspectJob(row)}>
                      {t('日志')}
                    </Button>
                    {row.status === 'failed' && (
                      <Button size="compact-xs" variant="default" onClick={() => retryJob(row)}>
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
