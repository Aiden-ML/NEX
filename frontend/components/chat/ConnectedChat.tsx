'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Timer } from 'lucide-react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Box, Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import type { ChatReference } from '@/lib/chat-references';
import { modelsPath, type ModelSelection } from '@/lib/models';
import { skillsPath, type WorkspaceSkill } from '@/lib/skills';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import {
  chatHistoryChange,
  serverChatPath,
  workspacePath,
  workspaceRunLabels,
  type ChatAttachment,
  type ServerChat,
  type WorkspaceRun,
} from '@/lib/workspace-api';
import {
  mcpPath,
  subagentsPath,
  type ConnectedMcp,
  type ConnectedSubagent,
} from '@/lib/workspace-tools';
import { useBackend } from '../platform/BackendProvider';
import { usePlatform } from '../platform/PlatformProvider';
import { ChatComposer } from './ChatComposer';
import { ConnectedAnswer } from './ConnectedAnswer';
import { ConnectedWriteOperations } from './ConnectedWriteOperations';
import classes from '../platform/platform.module.css';
import chatStyles from './ChatLanding.module.css';

type QueuedDraft = {
  message: string;
  references: ChatReference[];
  files: Map<string, File>;
  modelId?: string;
  permission: string;
};

type ReferencePage = { items: { id: string; name: string }[]; next_after_key: string | null };

/** Send exact authorized IDs, and render persisted execution state returned by the server. */
export function ConnectedChat({ chatId }: { chatId?: string }) {
  const t = useUiText();
  const { api, session } = useBackend();
  const { state } = usePlatform();
  const router = useRouter();
  const activeChatId = useRef(chatId);
  const pendingFiles = useRef(new Map<string, File>());
  const sending = useRef(false);
  const preemption = useRef<Promise<void>>(Promise.resolve());
  const queue = useRef<QueuedDraft[]>([]);
  const mounted = useRef(true);
  const [queued, setQueued] = useState(0);
  const [failedDraft, setFailedDraft] = useState<QueuedDraft | null>(null);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      queue.current = [];
    };
  }, []);
  const [input, setInput] = useState('');
  const [references, setReferences] = useState<ChatReference[]>([]);
  const [savedAttachments, setSavedAttachments] = useState<ChatReference[]>([]);
  const [busy, setBusy] = useState(false);
  const [changingModel, setChangingModel] = useState(false);
  const [failure, setFailure] = useState('');
  const [attachmentFailure, setAttachmentFailure] = useState('');
  const [branching, setBranching] = useState(false);
  const [branchFailure, setBranchFailure] = useState('');
  const record = useBackendQuery<ServerChat>(chatId ? serverChatPath(chatId) : null);
  const history = useWorkspaceList<WorkspaceRun>(
    api,
    chatId ? `${serverChatPath(chatId)}/turns` : null
  );
  const skills = useBackendQuery<WorkspaceSkill[]>(skillsPath);
  const mcps = useBackendQuery<ConnectedMcp[]>(mcpPath);
  const subagents = useBackendQuery<ConnectedSubagent[]>(subagentsPath);
  const modelSelection = useBackendQuery<ModelSelection>(`${modelsPath}/selection`);
  const canSend = modelSelection.data
    ? Boolean(modelSelection.data.selected_id)
    : !modelSelection.loading && Boolean(session?.agent_available);

  async function createBranch(turnId: string) {
    if (!api || !chatId || busy || branching || queued > 0) {
      return;
    }
    setBranching(true);
    setBranchFailure('');
    try {
      const branch = await api.post<ServerChat>(`${serverChatPath(chatId)}/branches`, {
        through_run_id: turnId,
      });
      window.dispatchEvent(new Event(chatHistoryChange));
      router.replace(`/chat/${encodeURIComponent(branch.id)}`);
    } catch (error) {
      setBranchFailure(describeBackendError(error));
    } finally {
      setBranching(false);
    }
  }

  function resumeWriteOperation(operationId: string) {
    if (!api || !canSend) {
      return;
    }
    queue.current.push({
      message: `我已处理写入请求 ${operationId}。请核对其真实执行回执后继续答复；不要再次执行或申请同一操作。`,
      references: [],
      files: new Map(),
      modelId: modelSelection.data?.selected_id ?? undefined,
      permission: state.preferences.executionPermission ?? 'confirm_write',
    });
    setQueued(queue.current.length);
    void drain();
  }

  async function chooseModel(modelId: string) {
    if (!api || changingModel || busy) {
      return;
    }
    setChangingModel(true);
    setFailure('');
    try {
      await api.put(`${modelsPath}/selection`, { model_id: modelId });
      modelSelection.reload();
    } catch (error) {
      setFailure(describeBackendError(error));
    } finally {
      setChangingModel(false);
    }
  }
  const attachments = useWorkspaceList<ChatAttachment>(
    api,
    chatId ? `${serverChatPath(chatId)}/attachments` : null
  );

  const searchDocuments = useCallback(
    async (query: string, afterKey?: string) => {
      const params = new URLSearchParams({ limit: '50' });
      if (query) {
        params.set('query', query);
      }
      if (afterKey) {
        params.set('after_key', afterKey);
      }
      const page = await api!.get<ReferencePage>(`${workspacePath}/reference-documents?${params}`);
      return {
        items: page.items.map((item) => ({ ...item, kind: '文档' })),
        next: page.next_after_key,
      };
    },
    [api]
  );

  function changeDraft(text: string, selected: ChatReference[]) {
    const selectedIds = new Set(selected.map(({ id }) => id));
    for (const id of pendingFiles.current.keys()) {
      if (!selectedIds.has(id)) {
        pendingFiles.current.delete(id);
      }
    }
    setInput(text);
    setReferences(selected);
  }

  async function sendTurn(draft: QueuedDraft) {
    if (!api) {
      return;
    }
    if (!activeChatId.current) {
      const created = await api.post<ServerChat>(`${workspacePath}/chats`, {
        title: draft.message.slice(0, 24) || t('资料讨论'),
      });
      activeChatId.current = created.id;
      window.dispatchEvent(new Event(chatHistoryChange));
    }
    const path = serverChatPath(activeChatId.current);
    const resolved = [...draft.references];
    for (const [index, reference] of resolved.entries()) {
      const file = draft.files.get(reference.id);
      if (!file) {
        continue;
      }
      const uploaded = await api.request<ChatAttachment>(
        `${path}/attachments?${new URLSearchParams({ name: file.name })}`,
        {
          method: 'POST',
          body: file,
          headers: { 'Content-Type': file.type || 'application/octet-stream' },
        }
      );
      const stored = { id: uploaded.id, name: uploaded.name, kind: '附件' };
      resolved[index] = stored;
      draft.files.delete(reference.id);
      draft.references = [...resolved];
      setSavedAttachments((current) => [...current, stored]);
    }
    const result = await api.post<WorkspaceRun>(`${path}/turns`, {
      message: draft.message,
      model_connection_id: draft.modelId,
      document_version_ids: resolved.filter(({ kind }) => kind === '文档').map(({ id }) => id),
      attachment_ids: resolved.filter(({ kind }) => kind === '附件').map(({ id }) => id),
      skill_ids: resolved.some(({ kind }) => kind === 'Skill')
        ? resolved.filter(({ kind }) => kind === 'Skill').map(({ id }) => id)
        : undefined,
      mcp_ids: resolved.some(({ kind }) => kind === 'MCP')
        ? resolved.filter(({ kind }) => kind === 'MCP').map(({ id }) => id)
        : undefined,
      subagent_ids: resolved.some(({ kind }) => kind === 'Subagent')
        ? resolved.filter(({ kind }) => kind === 'Subagent').map(({ id }) => id)
        : undefined,
      execution_permission: draft.permission,
    });
    history.setItems((current) => [result, ...current.filter(({ id }) => id !== result.id)]);
  }

  async function stopReply() {
    if (!api || !activeChatId.current) {
      return;
    }
    try {
      await api.post(`${serverChatPath(activeChatId.current)}/stop`, {});
    } catch (error) {
      setFailure(describeBackendError(error));
    }
  }

  async function drain() {
    if (sending.current || !api) {
      return;
    }
    sending.current = true;
    setBusy(true);
    setFailure('');
    try {
      while (queue.current.length && mounted.current) {
        await preemption.current;
        const draft = queue.current.shift()!;
        setQueued(queue.current.length);
        try {
          await sendTurn(draft);
        } catch (error) {
          setFailedDraft(draft);
          setFailure(describeBackendError(error));
          return;
        }
      }
      if (mounted.current && !chatId && activeChatId.current) {
        router.replace(`/chat/${activeChatId.current}`);
      }
    } finally {
      sending.current = false;
      if (mounted.current) {
        setBusy(false);
      }
    }
  }

  function send() {
    if (
      !api ||
      !canSend ||
      changingModel ||
      failedDraft ||
      queue.current.length >= 10 ||
      (!input.trim() && !references.length)
    ) {
      return;
    }
    const draft: QueuedDraft = {
      message: input.trim(),
      references: [...references],
      files: new Map(pendingFiles.current),
      modelId: modelSelection.data?.selected_id ?? undefined,
      permission: state.preferences.executionPermission ?? 'confirm_write',
    };
    pendingFiles.current.clear();
    changeDraft('', []);
    if (sending.current && state.preferences.messageQueueMode === 'immediate') {
      queue.current.unshift(draft);
      preemption.current = stopReply();
    } else {
      queue.current.push(draft);
    }
    setQueued(queue.current.length);
    void drain();
  }

  async function downloadAttachment(attachment: ChatReference) {
    if (!api || !activeChatId.current) {
      return;
    }
    setAttachmentFailure('');
    try {
      const blob = await api.download(
        `${serverChatPath(activeChatId.current)}/attachments/${encodeURIComponent(attachment.id)}`
      );
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = attachment.name;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setAttachmentFailure(describeBackendError(error));
    }
  }
  const availableAttachments = [
    ...new Map(
      [
        ...attachments.items.map((item): ChatReference => ({
          id: item.id,
          name: item.name,
          kind: '附件',
        })),
        ...savedAttachments,
      ].map((item) => [item.id, item])
    ).values(),
  ];

  return (
    <Box
      className={chatId ? chatStyles.thread : chatStyles.connectedLanding}
      style={{
        backgroundImage: state.preferences.background
          ? `url(${JSON.stringify(state.preferences.background)})`
          : undefined,
        backgroundSize: 'cover',
        backgroundPosition: 'center',
        backgroundAttachment: 'fixed',
      }}
    >
      <Stack gap="lg">
        <Group justify="space-between" className={chatStyles.threadHeader}>
          <h1 className={classes.title}>{chatId ? t('对话') : t('新建对话')}</h1>
          {session?.long_horizon_available && (
            <Button
              component={Link}
              href="/long-task"
              variant="outline"
              size="xs"
              leftSection={<Timer size={15} strokeWidth={1.75} aria-hidden />}
            >
              {t('长程任务')}
            </Button>
          )}
        </Group>
        {!canSend && !modelSelection.loading && (
          <Alert title={t('模型未配置')}>{t('请联系管理员配置服务端模型。')}</Alert>
        )}
        {modelSelection.data?.unavailable_default && (
          <Alert color="orange">{t('原默认模型已停用或授权变更，请重新选择。')}</Alert>
        )}
        {history.loading && <Text role="status">{t('正在读取对话…')}</Text>}
        {record.data?.payload?.branch && (
          <Alert title={t('分支对话')}>
            {t('已继承截至所选回复的消息、引用和附件；后续消息与原对话互不影响。')}
            <Link href={`/chat/${encodeURIComponent(record.data.payload.branch.chat_id)}`}>
              {t('查看原对话')}
            </Link>
          </Alert>
        )}
        {branchFailure && (
          <Alert color="red" title={t('分支创建失败')}>
            {branchFailure}
          </Alert>
        )}
        {history.error && (
          <Alert color="red" title={t('对话读取失败')}>
            {t(history.error)}
          </Alert>
        )}
        {history.hasMore && (
          <Button variant="subtle" disabled={history.loading} onClick={history.loadMore}>
            {t('更早的对话')}
          </Button>
        )}
        {[...history.items].reverse().map((turn) => (
          <article key={turn.id} className={chatStyles.turn}>
            <div className={chatStyles.userMessage} aria-label={t('我')}>
              {turn.message || t('引用资料')}
            </div>
            <div className={chatStyles.agentMessage}>
              <Text size="sm" c="dimmed">
                NEX · {t(workspaceRunLabels[turn.status])}
                {turn.inherited ? t(' · 继承的历史') : ''}
              </Text>
              <ConnectedAnswer turn={turn} />
              {turn.result?.warnings.map((warning) => (
                <Text key={warning} size="xs">
                  {warning}
                </Text>
              ))}
              {turn.result?.response.trace
                ?.filter((trace) => trace.tool_name !== 'model_generation')
                .map((trace, index) => (
                  <Text key={`${trace.tool_name}:${index}`} size="xs">
                    {t('调用 ·')}{' '}
                    {trace.tool_name === 'read_skill'
                      ? `Skill ${String(trace.metadata?.name ?? '')}`
                      : trace.tool_name === 'mcp_call'
                        ? `MCP ${String(trace.metadata?.service_name ?? '')}`
                        : trace.tool_name === 'call_subagent'
                          ? `Subagent ${String(trace.metadata?.name ?? '')}`
                          : trace.tool_name}{' '}
                    ·{' '}
                    {trace.status === 'success'
                      ? t('成功')
                      : trace.status === 'partial'
                        ? t('部分完成')
                        : trace.status === 'approval_required'
                          ? t('等待确认')
                          : trace.status === 'unknown'
                            ? t('结果待核实')
                            : trace.status === 'cancelled'
                              ? t('已停止')
                              : t('失败')}
                    {trace.error ? ` · ${t(trace.error)}` : ''}
                  </Text>
                ))}
              {turn.status !== 'running' && chatId && (
                <Button
                  variant="subtle"
                  size="xs"
                  disabled={busy || branching || queued > 0}
                  onClick={() => void createBranch(turn.id)}
                >
                  {t('从这条回复创建分支')}
                </Button>
              )}
            </div>
          </article>
        ))}
        {chatId && (
          <ConnectedWriteOperations
            chatId={chatId}
            busy={busy}
            version={`${history.items[0]?.id ?? ''}:${history.items[0]?.status ?? ''}`}
            onResolved={resumeWriteOperation}
          />
        )}
        {failure && (
          <Alert color="red" title={t('发送失败')}>
            {failure}
          </Alert>
        )}
        {!history.error && (attachments.error || attachmentFailure) && (
          <Text role="status" size="sm">
            {attachments.error || attachmentFailure}
          </Text>
        )}
        {availableAttachments.length > 0 && (
          <Group>
            <Text size="sm">{t('会话附件')}</Text>
            {availableAttachments.map((attachment) => (
              <Button
                key={attachment.id}
                size="xs"
                variant="outline"
                onClick={() => void downloadAttachment(attachment)}
              >
                {t('下载')}
                {attachment.name}
              </Button>
            ))}
          </Group>
        )}
        {busy && (
          <Group>
            <Text role="status" size="sm">
              {t('正在回复 · 等待发送 {count} 条', { count: queued })}
            </Text>
            <Button size="xs" variant="subtle" onClick={() => void stopReply()}>
              {t('停止当前回复')}
            </Button>
          </Group>
        )}
        {(busy || queued > 0) && (
          <Text size="xs" c="dimmed">
            {t('当前页面队列；离开页面会丢弃未发送消息。')}
            {state.preferences.messageQueueMode === 'immediate'
              ? t('立即发送会停止当前回复，再发送新消息。已完成的工具操作不会撤销。')
              : t('新消息会按顺序等待当前回复完成。')}
          </Text>
        )}
        {queued > 0 && !busy && !failedDraft && (
          <Button onClick={() => void drain()}>{t('继续发送队列')}</Button>
        )}
        {failedDraft && (
          <Group>
            <Text size="sm">
              {t('未确认成功的消息：')}
              {failedDraft.message || t('附件消息')}
              {t('。请先查看历史再决定重试。')}
            </Text>
            <Button
              onClick={() => {
                queue.current.unshift(failedDraft);
                setFailedDraft(null);
                void drain();
              }}
            >
              {t('重试这条消息')}
            </Button>
            <Button
              variant="subtle"
              onClick={() => {
                setFailedDraft(null);
              }}
            >
              {t('跳过这条消息')}
            </Button>
          </Group>
        )}
        <ChatComposer
          chatId={chatId}
          input={input}
          references={references}
          onDraftChange={changeDraft}
          onSend={() => void send()}
          models={[]}
          modelConnectionId={modelSelection.data?.selected_id ?? null}
          onModelChange={(id) => void chooseModel(id)}
          connected={{
            model: modelSelection.data?.model ?? session?.model_id ?? null,
            models: modelSelection.data?.models,
            canSend: canSend && !history.error && !changingModel && !failedDraft && queued < 10,
            sending: busy || changingModel,
            allowSendWhileBusy: true,
            attachments: availableAttachments,
            skills: (skills.data ?? [])
              .filter((skill) => skill.enabled)
              .map(({ id, name, description, scope }) => ({
                id,
                name,
                description,
                scope: scope === 'enterprise' ? t('企业') : t('个人'),
              })),
            mcps: (mcps.data ?? [])
              .filter((item) => item.enabled)
              .map(({ id, name, description, scope }) => ({ id, name, description, scope })),
            subagents: (subagents.data ?? [])
              .filter((item) => item.can_run)
              .map(({ id, name, description, scope }) => ({ id, name, description, scope })),
            stageFiles(files) {
              if (files.some((file) => file.size > 2 * 1024 * 1024)) {
                throw new Error(t('会话附件不能超过 2 MiB'));
              }
              return files.map((file) => {
                const id = crypto.randomUUID();
                pendingFiles.current.set(id, file);
                return { id, name: file.name, kind: '附件' };
              });
            },
            searchDocuments,
          }}
        />
      </Stack>
    </Box>
  );
}
