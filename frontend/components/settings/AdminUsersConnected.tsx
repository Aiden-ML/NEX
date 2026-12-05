'use client';

import { useMemo, useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { useConfirmation } from '@/components/ui/useConfirmation';
import { ClientValidationError, describeBackendError } from '@/lib/backend';
import type { ConversationMember } from '@/lib/collaboration';
import {
  enterpriseAccessPath as base,
  enterpriseServiceKey,
  enterpriseServiceKinds,
  type EnterpriseRole,
  type EnterpriseService,
  type EnterpriseServiceRef,
  type MemberServiceOverride,
  type EnterpriseSource,
  type MemberAssignment,
  type MemberSourceOverride,
  type OverrideMode,
} from '@/lib/enterprise-access';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { MemberIdentity } from '../platform/MemberIdentity';
import { EnterpriseSourceChoices } from './EnterpriseSourceChoices';
import { OrganizationMembers } from './OrganizationMembers';

type Account = { id: string; username: string; role: 'admin' | 'member' };
const serviceLabels = {
  model: '模型服务',
  mcp: 'MCP 服务',
  subagent: 'Subagent 服务',
  search_engine: '搜索引擎服务',
};

/** Separate member, provisioning, job-rule and custom-access tasks over the same persisted ACLs. */
export function AdminUsersConnected({
  initialTab = 'members',
}: {
  initialTab?: 'members' | 'create' | 'roles' | 'custom';
}) {
  const t = useUiText();
  const language = useUiLanguage();
  const { api, session } = useBackend();
  const { confirm, dialog } = useConfirmation();
  const [tab, setTab] = useState(initialTab);
  const [query, setQuery] = useState('');
  const [member, setMember] = useState('');
  const [assignment, setAssignment] = useState('');
  const [editingRole, setEditingRole] = useState<EnterpriseRole | null>(null);
  const [roleName, setRoleName] = useState('');
  const [roleSources, setRoleSources] = useState<string[]>([]);
  const [roleServices, setRoleServices] = useState<EnterpriseServiceRef[]>([]);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  const [changes, setChanges] = useState<{ member: string; values: Record<string, OverrideMode> }>({
    member: '',
    values: {},
  });
  const [serviceChanges, setServiceChanges] = useState<{
    member: string;
    values: Record<string, MemberServiceOverride>;
  }>({ member: '', values: {} });
  const [savedServices, setSavedServices] = useState<{
    member: string;
    overrides: MemberServiceOverride[];
  }>();
  const admin = session?.role === 'admin';
  const inventory = useWorkspaceList<EnterpriseSource>(api, admin ? `${base}/sources` : null);
  const services = useBackendQuery<EnterpriseService[]>(admin ? `${base}/services` : null);
  const roles = useWorkspaceList<EnterpriseRole>(api, admin ? `${base}/roles` : null);
  // The API keys assignments by user_id; adapt it for the shared paginated list's stable IDs.
  const assignmentReader = useMemo(
    () =>
      api
        ? {
            get: async <T,>(path: string): Promise<T> => {
              const rows = await api.get<Omit<MemberAssignment, 'id'>[]>(path);
              return rows.map((row) => ({ ...row, id: row.user_id })) as T;
            },
          }
        : null,
    [api]
  );
  const assignments = useWorkspaceList<MemberAssignment>(
    assignmentReader,
    admin ? `${base}/members` : null
  );
  const accounts = useWorkspaceList<Account>(
    api,
    admin && session?.organization_slug ? '/v1/workspace/accounts' : null
  );
  const profiles = useBackendQuery<ConversationMember[]>(
    admin ? '/v1/workspace/member-profiles' : null
  );
  const overrides = useBackendQuery<MemberSourceOverride[]>(
    admin && member ? `${base}/members/${encodeURIComponent(member)}/overrides` : null
  );
  const serviceOverrides = useBackendQuery<MemberServiceOverride[]>(
    admin && member ? `${base}/members/${encodeURIComponent(member)}/service-overrides` : null
  );
  const members = accounts.items.length
    ? accounts.items
    : assignments.items.map((item) => ({
        id: item.user_id,
        username: item.user_id,
        role: 'member' as const,
      }));
  const memberName = members.find((item) => item.id === member)?.username;
  const sourceName = (id: string) =>
    inventory.items.find((source) => source.id === id)?.name || t('未加载的企业资源');
  const serviceName = (ref: EnterpriseServiceRef) =>
    services.data?.find((service) => enterpriseServiceKey(service) === enterpriseServiceKey(ref))
      ?.name || t('未加载的企业服务');
  const roleSummary = (role: EnterpriseRole) =>
    [...role.source_ids.map(sourceName), ...(role.service_refs ?? []).map(serviceName)].join(
      language === 'en' ? ', ' : '、'
    ) || t('无授权资源');
  const roleInventoryReady =
    !inventory.loading &&
    !inventory.error &&
    services.data !== undefined &&
    !services.loading &&
    !services.error;
  function selectMember(id: string) {
    setMember(id);
    setAssignment(assignments.items.find((item) => item.user_id === id)?.role_id ?? '');
    setChanges({ member: id, values: {} });
    setServiceChanges({ member: id, values: {} });
    setSavedServices(undefined);
    setFeedback(undefined);
  }
  async function perform(event: FormEvent | null, action: () => Promise<void>, message: string) {
    event?.preventDefault();
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      await action();
      setFeedback({ text: message });
    } catch (error) {
      setFeedback({ text: t(describeBackendError(error)), error: true });
    } finally {
      setBusy(false);
    }
  }
  const errors =
    accounts.error ||
    profiles.error ||
    roles.error ||
    assignments.error ||
    inventory.error ||
    services.error;
  const currentRole = roles.items.find((role) => role.id === assignment);
  const customChanges = changes.member === member ? changes.values : {};
  const customServiceChanges = serviceChanges.member === member ? serviceChanges.values : {};
  const currentServiceOverrides =
    savedServices?.member === member ? savedServices.overrides : serviceOverrides.data;
  const chooseMember = (
    <label>
      {t('选择成员')}{' '}
      <select
        aria-label={t('选择成员')}
        value={member}
        disabled={busy || accounts.loading || assignments.loading}
        onChange={(event) => selectMember(event.currentTarget.value)}
      >
        <option value="">{t('请选择成员')}</option>
        {members
          .filter((account) => account.role !== 'admin')
          .map((account) => (
            <option key={account.id} value={account.id}>
              {account.username}
            </option>
          ))}
      </select>
    </label>
  );
  if (!admin) {
    return <Alert color="red">{t('仅管理员可管理成员及权限。')}</Alert>;
  }
  return (
    <Stack gap="md">
      {dialog}
      <PageHeading
        title={t('用户管理')}
        description={t('先选成员，再分配岗位规则或调整单独授权。审批通过会立即授予使用权。')}
      />
      <AppSegments
        aria-label={t('用户管理分区')}
        value={tab}
        onChange={(value) => {
          setTab(value as typeof tab);
          setFeedback(undefined);
        }}
        data={[
          { value: 'members', label: t('成员管理') },
          { value: 'create', label: t('创建账号') },
          { value: 'roles', label: t('角色规则') },
          { value: 'custom', label: t('自定义授权') },
        ]}
      />
      {errors && (
        <Alert color="red" title={t('加载失败')}>
          {t(errors || '')}
        </Alert>
      )}
      {feedback && (
        <Alert
          color={feedback.error ? 'red' : 'teal'}
          title={feedback.error ? t('操作失败') : t('操作成功')}
        >
          {feedback.text}
        </Alert>
      )}
      {tab === 'members' && (
        <>
          <Input
            label={t('搜索成员')}
            placeholder={t('按账号、姓名或职位搜索')}
            value={query}
            onChange={(event) => setQuery(event.currentTarget.value)}
          />
          <DataTable
            records={members.filter((account) => {
              const profile = profiles.data?.find((item) => item.id === account.id);
              return [account.username, profile?.name, profile?.position].some((value) =>
                value?.toLocaleLowerCase().includes(query.toLocaleLowerCase())
              );
            })}
            noRecordsText={t('暂无成员。')}
            columns={[
              {
                accessor: 'username',
                title: t('成员'),
                render: (account) => (
                  <MemberIdentity
                    member={profiles.data?.find((profile) => profile.id === account.id) ?? account}
                  />
                ),
              },
              {
                accessor: 'role',
                title: t('身份'),
                render: (account) => (account.role === 'admin' ? t('管理员') : t('员工')),
              },
              {
                accessor: 'rule',
                title: t('岗位规则'),
                render: (account) => {
                  const roleId = assignments.items.find(
                    (item) => item.user_id === account.id
                  )?.role_id;
                  return roleId
                    ? roles.items.find((role) => role.id === roleId)?.name || t('角色名称尚未加载')
                    : t('未分配');
                },
              },
              {
                accessor: 'actions',
                title: t('操作'),
                render: (account) =>
                  account.role !== 'admin' && (
                    <Group>
                      <Button
                        variant="subtle"
                        disabled={busy}
                        onClick={() => selectMember(account.id)}
                      >
                        {t('调整 {name} 的岗位', { name: account.username })}
                      </Button>
                      <Button
                        variant="subtle"
                        disabled={busy}
                        onClick={() => {
                          selectMember(account.id);
                          setTab('custom');
                        }}
                      >
                        {t('自定义授权 {name}', { name: account.username })}
                      </Button>
                    </Group>
                  ),
              },
            ]}
          />
          {member && (
            <Paper withBorder p="md">
              <form
                onSubmit={(event) =>
                  void perform(
                    event,
                    async () => {
                      await api!.put(`${base}/members/${encodeURIComponent(member)}/role`, {
                        role_id: assignment || null,
                      });
                      assignments.reload();
                    },
                    t('成员岗位已更新，角色对应的企业访问权限已同步变化。')
                  )
                }
              >
                <Stack gap="sm">
                  <Text fw={600}>{t('调整 {name} 的岗位', { name: memberName ?? member })}</Text>
                  <label>
                    {t('岗位规则')}{' '}
                    <select
                      aria-label={t('岗位规则')}
                      value={assignment}
                      disabled={busy}
                      onChange={(event) => setAssignment(event.currentTarget.value)}
                    >
                      <option value="">{t('不分配岗位规则')}</option>
                      {assignment && !currentRole && (
                        <option value={assignment}>{t('当前角色名称尚未加载')}</option>
                      )}
                      {roles.items.map((role) => (
                        <option key={role.id} value={role.id}>
                          {role.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Text size="sm">
                    {currentRole ? roleSummary(currentRole) : t('选择岗位规则后应用。')}
                  </Text>
                  <Button
                    type="submit"
                    loading={busy}
                    disabled={assignments.loading || Boolean(assignments.error)}
                  >
                    {t('应用岗位规则')}
                  </Button>
                </Stack>
              </form>
            </Paper>
          )}
        </>
      )}
      {tab === 'create' &&
        (session?.organization_slug ? (
          <OrganizationMembers
            view="create"
            onSelectMember={selectMember}
            onCreated={(id) => {
              accounts.reload();
              selectMember(id);
            }}
          />
        ) : (
          <Alert>{t('当前部署使用外部身份管理，请在身份服务创建账号。')}</Alert>
        ))}
      {tab === 'roles' && (
        <>
          <Paper withBorder p="md">
            <form
              onSubmit={(event) =>
                void perform(
                  event,
                  async () => {
                    if (!roleInventoryReady) {
                      throw new ClientValidationError(
                        t('请等待企业服务和数据资源加载完成后保存。')
                      );
                    }
                    const fields = {
                      name: roleName,
                      source_ids: roleSources,
                      service_refs: roleServices,
                    };
                    if (editingRole) {
                      await api!.put(`${base}/roles/${editingRole.id}`, fields);
                    } else {
                      await api!.post(`${base}/roles`, fields);
                    }
                    setEditingRole(null);
                    setRoleName('');
                    setRoleSources([]);
                    setRoleServices([]);
                    roles.reload();
                  },
                  t('岗位规则已保存，已分配成员的访问范围随规则同步更新。')
                )
              }
            >
              <Stack gap="sm">
                <Text component="h2" fw={600}>
                  {editingRole ? t('修改岗位规则') : t('创建岗位规则')}
                </Text>
                <Input
                  label={t('角色名称')}
                  placeholder={t('例如：基层员工、工程师')}
                  value={roleName}
                  maxLength={100}
                  required
                  disabled={busy}
                  onChange={(event) => setRoleName(event.currentTarget.value)}
                />
                <EnterpriseSourceChoices
                  sources={inventory.items}
                  selected={roleSources}
                  disabled={busy || !roleInventoryReady}
                  onChange={setRoleSources}
                />
                <Text fw={600}>{t('企业服务权限')}</Text>
                {services.loading && <Text role="status">{t('正在读取企业服务权限…')}</Text>}
                {enterpriseServiceKinds.map((kind) => {
                  const rows = services.data?.filter((service) => service.kind === kind) ?? [];
                  return (
                    rows.length > 0 && (
                      <fieldset key={kind} disabled={busy || !roleInventoryReady}>
                        <legend>{t(serviceLabels[kind])}</legend>
                        <Stack gap="xs">
                          {rows.map((service) => {
                            const key = enterpriseServiceKey(service);
                            return (
                              <label key={key}>
                                <input
                                  type="checkbox"
                                  checked={roleServices.some(
                                    (ref) => enterpriseServiceKey(ref) === key
                                  )}
                                  onChange={(event) => {
                                    const checked = event.currentTarget.checked;
                                    setRoleServices((current) =>
                                      checked
                                        ? [...current, { kind: service.kind, id: service.id }]
                                        : current.filter((ref) => enterpriseServiceKey(ref) !== key)
                                    );
                                  }}
                                />{' '}
                                {service.name} {!service.enabled && t('（服务已停用）')}
                              </label>
                            );
                          })}
                        </Stack>
                      </fieldset>
                    )
                  );
                })}
                {services.data?.length === 0 && (
                  <Text c="dimmed">{t('暂无企业服务。个人服务不参与岗位授权。')}</Text>
                )}
                {!inventory.loading && !inventory.items.length && (
                  <Text c="dimmed">{t('暂无开放的企业资源，请先创建企业知识库或数据库。')}</Text>
                )}
                <Group>
                  <Button
                    type="submit"
                    loading={busy}
                    disabled={!roleName.trim() || !roleInventoryReady}
                  >
                    {editingRole ? t('保存角色修改') : t('创建角色')}
                  </Button>
                  {editingRole && (
                    <Button
                      variant="subtle"
                      disabled={busy}
                      onClick={() => {
                        setEditingRole(null);
                        setRoleName('');
                        setRoleSources([]);
                        setRoleServices([]);
                      }}
                    >
                      {t('取消编辑')}
                    </Button>
                  )}
                </Group>
              </Stack>
            </form>
          </Paper>
          <DataTable
            records={roles.items}
            noRecordsText={t('尚未创建岗位规则。')}
            columns={[
              { accessor: 'name', title: t('角色') },
              {
                accessor: 'resources',
                title: t('数据资源与服务权限'),
                render: roleSummary,
              },
              {
                accessor: 'actions',
                title: t('操作'),
                render: (role) => (
                  <Group>
                    <Button
                      variant="subtle"
                      disabled={busy}
                      onClick={() => {
                        setEditingRole(role);
                        setRoleName(role.name);
                        setRoleSources([...role.source_ids]);
                        setRoleServices([...(role.service_refs ?? [])]);
                      }}
                    >
                      {t('编辑 {name}', { name: role.name })}
                    </Button>
                    <Button
                      variant="subtle"
                      disabled={busy}
                      onClick={() =>
                        confirm(
                          t('删除角色「{name}」并解除对应成员分配？', { name: role.name }),
                          () =>
                            void perform(
                              null,
                              async () => {
                                await api!.delete(`${base}/roles/${role.id}`);
                                roles.reload();
                                assignments.reload();
                                if (editingRole?.id === role.id) {
                                  setEditingRole(null);
                                  setRoleName('');
                                  setRoleSources([]);
                                  setRoleServices([]);
                                }
                                if (assignment === role.id) {
                                  setAssignment('');
                                }
                              },
                              t('角色已删除，由该角色产生的访问权限已解除。')
                            )
                        )
                      }
                    >
                      {t('删除 {name}', { name: role.name })}
                    </Button>
                  </Group>
                ),
              },
            ]}
          />
        </>
      )}
      {tab === 'custom' && (
        <Paper withBorder p="md">
          <Stack gap="sm">
            {chooseMember}
            <Text size="sm" c="dimmed">
              {t(
                '单独允许或拒绝会覆盖岗位与已有审批产生的访问；恢复继承后按岗位及审批决定。资源所有权与单独分享的权限另行管理。'
              )}
            </Text>
            {overrides.error && <Alert color="red">{t(overrides.error)}</Alert>}
            {member && (
              <>
                <Text fw={600}>{t('数据资源权限')}</Text>
                {inventory.items.map((source) => (
                  <label key={source.id}>
                    {source.name}{' '}
                    <select
                      aria-label={t('{name} 的自定义权限', { name: source.name })}
                      disabled={busy || overrides.loading || Boolean(overrides.error)}
                      value={
                        customChanges[source.id] ??
                        overrides.data?.find((item) => item.source_id === source.id)?.mode ??
                        'inherit'
                      }
                      onChange={(event) => {
                        const mode = event.currentTarget.value as OverrideMode;
                        setChanges((current) => ({
                          member,
                          values: {
                            ...(current.member === member ? current.values : {}),
                            [source.id]: mode,
                          },
                        }));
                      }}
                    >
                      <option value="inherit">{t('继承岗位及审批')}</option>
                      <option value="allow">{t('单独允许只读')}</option>
                      <option value="deny">{t('拒绝岗位及审批访问')}</option>
                    </select>
                  </label>
                ))}
                <Button
                  disabled={
                    busy ||
                    overrides.loading ||
                    Boolean(overrides.error) ||
                    Object.keys(customChanges).length === 0
                  }
                  onClick={() =>
                    void perform(
                      null,
                      async () => {
                        await api!.put(`${base}/members/${encodeURIComponent(member)}/overrides`, {
                          changes: Object.entries(customChanges).map(([source_id, mode]) => ({
                            source_id,
                            mode,
                          })),
                        });
                        setChanges({ member, values: {} });
                        overrides.reload();
                      },
                      t('成员自定义权限已保存并立即生效。')
                    )
                  }
                >
                  {t('保存自定义授权')}
                </Button>
                <Text fw={600}>{t('企业服务权限')}</Text>
                <Text size="sm" c="dimmed">
                  {t(
                    '服务拒绝优先于单独允许、岗位规则和已有下发。继承后沿用岗位与已有下发；停用服务仍不可调用。'
                  )}
                </Text>
                {(services.loading || serviceOverrides.loading) && (
                  <Text role="status">{t('正在读取企业服务权限…')}</Text>
                )}
                {serviceOverrides.error && <Alert color="red">{t(serviceOverrides.error)}</Alert>}
                {enterpriseServiceKinds.map((kind) => {
                  const rows = services.data?.filter((service) => service.kind === kind) ?? [];
                  return (
                    rows.length > 0 && (
                      <fieldset
                        key={kind}
                        disabled={
                          busy ||
                          services.loading ||
                          services.data === undefined ||
                          Boolean(services.error) ||
                          serviceOverrides.loading ||
                          serviceOverrides.data === undefined ||
                          Boolean(serviceOverrides.error)
                        }
                      >
                        <legend>{t(serviceLabels[kind])}</legend>
                        <Stack gap="xs">
                          {rows.map((service) => {
                            const key = enterpriseServiceKey(service);
                            const mode =
                              customServiceChanges[key]?.mode ??
                              currentServiceOverrides?.find(
                                (ref) => enterpriseServiceKey(ref) === key
                              )?.mode ??
                              'inherit';
                            return (
                              <label key={key}>
                                {service.name} {!service.enabled && t('（服务已停用）')}{' '}
                                <select
                                  aria-label={t('{name} 的服务权限', { name: service.name })}
                                  value={mode}
                                  onChange={(event) => {
                                    const mode = event.currentTarget.value as OverrideMode;
                                    setServiceChanges((current) => ({
                                      member,
                                      values: {
                                        ...(current.member === member ? current.values : {}),
                                        [key]: { kind: service.kind, id: service.id, mode },
                                      },
                                    }));
                                  }}
                                >
                                  <option value="inherit">{t('继承岗位及已有下发')}</option>
                                  <option value="allow">{t('单独允许调用')}</option>
                                  <option value="deny">{t('拒绝调用服务')}</option>
                                </select>
                              </label>
                            );
                          })}
                        </Stack>
                      </fieldset>
                    )
                  );
                })}
                {services.data?.length === 0 && (
                  <Text c="dimmed">{t('暂无企业服务。个人服务不参与岗位授权。')}</Text>
                )}
                <Button
                  disabled={
                    busy ||
                    services.loading ||
                    services.data === undefined ||
                    Boolean(services.error) ||
                    serviceOverrides.loading ||
                    serviceOverrides.data === undefined ||
                    Boolean(serviceOverrides.error) ||
                    Object.keys(customServiceChanges).length === 0
                  }
                  onClick={() =>
                    void perform(
                      null,
                      async () => {
                        const saved = await api!.put<MemberServiceOverride[]>(
                          `${base}/members/${encodeURIComponent(member)}/service-overrides`,
                          { overrides: Object.values(customServiceChanges) }
                        );
                        setSavedServices({ member, overrides: saved });
                        setServiceChanges({ member, values: {} });
                        serviceOverrides.reload();
                      },
                      t('成员服务授权已保存并立即生效。')
                    )
                  }
                >
                  {t('保存服务授权')}
                </Button>
              </>
            )}
          </Stack>
        </Paper>
      )}
      {accounts.hasMore && (tab === 'members' || tab === 'custom') && (
        <Button variant="outline" onClick={accounts.loadMore} disabled={accounts.loading}>
          {t('更多成员')}
        </Button>
      )}
      {assignments.hasMore && tab === 'members' && (
        <Button variant="outline" onClick={assignments.loadMore} disabled={assignments.loading}>
          {t('更多成员岗位')}
        </Button>
      )}
      {roles.hasMore && (tab === 'members' || tab === 'roles') && (
        <Button variant="outline" onClick={roles.loadMore} disabled={roles.loading}>
          {t('更多角色')}
        </Button>
      )}
      {inventory.hasMore && (tab === 'roles' || tab === 'custom') && (
        <Button variant="outline" onClick={inventory.loadMore} disabled={inventory.loading}>
          {t('更多企业资源')}
        </Button>
      )}
    </Stack>
  );
}
