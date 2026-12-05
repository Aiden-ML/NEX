'use client';

import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { PageHeading } from '../platform/Common';
import type { Dataset, Run } from './ConnectedEvaluation';
import classes from '../platform/platform.module.css';

/** Summarize recorded cohorts without combining scores from different datasets. */
export function EvaluationObservations({
  mode,
  onOpen,
}: {
  mode: 'overview' | 'leaderboard' | 'triage';
  onOpen: (id: string) => void;
}) {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const runs = useBackendQuery<Run[]>('/v1/evaluations/runs');
  const datasets = useBackendQuery<Dataset[]>('/v1/evaluations/datasets');
  const title =
    mode === 'overview'
      ? t('质量观测与告警')
      : mode === 'leaderboard'
        ? t('版本榜单')
        : t('异常与退化队列');
  const failures = (runs.data ?? []).filter((run) => run.passed === false);
  const name = (id: string) => {
    const dataset = datasets.data?.find((item) => item.id === id);
    return dataset ? `${dataset.name} · v${dataset.version}` : id;
  };
  const score = (run: Run) => run.metrics.find((metric) => metric.name === 'correctness')?.value;
  return (
    <div className={classes.page}>
      <PageHeading title={title} description={t('读取实际评测记录、计分方法与门禁结论。')} />
      <Stack gap="md">
        {(runs.error || datasets.error) && (
          <Alert color="red">{t(runs.error || datasets.error || '')}</Alert>
        )}
        <Button
          variant="default"
          onClick={() => {
            runs.reload();
            datasets.reload();
          }}
        >
          {t('刷新观测')}
        </Button>
        {mode === 'overview' && (
          <>
            <Group>
              <Paper withBorder p="md">
                <Text>{t('数据集')}</Text>
                <Text size="xl">{datasets.data?.length ?? '—'}</Text>
              </Paper>
              <Paper withBorder p="md">
                <Text>{t('真实运行')}</Text>
                <Text size="xl">{runs.data?.length ?? '—'}</Text>
              </Paper>
              <Paper withBorder p="md">
                <Text>{t('门禁通过')}</Text>
                <Text size="xl">
                  {runs.data?.filter((run) => run.passed === true).length ?? '—'}
                </Text>
              </Paper>
              <Paper withBorder p="md">
                <Text>{t('门禁失败')}</Text>
                <Text size="xl">{runs.data ? failures.length : '—'}</Text>
              </Paper>
            </Group>
            <Text size="sm">
              {t(
                '告警依据为已保存的门禁失败。没有门禁的运行不计为通过，也不据此推断检索质量或越权防护效果。'
              )}
            </Text>
          </>
        )}
        {mode === 'leaderboard' ? (
          <>
            <Text size="xs" c="dimmed">
              {t(
                '每个数据集版本单独比较，各目标版本只展示最新运行；按 correctness 降序排列。目标名称是运行标签，实际模型和 Prompt 见 Trace。'
              )}
            </Text>
            {datasets.data?.map((dataset) => {
              const latest = new Map<string, Run>();
              for (const run of [...(runs.data ?? [])].sort((left, right) =>
                (right.created_at ?? '').localeCompare(left.created_at ?? '')
              )) {
                if (run.dataset_id === dataset.id && !latest.has(run.target_version)) {
                  latest.set(run.target_version, run);
                }
              }
              const group = [...latest.values()].sort(
                (left, right) => (score(right) ?? -1) - (score(left) ?? -1)
              );
              return (
                <Paper key={dataset.id} withBorder p="md">
                  <Stack gap="sm">
                    <Text fw={600}>{name(dataset.id)}</Text>
                    {group.length ? (
                      group.map((run) => (
                        <Group key={run.id} justify="space-between">
                          <Stack gap={3}>
                            <Text>
                              {run.target_version} · correctness {score(run) ?? t('未计分')} ·{' '}
                              {run.passed === true
                                ? t('门禁通过')
                                : run.passed === false
                                  ? t('门禁失败')
                                  : t('未判定门禁')}
                            </Text>
                            <Text size="xs" c="dimmed">
                              {run.metrics.find((metric) => metric.name === 'correctness')
                                ?.method ?? t('没有正确性计分')}
                            </Text>
                          </Stack>
                          <Button size="xs" onClick={() => onOpen(run.id)}>
                            {t('查看')}
                            {run.target_version}
                          </Button>
                        </Group>
                      ))
                    ) : (
                      <Text c="dimmed">{t('尚未执行。')}</Text>
                    )}
                  </Stack>
                </Paper>
              );
            })}
          </>
        ) : (
          <>
            <Text fw={600}>
              {mode === 'triage' ? t('待复核的门禁失败运行') : t('实际门禁告警')}
            </Text>
            {!failures.length && !runs.loading && (
              <Text c="dimmed">{t('当前没有门禁失败记录。')}</Text>
            )}
            {failures.map((run) => (
              <Paper key={run.id} withBorder p="md">
                <Stack gap="sm">
                  <Text fw={600}>
                    {run.target_version} · {name(run.dataset_id)}
                  </Text>
                  <Text size="xs">
                    {run.created_at
                      ? new Date(run.created_at).toLocaleString(locale)
                      : t('未记录时间')}
                    {t('· 门禁')}
                    {run.gate?.name ?? t('未设置')}
                  </Text>
                  {Object.entries(run.gate?.minimums ?? {}).map(([metric, minimum]) => {
                    const actual = run.metrics.find((value) => value.name === metric)?.value;
                    return (
                      <Text size="sm" key={metric}>
                        {metric} ≥ {minimum}
                        {t('· 实际')}
                        {actual ?? t('缺失')}
                        {actual === undefined || actual < minimum ? t(' · 未达标') : ''}
                      </Text>
                    );
                  })}
                  <Button onClick={() => onOpen(run.id)}>
                    {t('查看失败运行')}
                    {run.target_version}
                  </Button>
                </Stack>
              </Paper>
            ))}
          </>
        )}
      </Stack>
    </div>
  );
}
