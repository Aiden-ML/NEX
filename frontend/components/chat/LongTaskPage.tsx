'use client';

import { useState, type FormEvent } from 'react';
import { useRouter } from 'next/navigation';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import classes from '../platform/platform.module.css';

const base = '/v1/agent/conversations';
type Task = {
  id: string;
  revision: number;
  status: 'active' | 'awaiting_review' | 'completed';
  definition: { goal: string; constraints: string; criteria: string[] };
  handoff: { summary: string; next_step: string; blockers: string } | null;
  output_id: string | null;
};
type Archive = { text: string; next_offset: number | null };
const statusLabels = { active: '进行中', awaiting_review: '等待人工验收', completed: '已完成' };

/** Use the persisted revision for each bounded advance, guidance and review. */
export function LongTaskPage({ taskId }: { taskId?: string }) {
  const t = useUiText();
  const { api, session } = useBackend();
  const router = useRouter();
  const path = taskId ? `${base}/${encodeURIComponent(taskId)}` : null;
  const saved = useBackendQuery<Task>(path);
  const [updated, setUpdated] = useState<Task | null>(null);
  const task =
    updated && (!saved.data || updated.revision >= saved.data.revision) ? updated : saved.data;
  const [goal, setGoal] = useState('');
  const [constraints, setConstraints] = useState('');
  const [criteria, setCriteria] = useState('');
  const [guidance, setGuidance] = useState('');
  const [notes, setNotes] = useState('');
  const [verified, setVerified] = useState<number[]>([]);
  const [offset, setOffset] = useState<number | null>(null);
  const archive = useBackendQuery<Archive>(
    path && task?.output_id && offset !== null
      ? `${path}/archive/${task.output_id}?offset=${offset}`
      : null
  );
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const checks = criteria
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
  async function perform(event: FormEvent | null, action: () => Promise<Task>) {
    event?.preventDefault();
    if (busy) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      const value = await action();
      if (!taskId) {
        router.replace(`/long-task/${value.id}`);
      } else {
        setUpdated(value);
      }
    } catch (failure) {
      setError(describeBackendError(failure));
      saved.reload();
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className={classes.page}>
      <PageHeading
        title={t('长程任务')}
        description={t('按轮推进任务，在检查点查看交接和执行结果。')}
      />
      <Stack gap="md">
        {!session?.long_horizon_available ? (
          <Alert title={t('长程模式暂不可用')}>{t('请联系管理员配置长程任务服务。')}</Alert>
        ) : (
          <>
            {(error || saved.error || archive.error) && (
              <Alert title={t('操作失败')} color="red">
                {error || saved.error || archive.error}
              </Alert>
            )}
            {!taskId ? (
              <Paper withBorder p="md">
                <form
                  onSubmit={(event) =>
                    void perform(event, () =>
                      api!.post(base, { goal, constraints, criteria: checks })
                    )
                  }
                >
                  <Stack gap="sm">
                    <Textarea
                      label={t('任务目标')}
                      value={goal}
                      required
                      maxLength={4500}
                      onChange={(event) => setGoal(event.target.value)}
                    />
                    <Textarea
                      label={t('任务约束')}
                      value={constraints}
                      maxLength={2000}
                      onChange={(event) => setConstraints(event.target.value)}
                    />
                    <Textarea
                      label={t('验收条件（每行一项）')}
                      value={criteria}
                      required
                      maxLength={2807}
                      onChange={(event) => setCriteria(event.target.value)}
                    />
                    <Button
                      type="submit"
                      loading={busy}
                      disabled={
                        !checks.length ||
                        checks.length > 8 ||
                        checks.some((line) => line.length > 350)
                      }
                    >
                      {t('创建长程任务')}
                    </Button>
                  </Stack>
                </form>
              </Paper>
            ) : (
              task && (
                <>
                  <Paper withBorder p="md">
                    <Text fw={600}>{task.definition.goal}</Text>
                    <Text>
                      {t(statusLabels[task.status])}
                      {t('· 修订')}
                      {task.revision}
                    </Text>
                    {task.handoff && (
                      <>
                        <Text>{task.handoff.summary}</Text>
                        <Text>
                          {t('下一步 ·')}
                          {task.handoff.next_step}
                        </Text>
                        {task.handoff.blockers && (
                          <Text>
                            {t('阻塞 ·')}
                            {task.handoff.blockers}
                          </Text>
                        )}
                      </>
                    )}
                    <Group>
                      {task.status === 'active' && (
                        <Button
                          loading={busy}
                          onClick={() =>
                            void perform(null, () =>
                              api!.post(`${path}/run`, { revision: task.revision, max_windows: 1 })
                            )
                          }
                        >
                          {t('运行下一轮')}
                        </Button>
                      )}
                      {task.output_id && (
                        <Button variant="outline" onClick={() => setOffset(0)}>
                          {t('查看本轮输出')}
                        </Button>
                      )}
                    </Group>
                  </Paper>
                  {archive.data && (
                    <Paper withBorder p="md">
                      <div style={{ whiteSpace: 'pre-wrap' }}>{archive.data.text}</div>
                      {archive.data.next_offset !== null && (
                        <Button
                          variant="subtle"
                          onClick={() => setOffset(archive.data!.next_offset)}
                        >
                          {t('下一页输出')}
                        </Button>
                      )}
                    </Paper>
                  )}
                  {task.status !== 'completed' && (
                    <form
                      onSubmit={(event) =>
                        void perform(event, async () => {
                          const next = await api!.post<Task>(`${path}/guidance`, {
                            revision: task.revision,
                            message: guidance,
                          });
                          setGuidance('');
                          return next;
                        })
                      }
                    >
                      <Stack gap="sm">
                        <Textarea
                          label={t('补充指令')}
                          value={guidance}
                          required
                          maxLength={1700}
                          onChange={(event) => setGuidance(event.target.value)}
                        />
                        <Button type="submit" loading={busy}>
                          {t('提交补充指令')}
                        </Button>
                      </Stack>
                    </form>
                  )}
                  {task.status === 'awaiting_review' && (
                    <form
                      onSubmit={(event) =>
                        void perform(event, async () => {
                          const next = await api!.post<Task>(`${path}/review`, {
                            revision: task.revision,
                            verified: task.definition.criteria.map((_, index) =>
                              verified.includes(index)
                            ),
                            notes,
                          });
                          setVerified([]);
                          setNotes('');
                          return next;
                        })
                      }
                    >
                      <Stack gap="sm">
                        {task.definition.criteria.map((criterion, index) => (
                          <label key={index}>
                            <input
                              type="checkbox"
                              checked={verified.includes(index)}
                              onChange={(event) =>
                                setVerified(
                                  event.target.checked
                                    ? [...verified, index]
                                    : verified.filter((value) => value !== index)
                                )
                              }
                            />{' '}
                            {criterion}
                          </label>
                        ))}
                        <Textarea
                          label={t('验收说明')}
                          required={verified.length !== task.definition.criteria.length}
                          value={notes}
                          maxLength={1400}
                          onChange={(event) => setNotes(event.target.value)}
                        />
                        <Button type="submit" loading={busy}>
                          {t('提交验收')}
                        </Button>
                      </Stack>
                    </form>
                  )}
                </>
              )
            )}
          </>
        )}
      </Stack>
    </div>
  );
}
