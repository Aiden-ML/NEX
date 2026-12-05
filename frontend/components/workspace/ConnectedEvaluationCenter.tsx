'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Stack, Text } from '@/components/ui/AppLayout';
import { useUiText } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import { AdminRequired } from '../platform/Common';
import { SidebarSlot } from '../platform/SidebarSlot';
import { ConnectedEvaluation } from './ConnectedEvaluation';
import { ConnectedEvaluationTasks } from './ConnectedEvaluationTasks';
import { EvaluationObservations } from './EvaluationObservations';
import { EvaluationPresets } from './EvaluationPresets';

/** Show stored evaluations and actual execution controls without preview quality claims. */
export function ConnectedEvaluationCenter() {
  const t = useUiText();
  const { session } = useBackend();
  const [view, setView] = useState<
    | 'runs'
    | 'datasets'
    | 'compare'
    | 'prompt'
    | 'gate'
    | 'tasks'
    | 'overview'
    | 'leaderboard'
    | 'triage'
  >('runs');
  const [runId, setRunId] = useState('');
  const [navigationRevision, setNavigationRevision] = useState(0);
  // Execution and Trace inspection navigate inside the panel. Re-selecting a sidebar
  // destination must still reopen that destination even if its outer value did not change.
  function openView(next: typeof view) {
    setView(next);
    setNavigationRevision((revision) => revision + 1);
  }
  if (session?.role !== 'admin') {
    return <AdminRequired />;
  }
  return (
    <>
      <SidebarSlot title={t('评测中台')}>
        <Stack px={4} gap="sm">
          {(
            [
              ['overview', '质量观测与告警'],
              ['leaderboard', '版本榜单'],
              ['triage', '异常与退化队列'],
            ] as const
          ).map(([id, label]) => (
            <Button
              key={id}
              size="xs"
              variant={view === id ? 'light' : 'subtle'}
              onClick={() => openView(id)}
            >
              {t(label)}
            </Button>
          ))}
          <Button
            size="xs"
            variant={view === 'tasks' ? 'light' : 'subtle'}
            onClick={() => openView('tasks')}
          >
            {t('评测任务管理')}
          </Button>
          <Button
            size="xs"
            variant={view === 'runs' ? 'light' : 'subtle'}
            onClick={() => openView('runs')}
          >
            {t('运行、门禁与 Trace')}
          </Button>
          <Button
            size="xs"
            variant={view === 'datasets' ? 'light' : 'subtle'}
            onClick={() => openView('datasets')}
          >
            {t('数据集与用例')}
          </Button>
          <Button
            size="xs"
            variant={view === 'compare' ? 'light' : 'subtle'}
            onClick={() => openView('compare')}
          >
            {t('版本对比')}
          </Button>
          <Text size="xs" c="dimmed">
            {t('统计来自服务端运行。进入运行结果可查看指标、实际回答和人工复核。')}
          </Text>
          <Button
            size="xs"
            variant={view === 'gate' ? 'light' : 'subtle'}
            onClick={() => openView('gate')}
          >
            {t('评估器与质量门禁')}
          </Button>
          <Button
            size="xs"
            variant={view === 'prompt' ? 'light' : 'subtle'}
            onClick={() => openView('prompt')}
          >
            {t('Prompt 版本管理')}
          </Button>
        </Stack>
      </SidebarSlot>
      {view === 'overview' || view === 'leaderboard' || view === 'triage' ? (
        <EvaluationObservations
          key={view}
          mode={view}
          onOpen={(id) => {
            setRunId(id);
            setView('runs');
          }}
        />
      ) : view === 'tasks' ? (
        <ConnectedEvaluationTasks />
      ) : view === 'prompt' || view === 'gate' ? (
        <EvaluationPresets key={view} kind={view} />
      ) : (
        <ConnectedEvaluation
          key={`${view}:${runId}:${navigationRevision}`}
          initialView={view}
          initialRunId={runId}
        />
      )}
    </>
  );
}
