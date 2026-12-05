'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import {
  BarChart3,
  BookOpen,
  Database,
  Globe,
  KeyRound,
  Laptop,
  Settings,
  Shield,
  SlidersHorizontal,
  Sparkles,
  Upload,
  User,
  Users,
} from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppTextarea as Textarea, AppInput as TextInput } from '@/components/ui/AppField';
import { Box, Group, SimpleGrid, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSegments as SegmentedControl } from '@/components/ui/AppSegments';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { Alert, Avatar, FileButton, Image, Paper } from '@/components/ui/AppSurface';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import { useColorScheme } from '@/components/ui/ThemeProvider';
import {
  observeBrowserNotificationPermission,
  requestBrowserNotifications,
  sendBrowserNotification,
} from '@/lib/browser-notifications';
import { readPreviewImage } from '@/lib/images';
import { notifications } from '@/lib/notifications';
import { canOpenAdmin, EXECUTION_PERMISSIONS, type ExecutionPermission } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { AutoWriteConfirmModal } from '../chat/ExecutionPermissionSelect';
import { useBackend } from '../platform/BackendProvider';
import { CodeEditor } from '../platform/CodeEditor';
import { AdminRequired, PageHeading, SampleBadge } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import { SidebarSlot } from '../platform/SidebarSlot';
import { AnalyticsPage } from '../workspace/AnalyticsPage';
import { ConnectedData } from '../workspace/ConnectedData';
import { ResourcePage } from '../workspace/ResourcePage';
import { AdminUsersConnected } from './AdminUsersConnected';
import { AdminUsersPage } from './AdminUsersPage';
import { ConnectedModels } from './ConnectedModels';
import { ConnectedUsage } from './ConnectedUsage';
import { ServicesPage } from './ServicesPage';
import { UsageHeatmap } from './UsageHeatmap';
import { WebSearchPage } from './WebSearchPage';
import classes from '../platform/platform.module.css';

const personalLinks = [
  { id: 'general', name: '通用', icon: Settings },
  { id: 'services', name: '模型与服务', icon: Sparkles },
  { id: 'behavior', name: '行为', icon: SlidersHorizontal },
  { id: 'account', name: '账号', icon: User },
];
const adminLinks = [
  { id: 'users', name: '用户管理', icon: Users },
  { id: 'models', name: '企业模型服务', icon: Laptop },
  { id: 'web-search', name: '联网搜索', icon: Globe },
  { id: 'analytics', name: '分析', icon: BarChart3 },
  { id: 'knowledge', name: '企业知识库', icon: BookOpen },
  { id: 'databases', name: '企业数据库', icon: Database },
];

/** Personal and administrative settings share a vertical navigation, with visibly separated section headings. */
export function SettingsPage({ section, admin = false }: { section: string; admin?: boolean }) {
  const t = useUiText();
  const { session } = useBackend();
  const { state } = usePlatform();
  const isAdmin = canOpenAdmin(state.profile.role);
  return (
    <div className={classes.settingShell}>
      <SidebarSlot title={t('设置')}>
        <div className={classes.settingsIdentity}>
          <Text size="xs" fw={600} truncate>
            {state.profile.name}
          </Text>
          <Badge size="xs" color={isAdmin ? 'blue' : 'gray'} variant="light">
            {t(isAdmin ? '管理员' : '员工')}
          </Badge>
        </div>
        <div className={classes.settingsGroup}>{t('个人设置')}</div>
        {personalLinks.map(({ id, name, icon: Icon }) => (
          <Link
            key={id}
            href={`/settings/${id}`}
            className={classes.settingsLink}
            data-active={!admin && section === id}
            aria-current={!admin && section === id ? 'page' : undefined}
          >
            <Icon size={16} strokeWidth={1.6} />
            {t(name)}
          </Link>
        ))}
        {isAdmin && (
          <>
            <Box mt={24}>
              <div className={classes.settingsGroup}>{t('管理员设置')}</div>
            </Box>
            {adminLinks.map(({ id, name, icon: Icon }) => (
              <Link
                key={id}
                href={`/settings/admin/${id}`}
                className={classes.settingsLink}
                data-active={admin && section === id}
                aria-current={admin && section === id ? 'page' : undefined}
              >
                <Icon size={16} strokeWidth={1.6} />
                {t(name)}
              </Link>
            ))}
          </>
        )}
      </SidebarSlot>
      <div className={classes.settingsContent}>
        {admin && !isAdmin ? (
          <AdminRequired />
        ) : admin ? (
          section === 'users' ? (
            session ? (
              <AdminUsersConnected />
            ) : (
              <AdminUsersPage />
            )
          ) : section === 'models' ? (
            session ? (
              <ConnectedModels enterprise />
            ) : (
              <ServicesPage enterprise />
            )
          ) : section === 'web-search' ? (
            <WebSearchPage />
          ) : section === 'analytics' ? (
            <AnalyticsPage />
          ) : session ? (
            <ConnectedData
              key={section}
              mode={section === 'databases' ? 'databases' : 'knowledge'}
              embedded
            />
          ) : (
            <ResourcePage
              section={section === 'databases' ? 'databases' : 'knowledge'}
              enterprise
              embedded
            />
          )
        ) : section === 'account' ? (
          <AccountSettings />
        ) : section === 'services' ? (
          session ? (
            <ConnectedModels />
          ) : (
            <ServicesPage />
          )
        ) : section === 'behavior' ? (
          <BehaviorSettings />
        ) : (
          <GeneralSettings />
        )}
      </div>
    </div>
  );
}

function GeneralSettings() {
  const t = useUiText();
  const { state, update } = usePlatform();
  const { colorScheme, setColorScheme } = useColorScheme();
  const [busy, setBusy] = useState(false);
  const [notificationPermission, setNotificationPermission] = useState('checking');
  const [notificationBusy, setNotificationBusy] = useState(false);
  const [notificationTest, setNotificationTest] = useState('');
  useEffect(() => observeBrowserNotificationPermission(setNotificationPermission), []);
  const chooseBackground = async (file: File | null) => {
    if (!file) {
      return;
    }
    setBusy(true);
    try {
      const background = await readPreviewImage(file);
      await update((current) => ({
        ...current,
        preferences: { ...current.preferences, background },
      }));
    } catch (error) {
      notifications.show({ color: 'red', message: t((error as Error).message) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div style={{ maxWidth: 760 }}>
      <PageHeading title={t('通用')} description={t('调整外观和偏好，让工作空间更适合你。')} />
      <div className={classes.settingsSection}>
        <div className={classes.sectionTitle}>{t('外观')}</div>
        <div className={classes.settingsRow}>
          <div>
            <div className={classes.settingLabel}>{t('主题')}</div>
            <div className={classes.settingDescription}>{t('选择界面的明暗外观。')}</div>
          </div>
          <SegmentedControl
            aria-label={t('主题')}
            value={colorScheme}
            onChange={(value) => setColorScheme(value as 'light' | 'dark' | 'auto')}
            data={[
              { value: 'light', label: t('浅色') },
              { value: 'dark', label: t('深色') },
              { value: 'auto', label: t('跟随系统') },
            ]}
          />
        </div>
        <div className={classes.settingsRow}>
          <div>
            <div className={classes.settingLabel}>{t('语言')}</div>
            <div className={classes.settingDescription}>{t('选择界面语言。')}</div>
          </div>
          <Select
            aria-label={t('界面语言')}
            value={state.preferences.language ?? 'zh-CN'}
            data={[
              { value: 'zh-CN', label: '简体中文' },
              { value: 'en', label: 'English' },
            ]}
            onChange={(language) => {
              if (language === 'zh-CN' || language === 'en') {
                void update((current) => ({
                  ...current,
                  preferences: { ...current.preferences, language },
                }));
              }
            }}
            w={180}
            allowDeselect={false}
          />
        </div>
      </div>
      <div className={classes.settingsSection}>
        <div className={classes.sectionTitle}>{t('对话背景')}</div>
        <Text size="sm" c="dimmed" mb={18}>
          {t('添加一张喜欢的图片，作为新对话的背景。')}
        </Text>
        {state.preferences.background ? (
          <Paper withBorder radius="md" p={6} mb="md">
            <Image
              src={state.preferences.background}
              alt={t('对话背景预览')}
              h={140}
              radius="sm"
              fit="cover"
            />
          </Paper>
        ) : (
          <Paper bg="var(--nex-subtle)" radius="md" h={120} mb="md">
            <Group justify="center" h="100%">
              <Text size="xs" c="dimmed">
                {t('默认背景')}
              </Text>
            </Group>
          </Paper>
        )}
        <Group>
          <FileButton accept="image/png,image/jpeg,image/webp" onChange={chooseBackground}>
            {(props) => (
              <Button
                {...props}
                variant="default"
                loading={busy}
                leftSection={<Upload size={14} />}
              >
                {t('上传图片')}
              </Button>
            )}
          </FileButton>
          {state.preferences.background && (
            <Button
              variant="subtle"
              color="gray"
              onClick={async () =>
                await update((current) => ({
                  ...current,
                  preferences: { ...current.preferences, background: '' },
                }))
              }
            >
              {t('恢复默认')}
            </Button>
          )}
          <Text size="xs" c="dimmed">
            {t('PNG、JPEG、WebP，最大 2 MB')}
          </Text>
        </Group>
      </div>
      <div className={classes.settingsSection}>
        <div className={classes.sectionTitle}>{t('消息与通知')}</div>
        <div className={classes.settingsRow}>
          <div>
            <div className={classes.settingLabel}>{t('消息队列')}</div>
            <div className={classes.settingDescription}>
              {t('当助手正在回复时，选择新发送消息的处理方式。')}
              {state.preferences.messageQueueMode === 'immediate'
                ? t('立即发送会停止当前回复，再发送新消息；已完成的工具操作不会撤销。')
                : t('排队发送会按顺序等待当前回复完成。')}
            </div>
          </div>
          <Select
            aria-label={t('消息队列模式')}
            value={state.preferences.messageQueueMode ?? 'queue'}
            data={[
              { value: 'queue', label: t('排队发送') },
              { value: 'immediate', label: t('立即发送') },
            ]}
            w={180}
            allowDeselect={false}
            onChange={async (value) => {
              if (!value) {
                return;
              }
              await update((current) => ({
                ...current,
                preferences: {
                  ...current.preferences,
                  messageQueueMode: value as 'queue' | 'immediate',
                },
              }));
            }}
          />
        </div>
        <div className={classes.settingsRow}>
          <div>
            <div className={classes.settingLabel}>{t('浏览器通知')}</div>
            <div className={classes.settingDescription}>
              {t('在浏览器中接收长程任务完成、定时任务与日程提醒通知。')}
              <Text component="span" style={{ display: 'block' }} size="xs">
                {t(
                  notificationPermission === 'granted'
                    ? '浏览器已允许通知'
                    : notificationPermission === 'denied'
                      ? '浏览器已拒绝通知，请在站点权限中修改'
                      : notificationPermission === 'unsupported'
                        ? '此浏览器不支持系统通知，站内通知仍可使用'
                        : '尚未取得浏览器通知权限'
                )}
              </Text>
              <Text component="span" style={{ display: 'block' }} size="xs">
                {t('浏览器授权和账号开关需同时开启。关闭开关仍保留站内提醒。')}
              </Text>
            </div>
          </div>
          <Switch
            aria-label={t('浏览器通知')}
            disabled={notificationBusy}
            checked={state.preferences.notifications}
            onCheckedChange={async (checked) => {
              setNotificationBusy(true);
              try {
                let enabled = checked;
                if (enabled) {
                  setNotificationPermission(await requestBrowserNotifications());
                }
                if (
                  enabled &&
                  (!('Notification' in window) || Notification.permission !== 'granted')
                ) {
                  enabled = false;
                  notifications.show({
                    message: t('未取得浏览器权限，系统通知未启用；站内通知仍可使用。'),
                  });
                }
                await update((current) => ({
                  ...current,
                  preferences: { ...current.preferences, notifications: enabled },
                }));
              } finally {
                setNotificationBusy(false);
              }
            }}
          />
        </div>
        <div className={classes.settingsRow}>
          <div>
            <div className={classes.settingLabel}>{t('桌面通知测试')}</div>
            <div className={classes.settingDescription}>
              {notificationTest || t('发送一条系统通知，检查桌面横幅；点击通知可打开日历。')}
            </div>
          </div>
          <Button
            variant="default"
            disabled={
              notificationBusy ||
              notificationPermission !== 'granted' ||
              !state.preferences.notifications
            }
            onClick={async () => {
              setNotificationBusy(true);
              try {
                await sendBrowserNotification({
                  title: t('NEX 桌面通知测试'),
                  body: t('这是一条系统通知。点击打开日历。'),
                  tag: `nex-desktop-test-${Date.now()}`,
                  href: '/calendar',
                });
                setNotificationTest(
                  t('已提交给浏览器。请确认桌面是否显示；若未显示，请检查系统通知和勿扰设置。')
                );
              } catch {
                setNotificationTest(t('浏览器发送系统通知失败，请检查站点通知权限。'));
              } finally {
                setNotificationBusy(false);
              }
            }}
          >
            {t('发送测试通知')}
          </Button>
        </div>
      </div>
    </div>
  );
}

function AccountSettings() {
  const t = useUiText();
  const { api } = useBackend();
  const { state, update } = usePlatform();
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [profileDraft, setProfileDraft] = useState({
    name: state.profile.name,
    bio: state.profile.bio,
    position: state.profile.position ?? '',
  });
  const [nameError, setNameError] = useState('');
  useEffect(() => {
    setProfileDraft({
      name: state.profile.name,
      bio: state.profile.bio,
      position: state.profile.position ?? '',
    });
  }, [state.profile.name, state.profile.bio, state.profile.position]);
  const selectAvatar = async (file: File | null) => {
    if (!file) {
      return;
    }
    try {
      const avatar = await readPreviewImage(file);
      await update((current) => ({ ...current, profile: { ...current.profile, avatar } }));
    } catch (error) {
      notifications.show({ color: 'red', message: t((error as Error).message) });
    }
  };
  return (
    <div style={{ maxWidth: 820 }}>
      <PageHeading title={t('账号')} description={t('管理个人资料，了解你的使用情况。')} />
      <div className={classes.settingsSection}>
        <div className={classes.sectionTitle}>{t('个人资料')}</div>
        <Group justify="space-between" mb={30} gap="md">
          <Group gap="md">
            <Avatar src={state.profile.avatar || undefined} size={64} radius="xl" color="gray">
              {state.profile.name.slice(0, 1)}
            </Avatar>
            <div>
              <Text fw={600} mb={6}>
                {state.profile.name}
              </Text>
              <FileButton accept="image/png,image/jpeg,image/webp" onChange={selectAvatar}>
                {(props) => (
                  <Button
                    {...props}
                    variant="subtle"
                    color="gray"
                    size="compact-xs"
                    leftSection={<Upload size={12} />}
                  >
                    {t('上传照片')}
                  </Button>
                )}
              </FileButton>
              <Text size="xs" c="dimmed" mt={5}>
                {t('未上传照片时显示姓名缩写')}
              </Text>
            </div>
          </Group>
          {!api && (
            <Button
              variant="default"
              size="sm"
              leftSection={<KeyRound size={14} />}
              onClick={() => setPasswordOpen(true)}
            >
              {t('更改密码')}
            </Button>
          )}
        </Group>
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            const values = profileDraft;
            if (!values.name.trim()) {
              setNameError(t('请输入名称'));
              return;
            }
            setNameError('');
            if (
              await update((current) => ({
                ...current,
                profile: {
                  ...current.profile,
                  name: values.name.trim(),
                  bio: values.bio,
                  position: values.position,
                },
              }))
            ) {
              notifications.show({ message: t('个人资料已保存') });
            }
          }}
        >
          <Stack gap={22}>
            <TextInput
              label={t('名称')}
              placeholder={t('你的名称')}
              required
              value={profileDraft.name}
              error={nameError}
              onChange={(event) =>
                setProfileDraft({ ...profileDraft, name: event.currentTarget.value })
              }
            />
            <Textarea
              label={t('个人简介')}
              placeholder={t('简单介绍一下自己')}
              minRows={3}
              autosize
              maxRows={8}
              value={profileDraft.bio}
              onChange={(event) =>
                setProfileDraft({ ...profileDraft, bio: event.currentTarget.value })
              }
            />
            <TextInput
              label={t('职位')}
              maxLength={120}
              value={profileDraft.position}
              onChange={(event) =>
                setProfileDraft({ ...profileDraft, position: event.currentTarget.value })
              }
            />
            <Text size="xs" c="dimmed">
              {t('对话中可使用以下变量引用当前账号资料：')} {'{{Username}}'} · {'{{Name}}'} ·{' '}
              {'{{Position}}'} · {'{{Bio}}'}
            </Text>
            <Group justify="flex-end">
              <Button type="submit">{t('保存资料')}</Button>
            </Group>
          </Stack>
        </form>
      </div>
      <div className={classes.settingsSection}>
        {api ? (
          <ConnectedUsage />
        ) : (
          <>
            <Group justify="space-between" mb={23}>
              <Text size="sm" fw={600}>
                {t('用量')}
              </Text>
              <SampleBadge />
            </Group>
            <SimpleGrid cols={3} mb={30}>
              <div>
                <Text size="xs" c="dimmed" mb={7}>
                  {t('本月对话')}
                </Text>
                <Text size="xl" fw={600}>
                  128{' '}
                  <Text component="span" size="xs" c="dimmed">
                    {t('次')}
                  </Text>
                </Text>
              </div>
              <div className={classes.stat}>
                <Text size="xs" c="dimmed" mb={7}>
                  {t('模型用量')}
                </Text>
                <Text size="xl" fw={600}>
                  342.8{' '}
                  <Text component="span" size="xs" c="dimmed">
                    K tokens
                  </Text>
                </Text>
              </div>
              <div className={classes.stat}>
                <Text size="xs" c="dimmed" mb={7}>
                  {t('活跃天数')}
                </Text>
                <Text size="xl" fw={600}>
                  19{' '}
                  <Text component="span" size="xs" c="dimmed">
                    {t('天')}
                  </Text>
                </Text>
              </div>
            </SimpleGrid>
            <Box style={{ overflowX: 'auto' }}>
              <UsageHeatmap />
            </Box>
            <Text size="xs" c="dimmed" mt={18}>
              {t('展示过去一年的活动趋势。这里的用量为示例，尚未连接计量服务。')}
            </Text>
          </>
        )}
      </div>
      <Modal
        opened={passwordOpen}
        onClose={() => setPasswordOpen(false)}
        title={t('更改密码')}
        centered
      >
        <Alert variant="light" color="gray" icon={<Shield size={16} />}>
          {t('当前为本机界面预览，尚未连接账号服务。此处不会收集或更改你的密码。')}
        </Alert>
        <Group justify="flex-end" mt="lg">
          <Button onClick={() => setPasswordOpen(false)}>{t('知道了')}</Button>
        </Group>
      </Modal>
    </div>
  );
}

const defaultMemoryTemplate =
  '# 长期记忆 (MEMORY.md)\n\n## 个人偏好\n- 使用简体中文，回答结构清晰并保留来源引用。\n\n## 常用项目与背景\n- 在此手工维护希望助手长期记住的事实与约定。';

function BehaviorSettings() {
  const t = useUiText();
  const { state, update } = usePlatform();
  const [prompt, setPrompt] = useState(state.preferences.prompt);
  const [instructions, setInstructions] = useState(state.preferences.agentInstructions);
  const [memoryContent, setMemoryContent] = useState(
    state.preferences.memoryContent ?? defaultMemoryTemplate
  );
  const [quickMemory, setQuickMemory] = useState('');
  const [file, setFile] = useState('prompt');

  useEffect(() => {
    setPrompt(state.preferences.prompt);
    setInstructions(state.preferences.agentInstructions);
    setMemoryContent(state.preferences.memoryContent ?? defaultMemoryTemplate);
  }, [
    state.preferences.prompt,
    state.preferences.agentInstructions,
    state.preferences.memoryContent,
  ]);

  const appendMemoryItem = () => {
    const note = quickMemory.trim();
    if (!note) {
      return;
    }
    const stamp = new Date().toISOString().slice(0, 10);
    setMemoryContent((current) => `${current.trimEnd()}\n- [${stamp}] ${note}`);
    setQuickMemory('');
  };

  const [confirmAutoOpen, setConfirmAutoOpen] = useState(false);

  const permission: ExecutionPermission = state.preferences.executionPermission ?? 'confirm_write';
  const activePermission =
    EXECUTION_PERMISSIONS.find((item) => item.value === permission) ?? EXECUTION_PERMISSIONS[1];

  const applyPermission = async (next: ExecutionPermission) => {
    await update((current) => ({
      ...current,
      preferences: { ...current.preferences, executionPermission: next },
    }));
  };

  const handlePermissionChange = (value: string) => {
    const next = value as ExecutionPermission;
    if (next === permission) {
      return;
    }
    if (next === 'auto_write') {
      setConfirmAutoOpen(true);
      return;
    }
    void applyPermission(next);
  };

  return (
    <div style={{ maxWidth: 860 }}>
      <PageHeading
        title={t('行为')}
        description={t('设定助手的执行权限、长期记忆、回答偏好与任务工作约定。')}
      />
      <div className={classes.settingsSection}>
        <div className={classes.settingsRow}>
          <div>
            <div className={classes.settingLabel}>{t('模型执行权限')}</div>
            <div className={classes.settingDescription}>{t(activePermission.description)}</div>
          </div>
          <SegmentedControl
            value={permission}
            activationMode="manual"
            onChange={handlePermissionChange}
            data={EXECUTION_PERMISSIONS.map((item) => ({
              label: t(item.label),
              value: item.value,
            }))}
          />
        </div>
      </div>
      <AutoWriteConfirmModal
        opened={confirmAutoOpen}
        onClose={() => setConfirmAutoOpen(false)}
        onConfirm={() => {
          setConfirmAutoOpen(false);
          void applyPermission('auto_write');
        }}
      />
      <div className={classes.settingsSection}>
        <div className={classes.settingsRow}>
          <div>
            <div className={classes.settingLabel}>{t('启用长期记忆')}</div>
            <div className={classes.settingDescription}>
              {t(
                '开启后，助手会在对话中读取下方 MEMORY.md 中的长期记忆条目，并在征得同意后沉淀新记忆。'
              )}
            </div>
          </div>
          <Switch
            aria-label={t('记忆')}
            checked={state.preferences.memory}
            onCheckedChange={async (checked) => {
              const memory = checked;
              await update((current) => ({
                ...current,
                preferences: { ...current.preferences, memory },
              }));
            }}
          />
        </div>
      </div>
      <Group justify="space-between" mb="md" wrap="wrap" gap="sm">
        <SegmentedControl
          value={file}
          onChange={setFile}
          data={[
            { label: t('系统提示词'), value: 'prompt' },
            { label: 'AGENTS.md', value: 'agents' },
            { label: t('长期记忆 (MEMORY.md)'), value: 'memory' },
          ]}
        />
        <Badge variant="light" color="gray" fw={400}>
          {file === 'memory' ? 'MEMORY.md · Markdown' : 'Markdown'}
        </Badge>
      </Group>

      {file === 'memory' && (
        <Group gap="xs" mb="sm" wrap="nowrap">
          <TextInput
            flex={1}
            size="sm"
            placeholder={t('快速追加一条长期记忆（如：所有财报口径以 Cube 语义层为准）…')}
            value={quickMemory}
            onChange={(event) => setQuickMemory(event.currentTarget.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                event.preventDefault();
                appendMemoryItem();
              }
            }}
          />
          <Button
            variant="default"
            size="sm"
            onClick={appendMemoryItem}
            disabled={!quickMemory.trim()}
          >
            {t('追加记忆')}
          </Button>
        </Group>
      )}

      <CodeEditor
        value={file === 'prompt' ? prompt : file === 'agents' ? instructions : memoryContent}
        onChange={
          file === 'prompt' ? setPrompt : file === 'agents' ? setInstructions : setMemoryContent
        }
      />
      <Text size="xs" c="dimmed" mt="md">
        {file === 'prompt'
          ? t('系统提示词描述全局回答风格与输出约束。')
          : file === 'agents'
            ? t('AGENTS.md 描述执行复杂任务与工具调用时的工作约定。')
            : t('MEMORY.md 存储长期记忆内容，支持随时手工修订、增删或整理分类。')}
      </Text>
      <Group justify="flex-end" mt="xl">
        <Button
          onClick={async () => {
            if (
              await update((current) => ({
                ...current,
                preferences: {
                  ...current.preferences,
                  prompt,
                  agentInstructions: instructions,
                  memoryContent,
                },
              }))
            ) {
              notifications.show({ message: t('行为与记忆配置已保存') });
            }
          }}
        >
          {t('保存配置')}
        </Button>
      </Group>
    </div>
  );
}
