'use client';

import { Plus } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { notifications } from '@/lib/notifications';
import type { DataCenterPreviewState } from './useDataCenterPreview';
import styles from './centres.module.css';

/** Present the connectors preview using local state and callbacks only. */
export function DataCenterConnectorsPreview({
  connectors,
  setConnectorModalOpen,
  setConnectors,
  setTestingConnId,
  t,
  testingConnId,
}: Pick<
  DataCenterPreviewState,
  | 'connectors'
  | 'setConnectorModalOpen'
  | 'setConnectors'
  | 'setTestingConnId'
  | 't'
  | 'testingConnId'
>) {
  return (
    <div className={styles.panel}>
      <div className={styles.panelHeader}>
        <h2 className={styles.panelTitle}>{t('企业数据源连接器列表')}</h2>
        <Button
          size="compact-xs"
          leftSection={<Plus size={13} />}
          onClick={() => setConnectorModalOpen(true)}
        >
          {t('添加连接器')}
        </Button>
      </div>
      <div className={styles.panelBody}>
        <DataTable
          records={connectors}
          columns={[
            {
              accessor: 'name',
              title: t('连接器'),
              render: (row) => (
                <Stack gap={2}>
                  <Text size="sm" fw={550}>
                    {row.name}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {row.endpoint}
                  </Text>
                </Stack>
              ),
            },
            { accessor: 'engine', title: t('底层引擎') },
            { accessor: 'tables', title: t('集合/表数'), width: 90 },
            { accessor: 'syncMode', title: t('同步策略') },
            { accessor: 'lastSync', title: t('最近同步'), width: 96 },
            {
              accessor: 'status',
              title: t('状态'),
              width: 90,
              render: (row) => (
                <Badge color={row.status === 'connected' ? 'teal' : 'blue'} variant="light">
                  {row.status === 'connected' ? t('在线') : t('同步中')}
                </Badge>
              ),
            },
            {
              accessor: 'actions',
              title: t('操作'),
              width: 145,
              render: (row) => (
                <Group gap={4}>
                  <Button
                    size="compact-xs"
                    variant="default"
                    loading={testingConnId === row.id}
                    onClick={() => {
                      setTestingConnId(row.id);
                      setTimeout(() => {
                        setTestingConnId(null);
                        notifications.show({
                          message: t('连接器「{v0}」连通性校验正常（RTT 14ms）', {
                            v0: row.name,
                          }),
                        });
                      }, 380);
                    }}
                  >
                    {t('测试')}
                  </Button>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    onClick={() => {
                      setConnectors((cur) =>
                        cur.map((c) => (c.id === row.id ? { ...c, lastSync: t('刚刚同步') } : c))
                      );
                      notifications.show({
                        message: t('已触发「{v0}」增量同步', { v0: row.name }),
                      });
                    }}
                  >
                    {t('同步')}
                  </Button>
                </Group>
              ),
            },
          ]}
        />
      </div>
    </div>
  );
}
