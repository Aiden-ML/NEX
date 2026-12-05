'use client';

import { useState } from 'react';
import {
  Bell,
  KeyRound,
  Megaphone,
  MoreHorizontal,
  Plus,
  Search,
  Shield,
  Users,
} from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppTextarea as Textarea, AppInput as TextInput } from '@/components/ui/AppField';
import { NumberInput } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppMultiSelect as MultiSelect } from '@/components/ui/AppMultiSelect';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { Avatar, Divider, Paper } from '@/components/ui/AppSurface';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { notifications } from '@/lib/notifications';
import {
  DEFAULT_STORAGE_QUOTA_MB,
  formatStorageQuota,
  type PlatformState,
  type RoleRule,
} from '@/lib/platform';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { EmptyView, PageHeading, PreviewNotice } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import classes from '../platform/platform.module.css';

/** Management UI for local preview members, named role rules and announcements. No account or message service is called. */
export function AdminUsersPage() {
  const t = useUiText();
  const language = useUiLanguage();
  const { state, update } = usePlatform();
  const [tab, setTab] = useState<string | null>('members');
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<PlatformState['members']>([]);
  const [member, setMember] = useState<PlatformState['members'][number] | null>(null);
  const [role, setRole] = useState<RoleRule | null>(null);
  const [bulkOpen, setBulkOpen] = useState(false);
  const [bulkRole, setBulkRole] = useState<string | null>(null);
  const [notice, setNotice] = useState({ title: '', content: '', audience: t('全体成员') });
  const [noticeOpen, setNoticeOpen] = useState(false);
  const memberOptions = state.roles.map((item) => ({ value: item.id, label: item.name }));
  const resourceOptions = (section: 'knowledge' | 'databases') =>
    state.resources
      .filter((item) => item.scope === 'enterprise' && item.section === section)
      .map((item) => ({ value: item.id, label: item.name }));
  const createMember = () =>
    setMember({
      id: '',
      name: '',
      email: '',
      department: '',
      roleId: state.roles[0]?.id ?? '',
      storageQuotaMb: DEFAULT_STORAGE_QUOTA_MB,
    });
  const createRole = () =>
    setRole({
      id: '',
      name: '',
      description: '',
      cloud: false,
      web: false,
      mcp: false,
      quota: 1000000,
      storageQuotaMb: DEFAULT_STORAGE_QUOTA_MB,
      knowledge: [],
      databases: [],
      services: [],
    });
  const saveMember = async () => {
    if (!member || !member.name.trim() || !member.email.trim() || !member.roleId) {
      return;
    }
    if (
      state.members.some(
        (item) =>
          item.email.toLowerCase() === member.email.trim().toLowerCase() && item.id !== member.id
      )
    ) {
      notifications.show({ color: 'orange', message: t('此账号邮箱已存在') });
      return;
    }
    const record = {
      ...member,
      id: member.id || crypto.randomUUID(),
      name: member.name.trim(),
      email: member.email.trim(),
    };
    if (
      await update((current) => ({
        ...current,
        members: current.members.some((item) => item.id === record.id)
          ? current.members.map((item) => (item.id === record.id ? record : item))
          : [...current.members, record],
      }))
    ) {
      setMember(null);
      notifications.show({ message: t('成员记录已保存，未创建真实登录账号') });
    }
  };
  const saveRole = async () => {
    if (!role || !role.name.trim()) {
      return;
    }
    const record = { ...role, id: role.id || crypto.randomUUID(), name: role.name.trim() };
    if (
      await update((current) => ({
        ...current,
        roles: current.roles.some((item) => item.id === record.id)
          ? current.roles.map((item) => (item.id === record.id ? record : item))
          : [...current.roles, record],
      }))
    ) {
      setRole(null);
      notifications.show({ message: t('角色规则已保存为本机预览配置') });
    }
  };
  const saveNotice = async () => {
    if (!notice.title.trim() || !notice.content.trim()) {
      return;
    }
    const kind = tab === 'announcements' ? 'announcement' : 'notification';
    if (
      await update((current) => ({
        ...current,
        notices: [
          ...current.notices,
          { ...notice, id: crypto.randomUUID(), kind, date: new Date().toISOString() },
        ],
      }))
    ) {
      setNoticeOpen(false);
      notifications.show({ message: t('内容已保存到本机预览，未向成员发送') });
    }
  };

  return (
    <>
      <PageHeading
        title={t('用户管理')}
        description={t('管理成员与角色规则，让授权清楚、有序。')}
      />
      <Tabs value={tab ?? undefined} onValueChange={setTab} style={{ marginBottom: 22 }}>
        <TabsList variant="line">
          <TabsTrigger value="members">
            <Users size={14} />
            {t('成员管理')}
          </TabsTrigger>
          <TabsTrigger value="roles">
            <Shield size={14} />
            {t('角色规则')}
          </TabsTrigger>
          <TabsTrigger value="notifications">
            <Bell size={14} />
            {t('通知')}
          </TabsTrigger>
          <TabsTrigger value="announcements">
            <Megaphone size={14} />
            {t('公告')}
          </TabsTrigger>
        </TabsList>
      </Tabs>
      {tab === 'members' ? (
        <>
          <Group justify="space-between" mb="lg">
            <TextInput
              aria-label={t('搜索成员')}
              placeholder={t('搜索姓名、邮箱或部门')}
              leftSection={<Search size={14} />}
              w={260}
              value={query}
              onChange={(event) => setQuery(event.currentTarget.value)}
            />
            <Group>
              {selected.length > 0 && (
                <Button
                  variant="default"
                  onClick={() => {
                    setBulkRole(null);
                    setBulkOpen(true);
                  }}
                >
                  {t('分配角色（')}
                  {selected.length}）
                </Button>
              )}
              <Button leftSection={<Plus size={15} />} onClick={createMember}>
                {t('创建账号')}
              </Button>
            </Group>
          </Group>
          <div className={classes.tableBox}>
            <DataTable
              minHeight={260}
              selectedRecords={selected}
              onSelectedRecordsChange={setSelected}
              allRecordsSelectionCheckboxProps={{ 'aria-label': t('选择全部成员') }}
              getRecordSelectionCheckboxProps={(record) => ({
                'aria-label': t('选择成员 {value0}', { value0: record.name }),
              })}
              highlightOnHover
              verticalSpacing="md"
              noRecordsText={t('没有匹配的成员')}
              records={state.members.filter((item) =>
                `${item.name} ${item.email} ${item.department}`
                  .toLowerCase()
                  .includes(query.toLowerCase())
              )}
              columns={[
                {
                  accessor: 'name',
                  title: t('成员'),
                  render: (item) => (
                    <Group gap={10} wrap="nowrap">
                      <Avatar size={31} radius="xl" color="gray">
                        {item.name.slice(0, 1)}
                      </Avatar>
                      <div>
                        <Text size="sm" fw={500}>
                          {item.name}
                        </Text>
                        <Text size="xs" c="dimmed">
                          {item.email}
                        </Text>
                      </div>
                    </Group>
                  ),
                },
                { accessor: 'department', title: t('部门'), width: 105 },
                {
                  accessor: 'roleId',
                  title: t('角色规则'),
                  render: (item) => (
                    <Badge color="blue" variant="light" fw={500}>
                      {state.roles.find((rule) => rule.id === item.roleId)?.name ?? t('未分配')}
                    </Badge>
                  ),
                },
                {
                  accessor: 'storageQuotaMb',
                  title: t('个人空间配额'),
                  width: 140,
                  render: (item) => {
                    const roleQuota =
                      state.roles.find((rule) => rule.id === item.roleId)?.storageQuotaMb ??
                      DEFAULT_STORAGE_QUOTA_MB;
                    const effective = item.storageQuotaMb ?? roleQuota;
                    return (
                      <Group gap={6} wrap="nowrap">
                        <Text size="sm" fw={500}>
                          {formatStorageQuota(effective)}
                        </Text>
                        <Badge
                          size="xs"
                          color={item.storageQuotaMb ? 'blue' : 'gray'}
                          variant="light"
                        >
                          {item.storageQuotaMb ? t('单独设定') : t('角色默认')}
                        </Badge>
                      </Group>
                    );
                  },
                },
                {
                  accessor: 'actions',
                  title: '',
                  width: 50,
                  render: (item) => (
                    <Menu position="bottom-end">
                      <Menu.Target>
                        <ActionIcon
                          variant="subtle"
                          color="gray"
                          aria-label={t('{value0}的成员操作', { value0: item.name })}
                        >
                          <MoreHorizontal size={17} />
                        </ActionIcon>
                      </Menu.Target>
                      <Menu.Dropdown>
                        <Menu.Item onClick={() => setMember({ ...item })}>
                          {t('编辑资料 / 角色')}
                        </Menu.Item>
                        <Menu.Item
                          leftSection={<KeyRound size={14} />}
                          onClick={() =>
                            notifications.show({
                              title: t('密码重置'),
                              message: t('账号服务尚未连接，当前不会更改成员密码。'),
                            })
                          }
                        >
                          {t('重置密码')}
                        </Menu.Item>
                      </Menu.Dropdown>
                    </Menu>
                  ),
                },
              ]}
            />
          </div>
          <Text size="xs" c="dimmed" mt="md">
            {t('成员资料为示例与本机记录。真实账号的创建、密码重置和权限分发尚未接入。')}
          </Text>
        </>
      ) : tab === 'roles' ? (
        <>
          <Group justify="space-between" mb="lg">
            <Text size="sm" c="dimmed">
              {t('按职责建立规则，再分配给单个或多个成员。')}
            </Text>
            <Button leftSection={<Plus size={15} />} onClick={createRole}>
              {t('创建规则')}
            </Button>
          </Group>
          <Stack gap="md">
            {state.roles.map((item) => (
              <Paper key={item.id} withBorder p="lg" radius="md">
                <Group justify="space-between" align="flex-start">
                  <div>
                    <Group gap={8}>
                      <Shield size={17} />
                      <Text fw={550} size="sm">
                        {item.name}
                      </Text>
                      <Text size="xs" c="dimmed">
                        {state.members.filter((person) => person.roleId === item.id).length}
                        {t('位成员')}
                      </Text>
                    </Group>
                    <Text size="xs" c="dimmed" mt={9} lh={1.8}>
                      {item.description}
                    </Text>
                    <Group gap={7} mt={14}>
                      <Badge size="xs" color="gray" variant="light">
                        {t('知识库')}
                        {item.knowledge.length}
                      </Badge>
                      <Badge size="xs" color="gray" variant="light">
                        {t('数据库')}
                        {item.databases.length}
                      </Badge>
                      <Badge size="xs" color={item.web ? 'indigo' : 'gray'} variant="light">
                        {item.web ? t('允许外部联网') : t('仅内网')}
                      </Badge>
                      <Badge size="xs" color="gray" variant="light">
                        {item.quota.toLocaleString(language)}
                        {t('tokens / 月')}
                      </Badge>
                      <Badge size="xs" color="blue" variant="light">
                        {t('个人空间')}{' '}
                        {formatStorageQuota(item.storageQuotaMb ?? DEFAULT_STORAGE_QUOTA_MB)}
                      </Badge>
                    </Group>
                  </div>
                  <Button
                    variant="subtle"
                    color="gray"
                    size="xs"
                    onClick={() => setRole(structuredClone(item))}
                  >
                    {t('配置规则')}
                  </Button>
                </Group>
              </Paper>
            ))}
          </Stack>
        </>
      ) : (
        <>
          <Group justify="space-between" mb="xl">
            <Text size="sm" c="dimmed">
              {tab === 'announcements'
                ? t('发布组织范围的公共信息。')
                : t('面向指定角色或全体成员的通知。')}
            </Text>
            <Button
              leftSection={<Plus size={15} />}
              onClick={() => {
                setNotice({ title: '', content: '', audience: t('全体成员') });
                setNoticeOpen(true);
              }}
            >
              {tab === 'announcements' ? t('新建公告') : t('新建通知')}
            </Button>
          </Group>
          <Stack>
            {state.notices
              .filter(
                (item) => item.kind === (tab === 'announcements' ? 'announcement' : 'notification')
              )
              .map((item) => (
                <Paper withBorder p="lg" radius="md" key={item.id}>
                  <Group justify="space-between">
                    <Text size="sm" fw={500}>
                      {item.title}
                    </Text>
                    <Badge color="gray" variant="light" size="xs">
                      {item.audience}
                    </Badge>
                  </Group>
                  <Text size="sm" c="dimmed" lh={1.9} mt="md" style={{ whiteSpace: 'pre-wrap' }}>
                    {item.content}
                  </Text>
                </Paper>
              ))}
          </Stack>
          {!state.notices.some(
            (item) => item.kind === (tab === 'announcements' ? 'announcement' : 'notification')
          ) && (
            <EmptyView
              title={t('暂时没有内容')}
              description={t('新建一条内容，预览它在账号通知中的呈现方式。')}
            />
          )}
        </>
      )}

      <Modal
        opened={member !== null}
        onClose={() => setMember(null)}
        title={member?.id ? t('编辑成员') : t('创建账号')}
        centered
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            saveMember();
          }}
        >
          {member && (
            <Stack gap="lg">
              <TextInput
                label={t('姓名')}
                required
                value={member.name}
                onChange={(event) => setMember({ ...member, name: event.currentTarget.value })}
              />
              <TextInput
                label={t('账号邮箱')}
                type="email"
                required
                value={member.email}
                onChange={(event) => setMember({ ...member, email: event.currentTarget.value })}
              />
              <TextInput
                label={t('部门')}
                value={member.department}
                onChange={(event) =>
                  setMember({ ...member, department: event.currentTarget.value })
                }
              />
              <Select
                label={t('角色规则')}
                data={memberOptions}
                value={member.roleId}
                required
                onChange={(roleId) => setMember({ ...member, roleId: roleId ?? '' })}
              />
              <Stack gap="xs">
                <NumberInput
                  label={t('个人空间容量配额（MB）')}
                  description={t(
                    '为该成员单独设定个人空间可用容量（1024 MB = 1 GB），留空则继承角色默认配额。'
                  )}
                  min={64}
                  max={102400}
                  step={256}
                  value={member.storageQuotaMb ?? ''}
                  onChange={(value) =>
                    setMember({
                      ...member,
                      storageQuotaMb:
                        value === '' || Number(value) <= 0 ? undefined : Number(value),
                    })
                  }
                />
                <Group gap={6}>
                  {[
                    { label: '512 MB', mb: 512 },
                    { label: '1 GB', mb: 1024 },
                    { label: '2 GB', mb: 2048 },
                    { label: '5 GB', mb: 5120 },
                    { label: '10 GB', mb: 10240 },
                  ].map((preset) => (
                    <Button
                      key={preset.mb}
                      type="button"
                      size="compact-xs"
                      variant={member.storageQuotaMb === preset.mb ? 'filled' : 'default'}
                      onClick={() => setMember({ ...member, storageQuotaMb: preset.mb })}
                    >
                      {preset.label}
                    </Button>
                  ))}
                  {member.storageQuotaMb !== undefined && (
                    <Button
                      type="button"
                      size="compact-xs"
                      variant="subtle"
                      color="gray"
                      onClick={() => setMember({ ...member, storageQuotaMb: undefined })}
                    >
                      {t('恢复默认')}
                    </Button>
                  )}
                </Group>
              </Stack>
              <PreviewNotice>{t('这里只保存成员资料，不会创建真实账号或分发密码。')}</PreviewNotice>
              <Group justify="flex-end">
                <Button variant="default" onClick={() => setMember(null)}>
                  {t('取消')}
                </Button>
                <Button type="submit">{t('保存')}</Button>
              </Group>
            </Stack>
          )}
        </form>
      </Modal>
      <Modal
        opened={bulkOpen}
        onClose={() => setBulkOpen(false)}
        title={t('批量分配角色')}
        centered
      >
        <Stack>
          <Text size="sm" c="dimmed">
            {t('为选中的')}
            {selected.length}
            {t('位成员分配同一条角色规则。')}
          </Text>
          <Select
            label={t('角色规则')}
            data={memberOptions}
            value={bulkRole}
            onChange={setBulkRole}
          />
          <Group justify="flex-end">
            <Button
              disabled={!bulkRole}
              onClick={async () => {
                if (
                  bulkRole &&
                  (await update((current) => ({
                    ...current,
                    members: current.members.map((person) =>
                      selected.some((item) => item.id === person.id)
                        ? { ...person, roleId: bulkRole }
                        : person
                    ),
                  })))
                ) {
                  setBulkOpen(false);
                  setSelected([]);
                  notifications.show({ message: t('本机成员角色已更新') });
                }
              }}
            >
              {t('应用规则')}
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal
        opened={role !== null}
        onClose={() => setRole(null)}
        title={role?.id ? t('配置角色规则') : t('创建角色规则')}
        centered
        size="lg"
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            saveRole();
          }}
        >
          {role && (
            <Stack gap={24}>
              <TextInput
                label={t('规则名称')}
                required
                placeholder={t('例如：工程师')}
                value={role.name}
                onChange={(event) => setRole({ ...role, name: event.currentTarget.value })}
              />
              <Textarea
                label={t('说明')}
                minRows={2}
                value={role.description}
                onChange={(event) => setRole({ ...role, description: event.currentTarget.value })}
              />
              <Divider label={t('企业数据范围')} labelPosition="left" />
              <MultiSelect
                label={t('允许访问的企业知识库')}
                data={resourceOptions('knowledge')}
                value={role.knowledge}
                onChange={(knowledge) => setRole({ ...role, knowledge })}
                placeholder={t('未选择即不授权')}
              />
              <MultiSelect
                label={t('允许访问的企业数据库')}
                data={resourceOptions('databases')}
                value={role.databases}
                onChange={(databases) => setRole({ ...role, databases })}
                placeholder={t('未选择即不授权')}
              />
              <Divider label={t('模型与服务')} labelPosition="left" />
              <MultiSelect
                label={t('允许使用的企业模型服务')}
                data={state.services
                  .filter((item) => item.kind === 'enterprise')
                  .map((item) => ({ value: item.id, label: item.name }))}
                value={role.services}
                onChange={(services) => setRole({ ...role, services })}
              />
              <NumberInput
                label={t('每月模型额度（tokens）')}
                min={0}
                thousandSeparator
                value={role.quota}
                onChange={(value) => setRole({ ...role, quota: Number(value) })}
              />
              <NumberInput
                label={t('默认个人空间容量配额（MB）')}
                description={t('分配给此角色成员的个人空间上限，例如 1024 MB 即 1 GB。')}
                min={64}
                max={102400}
                step={256}
                value={role.storageQuotaMb ?? DEFAULT_STORAGE_QUOTA_MB}
                onChange={(value) =>
                  setRole({
                    ...role,
                    storageQuotaMb: Math.max(64, Number(value) || DEFAULT_STORAGE_QUOTA_MB),
                  })
                }
              />
              <Divider label={t('外部连接能力')} labelPosition="left" />
              <Switch
                label={t('允许外部联网')}
                description={t('关闭后仍可使用已授权的内网服务。')}
                checked={role.web}
                onCheckedChange={(checked) => {
                  const web = checked;
                  setRole({ ...role, web, cloud: web && role.cloud, mcp: web && role.mcp });
                }}
              />
              <Switch
                label={t('允许配置和使用云端模型')}
                checked={role.cloud}
                disabled={!role.web}
                onCheckedChange={(checked) => setRole({ ...role, cloud: checked })}
              />
              <Switch
                label={t('允许使用外部 MCP / 工具')}
                checked={role.mcp}
                disabled={!role.web}
                onCheckedChange={(checked) => setRole({ ...role, mcp: checked })}
              />
              <PreviewNotice>
                {t(
                  '这里预览授权规则，不构成实际访问控制。数据的表、行、字段范围将在接入企业授权服务时配置。'
                )}
              </PreviewNotice>
              <Group justify="flex-end">
                <Button variant="default" onClick={() => setRole(null)}>
                  {t('取消')}
                </Button>
                <Button type="submit">{t('保存规则')}</Button>
              </Group>
            </Stack>
          )}
        </form>
      </Modal>
      <Modal
        opened={noticeOpen}
        onClose={() => setNoticeOpen(false)}
        title={tab === 'announcements' ? t('新建公告') : t('新建通知')}
        centered
        size="lg"
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            saveNotice();
          }}
        >
          <Stack gap="lg">
            <TextInput
              label={t('标题')}
              required
              value={notice.title}
              onChange={(event) => setNotice({ ...notice, title: event.currentTarget.value })}
            />
            <Select
              label={t('接收范围')}
              data={[t('全体成员'), ...state.roles.map((item) => item.name)]}
              value={notice.audience}
              onChange={(audience) => setNotice({ ...notice, audience: audience ?? t('全体成员') })}
            />
            <Textarea
              label={t('内容')}
              required
              minRows={6}
              autosize
              value={notice.content}
              onChange={(event) => setNotice({ ...notice, content: event.currentTarget.value })}
            />
            <PreviewNotice>{t('内容只保存在当前浏览器，不会发送给真实成员。')}</PreviewNotice>
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setNoticeOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit">{t('保存预览')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>
    </>
  );
}
