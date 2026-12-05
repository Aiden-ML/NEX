'use client';

import { useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { accountNamePattern, describeBackendError } from '@/lib/backend';
import { useUiText } from '@/lib/ui-text';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import { useBackend } from '../platform/BackendProvider';

const accountsPath = '/v1/workspace/accounts';
type Account = { id: string; username: string; role: 'admin' | 'member' };

/** Provision and list login accounts for the administrator's current organization. */
export function OrganizationMembers({
  onSelectMember,
  view = 'all',
  onCreated,
}: {
  onSelectMember: (id: string) => void;
  view?: 'all' | 'create' | 'list';
  onCreated?: (id: string) => void;
}) {
  const t = useUiText();
  const { api, session } = useBackend();
  const accounts = useWorkspaceList<Account>(api, view === 'create' ? null : accountsPath);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [created, setCreated] = useState('');

  async function createMember(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!api || busy) {
      return;
    }
    const form = event.currentTarget;
    const fields = new FormData(form);
    setBusy(true);
    setError('');
    setCreated('');
    try {
      const account = await api.post<Account>(accountsPath, {
        username: fields.get('username'),
        password: fields.get('password'),
      });
      form.reset();
      accounts.reload();
      setCreated(account.username);
      onCreated?.(account.id);
    } catch (failure) {
      setError(
        t(
          describeBackendError(failure, {
            409: '该账号名已在本组织使用。',
            422: '请检查账号格式与初始密码长度。',
          })
        )
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <Paper withBorder p="md">
      <Stack gap="md">
        <div>
          <Text component="h2" fw={600}>
            {t('组织账号')}
          </Text>
          <Text size="sm" c="dimmed">
            {t('组织代码 {code}。将组织代码、账号和初始密码交给成员登录。', {
              code: session?.organization_slug ?? '',
            })}
          </Text>
        </div>
        {view !== 'list' && (
          <form onSubmit={(event) => void createMember(event)}>
            <Stack gap="sm">
              <Input
                label={t('成员账号')}
                name="username"
                autoCapitalize="none"
                spellCheck={false}
                pattern={accountNamePattern}
                maxLength={100}
                required
                disabled={busy}
              />
              <Input
                label={t('初始密码')}
                name="password"
                type="password"
                autoComplete="new-password"
                description={t('至少 12 个字符。')}
                minLength={12}
                maxLength={128}
                required
                disabled={busy}
              />
              <Group>
                <Button type="submit" loading={busy}>
                  {t('创建成员账号')}
                </Button>
              </Group>
            </Stack>
          </form>
        )}
        {error && (
          <Alert color="red" title={t('创建失败')}>
            {error}
          </Alert>
        )}
        {created && (
          <Alert color="teal" title={t('成员已创建')}>
            {t('{name} 可以登录工作台。', { name: created })}
          </Alert>
        )}
        {accounts.error && (
          <Alert color="red" title={t('账号加载失败')}>
            {t(accounts.error)}{' '}
            <Button variant="subtle" onClick={accounts.retry}>
              {t('重试')}
            </Button>
          </Alert>
        )}
        {accounts.items.map((account) => (
          <Group key={account.id} justify="space-between">
            <Text>
              {account.username} · {account.role === 'admin' ? t('管理员') : t('成员')}
            </Text>
            {account.role === 'member' && (
              <Button variant="subtle" onClick={() => onSelectMember(account.id)}>
                {t('分配资源角色')}
              </Button>
            )}
          </Group>
        ))}
        {accounts.hasMore && (
          <Button variant="outline" onClick={accounts.loadMore} disabled={accounts.loading}>
            {t('加载更多账号')}
          </Button>
        )}
      </Stack>
    </Paper>
  );
}
