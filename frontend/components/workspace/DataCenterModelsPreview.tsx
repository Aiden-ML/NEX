'use client';

import { FileCode2, Zap } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { notifications } from '@/lib/notifications';
import { CodeEditor } from '../platform/CodeEditor';
import { cubeModels } from './dataCenterPreviewData';
import type { DataCenterPreviewState } from './useDataCenterPreview';
import styles from './centres.module.css';

/** Present the models preview using local state and callbacks only. */
export function DataCenterModelsPreview({
  activeCube,
  modelEdits,
  setModelEdits,
  setSelectedCubeId,
  t,
}: Pick<
  DataCenterPreviewState,
  'activeCube' | 'modelEdits' | 'setModelEdits' | 'setSelectedCubeId' | 't'
>) {
  return (
    <div className={styles.splitWorkbench}>
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <Group gap={6}>
            <FileCode2 size={14} />
            <h2 className={styles.panelTitle}>{t('Cube 模型目录')}</h2>
          </Group>
        </div>
        <div className={styles.panelBody}>
          <Stack gap={6}>
            {cubeModels.map((cube) => (
              <button
                key={cube.id}
                type="button"
                className={styles.cubeHeaderBtn}
                data-active={cube.id === activeCube.id}
                onClick={() => setSelectedCubeId(cube.id)}
              >
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{cube.name}</span>
                <Badge size="xs" color="teal" variant="light">
                  {cube.cacheState}
                </Badge>
              </button>
            ))}
          </Stack>
        </div>
      </div>

      <Stack gap="md">
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <div>
              <h2 className={styles.panelTitle}>{activeCube.name}.yml</h2>
              <Text size="xs" c="dimmed">
                {t('物理表：')}
                {activeCube.table}
              </Text>
            </div>
            <Group gap="xs">
              <Button
                size="compact-xs"
                variant="default"
                onClick={() =>
                  notifications.show({
                    message: t('{v0}.yml 语法校验通过', { v0: activeCube.name }),
                  })
                }
              >
                {t('校验 Schema')}
              </Button>
              <Button
                size="compact-xs"
                leftSection={<Zap size={12} />}
                onClick={() =>
                  notifications.show({
                    message: t('已触发预聚合「{v0}」增量重建', {
                      v0: activeCube.preAggregation,
                    }),
                  })
                }
              >
                {t('重建预聚合')}
              </Button>
            </Group>
          </div>
          <div className={styles.panelBody}>
            <CodeEditor
              language="markdown"
              value={modelEdits[activeCube.id] ?? activeCube.sdl}
              onChange={(next) => setModelEdits((cur) => ({ ...cur, [activeCube.id]: next }))}
            />
          </div>
        </div>

        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <h2 className={styles.panelTitle}>
              {t('Cube Store 预聚合缓存状态 (Pre-Aggregations)')}
            </h2>
          </div>
          <div className={styles.panelBody}>
            <DataTable
              records={cubeModels.map((m) => ({
                id: m.id,
                cube: m.name,
                rollup: m.preAggregation,
                refresh: m.refreshEvery,
                state: m.cacheState,
                lastBuilt: m.lastBuilt,
              }))}
              columns={[
                { accessor: 'cube', title: t('Cube 模型') },
                { accessor: 'rollup', title: t('Rollup 名称') },
                { accessor: 'refresh', title: t('刷新周期') },
                { accessor: 'lastBuilt', title: t('最近构建') },
                {
                  accessor: 'state',
                  title: t('缓存状态'),
                  render: (row) => (
                    <Badge color="teal" variant="light">
                      {row.state}
                    </Badge>
                  ),
                },
              ]}
            />
          </div>
        </div>
      </Stack>
    </div>
  );
}
