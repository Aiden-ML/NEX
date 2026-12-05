'use client';

import { useEffect, useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { NativeSelect, NumberInput } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
const boardPath = '/v1/workspace/taskboard';
type Project = {
  id: string;
  name: string;
};
type Issue = {
  id: string;
  identifier: string;
  title: string;
  status: string;
};
type Policy = {
  enabled: boolean;
  interval_minutes: number;
  run_once: boolean;
  next_due: number | null;
  last_message: string | null;
  can_manage: boolean;
};
type BoardRun = {
  id: string;
  task_id: string;
  kind: string;
  status: string;
  created_at: number;
  error_code: string | null;
  result: {
    response?: {
      answer: string;
    };
    children?: {
      identifier: string;
      title: string;
    }[];
  } | null;
};
/** Operate the authenticated board queue through NEX rather than a Codex desktop host. */
export function TaskboardAutomation({
  projectId,
  onProjectChange,
  onChanged,
}: {
  projectId: string;
  onProjectChange: (id: string) => void;
  onChanged: () => void;
}) {
  const t = useUiText();
  const language = useUiLanguage();
  const { api } = useBackend();
  const projects = useBackendQuery<Project[]>(`${boardPath}/projects`);
  const issues = useBackendQuery<Issue[]>(
    projectId ? `${boardPath}/projects/${projectId}/issues` : null
  );
  const policy = useBackendQuery<Policy>(
    projectId ? `${boardPath}/projects/${projectId}/policy` : null
  );
  const runs = useBackendQuery<BoardRun[]>(
    projectId ? `${boardPath}/projects/${projectId}/runs` : null
  );
  const [issueId, setIssueId] = useState('');
  const [enabled, setEnabled] = useState(false);
  const [interval, setIntervalValue] = useState(1);
  const [runOnce, setRunOnce] = useState(true);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    if (!projectId && projects.data?.length) {
      onProjectChange(projects.data[0].id);
    }
  }, [projectId, projects.data, onProjectChange]);
  useEffect(() => {
    if (!policy.data) {
      return;
    }
    setEnabled(policy.data.enabled);
    setIntervalValue(policy.data.interval_minutes);
    setRunOnce(policy.data.run_once);
  }, [policy.data]);
  useEffect(() => {
    setIssueId('');
  }, [projectId]);
  const reload = () => {
    projects.reload();
    issues.reload();
    policy.reload();
    runs.reload();
    onChanged();
  };
  async function perform(action: () => Promise<string>) {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      setFeedback(await action());
      reload();
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }
  const selectedIssue = issues.data?.find((item) => item.id === issueId);
  return (
    <Stack
      gap="sm"
      component="section"
      aria-label={t('NEX 看板自动处理')}
      style={{ padding: '12px 18px', borderBottom: '1px solid var(--border)' }}
    >
      <Group justify="space-between">
        <Text fw={600}>{t('看板自动处理')}</Text>
        <Button size="xs" variant="default" onClick={reload}>
          {t('刷新项目与执行记录')}
        </Button>
      </Group>
      {projects.error && <Alert color="red">{projects.error}</Alert>}
      <Group align="end">
        <NativeSelect
          label={t('自动处理项目')}
          value={projectId || null}
          onChange={(value) => onProjectChange(value ?? '')}
          data={(projects.data ?? []).map((item) => ({ value: item.id, label: item.name }))}
          placeholder={t('先在看板中创建项目，再刷新')}
        />
        <NativeSelect
          label={t('待处理议题')}
          value={issueId || null}
          onChange={(value) => setIssueId(value ?? '')}
          data={(issues.data ?? []).map((item) => ({
            value: item.id,
            label: `${item.identifier} · ${item.title}`,
          }))}
          placeholder={t('选择议题')}
        />
        <Button
          size="sm"
          disabled={busy || !issueId}
          onClick={() =>
            void perform(async () => {
              const result = await api!.post<BoardRun>(`${boardPath}/issues/${issueId}/extract`, {
                enqueue: true,
              });
              return result.status === 'succeeded'
                ? t('已从议题提取 {value0} 个子任务并保存父子关系。', {
                    value0: result.result?.children?.length ?? 0,
                  })
                : t('提取{value0}：{value1}', {
                    value0: result.status === 'partial' ? t('部分完成') : t('失败'),
                    value1: result.error_code ?? '',
                  });
            })
          }
        >
          {t('从议题提取子任务')}
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={busy || selectedIssue?.status !== 'todo'}
          onClick={() =>
            void perform(async () => {
              const result = await api!.post<BoardRun>(
                `${boardPath}/issues/${issueId}/execute`,
                {}
              );
              return t('实际执行结果：{value0}{value1}。', {
                value0: result.status,
                value1: result.error_code ? ` · ${result.error_code}` : '',
              });
            })
          }
        >
          {t('认领并执行此待办')}
        </Button>
      </Group>
      {(issues.error || policy.error) && <Alert color="red">{issues.error || policy.error}</Alert>}
      {projectId && (
        <Group align="end">
          <label>
            <input
              type="checkbox"
              checked={enabled}
              disabled={busy || !policy.data?.can_manage}
              onChange={(event) => setEnabled(event.currentTarget.checked)}
            />{' '}
            {t('自动从等待认领队列获取任务')}
          </label>
          <NumberInput
            label={t('扫描间隔（分钟）')}
            min={1}
            max={60}
            value={interval}
            disabled={busy || !policy.data?.can_manage}
            onChange={(value) => setIntervalValue(Number(value))}
          />
          <label>
            <input
              type="checkbox"
              checked={runOnce}
              disabled={busy || !policy.data?.can_manage}
              onChange={(event) => setRunOnce(event.currentTarget.checked)}
            />{' '}
            {t('扫描一轮后暂停')}
          </label>
          <Button
            size="sm"
            disabled={busy || !policy.data?.can_manage}
            onClick={() =>
              void perform(async () => {
                await api!.put(`${boardPath}/projects/${projectId}/policy`, {
                  enabled,
                  interval_minutes: interval,
                  run_once: runOnce,
                });
                return enabled
                  ? t('自动处理已启用，服务器将在数秒后扫描待办。')
                  : t('自动处理已暂停。');
              })
            }
          >
            {t('保存自动处理')}
          </Button>
          <Text size="sm">
            {policy.data?.enabled ? t('自动处理运行中') : t('自动处理已暂停')}
            {policy.data?.last_message ? ` · ${policy.data.last_message}` : ''}
          </Text>
        </Group>
      )}
      <Text size="xs" c="dimmed">
        {t(
          '使用启用者获授权的模型处理本组织待办。明确等待审批的议题会跳过，执行结果写回评论并进入待确认。'
        )}
      </Text>
      {busy && <Text role="status">{t('正在执行真实模型与看板操作…')}</Text>}
      {feedback && <Alert title={t('操作结果')}>{feedback}</Alert>}
      {error && (
        <Alert title={t('操作失败')} color="red">
          {error}
        </Alert>
      )}
      <details>
        <summary>{t('执行记录（{count}）', { count: runs.data?.length ?? 0 })}</summary>
        {runs.error && <Alert color="red">{runs.error}</Alert>}
        {runs.data?.map((run) => (
          <article key={run.id}>
            <Text size="sm">
              {new Date(run.created_at * 1000).toLocaleString(language)} ·{' '}
              {run.kind === 'extract' ? t('任务提取') : t('待办执行')} · {run.status} · {run.id}
            </Text>
            {run.result?.response?.answer && (
              <pre style={{ whiteSpace: 'pre-wrap' }}>{run.result.response.answer}</pre>
            )}
            {run.result?.children?.map((child) => (
              <Text key={child.identifier} size="sm">
                {child.identifier} · {child.title}
              </Text>
            ))}
            {run.error_code && <Text c="red">{run.error_code}</Text>}
          </article>
        ))}
      </details>
    </Stack>
  );
}
