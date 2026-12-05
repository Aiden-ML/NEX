'use client';

import { useState } from 'react';
import Link from 'next/link';
import { CalendarDays, Clock3, ListTodo, RefreshCw } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import { SidebarSlot } from '../platform/SidebarSlot';
import { TaskboardAutomation } from './TaskboardAutomation';
import classes from '../platform/platform.module.css';

/** Mount the original board directly and project Taskboard controls into the contextual left sidebar. */
export function TaskboardPage() {
  const t = useUiText();
  const language = useUiLanguage();
  const [reloadKey, setReloadKey] = useState(0);
  const [projectId, setProjectId] = useState('');
  const { session } = useBackend();
  const boardLocale = language === 'en' ? 'en' : 'zh-CN';
  const taskboardUrl = new URL(process.env.NEXT_PUBLIC_TASKBOARD_URL || 'http://localhost:47823');
  taskboardUrl.searchParams.set('lang', boardLocale);
  const connectedUrl = `/api/nex-taskboard/?lang=${boardLocale}${projectId ? `&project=${encodeURIComponent(projectId)}` : ''}`;
  return (
    <>
      <SidebarSlot title={t('任务面板')}>
        <Stack gap="sm" px={4}>
          <Group justify="space-between" px={6}>
            <Group gap={6}>
              <ListTodo size={15} />
              <Text size="xs" fw={600}>
                {t('大事报看板')}
              </Text>
            </Group>
            <Badge size="xs" color="teal" variant="light">
              {session ? t('组织看板') : t('本机服务')}
            </Badge>
          </Group>
          <Text size="xs" c="dimmed" px={6} lh={1.6}>
            {session
              ? t('项目按组织隔离，操作身份与实际模型执行由 NEX 后端管理。')
              : t('任务数据由本机独立 SQLite 看板服务实时托管。')}
          </Text>
          <Button
            variant="default"
            size="xs"
            leftSection={<RefreshCw size={13} />}
            onClick={() => setReloadKey((current) => current + 1)}
          >
            {t('刷新看板视图')}
          </Button>
          <div className={classes.settingsGroup} style={{ marginTop: 8, marginBottom: 2 }}>
            {t('关联效率工具')}
          </div>
          <Link href="/automations" className={classes.settingsLink}>
            <Clock3 size={15} />
            {t('定时任务')}
          </Link>
          <Link href="/calendar" className={classes.settingsLink}>
            <CalendarDays size={15} />
            {t('日程日历')}
          </Link>
        </Stack>
      </SidebarSlot>
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          height: 'calc(100dvh - var(--nex-topbar-height))',
          minHeight: 0,
        }}
      >
        {session && (
          <TaskboardAutomation
            projectId={projectId}
            onProjectChange={setProjectId}
            onChanged={() => setReloadKey((current) => current + 1)}
          />
        )}
        <iframe
          key={reloadKey}
          src={session ? connectedUrl : taskboardUrl.href}
          title={t('大事报任务看板')}
          style={{
            display: 'block',
            flex: 1,
            minHeight: 400,
            width: '100%',
            border: 0,
          }}
        />
      </div>
    </>
  );
}
