'use client';

import { useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { useConfirmation } from '@/components/ui/useConfirmation';
import {
  scheduleLabel,
  validateSchedule,
  type AutomationSchedule,
} from '@/lib/automation-schedule';
import { ClientValidationError, describeBackendError } from '@/lib/backend';
import { modelsPath, type ModelSelection } from '@/lib/models';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import {
  workspacePath,
  workspaceRunLabels,
  type WorkspaceRecord,
  type WorkspaceRun,
} from '@/lib/workspace-api';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { ScheduleEditor } from './ScheduleEditor';
import classes from '../platform/platform.module.css';
type Todo = {
  title: string;
  notes: string;
  completed: boolean;
};
type Schedule = {
  frequency: AutomationSchedule['frequency'];
  time: string;
  timezone: string;
  weekdays: number[];
  month_day: number | 'last';
  every_hours: number;
  date: string | null;
};
type Automation = {
  name: string;
  prompt: string;
  enabled: boolean;
  schedule: Schedule;
};
const timezone = 'Asia/Shanghai';
const defaultSchedule: AutomationSchedule = {
  frequency: 'daily',
  weekdays: [1],
  monthDay: '1',
  everyHours: 1,
  date: null,
};
const emptyTodo: Todo = { title: '', notes: '', completed: false };
function uiSchedule(schedule: Schedule): AutomationSchedule {
  return {
    frequency: schedule.frequency,
    weekdays: schedule.weekdays,
    monthDay: String(schedule.month_day),
    everyHours: schedule.every_hours,
    date: schedule.date,
  };
}
/** Persist personal work and recurring Agent tasks through the workspace API. */
export function ConnectedTasks({ mode }: { mode: 'todos' | 'automations' }) {
  const t = useUiText();
  const language = useUiLanguage();
  const { api, session } = useBackend();
  const models = useBackendQuery<ModelSelection>(
    mode === 'automations' ? `${modelsPath}/selection` : null
  );
  const hasModel = models.data
    ? Boolean(models.data.selected_id)
    : Boolean(session?.agent_available);
  const { confirm, dialog } = useConfirmation();
  const base = `${workspacePath}/${mode}`;
  const todos = useWorkspaceList<WorkspaceRecord<Todo>>(api, mode === 'todos' ? base : null);
  const automations = useWorkspaceList<WorkspaceRecord<Automation>>(
    api,
    mode === 'automations' ? base : null
  );
  const [todo, setTodo] = useState(emptyTodo);
  const [editing, setEditing] = useState('');
  const [name, setName] = useState('');
  const [prompt, setPrompt] = useState('');
  const [time, setTime] = useState('09:00');
  const [schedule, setSchedule] = useState(defaultSchedule);
  const [isEnabled, setIsEnabled] = useState(true);
  const [historyId, setHistoryId] = useState('');
  const runs = useBackendQuery<WorkspaceRun[]>(historyId ? `${base}/${historyId}/runs` : null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{
    text: string;
    error?: boolean;
  }>();
  async function perform(event: FormEvent | null, action: () => Promise<unknown>, message: string) {
    event?.preventDefault();
    if (busy) {
      return;
    }
    setFeedback(undefined);
    setBusy(true);
    try {
      await action();
      (mode === 'todos' ? todos : automations).reload();
      setFeedback({ text: message });
    } catch (error) {
      setFeedback({ text: describeBackendError(error), error: true });
    } finally {
      setBusy(false);
    }
  }
  function clear() {
    setEditing('');
    setName('');
    setPrompt('');
    setTime('09:00');
    setSchedule(defaultSchedule);
    setIsEnabled(true);
    setTodo(emptyTodo);
  }
  const write = (payload: Todo | Automation) =>
    editing ? api!.put(`${base}/${editing}`, payload) : api!.post(base, payload);
  function remove(id: string, title: string) {
    confirm(t('删除「{value0}」？', { value0: title }), () => {
      void perform(
        null,
        async () => {
          await api!.delete(`${base}/${id}`);
          if (historyId === id) {
            setHistoryId('');
          }
          if (editing === id) {
            clear();
          }
        },
        t('记录已删除。')
      );
    });
  }
  return (
    <div className={classes.page}>
      <PageHeading
        title={mode === 'todos' ? t('个人待办') : t('自动化任务')}
        description={
          mode === 'todos'
            ? t('管理当前账号的待办事项。')
            : t('创建由服务端按计划执行的 Agent 任务。')
        }
      />
      <Stack gap="md">
        {dialog}
        {feedback && (
          <Alert
            title={feedback.error ? t('操作失败') : t('操作成功')}
            color={feedback.error ? 'red' : 'teal'}
          >
            {feedback.text}
          </Alert>
        )}
        {(todos.error || automations.error || runs.error) && (
          <Alert title={t('加载失败')} color="red">
            {todos.error || automations.error || runs.error}
          </Alert>
        )}
        {mode === 'todos' ? (
          <>
            <Paper p="md" withBorder>
              <form
                onSubmit={(event) =>
                  void perform(
                    event,
                    async () => {
                      await write(todo);
                      clear();
                    },
                    t('待办已保存。')
                  )
                }
              >
                <Stack gap="sm">
                  <Input
                    label={t('待办标题')}
                    value={todo.title}
                    required
                    maxLength={160}
                    onChange={(event) => setTodo({ ...todo, title: event.target.value })}
                  />
                  <Textarea
                    label={t('待办备注')}
                    value={todo.notes}
                    maxLength={3000}
                    onChange={(event) => setTodo({ ...todo, notes: event.target.value })}
                  />
                  <Group>
                    <Button loading={busy} type="submit">
                      {editing ? t('保存待办') : t('添加待办')}
                    </Button>
                    {editing && (
                      <Button variant="subtle" onClick={clear}>
                        {t('取消')}
                      </Button>
                    )}
                  </Group>
                </Stack>
              </form>
            </Paper>
            {todos.items.map((item) => (
              <Paper key={item.id} withBorder p="md">
                <label>
                  <input
                    type="checkbox"
                    checked={item.payload.completed}
                    disabled={busy}
                    onChange={(event) => {
                      const completed = event.target.checked;
                      void perform(
                        null,
                        () => api!.put(`${base}/${item.id}`, { ...item.payload, completed }),
                        t('待办状态已更新。')
                      );
                    }}
                  />{' '}
                  {item.payload.title}
                </label>
                {item.payload.notes && <Text>{item.payload.notes}</Text>}
                <Group>
                  <Button
                    variant="subtle"
                    onClick={() => {
                      setEditing(item.id);
                      setTodo(item.payload);
                    }}
                  >
                    {t('编辑待办')}
                  </Button>
                  <Button variant="subtle" onClick={() => remove(item.id, item.payload.title)}>
                    {t('删除待办')}
                  </Button>
                </Group>
              </Paper>
            ))}
          </>
        ) : (
          <>
            {!hasModel && !models.loading && (
              <Alert title={t('模型未配置')}>
                {t('可以保存暂停的任务。启用前需配置服务端模型。')}
              </Alert>
            )}
            <Paper p="md" withBorder>
              <form
                onSubmit={(event) =>
                  void perform(
                    event,
                    async () => {
                      try {
                        validateSchedule(schedule);
                      } catch (err) {
                        throw new ClientValidationError(
                          err instanceof Error ? t(err.message) : t('请检查计划设置。')
                        );
                      }
                      await write({
                        name,
                        prompt,
                        enabled: isEnabled,
                        schedule: {
                          frequency: schedule.frequency,
                          time,
                          timezone,
                          weekdays: schedule.weekdays,
                          month_day:
                            schedule.monthDay === 'last' ? 'last' : Number(schedule.monthDay),
                          every_hours: schedule.everyHours,
                          date: schedule.frequency === 'once' ? schedule.date : null,
                        },
                      });
                      clear();
                    },
                    t('任务计划已保存。')
                  )
                }
              >
                <Stack gap="sm">
                  <Input
                    label={t('任务名称')}
                    value={name}
                    required
                    maxLength={160}
                    onChange={(event) => setName(event.target.value)}
                  />
                  <Textarea
                    label={t('任务指令')}
                    value={prompt}
                    required
                    maxLength={20000}
                    onChange={(event) => setPrompt(event.target.value)}
                  />
                  <ScheduleEditor
                    schedule={schedule}
                    time={time}
                    timezone={timezone}
                    onChange={setSchedule}
                    onTimeChange={setTime}
                  />
                  <label>
                    <input
                      type="checkbox"
                      checked={isEnabled}
                      onChange={(event) => setIsEnabled(event.target.checked)}
                    />{' '}
                    {t('启用任务')}
                  </label>
                  <Group>
                    <Button
                      type="submit"
                      loading={busy}
                      disabled={isEnabled && (!hasModel || models.loading)}
                    >
                      {editing ? t('保存任务') : t('创建任务')}
                    </Button>
                    {editing && (
                      <Button variant="subtle" onClick={clear}>
                        {t('取消')}
                      </Button>
                    )}
                  </Group>
                </Stack>
              </form>
            </Paper>
            {automations.items.map((item) => (
              <Paper key={item.id} p="md" withBorder>
                <Text fw={600}>
                  {item.payload.name} · {item.payload.enabled ? t('已启用') : t('已暂停')}
                </Text>
                <Text>
                  {scheduleLabel(uiSchedule(item.payload.schedule), language)} ·{' '}
                  {item.payload.schedule.time}
                </Text>
                {item.next_due && (
                  <Text size="sm">
                    {t('下次执行')}{' '}
                    {new Date(item.next_due * 1000).toLocaleString(language, {
                      timeZone: item.payload.schedule.timezone,
                    })}
                  </Text>
                )}
                <Group>
                  <Button
                    variant="subtle"
                    onClick={() => {
                      setEditing(item.id);
                      setName(item.payload.name);
                      setPrompt(item.payload.prompt);
                      setTime(item.payload.schedule.time.slice(0, 5));
                      setSchedule(uiSchedule(item.payload.schedule));
                      setIsEnabled(item.payload.enabled);
                    }}
                  >
                    {t('编辑任务')}
                  </Button>
                  <Button variant="subtle" onClick={() => setHistoryId(item.id)}>
                    {t('执行记录')}
                  </Button>
                  <Button variant="subtle" onClick={() => remove(item.id, item.payload.name)}>
                    {t('删除任务')}
                  </Button>
                </Group>
              </Paper>
            ))}
            {historyId && (
              <Paper withBorder p="md">
                <Group justify="space-between">
                  <Text fw={600}>{t('执行记录')}</Text>
                  <Button
                    variant="outline"
                    onClick={() => {
                      runs.reload();
                      automations.reload();
                      models.reload();
                    }}
                  >
                    {t('刷新执行记录')}
                  </Button>
                </Group>
                {!runs.loading && !runs.data?.length && <Text>{t('暂无执行记录。')}</Text>}
                {runs.data?.map((run) => (
                  <Text key={run.id}>
                    {t(workspaceRunLabels[run.status])} ·{' '}
                    {new Date(run.created_at * 1000).toLocaleString(language, {
                      timeZone: timezone,
                    })}{' '}
                    · {run.result?.response.answer || run.error_code || run.message}
                  </Text>
                ))}
              </Paper>
            )}
          </>
        )}
        {(mode === 'todos' ? todos : automations).hasMore && (
          <Button variant="outline" onClick={(mode === 'todos' ? todos : automations).loadMore}>
            {t('加载更多')}
          </Button>
        )}
      </Stack>
    </div>
  );
}
