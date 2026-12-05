'use client';

import { useEffect, useRef } from 'react';
import { ArrowLeft, GitBranch, Sparkles } from 'lucide-react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Box, Group, Stack, Text } from '@/components/ui/AppLayout';
import { Avatar } from '@/components/ui/AppSurface';
import { notifications } from '@/lib/notifications';
import type { PlatformState, Service } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { usePaneLayout, usePaneWidth } from '../platform/PaneLayout';
import { ResizeHandle } from '../platform/ResizeHandle';
import { ChatComposer } from './ChatComposer';
import { useTemporaryDiscussion } from './TemporaryChatsProvider';
import classes from '../platform/platform.module.css';
import conversationStyles from './Conversation.module.css';

type Conversation = PlatformState['chats'][number];

/**
 * Push-layout side branch pane isolated per main conversation.
 * Opens from a message node's "..." -> "分支到新聊天" menu; returning to the main chat
 * cleanly resets the branch so re-opening the same node starts from the exact original state.
 */
export function TemporaryChat({
  source,
  account,
  models,
  sourceModel,
}: {
  source?: Conversation;
  account: string;
  models: Service[];
  sourceModel?: Service;
}) {
  const t = useUiText();
  const { discussion, updateDiscussion } = useTemporaryDiscussion(source?.id ?? null);
  const { opened, context, branchLabel, messages, draft, modelId, instanceId } = discussion;
  const scrollArea = useRef<HTMLDivElement>(null);
  const model = models.find((item) => item.id === modelId) ?? sourceModel;
  const { viewport, navigationWidth } = usePaneLayout();
  const screen = viewport || 1280;
  const pane = usePaneWidth(
    'temporary-chat',
    460,
    360,
    Math.min(720, screen >= 1080 ? screen - navigationWidth - 360 : screen - 32),
    180
  );

  useEffect(() => {
    if (opened && scrollArea.current) {
      scrollArea.current.scrollTop = scrollArea.current.scrollHeight;
    }
  }, [opened, messages.length]);

  if (!opened) {
    return null;
  }

  /** Actively returning to main chat closes and resets the branch so next click starts clean. */
  const returnToMainChat = () => {
    pane.onCancel();
    updateDiscussion(() => ({
      instanceId: null,
      opened: false,
      context: null,
      branchLabel: null,
      messages: [],
      draft: { input: '', references: [] },
      modelId: null,
      handoff: null,
    }));
  };

  const send = () => {
    if (!draft.input.trim() && !draft.references.length) {
      return;
    }
    if (!model) {
      notifications.show({ message: t('请先配置并选择一个 LLM 模型'), color: 'orange' });
      return;
    }
    const message = { ...draft, input: draft.input.trim(), id: crypto.randomUUID() };
    updateDiscussion((current) => ({
      ...current,
      messages: [...current.messages, message],
      draft: { input: '', references: [] },
    }));
  };

  return (
    <aside
      className={conversationStyles.branchSidePane}
      aria-label={t('分支对话边栏')}
      style={{ width: screen <= 960 ? '100%' : pane.width }}
    >
      {screen > 960 && (
        <ResizeHandle
          {...pane}
          edge="left"
          label={t('调整分支边栏宽度')}
          collapseAt={260}
          onCollapse={returnToMainChat}
          snapWidth={460}
        />
      )}
      <div className={conversationStyles.branchPaneHeader}>
        <Group gap={8} miw={0} flex={1} wrap="nowrap">
          <GitBranch size={15} className={classes.chatPinIcon} aria-hidden />
          <div style={{ minWidth: 0 }}>
            <Text size="sm" fw={600} truncate>
              {source?.name ?? t('分支对话')}
            </Text>
            <Text size="xs" c="dimmed" truncate>
              {branchLabel ?? t('从当前节点开启分支')}
            </Text>
          </div>
        </Group>
        <Button
          size="compact-xs"
          variant="default"
          leftSection={<ArrowLeft size={13} />}
          onClick={returnToMainChat}
        >
          {t('返回主对话')}
        </Button>
      </div>

      <Box className={conversationStyles.branchPaneScroll} ref={scrollArea}>
        {!!context?.length && (
          <Stack gap={16} mb={16}>
            {context.map((item) => (
              <Group key={item.id} align="flex-start" gap={10} wrap="nowrap">
                <Avatar size={24} radius="md" color="gray">
                  {item.author === '我' ? account.slice(0, 1) : <Sparkles size={12} />}
                </Avatar>
                <Box flex={1} miw={0}>
                  <Text size="xs" fw={550} c="dimmed" mb={3}>
                    {item.author === '我' ? account : item.author}
                  </Text>
                  <Text size="sm" className={conversationStyles.temporaryChatText} lh={1.7}>
                    {item.content}
                  </Text>
                </Box>
              </Group>
            ))}
          </Stack>
        )}

        <div className={conversationStyles.branchDivider}>
          <span className={conversationStyles.branchDividerLine} />
          <span className={conversationStyles.branchDividerLabel}>
            <GitBranch size={13} aria-hidden />
            <span>{t('从聊天中继续')}</span>
          </span>
          <span className={conversationStyles.branchDividerLine} />
        </div>

        {!messages.length ? (
          <Text size="xs" c="dimmed" ta="center" py="lg">
            {t('在此节点继续对话不会影响主对话；点击右上角「返回主对话」后将重置此分支。')}
          </Text>
        ) : (
          <Stack gap={14} py="sm">
            {messages.map((message) => (
              <div key={message.id} className={conversationStyles.temporaryMessage}>
                <Text size="xs" fw={550} c="dimmed" mb={4}>
                  {account}
                </Text>
                <Text size="sm" className={conversationStyles.temporaryChatText}>
                  {message.input}
                </Text>
                {!!message.references.length && (
                  <Text size="xs" c="dimmed" mt={6}>
                    {t('引用：')}
                    {message.references.map((item) => item.name).join('、')}
                  </Text>
                )}
              </div>
            ))}
          </Stack>
        )}
      </Box>

      <div className={conversationStyles.branchPaneComposer}>
        <ChatComposer
          chatId={source?.id}
          input={draft.input}
          references={draft.references}
          onDraftChange={(input, references) => {
            updateDiscussion((current) =>
              current.instanceId === instanceId
                ? { ...current, draft: { input, references } }
                : current
            );
          }}
          onSend={send}
          models={models}
          modelConnectionId={model?.id ?? null}
          onModelChange={(modelId) => updateDiscussion((current) => ({ ...current, modelId }))}
        />
      </div>
    </aside>
  );
}
