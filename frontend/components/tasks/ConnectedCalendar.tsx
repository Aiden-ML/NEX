'use client';

import dayjs from 'dayjs';
import { useCallback, useEffect, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppDateTimePicker as DateTimePicker } from '@/components/ui/AppDatePicker';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { NativeSelect as Select } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { Alert } from '@/components/ui/AppSurface';
import { ClientValidationError, describeBackendError } from '@/lib/backend';
import { useUiText } from '@/lib/ui-text';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import { workspacePath, type WorkspaceRecord } from '@/lib/workspace-api';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { SidebarSlot } from '../platform/SidebarSlot';
import { CalendarSchedule } from './CalendarSchedule';
import classes from '../platform/platform.module.css';
type Todo = {
  title: string;
  notes: string;
  completed: boolean;
  starts_at?: number | null;
  ends_at?: number | null;
  remind_at?: number | null;
  color?: string;
};
type Record = WorkspaceRecord<Todo>;
type Draft = {
  id: string;
  title: string;
  notes: string;
  start: string;
  end: string;
  reminder: string;
  color: string;
  completed: boolean;
};
const path = `${workspacePath}/todos`;
const localTime = (epoch: number) => dayjs(epoch * 1000).format('YYYY-MM-DD HH:mm:ss');
/** Edit server-owned todos on the calendar, retaining reminder receipts in the personal inbox. */
export function ConnectedCalendar() {
  const t = useUiText();
  const { api } = useBackend();
  const router = useRouter();
  const selectedTodo = useSearchParams().get('todo');
  const todos = useWorkspaceList<Record>(api, path);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{
    text: string;
    error?: boolean;
  }>();
  function create(date?: string) {
    const start = date ? dayjs(`${date} 09:00:00`) : dayjs().add(2, 'minute').second(0);
    setFeedback(undefined);
    setDraft({
      id: '',
      title: '',
      notes: '',
      start: start.format('YYYY-MM-DD HH:mm:ss'),
      end: start.add(1, 'hour').format('YYYY-MM-DD HH:mm:ss'),
      reminder: '0',
      color: 'indigo',
      completed: false,
    });
  }
  const edit = useCallback((item: Record) => {
    const start = item.payload.starts_at
      ? localTime(item.payload.starts_at)
      : dayjs().format('YYYY-MM-DD HH:mm:ss');
    setFeedback(undefined);
    setDraft({
      id: item.id,
      title: item.payload.title,
      notes: item.payload.notes,
      completed: item.payload.completed,
      start,
      end: item.payload.ends_at
        ? localTime(item.payload.ends_at)
        : dayjs(start).add(1, 'hour').format('YYYY-MM-DD HH:mm:ss'),
      color: item.payload.color ?? 'indigo',
      reminder:
        item.payload.remind_at && item.payload.starts_at
          ? String(Math.round((item.payload.starts_at - item.payload.remind_at) / 60))
          : 'none',
    });
  }, []);
  // Resolve the exact reminder target, including records beyond the first list page.
  useEffect(() => {
    if (!api || !selectedTodo) {
      return;
    }
    let active = true;
    void api
      .get<Record>(`${path}/${encodeURIComponent(selectedTodo)}`)
      .then((item) => {
        if (active) {
          edit(item);
        }
      })
      .catch((failure) => {
        if (active) {
          setFeedback({ text: describeBackendError(failure), error: true });
        }
      });
    return () => {
      active = false;
    };
  }, [api, selectedTodo, edit]);
  function closeDraft() {
    setDraft(null);
    if (selectedTodo) {
      router.replace('/calendar', { scroll: false });
    }
  }
  async function persist(id: string, payload: Todo) {
    return id
      ? api!.put<Record>(`${path}/${encodeURIComponent(id)}`, payload)
      : api!.post<Record>(path, payload);
  }
  async function save() {
    if (!draft || busy) {
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      const start = dayjs(draft.start),
        end = dayjs(draft.end);
      if (!draft.title.trim() || !start.isValid() || !end.isAfter(start)) {
        throw new ClientValidationError(t('请填写名称，并确保结束时间晚于开始时间。'));
      }
      await persist(draft.id, {
        title: draft.title,
        notes: draft.notes,
        completed: draft.completed,
        starts_at: start.unix(),
        ends_at: end.unix(),
        remind_at:
          draft.reminder === 'none'
            ? null
            : start.subtract(Number(draft.reminder), 'minute').unix(),
        color: draft.color,
      });
      todos.reload();
      closeDraft();
      setFeedback({
        text: t('待办已保存到服务器，提醒将出现在通知中心。'),
      });
    } catch (failure) {
      setFeedback({ text: describeBackendError(failure), error: true });
    } finally {
      setBusy(false);
    }
  }
  async function complete(item: Record) {
    setBusy(true);
    setFeedback(undefined);
    try {
      await persist(item.id, { ...item.payload, completed: !item.payload.completed });
      todos.reload();
    } catch (failure) {
      setFeedback({ text: describeBackendError(failure), error: true });
    } finally {
      setBusy(false);
    }
  }
  const events = todos.items
    .filter((item) => item.payload.starts_at && item.payload.ends_at)
    .map((item) => ({
      id: item.id,
      title: `${item.payload.completed ? '✓ ' : ''}${item.payload.title}`,
      start: localTime(item.payload.starts_at!),
      end: localTime(item.payload.ends_at!),
      color: item.payload.color ?? 'indigo',
    }));
  return (
    <div className={classes.page}>
      <SidebarSlot title={t('日历待办')}>
        <Stack gap="sm" px={4}>
          <Button size="xs" onClick={() => create()}>
            {t('创建待办')}
          </Button>
          <Text size="xs">
            {t('个人待办 ·')}
            {todos.items.length}
          </Text>
          {todos.items.map((item) => (
            <Button key={item.id} size="xs" variant="subtle" onClick={() => edit(item)}>
              {item.payload.completed ? '✓ ' : ''}
              {item.payload.title}
            </Button>
          ))}
        </Stack>
      </SidebarSlot>
      <PageHeading
        title={t('日历')}
        description={t('安排个人待办，到期提醒保存在通知中心。')}
        action={
          <Group>
            <Button variant="default" onClick={todos.reload}>
              {t('刷新待办')}
            </Button>
            <Button onClick={() => create()}>{t('创建待办')}</Button>
          </Group>
        }
      />
      {(todos.error || feedback) && (
        <Alert color={todos.error || feedback?.error ? 'red' : 'blue'}>
          {todos.error || feedback?.text}
        </Alert>
      )}
      <div className={classes.tableBox}>
        <CalendarSchedule
          defaultDate={dayjs().format('YYYY-MM-DD')}
          defaultView="month"
          events={events}
          withAgenda
          withEventsDragAndDrop
          onDayClick={create}
          onEventClick={(event) => {
            const item = todos.items.find((record) => record.id === event.id);
            if (item) {
              edit(item);
            }
          }}
          onEventDrop={async ({ eventId, newStart, newEnd }) => {
            const item = todos.items.find((record) => record.id === eventId);
            if (!item) {
              return false;
            }
            try {
              const delta = dayjs(newStart).unix() - item.payload.starts_at!;
              await persist(item.id, {
                ...item.payload,
                starts_at: dayjs(newStart).unix(),
                ends_at: dayjs(newEnd).unix(),
                remind_at: item.payload.remind_at ? item.payload.remind_at + delta : null,
              });
              todos.reload();
              return true;
            } catch (failure) {
              setFeedback({ text: describeBackendError(failure), error: true });
              return false;
            }
          }}
        />
      </div>
      <Stack gap="sm" mt="lg">
        <Text fw={600}>{t('个人待办')}</Text>
        {todos.loading && <Text>{t('正在读取服务器待办…')}</Text>}
        {!todos.loading && !todos.items.length && <Text c="dimmed">{t('暂无待办。')}</Text>}
        {todos.items.map((item) => (
          <Group
            key={item.id}
            justify="space-between"
            p="sm"
            style={{ borderBottom: '1px solid var(--nex-border)' }}
          >
            <Stack gap={3}>
              <Text fw={550}>
                {item.payload.title} · {item.payload.completed ? t('已完成') : t('待完成')}
              </Text>
              <Text size="xs" c="dimmed">
                {item.payload.starts_at ? localTime(item.payload.starts_at) : t('未安排时间')}
                {item.payload.remind_at
                  ? t(' · 提醒 {value0}', {
                      value0: localTime(item.payload.remind_at),
                    })
                  : t(' · 不提醒')}
              </Text>
            </Stack>
            <Group>
              <Button variant="default" size="xs" onClick={() => edit(item)}>
                {t('编辑')} {item.payload.title}
              </Button>
              <Button size="xs" disabled={busy} onClick={() => void complete(item)}>
                {item.payload.completed ? t('重新打开') : t('完成')} {item.payload.title}
              </Button>
            </Group>
          </Group>
        ))}
        {todos.hasMore && <Button onClick={todos.loadMore}>{t('加载更多待办')}</Button>}
      </Stack>
      <Modal
        opened={!!draft}
        onClose={closeDraft}
        title={draft?.id ? t('编辑待办') : t('创建待办')}
      >
        {draft && (
          <Stack gap="md">
            <Input
              label={t('待办名称')}
              required
              disabled={busy}
              value={draft.title}
              onChange={(event) => setDraft({ ...draft, title: event.currentTarget.value })}
            />
            <Textarea
              label={t('待办说明')}
              disabled={busy}
              value={draft.notes}
              onChange={(event) => setDraft({ ...draft, notes: event.currentTarget.value })}
            />
            <DateTimePicker
              label={t('开始时间')}
              required
              value={draft.start}
              onChange={(value) => value && setDraft({ ...draft, start: value })}
            />
            <DateTimePicker
              label={t('结束时间')}
              required
              value={draft.end}
              onChange={(value) => value && setDraft({ ...draft, end: value })}
            />
            <Select
              label={t('提醒时间')}
              value={draft.reminder}
              onChange={(value) => setDraft({ ...draft, reminder: value ?? 'none' })}
              data={[
                { value: 'none', label: t('不提醒') },
                { value: '0', label: t('开始时提醒') },
                { value: '1', label: t('提前 1 分钟') },
                { value: '5', label: t('提前 5 分钟') },
                { value: '15', label: t('提前 15 分钟') },
                { value: '60', label: t('提前 1 小时') },
              ]}
            />
            <Text size="xs" c="dimmed">
              {t('后台到期后写入通知中心。已完成的待办停止提醒；关闭浏览器后可在下次登录查看。')}
            </Text>
            {feedback?.error && <Alert color="red">{feedback.text}</Alert>}
            <Button disabled={busy || !draft.title.trim()} onClick={() => void save()}>
              {t('保存待办')}
            </Button>
          </Stack>
        )}
      </Modal>
    </div>
  );
}
