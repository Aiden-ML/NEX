'use client';

import dynamic from 'next/dynamic';
import Link from 'next/link';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Center, Stack, Text } from '@/components/ui/AppLayout';
import { Loader } from '@/components/ui/AppSurface';
import { PRODUCT_NAME } from '@/lib/brand';
import { useUiText } from '@/lib/ui-text';
import { ChatPage } from '../chat/ChatPage';
import { LongTaskPage } from '../chat/LongTaskPage';
import { ConnectedTasks } from '../tasks/ConnectedTasks';
import { useBackend } from './BackendProvider';

const loading = () => (
  <Center mih={350}>
    <Loader size="sm" color="gray" />
  </Center>
);
const SettingsPage = dynamic(
  () => import('../settings/SettingsPage').then((module) => module.SettingsPage),
  { loading }
);
const WorkspacePage = dynamic(
  () => import('../workspace/WorkspacePage').then((module) => module.WorkspacePage),
  { loading }
);
const DataCenterPage = dynamic(
  () => import('../workspace/DataCenterPage').then((module) => module.DataCenterPage),
  { loading }
);
const EvaluationCenterPage = dynamic(
  () => import('../workspace/EvaluationCenterPage').then((module) => module.EvaluationCenterPage),
  { loading }
);
const CalendarPage = dynamic(
  () => import('../tasks/CalendarPage').then((module) => module.CalendarPage),
  { loading }
);
const AutomationsPage = dynamic(
  () => import('../tasks/AutomationsPage').then((module) => module.AutomationsPage),
  { loading }
);
const ChannelsPage = dynamic(
  () => import('../collaboration/ChannelsPage').then((module) => module.ChannelsPage),
  { loading }
);
const TaskboardPage = dynamic(
  () => import('../tasks/TaskboardPage').then((module) => module.TaskboardPage),
  { loading }
);

/** Explicit route allowlist prevents unrelated URLs from silently displaying a default feature. */
export function PlatformPage({ route }: { route: string[] }) {
  const t = useUiText();
  const { session } = useBackend();
  if (!route.length) {
    return <ChatPage key="new" />;
  }
  if (route[0] === 'chat' && route.length === 2) {
    return <ChatPage key={route[1]} chatId={route[1]} />;
  }
  if (route.length === 1 && route[0] === 'data-center') {
    return <DataCenterPage />;
  }
  if (route.length === 1 && route[0] === 'evaluations') {
    return <EvaluationCenterPage />;
  }
  if (
    route[0] === 'workspace' &&
    route.length <= 2 &&
    (!route[1] ||
      ['knowledge', 'databases', 'skills', 'tools', 'permissions', 'data', 'evaluations'].includes(
        route[1]
      ))
  ) {
    if (route[1] === 'data') {
      return <DataCenterPage />;
    }
    if (route[1] === 'evaluations') {
      return <EvaluationCenterPage />;
    }
    return <WorkspacePage section={route[1] ?? 'knowledge'} />;
  }
  if (
    route[0] === 'settings' &&
    route.length <= 2 &&
    (!route[1] || ['general', 'services', 'behavior', 'account'].includes(route[1]))
  ) {
    return <SettingsPage section={route[1] ?? 'general'} />;
  }
  if (
    route[0] === 'settings' &&
    route[1] === 'admin' &&
    route.length === 3 &&
    ['users', 'models', 'web-search', 'analytics', 'knowledge', 'databases'].includes(route[2])
  ) {
    return <SettingsPage section={route[2]} admin />;
  }
  if (route.length === 1 && route[0] === 'calendar') {
    return <CalendarPage />;
  }
  if (route.length === 1 && route[0] === 'automations') {
    return session ? <ConnectedTasks mode="automations" /> : <AutomationsPage />;
  }
  if (route.length === 1 && route[0] === 'channels') {
    return <ChannelsPage />;
  }
  if (route.length === 1 && route[0] === 'tasks') {
    return <TaskboardPage />;
  }
  if (route.length === 1 && route[0] === 'todos' && session) {
    return <ConnectedTasks mode="todos" />;
  }
  if (route[0] === 'long-task' && route.length <= 2 && session) {
    return <LongTaskPage key={route[1]} taskId={route[1]} />;
  }
  if (route.length === 1 && route[0] === 'welcome') {
    return (
      <Center mih="100dvh">
        <Stack align="center" gap="lg">
          <Text fz={32} fw={600}>
            {PRODUCT_NAME}
          </Text>
          <Text c="dimmed" size="sm">
            {t('你已退出界面预览，原有本机草稿仍然保留。')}
          </Text>
          <Button component={Link} href="/">
            {t('返回界面预览')}
          </Button>
        </Stack>
      </Center>
    );
  }
  return (
    <Center mih={450}>
      <Stack align="center">
        <Text fw={500}>{t('没有找到这个页面')}</Text>
        <Button variant="default" component={Link} href="/">
          {t('返回首页')}
        </Button>
      </Stack>
    </Center>
  );
}
