'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import {
  ArrowDownToLine,
  ChevronDown,
  Copy,
  Folder,
  GitBranch,
  MoreHorizontal,
  Quote,
  Sparkles,
} from 'lucide-react';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { Box, Group, Text } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { Alert, Avatar } from '@/components/ui/AppSurface';
import { AppTooltip as Tooltip } from '@/components/ui/AppTooltip';
import { PRODUCT_NAME } from '@/lib/brand';
import { referenceUrl, type ChatReference } from '@/lib/chat-references';
import { downloadFile } from '@/lib/files';
import { notifications } from '@/lib/notifications';
import { availableChatModels } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import { EmptyView } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import { AssistantTracePreview } from './AssistantTracePreview';
import { ChatComposer } from './ChatComposer';
import { ChatLanding } from './ChatLanding';
import { ConnectedChat } from './ConnectedChat';
import { SaveToSpaceButton } from './SaveToSpaceButton';
import { TemporaryChat } from './TemporaryChat';
import { useTemporaryDiscussion } from './TemporaryChatsProvider';
import classes from '../platform/platform.module.css';
import composerStyles from '../ui/ComposerControls.module.css';
import conversationStyles from './Conversation.module.css';

function downloadText(content: string) {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/plain;charset=utf-8' }));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `${PRODUCT_NAME}-对话内容.txt`;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ChatPage({ chatId }: { chatId?: string }) {
  const { session } = useBackend();
  return session ? <ConnectedChat chatId={chatId} /> : <PreviewChat chatId={chatId} />;
}

/** Conversation preview persists user messages locally. */
function PreviewChat({ chatId }: { chatId?: string }) {
  const t = useUiText();
  const { state, update } = usePlatform();
  const router = useRouter();
  const { attachDraftDiscussion, updateDiscussion } = useTemporaryDiscussion(chatId ?? null);
  const [input, setInput] = useState('');
  const [references, setReferences] = useState<ChatReference[]>([]);
  const [greeting, setGreeting] = useState(t('你好'));
  useEffect(() => {
    const hour = new Date().getHours();
    setGreeting(
      hour < 5
        ? t('夜深了')
        : hour < 11
          ? t('早上好')
          : hour < 13
            ? t('中午好')
            : hour < 18
              ? t('下午好')
              : t('晚上好')
    );
    try {
      const draft = JSON.parse(
        sessionStorage.getItem(`nex-chat-draft:${chatId ?? 'new'}`) ?? 'null'
      );
      if (draft) {
        setInput(draft.input ?? '');
        setReferences(draft.references ?? []);
      }
    } catch {
      /* A malformed draft does not affect saved conversations. */
    }
  }, [chatId]);
  const saveDraft = (value: string, refs: ChatReference[]) => {
    try {
      sessionStorage.setItem(
        `nex-chat-draft:${chatId ?? 'new'}`,
        JSON.stringify({ input: value, references: refs })
      );
    } catch {
      /* Sending remains possible when session storage is full. */
    }
  };
  const chat = state.chats.find((item) => item.id === chatId);
  const models = availableChatModels(state);
  const preferredModelId = chat?.modelConnectionId ?? state.preferences.modelConnectionId;
  const selectedModel = models.find((item) => item.id === preferredModelId) ?? models[0];
  const selectModel = async (modelConnectionId: string) => {
    await update((current) => ({
      ...current,
      preferences: { ...current.preferences, modelConnectionId },
      chats: current.chats.map((item) =>
        item.id === chatId ? { ...item, modelConnectionId } : item
      ),
    }));
  };
  const send = async () => {
    if (!input.trim() && !references.length) {
      return;
    }
    if (!selectedModel) {
      notifications.show({ message: t('请先配置并选择一个 LLM 模型'), color: 'orange' });
      return;
    }
    const id = chat?.id ?? crypto.randomUUID();
    const text = input.trim();
    const message = {
      id: crypto.randomUUID(),
      author: t('我'),
      content: text,
      references,
      model: { connectionId: selectedModel.id, id: selectedModel.model },
      time: new Intl.DateTimeFormat('zh-CN', {
        hour: '2-digit',
        minute: '2-digit',
        timeZone: 'Asia/Shanghai',
      }).format(new Date()),
    };
    if (
      await update((current) => ({
        ...current,
        chats: current.chats.some((item) => item.id === id)
          ? current.chats.map((item) =>
              item.id === id
                ? {
                    ...item,
                    modelConnectionId: selectedModel.id,
                    messages: [...item.messages, message],
                  }
                : item
            )
          : [
              {
                id,
                name: input.trim().slice(0, 24) || t('文件讨论'),
                groupId: null,
                modelConnectionId: selectedModel.id,
                messages: [message],
              },
              ...current.chats,
            ],
      }))
    ) {
      setInput('');
      setReferences([]);
      saveDraft('', []);
      if (!chat) {
        attachDraftDiscussion(id, [message]);
        router.push(`/chat/${id}`);
      }
    }
  };
  const composer = (
    <ChatComposer
      chatId={chatId}
      models={models}
      modelConnectionId={selectedModel?.id ?? null}
      onModelChange={selectModel}
      input={input}
      onDraftChange={(value, refs) => {
        setInput(value);
        setReferences(refs);
        saveDraft(value, refs);
      }}
      references={references}
      onSend={send}
    />
  );
  const temporaryChat = (
    <TemporaryChat
      source={chat}
      account={state.profile.name}
      models={models}
      sourceModel={selectedModel}
    />
  );

  const branchFromMessage = (index: number) => {
    if (!chat) {
      return;
    }
    const inherited = chat.messages.slice(0, index + 1);
    updateDiscussion?.(() => ({
      instanceId: crypto.randomUUID(),
      opened: true,
      context: inherited,
      branchLabel: t('继承自主对话前 {value0} 条消息（不影响主对话）', {
        value0: inherited.length,
      }),
      messages: [],
      draft: { input: '', references: [] },
      modelId: selectedModel?.id ?? null,
      handoff: null,
    }));
  };

  if (chatId && !chat) {
    return (
      <div className={classes.page}>
        <EmptyView
          title={t('没有找到这条对话')}
          description={t('这条对话可能已不在当前浏览器中，请从左侧重新选择。')}
        />
        <Button component={Link} href="/">
          {t('新建对话')}
        </Button>
      </div>
    );
  }
  if (!chat) {
    return (
      <div
        className={conversationStyles.chatLandingWrap}
        style={{
          backgroundImage: state.preferences.background
            ? `url(${JSON.stringify(state.preferences.background)})`
            : undefined,
          backgroundSize: 'cover',
          backgroundPosition: 'center',
        }}
      >
        <ChatLanding greeting={greeting} composer={composer} />
      </div>
    );
  }
  return (
    <div className={conversationStyles.chatSplitLayout}>
      <div className={conversationStyles.chatView}>
        <div className={conversationStyles.chatHeaderBar}>
          <Text size="sm" fw={550} truncate>
            {chat.name}
          </Text>
          <Menu>
            <Menu.Target>
              <button type="button" className={conversationStyles.branchTrigger}>
                <Folder size={14} strokeWidth={1.7} aria-hidden />
                <span>
                  {state.groups.find((group) => group.id === chat.groupId)?.name ?? t('未分组')}
                </span>
                <ChevronDown size={12} aria-hidden />
              </button>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Item
                onClick={async () =>
                  await update((current) => ({
                    ...current,
                    chats: current.chats.map((item) =>
                      item.id === chat.id ? { ...item, groupId: null } : item
                    ),
                  }))
                }
              >
                {t('未分组')}
              </Menu.Item>
              {state.groups.map((group) => (
                <Menu.Item
                  key={group.id}
                  onClick={async () =>
                    await update((current) => ({
                      ...current,
                      chats: current.chats.map((item) =>
                        item.id === chat.id ? { ...item, groupId: group.id } : item
                      ),
                    }))
                  }
                >
                  {group.name}
                </Menu.Item>
              ))}
            </Menu.Dropdown>
          </Menu>
        </div>
        <div className={conversationStyles.chatThreadScroll}>
          <div className={conversationStyles.messageList}>
            {chat.messages.map((message, index) => (
              <div key={message.id} className={conversationStyles.message}>
                <Group align="flex-start" gap={13} wrap="nowrap">
                  <Avatar
                    size={29}
                    radius="md"
                    src={message.author === '我' ? state.profile.avatar || undefined : undefined}
                    color="gray"
                  >
                    {message.author === '我' ? (
                      state.profile.name.slice(0, 1)
                    ) : (
                      <Sparkles size={15} />
                    )}
                  </Avatar>
                  <Box flex={1} miw={0}>
                    <Group justify="space-between" mb={7}>
                      <Text size="xs" fw={500}>
                        {message.author === '我' ? state.profile.name : message.author}
                      </Text>
                      <Text size="xs" c="dimmed">
                        {message.time}
                      </Text>
                    </Group>
                    {message.author !== '我' && <AssistantTracePreview />}
                    <div className={conversationStyles.messageText}>{message.content}</div>
                    {!!message.references?.length && (
                      <Group gap={7} mt="sm">
                        {message.references.map((item) => (
                          <Group key={`${item.kind}:${item.id}`} gap={2}>
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              color="gray"
                              onClick={() => {
                                if (
                                  [t('附件'), t('个人文件'), t('本地文件上传'), t('产物')].includes(
                                    item.kind
                                  )
                                ) {
                                  downloadFile(
                                    state.personalFiles.find((file) => file.id === item.id)
                                      ?.storageId ?? item.id,
                                    item.name.split('/').at(-1) ?? item.name
                                  ).catch((error) =>
                                    notifications.show({ color: 'red', message: error.message })
                                  );
                                } else if (item.kind === '网页') {
                                  const url = referenceUrl(item.id);
                                  if (url) {
                                    window.open(url.href, '_blank', 'noopener,noreferrer');
                                  }
                                } else if (item.kind === '对话') {
                                  router.push(`/chat/${encodeURIComponent(item.id)}`);
                                } else {
                                  router.push(
                                    item.kind === '知识库'
                                      ? '/workspace/knowledge'
                                      : item.kind === '数据库'
                                        ? '/workspace/databases'
                                        : item.kind === 'Skill'
                                          ? '/workspace/skills'
                                          : '/workspace/tools'
                                  );
                                }
                              }}
                            >
                              {item.kind} · {item.name}
                            </Button>
                            {[t('产物'), t('附件')].includes(item.kind) && (
                              <SaveToSpaceButton
                                name={item.name.split('/').at(-1) ?? item.name}
                                fileId={item.id}
                              />
                            )}
                          </Group>
                        ))}
                      </Group>
                    )}
                    <Group gap={4} mt={8}>
                      <Tooltip label={t('复制内容')}>
                        <ActionIcon
                          variant="subtle"
                          color="gray"
                          aria-label={t('复制消息内容')}
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(message.content);
                              notifications.show({ message: t('已复制消息内容') });
                            } catch {
                              notifications.show({ color: 'red', message: t('复制失败') });
                            }
                          }}
                        >
                          <Copy size={14} />
                        </ActionIcon>
                      </Tooltip>
                      <Menu position="bottom-start" offset={6} width={168}>
                        <Menu.Target>
                          <button
                            type="button"
                            className={composerStyles.composerIconBtn}
                            aria-label={t('更多消息操作')}
                            title={t('更多操作（分支到新聊天等）')}
                          >
                            <MoreHorizontal size={15} />
                          </button>
                        </Menu.Target>
                        <Menu.Dropdown>
                          <Menu.Item
                            leftSection={<GitBranch size={14} />}
                            onClick={() => branchFromMessage(index)}
                          >
                            {t('分支到新聊天')}
                          </Menu.Item>
                          <Menu.Item
                            leftSection={<Quote size={14} />}
                            onClick={() => {
                              const value = `${input}${input ? '\n\n' : ''}${message.content
                                .split('\n')
                                .map((line) => `> ${line}`)
                                .join('\n')}\n\n`;
                              setInput(value);
                              saveDraft(value, references);
                            }}
                          >
                            {t('引用此消息')}
                          </Menu.Item>
                          <Menu.Item
                            leftSection={<ArrowDownToLine size={14} />}
                            onClick={() => downloadText(message.content)}
                          >
                            {t('下载文本')}
                          </Menu.Item>
                        </Menu.Dropdown>
                      </Menu>
                      {message.author !== '我' && (
                        <SaveToSpaceButton name={`${chat.name}.md`} content={message.content} />
                      )}
                    </Group>
                  </Box>
                </Group>
              </div>
            ))}
            {chat.messages.at(-1)?.author === '我' && (
              <Alert color="gray" variant="light" mt="md">
                {t('消息已保存在本机。模型服务尚未连接，因此没有生成回复。')}
              </Alert>
            )}
          </div>
        </div>
        <div className={conversationStyles.chatComposerDock}>{composer}</div>
      </div>
      {temporaryChat}
    </div>
  );
}
