'use client';

import { Plus, Trash2 } from 'lucide-react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group } from '@/components/ui/AppLayout';
import { notifications } from '@/lib/notifications';
import { ConnectedEvaluation } from './ConnectedEvaluation';
import type { EvaluationCenterPreviewState } from './useEvaluationCenterPreview';
import styles from './centres.module.css';

/** Present the datasets preview using local state and callbacks only. */
export function EvaluationCenterDatasetsPreview({
  datasets,
  session,
  setCreateDsOpen,
  setDatasets,
  setManageDataset,
  setRunDatasetId,
  setRunModalOpen,
  t,
}: Pick<
  EvaluationCenterPreviewState,
  | 'datasets'
  | 'session'
  | 'setCreateDsOpen'
  | 'setDatasets'
  | 'setManageDataset'
  | 'setRunDatasetId'
  | 'setRunModalOpen'
  | 't'
>) {
  return session ? (
    <ConnectedEvaluation />
  ) : (
    <div className={styles.panel}>
      <div className={styles.panelHeader}>
        <h2 className={styles.panelTitle}>{t('企业评测数据集与金标准库')}</h2>
        <Button
          size="compact-xs"
          leftSection={<Plus size={13} />}
          onClick={() => setCreateDsOpen(true)}
        >
          {t('新建数据集')}
        </Button>
      </div>
      <div className={styles.panelBody}>
        <DataTable
          records={datasets}
          columns={[
            { accessor: 'name', title: t('数据集名称') },
            { accessor: 'version', title: t('版本'), width: 80 },
            { accessor: 'domain', title: t('覆盖评测场景') },
            { accessor: 'cases', title: t('金标准用例数'), width: 120 },
            { accessor: 'owner', title: t('维护人'), width: 110 },
            { accessor: 'updatedAt', title: t('更新时间'), width: 110 },
            {
              accessor: 'actions',
              title: t('管理操作'),
              width: 220,
              render: (row) => (
                <Group gap={6} wrap="nowrap">
                  <Button size="compact-xs" variant="subtle" onClick={() => setManageDataset(row)}>
                    {t('样本管理')}
                  </Button>
                  <Button
                    size="compact-xs"
                    variant="default"
                    onClick={() => {
                      setRunDatasetId(row.id);
                      setRunModalOpen(true);
                    }}
                  >
                    {t('执行评测')}
                  </Button>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    color="gray"
                    aria-label={t('删除 {v0}', { v0: row.name })}
                    onClick={() => {
                      setDatasets((cur) => cur.filter((d) => d.id !== row.id));
                      notifications.show({
                        message: t('已删除数据集「{v0}」', { v0: row.name }),
                      });
                    }}
                  >
                    <Trash2 size={13} />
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
