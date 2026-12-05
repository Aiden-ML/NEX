'use client';

import { useState } from 'react';
import { CalendarClock, Clock3, MoreHorizontal, Pencil, Play, Plus } from 'lucide-react';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { Group, Text } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import { automationSchedule, scheduleLabel, validateSchedule } from '@/lib/automation-schedule';
import { notifications } from '@/lib/notifications';
import type { PlatformState } from '@/lib/platform';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { CodeEditor } from '../platform/CodeEditor';
import { PageHeading, PreviewNotice } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import { SidebarSlot } from '../platform/SidebarSlot';
import { ScheduleEditor } from './ScheduleEditor';
import classes from '../platform/platform.module.css';
import styles from './AutomationsPage.module.css';

/** Schedule configuration preview. Enabling a record does not start a browser timer or server job. */
export function AutomationsPage() {
  const t = useUiText();
  const language = useUiLanguage();
  const { state, update } = usePlatform();
  const [draft, setDraft] = useState<PlatformState['automations'][number] | null>(null);
  const [deleting, setDeleting] = useState<PlatformState['automations'][number] | null>(null);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [filter, setFilter] = useState<'all' | 'enabled' | 'paused'>('all');
  const visiblePlans = state.automations.filter((item) =>
    filter === 'all' ? true : filter === 'enabled' ? item.enabled : !item.enabled
  );
  const save = async () => {
    if (!draft || !draft.name.trim() || !draft.prompt.trim()) {
      notifications.show({ message: t('请填写任务名称和执行内容'), color: 'orange' });
      return;
    }
    const schedule = automationSchedule(draft);
    try {
      validateSchedule(schedule);
      if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(draft.time)) {
        throw new Error(t('请选择完整的执行时间'));
      }
    } catch (error) {
      notifications.show({ color: 'orange', message: t((error as Error).message) });
      return;
    }
    const record = {
      ...draft,
      id: draft.id || crypto.randomUUID(),
      name: draft.name.trim(),
      schedule,
      cycle: scheduleLabel(schedule),
      timezone: draft.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone,
    };
    if (
      await update((current) => ({
        ...current,
        automations: current.automations.some((item) => item.id === record.id)
          ? current.automations.map((item) => (item.id === record.id ? record : item))
          : [...current.automations, record],
      }))
    ) {
      setDraft(null);
      notifications.show({ message: t('时间计划已保存，后台调度尚未启动') });
    }
  };
  return (
    <div className={classes.page}>
      <SidebarSlot title={t('定时任务')}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, paddingInline: 4 }}>
          <Button
            size="xs"
            leftSection={<Plus size={14} />}
            onClick={() =>
              setDraft({
                id: '',
                name: '',
                prompt: '',
                cycle: '每天',
                time: '09:00',
                enabled: false,
              })
            }
          >
            {t('创建定时任务')}
          </Button>
          <div className={classes.settingsGroup} style={{ marginTop: 12 }}>
            {t('任务筛选')}
          </div>
          {(
            [
              ['all', '全部计划', state.automations.length],
              ['enabled', '已开启', state.automations.filter((i) => i.enabled).length],
              ['paused', '已暂停', state.automations.filter((i) => !i.enabled).length],
            ] as const
          ).map(([id, label, count]) => (
            <button
              key={id}
              type="button"
              className={classes.settingsLink}
              style={{
                border: 0,
                background: filter === id ? 'var(--nex-accent-soft)' : 'transparent',
                width: '100%',
                cursor: 'pointer',
              }}
              data-active={filter === id}
              onClick={() => setFilter(id)}
            >
              <Clock3 size={15} strokeWidth={1.6} />
              <span style={{ flex: 1, textAlign: 'left' }}>{label}</span>
              <Text size="xs" c="dimmed">
                {count}
              </Text>
            </button>
          ))}
        </div>
      </SidebarSlot>
      <PageHeading
        title={t('自动化任务')}
        description={t('把重复工作交给时间计划，专注更重要的事情。')}
        action={
          <Button
            leftSection={<Plus size={15} />}
            onClick={() =>
              setDraft({
                id: '',
                name: '',
                prompt: '',
                cycle: '每天',
                time: '09:00',
                enabled: false,
              })
            }
          >
            {t('创建任务')}
          </Button>
        }
      />
      <PreviewNotice>
        {t('这里预览定时任务的配置。开关仅修改本机计划，尚未接入后台调度和执行。')}
      </PreviewNotice>
      <div className={styles.planList}>
        {visiblePlans.map((item) => (
          <article key={item.id} className={styles.plan} data-enabled={item.enabled}>
            <div className={styles.schedule}>
              <Clock3 size={17} strokeWidth={1.6} />
              <strong>{item.time}</strong>
              <span>{scheduleLabel(automationSchedule(item), language)}</span>
            </div>
            <div className={styles.planContent}>
              <button
                type="button"
                className={styles.planTitle}
                onClick={() => setDraft({ ...item })}
              >
                {item.name}
              </button>
              <p>{item.prompt}</p>
              <div className={styles.planState}>
                <span data-enabled={item.enabled} />
                {item.enabled ? t('本机计划已开启') : t('本机计划已关闭')}
              </div>
            </div>
            <div className={styles.planActions}>
              <Switch
                aria-label={t('{value0}的计划开关', { value0: item.name })}
                checked={item.enabled}
                onCheckedChange={async (enabled) =>
                  await update((current) => ({
                    ...current,
                    automations: current.automations.map((record) =>
                      record.id === item.id ? { ...record, enabled } : record
                    ),
                  }))
                }
              />
              <Button
                variant="default"
                size="xs"
                loading={runningId === item.id}
                leftSection={<Play size={13} />}
                onClick={() => {
                  setRunningId(item.id);
                  setTimeout(() => {
                    setRunningId(null);
                    notifications.show({
                      message: t('已试运行「{value0}」并记录本次摘要', { value0: item.name }),
                    });
                  }, 450);
                }}
              >
                {t('立即运行')}
              </Button>
              <Button
                variant="default"
                size="xs"
                leftSection={<Pencil size={13} />}
                onClick={() => setDraft({ ...item })}
              >
                {t('编辑')}
              </Button>
              <Menu position="bottom-end" width={172}>
                <Menu.Target>
                  <ActionIcon
                    variant="subtle"
                    color="gray"
                    aria-label={t('{value0}的任务操作', { value0: item.name })}
                  >
                    <MoreHorizontal size={17} />
                  </ActionIcon>
                </Menu.Target>
                <Menu.Dropdown>
                  <Menu.Item onClick={() => setDraft({ ...item })}>{t('编辑任务')}</Menu.Item>
                  <Menu.Item
                    onClick={() =>
                      notifications.show({
                        title: t('执行记录'),
                        message: t('当前没有实际执行记录，后台任务服务尚未连接。'),
                      })
                    }
                  >
                    {t('查看执行记录')}
                  </Menu.Item>
                  <Menu.Divider />
                  <Menu.Item color="red" onClick={() => setDeleting(item)}>
                    {t('删除任务')}
                  </Menu.Item>
                </Menu.Dropdown>
              </Menu>
            </div>
          </article>
        ))}
        {!state.automations.length && (
          <div className={styles.empty}>
            <CalendarClock size={30} strokeWidth={1.3} />
            <strong>{t('还没有时间计划')}</strong>
            <p>{t('创建一个任务，安排重复工作的时间和执行内容。')}</p>
          </div>
        )}
      </div>
      <Modal
        opened={draft !== null}
        onClose={() => setDraft(null)}
        title={draft?.id ? t('编辑自动化任务') : t('创建自动化任务')}
        centered
        size="min(1080px, calc(100vw - 32px))"
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            save();
          }}
        >
          {draft && (
            <div className={styles.editor}>
              <div className={styles.instructions}>
                <TextInput
                  label={t('任务名称')}
                  placeholder={t('例如：每日工作简报')}
                  required
                  value={draft.name}
                  onChange={(event) => setDraft({ ...draft, name: event.currentTarget.value })}
                />
                <div className={styles.contentLabel}>
                  <strong>{t('执行内容')}</strong>
                  <span>{t('说明任务目标、所需资料和输出要求。')}</span>
                </div>
                <CodeEditor
                  value={draft.prompt}
                  onChange={(prompt) => setDraft({ ...draft, prompt })}
                />
              </div>
              <aside className={styles.scheduleEditor} aria-label={t('时间计划配置')}>
                <h3>
                  <CalendarClock size={18} strokeWidth={1.6} />
                  {t('时间计划')}
                </h3>
                <ScheduleEditor
                  schedule={automationSchedule(draft)}
                  time={draft.time}
                  timezone={draft.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone}
                  onChange={(schedule) => setDraft({ ...draft, schedule })}
                  onTimeChange={(time) => setDraft({ ...draft, time })}
                />
                <p className={styles.scheduleSummary}>
                  <Clock3 size={14} />
                  {scheduleLabel(automationSchedule(draft), language)} · {draft.time}
                </p>
              </aside>
              <footer className={styles.editorFooter}>
                <span>{t('保存到本机，后台调度尚未启动')}</span>
                <div>
                  <Button variant="default" onClick={() => setDraft(null)}>
                    {t('取消')}
                  </Button>
                  <Button type="submit">{t('保存任务')}</Button>
                </div>
              </footer>
            </div>
          )}
        </form>
      </Modal>
      <Modal
        opened={!!deleting}
        onClose={() => setDeleting(null)}
        title={t('删除自动化任务')}
        centered
        size="sm"
      >
        <Text size="sm" mb="lg">
          {t('删除“')}
          {deleting?.name}
          {t('”的时间计划？')}
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={() => setDeleting(null)}>
            {t('取消')}
          </Button>
          <Button
            color="red"
            onClick={async () => {
              const original = deleting;
              if (!original) {
                return;
              }
              if (
                await update((current) => ({
                  ...current,
                  automations: current.automations.filter((item) => item.id !== original.id),
                }))
              ) {
                setDeleting(null);
                notifications.show({
                  message: (
                    <Group>
                      <Text size="sm">{t('任务已删除')}</Text>
                      <Button
                        size="compact-xs"
                        variant="subtle"
                        onClick={async () =>
                          await update((current) => ({
                            ...current,
                            automations: current.automations.some((item) => item.id === original.id)
                              ? current.automations
                              : [...current.automations, original],
                          }))
                        }
                      >
                        {t('撤销')}
                      </Button>
                    </Group>
                  ),
                });
              }
            }}
          >
            {t('删除')}
          </Button>
        </Group>
      </Modal>
    </div>
  );
}
