'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { NativeSelect, NumberInput } from '@/components/ui/AppInputs';
import { Group, Stack } from '@/components/ui/AppLayout';
import { Alert } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import type { ConversationMember } from '@/lib/collaboration';
import { modelsPath, type ModelSelection } from '@/lib/models';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import {
  mcpPath,
  subagentsPath,
  type ConnectedMcp,
  type ConnectedSubagent,
} from '@/lib/workspace-tools';
import { useBackend } from '../platform/BackendProvider';
import { MemberIdentity } from '../platform/MemberIdentity';

type Props = {
  kind: 'mcp' | 'subagent';
  record?: ConnectedMcp | ConnectedSubagent;
  onSaved: () => void;
  onClose: () => void;
};

/** Edit a server definition; failed saves retain the draft and readonly grants cannot mutate it. */
export function ConnectedToolEditor({ kind, record, onSaved, onClose }: Props) {
  const t = useUiText();
  const { api, session } = useBackend();
  const models = useBackendQuery<ModelSelection>(`${modelsPath}/selection`);
  const members = useWorkspaceList<{ id: string; username: string }>(
    api,
    session?.role === 'admin' ? '/v1/workspace/accounts' : null
  );
  const profiles = useBackendQuery<ConversationMember[]>(
    session?.role === 'admin' ? '/v1/workspace/member-profiles' : null
  );
  const agent = record && 'role_key' in record ? record : undefined;
  const [name, setName] = useState(record?.name ?? '');
  const [role, setRole] = useState(agent?.role_key ?? '');
  const [description, setDescription] = useState(record?.description ?? '');
  const [instructions, setInstructions] = useState(agent?.instructions ?? '');
  const [model, setModel] = useState(agent?.model_connection_id ?? '');
  const [timeout, setTimeout] = useState(agent?.timeout_seconds ?? 120);
  const [document, setDocument] = useState(
    record && 'document' in record
      ? (record.document ?? '')
      : '{\n  "mcpServers": {\n    "my-service": {\n      "transport": "http",\n      "url": "http://localhost:8080/mcp",\n      "allow_tools": []\n    }\n  }\n}'
  );
  const [scope, setScope] = useState(record?.scope ?? 'personal');
  const [enabled, setEnabled] = useState(record?.enabled ?? true);
  const [recipients, setRecipients] = useState(record?.recipients ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const readonly = Boolean(record && !record.can_manage);
  const title =
    kind === 'mcp'
      ? record
        ? t('MCP 配置')
        : t('导入 MCP 配置')
      : record
        ? t('Subagent 配置')
        : t('创建 Subagent');

  async function save() {
    if (!api || busy || readonly) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      const common = { scope, enabled, recipients: scope === 'enterprise' ? recipients : [] };
      const fields =
        kind === 'mcp'
          ? { ...common, document }
          : {
              ...common,
              name,
              role_key: role,
              description,
              instructions,
              model_connection_id: model || null,
              timeout_seconds: timeout,
            };
      const path = kind === 'mcp' ? mcpPath : subagentsPath;
      if (record) {
        await api.put(`${path}/${record.id}`, { ...fields, revision: record.revision });
      } else {
        await api.post(kind === 'mcp' ? `${path}/import` : path, fields);
      }
      onSaved();
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Stack component="section" gap="md" aria-label={title}>
      <Group justify="space-between">
        <h2>{title}</h2>
        <Button variant="default" onClick={onClose}>
          {t('返回工具')}
        </Button>
      </Group>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <Stack gap="md">
          {kind === 'mcp' ? (
            <Textarea
              label={t('MCP 配置 JSON')}
              description={t('保存后连接以发现工具。用 read_only_tools 填写已确认只读的工具名。')}
              minRows={12}
              value={document}
              readOnly={readonly}
              onChange={(event) => setDocument(event.currentTarget.value)}
              required
            />
          ) : (
            <>
              <Input
                label={t('角色名称')}
                value={name}
                readOnly={readonly}
                onChange={(event) => setName(event.currentTarget.value)}
                required
                maxLength={100}
              />
              <Input
                label={t('角色标识')}
                description={t('英文小写字母、数字和连字符，例如 expense-reviewer。')}
                value={role}
                readOnly={readonly}
                onChange={(event) => setRole(event.currentTarget.value)}
                required
                maxLength={48}
                pattern="[a-z][a-z0-9-]{0,47}"
              />
              <Textarea
                label={t('职责描述')}
                value={description}
                readOnly={readonly}
                onChange={(event) => setDescription(event.currentTarget.value)}
                required
                maxLength={1000}
              />
              <Textarea
                label={t('角色指令')}
                minRows={7}
                value={instructions}
                readOnly={readonly}
                onChange={(event) => setInstructions(event.currentTarget.value)}
                required
                maxLength={12000}
              />
              <NativeSelect
                label={t('Subagent 模型')}
                value={model}
                disabled={readonly}
                onChange={(value) => setModel(value ?? '')}
                data={[
                  { value: '', label: t('使用调用者的默认模型') },
                  ...(models.data?.models ?? []).map((item) => ({
                    value: item.id,
                    label: item.name,
                  })),
                ]}
              />
              <NumberInput
                label={t('执行超时（秒）')}
                value={timeout}
                min={10}
                max={180}
                disabled={readonly}
                onChange={(value) => setTimeout(Number(value))}
              />
            </>
          )}
          {session?.role === 'admin' && (
            <NativeSelect
              label={t('工具归属')}
              value={scope}
              disabled={Boolean(record)}
              onChange={(value) => setScope((value ?? 'personal') as typeof scope)}
              data={[
                { value: 'personal', label: t('个人') },
                { value: 'enterprise', label: t('企业') },
              ]}
            />
          )}
          <label>
            <input
              type="checkbox"
              checked={enabled}
              disabled={readonly}
              onChange={(event) => setEnabled(event.currentTarget.checked)}
            />{' '}
            {t('启用工具')}
          </label>
          {scope === 'enterprise' && session?.role === 'admin' && (
            <fieldset>
              <legend>{t('下发给成员')}</legend>
              {members.error && <Alert color="red">{t(members.error)}</Alert>}
              {profiles.error && <Alert color="red">{t(profiles.error)}</Alert>}
              {members.items.map((member) => (
                <label key={member.id} style={{ display: 'block' }}>
                  <input
                    type="checkbox"
                    checked={recipients.includes(member.id)}
                    disabled={readonly}
                    onChange={(event) =>
                      setRecipients((current) =>
                        event.target.checked
                          ? [...current, member.id]
                          : current.filter((id) => id !== member.id)
                      )
                    }
                  />{' '}
                  <MemberIdentity
                    member={
                      profiles.data?.find((profile) => profile.id === member.id) ?? {
                        ...member,
                        role: 'member',
                      }
                    }
                  />
                </label>
              ))}
            </fieldset>
          )}
          {error && (
            <Alert color="red" title={t('保存失败')}>
              {t(error)}
            </Alert>
          )}
          {!readonly && (
            <Button type="submit" disabled={busy}>
              {busy ? t('正在保存…') : t('保存工具')}
            </Button>
          )}
        </Stack>
      </form>
    </Stack>
  );
}
