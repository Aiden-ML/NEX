'use client';

import dayjs from 'dayjs';
import { useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppDateTimePicker as DateTimePicker } from '@/components/ui/AppDatePicker';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { notifications } from '@/lib/notifications';
import type { PlatformState } from '@/lib/platform';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import { SidebarSlot } from '../platform/SidebarSlot';
import { CalendarSchedule } from './CalendarSchedule';
import { ConnectedCalendar } from './ConnectedCalendar';
import classes from '../platform/platform.module.css';

const labels = {
  day: '日',
  week: '周',
  month: '月',
  year: '年',
  allDay: '全天',
  weekday: '星期',
  timeSlot: '时间段',
  today: '今天',
  next: '下一页',
  previous: '上一页',
  more: '更多',
  selectMonth: '选择月份',
  selectYear: '选择年份',
  switchToDayView: '日视图',
  switchToWeekView: '周视图',
  switchToMonthView: '月视图',
  switchToYearView: '年视图',
  viewSelectLabel: '切换视图',
  noEvents: '暂无日程',
  moreLabel: (count: number) => `另有 ${count} 项`,
  agenda: '日程列表',
};

/** Local calendar preview with editable events; calendar views receive only supported interaction props. */
export function CalendarPage() {
  const { api } = useBackend();
  return api ? <ConnectedCalendar /> : <PreviewCalendar />;
}

/** Keep local calendar drafts isolated from authenticated personal todos. */
function PreviewCalendar() {
  const t = useUiText();
  const language = useUiLanguage();
  const { state, update } = usePlatform();
  const [draft, setDraft] = useState<PlatformState['events'][number] | null>(null);
  const create = (date?: string) => {
    const start = date ? `${date} 09:00:00` : dayjs().format('YYYY-MM-DD HH:mm:ss');
    setDraft({
      id: '',
      title: '',
      start,
      end: dayjs(start).add(1, 'hour').format('YYYY-MM-DD HH:mm:ss'),
      color: 'indigo',
    });
  };
  const save = async () => {
    if (!draft || !draft.title.trim()) {
      return;
    }
    if (!dayjs(draft.start).isValid() || !dayjs(draft.end).isAfter(dayjs(draft.start))) {
      notifications.show({ color: 'orange', message: t('结束时间需要晚于开始时间') });
      return;
    }
    const record = { ...draft, id: draft.id || crypto.randomUUID(), title: draft.title.trim() };
    if (
      await update((current) => ({
        ...current,
        events: current.events.some((item) => item.id === record.id)
          ? current.events.map((item) => (item.id === record.id ? record : item))
          : [...current.events, record],
      }))
    ) {
      setDraft(null);
      notifications.show({ message: t('日程已保存到本机，尚未启用提醒推送') });
    }
  };
  return (
    <div className={classes.page}>
      <SidebarSlot title={t('日历日程')}>
        <Stack gap="sm" px={4}>
          <Button size="xs" leftSection={<Plus size={14} />} onClick={() => create()}>
            {t('创建新日程')}
          </Button>
          <div className={classes.settingsGroup} style={{ marginTop: 8 }}>
            {t('全部日程 (')}
            {state.events.length})
          </div>
          <Stack gap={4}>
            {state.events.map((ev) => (
              <button
                key={ev.id}
                type="button"
                className={classes.settingsLink}
                style={{
                  border: 0,
                  background: 'transparent',
                  width: '100%',
                  cursor: 'pointer',
                  flexDirection: 'column',
                  alignItems: 'flex-start',
                  gap: 2,
                }}
                onClick={() => setDraft({ ...ev })}
              >
                <Text size="xs" fw={550} truncate>
                  {ev.title}
                </Text>
                <Text size="xs" c="dimmed">
                  {dayjs(ev.start).format('MM/DD HH:mm')}
                </Text>
              </button>
            ))}
          </Stack>
        </Stack>
      </SidebarSlot>
      <PageHeading
        title={t('日历')}
        description={t('留出专注时间，安排待办与重要日程。')}
        action={
          <Button leftSection={<Plus size={15} />} onClick={() => create()}>
            {t('创建日程')}
          </Button>
        }
      />
      <div className={classes.tableBox}>
        <CalendarSchedule
          locale={language === 'en' ? 'en' : 'zh-cn'}
          labels={labels}
          defaultDate="2026-11-26"
          defaultView="month"
          events={state.events}
          layout="responsive"
          withAgenda
          withEventsDragAndDrop
          onDayClick={(date) => create(date)}
          onEventClick={(event) =>
            setDraft({
              id: String(event.id),
              title: event.title,
              start: dayjs(event.start).format('YYYY-MM-DD HH:mm:ss'),
              end: dayjs(event.end).format('YYYY-MM-DD HH:mm:ss'),
              color: event.color,
            })
          }
          onEventDrop={async ({ eventId, newStart, newEnd }) =>
            await update((current) => ({
              ...current,
              events: current.events.map((item) =>
                item.id === eventId ? { ...item, start: newStart, end: newEnd } : item
              ),
            }))
          }
        />
      </div>
      <Text size="xs" c="dimmed" mt="lg">
        {t('示例日程与本机待办 · 拖动日程可调整时间；尚未连接后台提醒服务。')}
      </Text>
      <Modal
        opened={draft !== null}
        onClose={() => setDraft(null)}
        title={draft?.id ? t('编辑日程') : t('创建日程')}
        centered
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            save();
          }}
        >
          {draft && (
            <Stack gap="lg">
              <TextInput
                label={t('日程名称')}
                placeholder={t('例如：产品方案讨论')}
                required
                value={draft.title}
                onChange={(event) => setDraft({ ...draft, title: event.currentTarget.value })}
              />
              <DateTimePicker
                label={t('开始时间')}
                required
                value={draft.start}
                onChange={(start) => start && setDraft({ ...draft, start })}
                valueFormat={t('YYYY年MM月DD日 HH:mm')}
              />
              <DateTimePicker
                label={t('结束时间')}
                required
                value={draft.end}
                onChange={(end) => end && setDraft({ ...draft, end })}
                valueFormat={t('YYYY年MM月DD日 HH:mm')}
              />
              <Group gap="xs">
                {[
                  { id: 'indigo', label: t('靛蓝') },
                  { id: 'teal', label: t('青绿') },
                  { id: 'amber', label: t('琥珀') },
                  { id: 'rose', label: t('玫红') },
                ].map((palette) => (
                  <Button
                    key={palette.id}
                    type="button"
                    size="compact-xs"
                    variant={draft.color === palette.id ? 'filled' : 'default'}
                    onClick={() => setDraft({ ...draft, color: palette.id })}
                  >
                    {palette.label}
                  </Button>
                ))}
              </Group>
              <Group justify="space-between">
                <div>
                  {draft.id && (
                    <Button
                      type="button"
                      variant="subtle"
                      color="red"
                      leftSection={<Trash2 size={14} />}
                      onClick={async () => {
                        if (
                          await update((current) => ({
                            ...current,
                            events: current.events.filter((ev) => ev.id !== draft.id),
                          }))
                        ) {
                          setDraft(null);
                          notifications.show({ message: t('日程已删除') });
                        }
                      }}
                    >
                      {t('删除日程')}
                    </Button>
                  )}
                </div>
                <Group>
                  <Button variant="default" onClick={() => setDraft(null)}>
                    {t('取消')}
                  </Button>
                  <Button type="submit">{t('保存日程')}</Button>
                </Group>
              </Group>
            </Stack>
          )}
        </form>
      </Modal>
    </div>
  );
}
