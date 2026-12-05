'use client';

import { Check, Copy } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppChart } from '@/components/ui/AppChart';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { cubeModels } from './dataCenterPreviewData';
import type { DataCenterPreviewState } from './useDataCenterPreview';
import styles from './centres.module.css';

/** Present the explore preview using local state and callbacks only. */
export function DataCenterExplorePreview({
  activeCube,
  chartType,
  copiedKey,
  copySnippet,
  filteredCubeRows,
  generatedSql,
  granularity,
  primaryDimension,
  primaryMeasure,
  restPayload,
  resultTab,
  schemaQuery,
  securityDept,
  securityTenant,
  selectedMeasures,
  setChartType,
  setGranularity,
  setResultTab,
  setSchemaQuery,
  setSecurityDept,
  setSecurityTenant,
  setSelectedCubeId,
  setSelectedDimensions,
  setSelectedMeasures,
  t,
}: Pick<
  DataCenterPreviewState,
  | 'activeCube'
  | 'chartType'
  | 'copiedKey'
  | 'copySnippet'
  | 'filteredCubeRows'
  | 'generatedSql'
  | 'granularity'
  | 'primaryDimension'
  | 'primaryMeasure'
  | 'restPayload'
  | 'resultTab'
  | 'schemaQuery'
  | 'securityDept'
  | 'securityTenant'
  | 'selectedMeasures'
  | 'setChartType'
  | 'setGranularity'
  | 'setResultTab'
  | 'setSchemaQuery'
  | 'setSecurityDept'
  | 'setSecurityTenant'
  | 'setSelectedCubeId'
  | 'setSelectedDimensions'
  | 'setSelectedMeasures'
  | 't'
>) {
  return (
    <div className={styles.splitWorkbench}>
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>{t('选择度量与维度')}</h2>
        </div>
        <div className={styles.panelBody}>
          <Input
            aria-label={t('搜索 Cube 成员')}
            placeholder={t('搜索度量或维度')}
            value={schemaQuery}
            onChange={(e) => setSchemaQuery(e.currentTarget.value)}
            mb={10}
          />
          {cubeModels.map((cube) => {
            const isSelected = cube.id === activeCube.id;
            const matches = cube.members.filter((m) =>
              `${m.label} ${m.id}`.toLowerCase().includes(schemaQuery.trim().toLowerCase())
            );
            return (
              <div key={cube.id} className={styles.schemaGroup}>
                <button
                  type="button"
                  className={styles.cubeHeaderBtn}
                  data-active={isSelected}
                  onClick={() => {
                    setSelectedCubeId(cube.id);
                    const m0 = cube.members.find((m) => m.kind === 'measure');
                    const d0 = cube.members.find((m) => m.kind === 'dimension');
                    if (m0) {
                      setSelectedMeasures([m0.id]);
                    }
                    if (d0) {
                      setSelectedDimensions([d0.id]);
                    }
                  }}
                >
                  <span>{cube.name}</span>
                  <Badge size="xs" color="gray" variant="light">
                    {cube.members.length}
                  </Badge>
                </button>
                {isSelected && (
                  <Stack gap={2} mt={4}>
                    <div className={styles.memberCategory}>{t('度量 (Measures)')}</div>
                    {matches
                      .filter((m) => m.kind === 'measure')
                      .map((member) => (
                        <button
                          key={member.id}
                          type="button"
                          className={styles.memberBtn}
                          data-selected={selectedMeasures.includes(member.id)}
                          onClick={() =>
                            setSelectedMeasures((cur) =>
                              cur.includes(member.id)
                                ? cur.length > 1
                                  ? cur.filter((x) => x !== member.id)
                                  : cur
                                : [...cur, member.id]
                            )
                          }
                        >
                          <span>{t(member.label)}</span>
                          <span className={styles.memberTypeTag}>{member.valueType}</span>
                        </button>
                      ))}
                    <div className={styles.memberCategory}>{t('维度 (Dimensions)')}</div>
                    {matches
                      .filter((m) => m.kind !== 'measure')
                      .map((member) => (
                        <button
                          key={member.id}
                          type="button"
                          className={styles.memberBtn}
                          data-selected={primaryDimension.id === member.id}
                          onClick={() => setSelectedDimensions([member.id])}
                        >
                          <span>{t(member.label)}</span>
                          <span className={styles.memberTypeTag}>{member.valueType}</span>
                        </button>
                      ))}
                  </Stack>
                )}
              </div>
            );
          })}
        </div>
      </div>

      <div className={styles.panel}>
        <div className={styles.chipBar}>
          <Badge color="blue" variant="light">
            {t('度量：')}
            {t(primaryMeasure.label)}
          </Badge>
          <Badge color="indigo" variant="light">
            {t('维度：')}
            {t(primaryDimension.label)}
          </Badge>
          <div style={{ width: 112 }}>
            <Select
              aria-label={t('时间粒度')}
              value={granularity}
              onChange={(v) => setGranularity(v ?? 'day')}
              data={[
                { value: 'hour', label: t('按小时') },
                { value: 'day', label: t('按天') },
                { value: 'week', label: t('按周') },
                { value: 'month', label: t('按月') },
              ]}
            />
          </div>
          <div style={{ width: 185 }}>
            <Select
              aria-label={t('安全上下文部门')}
              value={securityDept}
              onChange={(v) => setSecurityDept(v ?? t('全部部门（管理员）'))}
              data={[
                { value: '全部部门（管理员）', label: t('安全上下文：全部部门') },
                { value: '研发中心', label: t('安全上下文：研发中心') },
                { value: '财务投研', label: t('安全上下文：财务投研') },
                { value: '法务合规', label: t('安全上下文：法务合规') },
              ]}
            />
          </div>
          <div style={{ width: 135 }}>
            <Input
              aria-label={t('租户 ID')}
              value={securityTenant}
              onChange={(e) => setSecurityTenant(e.currentTarget.value)}
            />
          </div>
        </div>

        <div className={styles.panelBody}>
          <Group justify="space-between" mb="md" wrap="wrap" gap="sm">
            <AppSegments
              aria-label={t('查询视图')}
              value={resultTab}
              onChange={(v) => setResultTab(v as typeof resultTab)}
              data={[
                { value: 'chart', label: t('图表透视') },
                { value: 'table', label: t('数据表') },
                { value: 'sql', label: 'Generated SQL' },
                { value: 'rest', label: 'REST JSON' },
                { value: 'rollup', label: t('预聚合状态') },
              ]}
            />
            {resultTab === 'chart' && (
              <AppSegments
                aria-label={t('图表类型')}
                value={chartType}
                onChange={(v) => setChartType(v as 'bar' | 'area')}
                data={[
                  { value: 'bar', label: t('柱状图') },
                  { value: 'area', label: t('面积图') },
                ]}
              />
            )}
          </Group>

          {resultTab === 'chart' && (
            <AppChart
              data={filteredCubeRows}
              dataKey={primaryDimension.id}
              metric={primaryMeasure.id}
              label={t(primaryMeasure.label)}
              variant={chartType}
            />
          )}
          {resultTab === 'table' && (
            <DataTable<{ id: string } & Record<string, string | number>>
              records={filteredCubeRows.map((row, idx) => ({
                ...row,
                id: String(row.id ?? idx),
              }))}
              columns={activeCube.members.map((m) => ({
                accessor: m.id,
                title: m.label,
                render: (row) => String(row[m.id] ?? '—'),
              }))}
            />
          )}
          {resultTab === 'sql' && (
            <Stack gap="sm">
              <Group justify="space-between">
                <Text size="xs" c="dimmed">
                  {t('已注入多租户 Security Context 条件')}
                </Text>
                <Button
                  size="compact-xs"
                  variant="default"
                  leftSection={copiedKey === 'sql' ? <Check size={12} /> : <Copy size={12} />}
                  onClick={() => void copySnippet('sql', generatedSql)}
                >
                  {t('复制 SQL')}
                </Button>
              </Group>
              <pre className={styles.codeBlock}>{generatedSql}</pre>
            </Stack>
          )}
          {resultTab === 'rest' && (
            <Stack gap="sm">
              <Group justify="space-between">
                <Text size="xs" c="dimmed">
                  POST /cubejs-api/v1/load
                </Text>
                <Button
                  size="compact-xs"
                  variant="default"
                  leftSection={copiedKey === 'rest' ? <Check size={12} /> : <Copy size={12} />}
                  onClick={() => void copySnippet('rest', restPayload)}
                >
                  {t('复制 JSON')}
                </Button>
              </Group>
              <pre className={styles.codeBlock}>{restPayload}</pre>
            </Stack>
          )}
          {resultTab === 'rollup' && (
            <Stack gap="sm">
              <Badge color="teal" variant="light">
                {t('命中预聚合：')}
                {activeCube.preAggregation}
                {t('（刷新周期')}
                {activeCube.refreshEvery}）
              </Badge>
              <pre className={styles.codeBlock}>{activeCube.sdl}</pre>
            </Stack>
          )}
        </div>
      </div>
    </div>
  );
}
