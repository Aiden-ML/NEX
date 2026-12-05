'use client';

import { GitBranch, RefreshCw, Search } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { notifications } from '@/lib/notifications';
import { ConnectedData } from './ConnectedData';
import type { DataCenterPreviewState } from './useDataCenterPreview';
import styles from './centres.module.css';

/** Present the catalog preview using local state and callbacks only. */
export function DataCenterCatalogPreview({
  assetQuery,
  assetStatusFilter,
  locale,
  session,
  setAssetQuery,
  setAssetStatusFilter,
  setInspectAsset,
  t,
  visibleAssets,
}: Pick<
  DataCenterPreviewState,
  | 'assetQuery'
  | 'assetStatusFilter'
  | 'locale'
  | 'session'
  | 'setAssetQuery'
  | 'setAssetStatusFilter'
  | 'setInspectAsset'
  | 't'
  | 'visibleAssets'
>) {
  return session ? (
    <ConnectedData mode="data" embedded />
  ) : (
    <Stack gap="md">
      <Group justify="space-between" wrap="wrap" gap="sm">
        <Group gap="sm" style={{ flex: 1 }}>
          <div style={{ minWidth: 240, flex: 1, maxWidth: 380 }}>
            <Input
              aria-label={t('搜索企业数据资产')}
              placeholder={t('搜索文档名称、数据源或授权部门')}
              leftSection={<Search size={14} />}
              value={assetQuery}
              onChange={(e) => setAssetQuery(e.currentTarget.value)}
            />
          </div>
          <div style={{ width: 150 }}>
            <Select
              aria-label={t('筛选资产状态')}
              value={assetStatusFilter}
              onChange={(v) => setAssetStatusFilter(v ?? 'all')}
              data={[
                { value: 'all', label: t('全部状态') },
                { value: 'published', label: t('已发布') },
                { value: 'processing', label: t('处理中') },
                { value: 'failed', label: t('清洗拦截') },
              ]}
            />
          </div>
        </Group>
        <Button
          size="xs"
          variant="default"
          leftSection={<RefreshCw size={13} />}
          onClick={() => notifications.show({ message: t('已刷新资产目录与索引状态') })}
        >
          {t('刷新目录')}
        </Button>
      </Group>

      <div className={styles.panel}>
        <div className={styles.panelBody}>
          <DataTable
            records={visibleAssets}
            highlightOnHover
            onRowClick={({ record }) => setInspectAsset(record)}
            columns={[
              {
                accessor: 'name',
                title: t('资产名称'),
                render: (row) => (
                  <Stack gap={2}>
                    <Text size="sm" fw={550}>
                      {row.name}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {t(row.source)} / {row.category}
                    </Text>
                  </Stack>
                ),
              },
              { accessor: 'version', title: t('版本'), width: 70 },
              {
                accessor: 'chunks',
                title: t('切片数'),
                width: 90,
                render: (row) => row.chunks.toLocaleString(locale),
              },
              {
                accessor: 'qualityScore',
                title: t('清洗质量'),
                width: 100,
                render: (row) => (
                  <span
                    className={styles.scoreCell}
                    data-level={
                      row.qualityScore >= 85 ? 'pass' : row.qualityScore >= 60 ? 'warn' : 'fail'
                    }
                  >
                    {row.qualityScore.toFixed(1)}
                  </span>
                ),
              },
              { accessor: 'aclScope', title: t('授权范围'), width: 150 },
              {
                accessor: 'status',
                title: t('发布状态'),
                width: 100,
                render: (row) => (
                  <Badge
                    color={
                      row.status === 'published' ? 'teal' : row.status === 'failed' ? 'red' : 'blue'
                    }
                    variant="light"
                  >
                    {row.status === 'published'
                      ? t('已发布')
                      : row.status === 'failed'
                        ? t('质检拦截')
                        : t('入库中')}
                  </Badge>
                ),
              },
              {
                accessor: 'actions',
                title: t('血缘'),
                width: 90,
                render: (row) => (
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    leftSection={<GitBranch size={12} />}
                    onClick={(e) => {
                      e.stopPropagation();
                      setInspectAsset(row);
                    }}
                  >
                    {t('详情')}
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
