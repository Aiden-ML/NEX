'use client';

import { useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Avatar, Paper } from '@/components/ui/AppSurface';
import { useConfirmation } from '@/components/ui/useConfirmation';
import { describeBackendError } from '@/lib/backend';
import type { ConversationMember } from '@/lib/collaboration';
import type { DataAccessRole } from '@/lib/data-catalog';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';

type Permissions = {
  policy: { owner_id: string; inherit_from_source: boolean };
  grants: { user_id: string; role: DataAccessRole }[];
  audit: {
    id: string;
    action: string;
    actor_id: string;
    subject_id: string | null;
    created_at: string;
  }[];
};
const roleLabels = { reader: '只读', editor: '编辑', manager: '管理授权' };
const auditLabels: Record<string, string> = {
  created: '创建策略',
  grant: '授权',
  revoke: '撤权',
  inheritance: '修改继承',
  bootstrap: '初始化策略',
};

/** Inspect, change, and verify persisted direct grants and document inheritance. */
export function ResourceGrants({
  resourceId,
  name,
  resourceType,
  onClose,
}: {
  resourceId: string;
  name: string;
  resourceType: 'sources' | 'documents';
  onClose: () => void;
}) {
  const t = useUiText();
  const language = useUiLanguage();
  const { api } = useBackend();
  const { confirm, dialog } = useConfirmation();
  const path = `/v1/data/${resourceType}/${encodeURIComponent(resourceId)}/permissions`;
  const result = useBackendQuery<Permissions>(path);
  const profiles = useBackendQuery<ConversationMember[]>('/v1/workspace/member-profiles');
  const [member, setMember] = useState('');
  const [role, setRole] = useState<DataAccessRole>('reader');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ error: boolean; text: string }>();
  const selectedMember = profiles.data?.find((profile) => profile.id === member);
  const memberLabel = (id: string) => {
    const profile = profiles.data?.find((item) => item.id === id);
    return profile ? `${profile.name || profile.username} · @${profile.username}` : id;
  };

  async function update(action: () => Promise<void>, text: string) {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setMessage(undefined);
    try {
      await action();
      result.reload();
      setMessage({ error: false, text });
    } catch (error) {
      setMessage({ error: true, text: describeBackendError(error) });
    } finally {
      setBusy(false);
    }
  }
  const memberPath = (user: string) => `${path}/${encodeURIComponent(user)}`;
  function save(event: FormEvent) {
    event.preventDefault();
    if (!selectedMember) {
      return;
    }
    void update(() => api!.put<void>(memberPath(member.trim()), { role }), t('成员权限已保存。'));
  }
  function revoke(user: string) {
    confirm(t('撤销「{value0}」的直接授权？', { value0: memberLabel(user) }), () => {
      void update(() => api!.delete(memberPath(user)), t('直接授权已撤销。'));
    });
  }

  return (
    <Paper withBorder p="md">
      {dialog}
      <Stack gap="sm">
        <Group justify="space-between">
          <Text fw={600}>
            {name}
            {t('· 成员直接授权')}
          </Text>
          <Button variant="subtle" onClick={onClose}>
            {t('关闭授权')}
          </Button>
        </Group>
        {result.loading && <Text role="status">{t('正在读取权限…')}</Text>}
        {result.error && (
          <Alert title={t('权限读取失败')} color="red">
            {t(result.error)}
          </Alert>
        )}
        {message && (
          <Alert
            title={message.error ? t('操作失败') : t('操作成功')}
            color={message.error ? 'red' : 'teal'}
          >
            {message.text}
          </Alert>
        )}
        {result.data && (
          <>
            <Text size="sm">
              {t('所有者 ·')}
              {memberLabel(result.data.policy.owner_id)}
            </Text>
            <Text size="xs" c="dimmed">
              {t(
                '此处只管理直接授权。撤销直接授权后，角色规则、审批或文档继承授予的权限仍可能有效；如需禁止成员访问，请到用户管理的自定义授权核对。'
              )}
            </Text>
            {resourceType === 'documents' && (
              <Group>
                <Text size="sm">
                  {result.data.policy.inherit_from_source
                    ? t('已继承数据源权限')
                    : t('仅使用文档权限')}
                </Text>
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => {
                    const inherit = !result.data!.policy.inherit_from_source;
                    confirm(
                      inherit
                        ? t('开启继承后，数据源授权将适用于本文档。确认开启？')
                        : t('关闭继承后，仅有数据源权限的成员将失去文档访问权。确认关闭？'),
                      () => {
                        void update(
                          () => api!.patch<void>(path, { inherit_from_source: inherit }),
                          t('文档继承策略已保存。')
                        );
                      }
                    );
                  }}
                >
                  {result.data.policy.inherit_from_source ? t('关闭权限继承') : t('开启权限继承')}
                </Button>
              </Group>
            )}
            {result.data.grants.map((grant) => (
              <Group key={grant.user_id} justify="space-between">
                <Text size="sm">
                  {memberLabel(grant.user_id)} · {t(roleLabels[grant.role])}
                </Text>
                <Button variant="subtle" disabled={busy} onClick={() => revoke(grant.user_id)}>
                  {t('撤销')}
                  {memberLabel(grant.user_id)}
                  {t('的直接授权')}
                </Button>
              </Group>
            ))}
            {!result.data.grants.length && (
              <Text size="sm" c="dimmed">
                {t('暂无直接授权。')}
              </Text>
            )}
            <form onSubmit={save}>
              <Group align="end">
                <label>
                  {t('授权成员')}{' '}
                  <select
                    required
                    value={member}
                    disabled={busy || profiles.loading || !!profiles.error}
                    onChange={(event) => setMember(event.target.value)}
                  >
                    <option value="">{t('选择组织成员')}</option>
                    {(profiles.data ?? [])
                      .filter((profile) => profile.id !== result.data!.policy.owner_id)
                      .map((profile) => (
                        <option key={profile.id} value={profile.id}>
                          {memberLabel(profile.id)}
                          {profile.position ? ` · ${profile.position}` : ''}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  {t('资源权限')}{' '}
                  <select
                    value={role}
                    onChange={(event) => setRole(event.target.value as DataAccessRole)}
                  >
                    {Object.entries(roleLabels).map(([value, label]) => (
                      <option key={value} value={value}>
                        {t(label)}
                      </option>
                    ))}
                  </select>
                </label>
                <Button type="submit" loading={busy} disabled={!selectedMember}>
                  {t('保存成员权限')}
                </Button>
              </Group>
            </form>
            {profiles.error && (
              <Alert color="red">
                {t(profiles.error)}
                <Button variant="subtle" onClick={profiles.reload}>
                  {t('重试成员加载')}
                </Button>
              </Alert>
            )}
            {selectedMember && (
              <Group align="flex-start">
                <Avatar src={selectedMember.avatar} size={36}>
                  {(selectedMember.name || selectedMember.username).slice(0, 1)}
                </Avatar>
                <Stack gap={3}>
                  <Text size="sm">{memberLabel(selectedMember.id)}</Text>
                  <Text size="xs" c="dimmed">
                    {selectedMember.position || t('未填写职位')}
                  </Text>
                  <Text size="xs">{selectedMember.bio || t('未填写个人简介')}</Text>
                </Stack>
              </Group>
            )}
            {!!result.data.audit.length && (
              <details>
                <summary>{t('最近权限变更')}</summary>
                {result.data.audit.map((event) => (
                  <Text key={event.id} size="sm">
                    {new Date(event.created_at).toLocaleString(language)} ·{' '}
                    {t(auditLabels[event.action] ?? event.action)} · {memberLabel(event.actor_id)}
                    {event.subject_id ? ` → ${memberLabel(event.subject_id)}` : ''}
                  </Text>
                ))}
              </details>
            )}
          </>
        )}
      </Stack>
    </Paper>
  );
}
