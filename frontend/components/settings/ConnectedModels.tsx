'use client';

import { useState } from 'react';
import Link from 'next/link';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { ClientValidationError, describeBackendError } from '@/lib/backend';
import type { ConversationMember } from '@/lib/collaboration';
import {
  modelsPath,
  type ModelRequest,
  type ModelSelection,
  type WorkspaceModel,
} from '@/lib/models';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { MemberIdentity } from '../platform/MemberIdentity';

type Draft = WorkspaceModel & { api_key: string; extra: string };
type Member = { id: string; username: string; role: string };

/** Configure API models on the server, test real upstream responses and approve actual model use. */
export function ConnectedModels({ enterprise = false }: { enterprise?: boolean }) {
  const t = useUiText();
  const { api, session } = useBackend();
  const catalog = useBackendQuery<WorkspaceModel[]>(modelsPath);
  const selection = useBackendQuery<ModelSelection>(`${modelsPath}/selection`);
  const policy = useBackendQuery<{ allow_personal_models: boolean }>(`${modelsPath}/policy`);
  const requests = useBackendQuery<ModelRequest[]>(`${modelsPath}/requests`);
  const members = useWorkspaceList<Member>(
    api,
    session?.role === 'admin' ? '/v1/workspace/accounts' : null
  );
  const profiles = useBackendQuery<ConversationMember[]>(
    session?.role === 'admin' ? '/v1/workspace/member-profiles' : null
  );
  const [tab, setTab] = useState('models');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  const [busy, setBusy] = useState(false);
  const [requestModel, setRequestModel] = useState<WorkspaceModel | null>(null);
  const [reason, setReason] = useState('');
  const [decision, setDecision] = useState<{ request: ModelRequest; approved: boolean } | null>(
    null
  );
  const [note, setNote] = useState('');
  const [discovered, setDiscovered] = useState<string[]>([]);
  const admin = session?.role === 'admin';
  const mayCreate = admin || (!enterprise && policy.data?.allow_personal_models);
  async function perform(action: () => Promise<string>) {
    if (busy || !api) {
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      setFeedback({ text: await action() });
    } catch (error) {
      setFeedback({ text: t(describeBackendError(error)), error: true });
    } finally {
      catalog.reload();
      selection.reload();
      requests.reload();
      setBusy(false);
    }
  }
  function edit(model?: WorkspaceModel) {
    setDraft(
      model
        ? {
            ...model,
            recipients: [...model.recipients],
            api_key: '',
            extra: JSON.stringify(model.extra_body ?? {}, null, 2),
          }
        : {
            id: '',
            name: '',
            model: '',
            base_url: '',
            scope: enterprise ? 'enterprise' : 'personal',
            enabled: true,
            recipients: [],
            revision: 0,
            can_manage: true,
            can_use: false,
            test_result: null,
            max_tokens: 4096,
            api_key: '',
            extra: '{}',
          }
    );
    setDiscovered([]);
    setFeedback(undefined);
  }
  function save() {
    if (!draft) {
      return;
    }
    void perform(async () => {
      let extra: unknown;
      try {
        extra = JSON.parse(draft.extra);
      } catch {
        throw new ClientValidationError(t('附加参数必须为 JSON 对象。'));
      }
      if (!extra || typeof extra !== 'object' || Array.isArray(extra)) {
        throw new ClientValidationError(t('附加参数必须为 JSON 对象。'));
      }
      const fields = {
        name: draft.name,
        model: draft.model,
        base_url: draft.base_url,
        api_key: draft.api_key || null,
        scope: draft.scope,
        enabled: draft.enabled,
        recipients: draft.scope === 'enterprise' ? draft.recipients : [],
        max_tokens: draft.max_tokens,
        extra_body: extra,
      };
      if (draft.id) {
        await api!.put(`${modelsPath}/${draft.id}`, { ...fields, revision: draft.revision });
      } else {
        await api!.post(modelsPath, fields);
      }
      setDraft(null);
      return t('模型配置已保存到服务器。连接状态以真实测试或对话结果为准。');
    });
  }
  const records = (catalog.data ?? []).filter(
    (model) => !enterprise || model.scope === 'enterprise'
  );
  const loadError = catalog.error || selection.error || policy.error || requests.error;
  return (
    <Stack>
      <PageHeading
        title={enterprise ? t('企业模型服务') : t('模型与服务')}
        description={
          enterprise
            ? t('配置企业模型，按成员下发或审批使用申请。')
            : t('管理个人模型，选择默认模型并申请企业服务。')
        }
        action={
          mayCreate && (
            <Button disabled={busy} onClick={() => edit()}>
              {t('添加模型')}
            </Button>
          )
        }
      />
      <Group justify="space-between">
        <AppSegments
          value={tab}
          onChange={setTab}
          data={[
            { value: 'models', label: t('模型') },
            { value: 'requests', label: enterprise ? t('服务审批') : t('我的申请') },
          ]}
        />
        <Button
          variant="subtle"
          onClick={() => {
            catalog.reload();
            selection.reload();
            requests.reload();
            policy.reload();
          }}
        >
          {t('刷新')}
        </Button>
      </Group>
      {(feedback || loadError) && (
        <Alert
          title={feedback?.error || loadError ? t('操作失败') : t('操作结果')}
          color={feedback?.error || loadError ? 'red' : 'teal'}
        >
          {t(feedback?.text || loadError || '')}
        </Alert>
      )}
      {enterprise && admin && (
        <label>
          <input
            type="checkbox"
            checked={policy.data?.allow_personal_models ?? false}
            disabled={busy || !policy.data}
            onChange={(event) => {
              const enabled = event.currentTarget.checked;
              void perform(async () => {
                await api!.put(`${modelsPath}/policy`, { allow_personal_models: enabled });
                policy.reload();
                return t('员工个人模型接入规则已保存。');
              });
            }}
          />{' '}
          {t('允许员工添加个人 API 模型')}
        </label>
      )}
      {selection.data?.unavailable_default && (
        <Alert color="orange">{t('原默认模型已停用或授权已变更，请重新选择模型。')}</Alert>
      )}
      {tab === 'models' ? (
        <>
          <DataTable
            records={records}
            noRecordsText={t('暂无模型，请添加配置或向管理员申请。')}
            columns={[
              {
                accessor: 'name',
                title: t('模型'),
                render: (model) => (
                  <Stack gap={4}>
                    <Text fw={600}>{model.name}</Text>
                    <Text size="xs" c="dimmed">
                      {model.model}
                    </Text>
                  </Stack>
                ),
              },
              {
                accessor: 'scope',
                title: t('归属'),
                render: (model) =>
                  model.scope === 'personal'
                    ? t('个人')
                    : model.scope === 'deployment'
                      ? t('部署')
                      : t('企业'),
              },
              {
                accessor: 'status',
                title: t('状态'),
                render: (model) =>
                  !model.enabled
                    ? t('已停用')
                    : model.test_result?.status === 'success'
                      ? t('连接测试通过')
                      : model.test_result?.status === 'failed'
                        ? t('连接测试失败')
                        : t('尚未测试'),
              },
              {
                accessor: 'access',
                title: t('使用权'),
                render: (model) =>
                  model.can_use
                    ? selection.data?.selected_id === model.id
                      ? t('当前默认')
                      : t('可使用')
                    : t('未授权'),
              },
              {
                accessor: 'actions',
                title: t('操作'),
                render: (model) => (
                  <Group gap="xs">
                    {model.can_manage && (
                      <>
                        <Button variant="subtle" disabled={busy} onClick={() => edit(model)}>
                          {t('配置')} {model.name}
                        </Button>
                        <Button
                          variant="outline"
                          disabled={busy}
                          onClick={() =>
                            void perform(async () => {
                              const result = await api!.post<{
                                connected: boolean;
                                latency_ms: number;
                              }>(`${modelsPath}/${model.id}/test`, {});
                              if (!result.connected) {
                                throw new ClientValidationError(t('供应商没有返回有效模型响应。'));
                              }
                              return t('真实连接测试通过，耗时 {latency} ms。', {
                                latency: result.latency_ms,
                              });
                            })
                          }
                        >
                          {t('测试连接')} {model.name}
                        </Button>
                        <Button
                          variant="subtle"
                          disabled={busy}
                          onClick={() =>
                            void perform(async () => {
                              const result = await api!.post<{ models: string[] }>(
                                `${modelsPath}/${model.id}/discover`,
                                {}
                              );
                              edit(model);
                              setDiscovered(result.models);
                              return t('供应商实际返回 {count} 个模型。', {
                                count: result.models.length,
                              });
                            })
                          }
                        >
                          {t('获取模型')} {model.name}
                        </Button>
                      </>
                    )}
                    {model.can_use && (
                      <Button
                        variant="subtle"
                        disabled={busy || selection.data?.selected_id === model.id}
                        onClick={() =>
                          void perform(async () => {
                            await api!.put(`${modelsPath}/selection`, { model_id: model.id });
                            return t('默认模型已保存。');
                          })
                        }
                      >
                        {t('设为默认')} {model.name}
                      </Button>
                    )}
                    {model.scope === 'enterprise' && model.enabled && !model.can_use && (
                      <Button
                        disabled={busy}
                        onClick={() => {
                          setRequestModel(model);
                          setReason('');
                        }}
                      >
                        {t('申请使用')} {model.name}
                      </Button>
                    )}
                  </Group>
                ),
              },
            ]}
          />
          {draft && (
            <Paper withBorder p="md">
              <Stack>
                <Group justify="space-between">
                  <Text component="h2" fw={600}>
                    {draft.id ? t('配置模型') : t('添加模型')}
                  </Text>
                  <Button variant="subtle" disabled={busy} onClick={() => setDraft(null)}>
                    {t('关闭模型配置')}
                  </Button>
                </Group>
                <Input
                  label={t('显示名称')}
                  value={draft.name}
                  maxLength={100}
                  disabled={busy}
                  onChange={(event) => setDraft({ ...draft, name: event.currentTarget.value })}
                />
                <Input
                  label={t('API 基础地址')}
                  description={t('兼容 Chat Completions 的服务地址，例如 https://example.com/v1。')}
                  value={draft.base_url ?? ''}
                  maxLength={500}
                  disabled={busy}
                  onChange={(event) => setDraft({ ...draft, base_url: event.currentTarget.value })}
                />
                <Input
                  label={t('模型标识')}
                  value={draft.model}
                  maxLength={200}
                  disabled={busy}
                  onChange={(event) => setDraft({ ...draft, model: event.currentTarget.value })}
                />
                {discovered.length > 0 && (
                  <label>
                    {t('供应商返回模型')}{' '}
                    <select
                      aria-label={t('供应商返回模型')}
                      value=""
                      onChange={(event) => setDraft({ ...draft, model: event.currentTarget.value })}
                    >
                      <option value="">{t('选择模型标识')}</option>
                      {discovered.map((id) => (
                        <option key={id} value={id}>
                          {id}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <Input
                  label={t('API 密钥')}
                  type="password"
                  autoComplete="new-password"
                  value={draft.api_key}
                  maxLength={4096}
                  disabled={busy}
                  description={
                    draft.has_api_key
                      ? t('已保存；留空保留原密钥。')
                      : t('仅发送到服务器，不保存在浏览器。')
                  }
                  onChange={(event) => setDraft({ ...draft, api_key: event.currentTarget.value })}
                />
                <Input
                  label={t('最大输出 Token')}
                  type="number"
                  min={128}
                  max={32768}
                  value={draft.max_tokens ?? 4096}
                  disabled={busy}
                  onChange={(event) =>
                    setDraft({ ...draft, max_tokens: Number(event.currentTarget.value) })
                  }
                />
                <Textarea
                  label={t('附加参数 JSON')}
                  description={t('可填写供应商需要的思考模式等参数。')}
                  value={draft.extra}
                  disabled={busy}
                  onChange={(event) => setDraft({ ...draft, extra: event.currentTarget.value })}
                />
                <label>
                  <input
                    type="checkbox"
                    checked={draft.enabled}
                    disabled={busy}
                    onChange={(event) =>
                      setDraft({ ...draft, enabled: event.currentTarget.checked })
                    }
                  />{' '}
                  {t('启用模型')}
                </label>
                {draft.scope === 'enterprise' && (
                  <fieldset>
                    <legend>{t('直接下发给成员')}</legend>
                    <Stack gap="xs">
                      {members.error && <Text c="red">{t(members.error)}</Text>}
                      {profiles.error && <Text c="red">{t(profiles.error)}</Text>}
                      {members.items.map((member) => (
                        <label key={member.id}>
                          <input
                            type="checkbox"
                            disabled={busy}
                            checked={draft.recipients.includes(member.id)}
                            onChange={(event) =>
                              setDraft({
                                ...draft,
                                recipients: event.currentTarget.checked
                                  ? [...draft.recipients, member.id]
                                  : draft.recipients.filter((id) => id !== member.id),
                              })
                            }
                          />{' '}
                          <MemberIdentity
                            member={
                              profiles.data?.find((profile) => profile.id === member.id) ?? member
                            }
                          />
                        </label>
                      ))}
                      {members.hasMore && (
                        <Button
                          variant="subtle"
                          disabled={members.loading}
                          onClick={members.loadMore}
                        >
                          {t('更多成员')}
                        </Button>
                      )}
                    </Stack>
                  </fieldset>
                )}
                <Button
                  disabled={
                    busy || !draft.name.trim() || !draft.model.trim() || !draft.base_url?.trim()
                  }
                  onClick={save}
                >
                  {t('保存模型')}
                </Button>
              </Stack>
            </Paper>
          )}
          {requestModel && (
            <Paper withBorder p="md">
              <Stack>
                <Text>
                  {t('申请')} {requestModel.name}
                </Text>
                <Textarea
                  label={t('申请理由')}
                  value={reason}
                  maxLength={2000}
                  onChange={(event) => setReason(event.currentTarget.value)}
                />
                <Group>
                  <Button
                    disabled={busy || !reason.trim()}
                    onClick={() =>
                      void perform(async () => {
                        await api!.post(`${modelsPath}/${requestModel.id}/requests`, { reason });
                        setRequestModel(null);
                        return t('模型使用申请已提交。');
                      })
                    }
                  >
                    {t('提交模型申请')}
                  </Button>
                  <Button variant="subtle" onClick={() => setRequestModel(null)}>
                    {t('取消申请')}
                  </Button>
                </Group>
              </Stack>
            </Paper>
          )}
        </>
      ) : (
        <>
          <DataTable
            records={requests.data ?? []}
            columns={[
              { accessor: 'model_name', title: t('模型') },
              {
                accessor: 'applicant',
                title: t('申请人'),
                render: (request) => request.applicant_name || request.applicant_id,
              },
              { accessor: 'reason', title: t('申请理由') },
              {
                accessor: 'status',
                title: t('决定'),
                render: (request) =>
                  ({ pending: t('待审批'), approved: t('已批准'), rejected: t('已拒绝') })[
                    request.status
                  ],
              },
              { accessor: 'note', title: t('审批说明') },
              {
                accessor: 'actions',
                title: t('操作'),
                render: (request) =>
                  admin &&
                  enterprise &&
                  request.status === 'pending' && (
                    <Group>
                      <Button
                        disabled={busy}
                        onClick={() => {
                          setDecision({ request, approved: true });
                          setNote('');
                        }}
                      >
                        {t('批准')} {request.model_name}
                      </Button>
                      <Button
                        variant="outline"
                        disabled={busy}
                        onClick={() => {
                          setDecision({ request, approved: false });
                          setNote('');
                        }}
                      >
                        {t('拒绝')} {request.model_name}
                      </Button>
                    </Group>
                  ),
              },
            ]}
          />
          {decision && (
            <Paper withBorder p="md">
              <Stack>
                <Text>
                  {decision.approved ? t('批准并授权') : t('拒绝申请')} ·{' '}
                  {decision.request.model_name}
                </Text>
                <Textarea
                  label={t('审批说明')}
                  value={note}
                  maxLength={2000}
                  onChange={(event) => setNote(event.currentTarget.value)}
                />
                <Group>
                  <Button
                    disabled={busy}
                    onClick={() =>
                      void perform(async () => {
                        await api!.post(`${modelsPath}/requests/${decision.request.id}/decision`, {
                          approved: decision.approved,
                          note,
                        });
                        setDecision(null);
                        return t('审批已保存，使用权限已同步更新。');
                      })
                    }
                  >
                    {t('确认模型审批')}
                  </Button>
                  <Button variant="subtle" onClick={() => setDecision(null)}>
                    {t('取消审批')}
                  </Button>
                </Group>
              </Stack>
            </Paper>
          )}
        </>
      )}
      {!enterprise && (
        <Button component={Link} href="/workspace/tools" variant="subtle">
          {t('在工作空间管理工具与 Subagent')}
        </Button>
      )}
    </Stack>
  );
}
