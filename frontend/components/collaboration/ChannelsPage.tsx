'use client';

import { useRef, useState } from 'react';
import {
  ArrowUp,
  Cloud,
  FileText,
  FolderPlus,
  HardDrive,
  Hash,
  Paperclip,
  Plus,
  Search,
  Users,
  X,
} from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppTextarea as Textarea, AppInput as TextInput } from '@/components/ui/AppField';
import { Box, Group, Stack, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppMultiSelect as MultiSelect } from '@/components/ui/AppMultiSelect';
import { AppSegments as SegmentedControl } from '@/components/ui/AppSegments';
import { Avatar, FileButton } from '@/components/ui/AppSurface';
import type { ChatReference } from '@/lib/chat-references';
import { createLocalSpaceWriter, readLocalSpaceFile, useLocalSpace } from '@/lib/local-space';
import { notifications } from '@/lib/notifications';
import { checkPersonalName, personalFilePath } from '@/lib/personal-space';
import { formatStorageQuota, resolveMemberStorageQuotaMb } from '@/lib/platform';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useFiles } from '@/lib/use-files';
import { useBackend } from '../platform/BackendProvider';
import { usePlatform } from '../platform/PlatformProvider';
import { SidebarSlot } from '../platform/SidebarSlot';
import { ConnectedChannels } from './ConnectedChannels';
import classes from '../platform/platform.module.css';
import composerStyles from '../ui/ComposerControls.module.css';

/** Organization conversation UI with cloud/local Personal Space file sharing and save-to-space actions. */
export function ChannelsPage() {
  const { api } = useBackend();
  return api ? <ConnectedChannels /> : <PreviewChannels />;
}

/** Preserve the standalone preview without using its drafts for authenticated messages. */
function PreviewChannels() {
  const t = useUiText();
  const language = useUiLanguage();
  const { readFile, saveFile } = useFiles();
  const { state, update } = usePlatform();
  const localSpace = useLocalSpace();
  const [selected, setSelected] = useState<string | null>(() => state.channels[0]?.id ?? null);
  const [query, setQuery] = useState('');
  const [message, setMessage] = useState('');
  const [attachments, setAttachments] = useState<ChatReference[]>([]);
  const [spacePickerOpen, setSpacePickerOpen] = useState<'cloud' | 'local' | null>(null);
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState('direct');
  const [members, setMembers] = useState<string[]>([]);
  const [name, setName] = useState('');
  const fileReset = useRef<() => void>(null);

  const channel = state.channels.find((item) => item.id === selected);
  const cloudFiles = state.personalFiles.filter((f) => f.kind === 'file' && !f.trashed);
  const localFiles = localSpace.entries.filter((f) => f.kind === 'file');

  const create = async () => {
    if (!members.length || (kind === 'group' && !name.trim())) {
      return;
    }
    const id = crypto.randomUUID();
    const conversation = {
      id,
      name:
        kind === 'group'
          ? name.trim()
          : (state.members.find((item) => item.id === members[0])?.name ?? t('私聊')),
      kind: kind as 'direct' | 'group',
      members: kind === 'group' ? members : members.slice(0, 1),
      messages: [],
    };
    if (
      await update((current) => ({ ...current, channels: [...current.channels, conversation] }))
    ) {
      setSelected(id);
      setOpen(false);
    }
  };

  const uploadLocalFiles = async (incoming: File[]) => {
    const added: ChatReference[] = [];
    for (const file of incoming) {
      const id = crypto.randomUUID();
      await saveFile(id, file);
      added.push({ id, name: file.name, kind: '本地上传' });
    }
    setAttachments((cur) => [...cur, ...added]);
    fileReset.current?.();
  };

  const attachFromLocalSpace = async (relPath: string, fileName: string) => {
    try {
      const file = await readLocalSpaceFile(relPath);
      const id = crypto.randomUUID();
      await saveFile(id, file);
      setAttachments((cur) => [...cur, { id, name: fileName, kind: '本地空间上传' }]);
      notifications.show({
        message: t('已从本地空间读取并上传「{value0}」', { value0: fileName }),
      });
      setSpacePickerOpen(null);
    } catch (error) {
      notifications.show({
        color: 'red',
        message: error instanceof Error ? error.message : t('读取本地文件失败'),
      });
    }
  };

  const saveAttachmentToSpace = async (ref: ChatReference) => {
    const storageMode = state.preferences.personalSpaceMode ?? 'cloud';
    const fileName = ref.name.split('/').at(-1) ?? ref.name;
    try {
      const writeToFolder = storageMode === 'local' ? createLocalSpaceWriter() : null;
      const storedId = state.personalFiles.find((f) => f.id === ref.id)?.storageId ?? ref.id;
      const blob = await readFile(storedId);

      if (writeToFolder) {
        await writeToFolder(fileName, blob);
        notifications.show({
          message: t('已直接落盘到本地个人空间目录：{value0}', { value0: fileName }),
        });
        return;
      }

      const { mb: quotaMb } = resolveMemberStorageQuotaMb(state);
      const usedBytes = cloudFiles.reduce((sum, f) => sum + Math.max(0, f.size), 0);
      if (usedBytes + blob.size > quotaMb * 1024 * 1024) {
        notifications.show({
          color: 'red',
          message: t('超出云端空间配额（{value0}），请清理空间或绑定本地目录', {
            value0: formatStorageQuota(quotaMb),
          }),
        });
        return;
      }

      const validName = checkPersonalName(state.personalFiles, fileName, null);
      const id = crypto.randomUUID();
      await saveFile(
        id,
        new File([blob], validName, { type: blob.type || 'application/octet-stream' })
      );
      await update((current) => ({
        ...current,
        personalFiles: [
          ...current.personalFiles,
          {
            id,
            name: validName,
            kind: 'file',
            parentId: null,
            size: blob.size,
            type: blob.type || 'application/octet-stream',
            updatedAt: new Date().toISOString(),
          },
        ],
      }));
      notifications.show({ message: t('已存入云端个人空间：{value0}', { value0: validName }) });
    } catch (error) {
      notifications.show({
        color: 'red',
        message: error instanceof Error ? error.message : t('保存文件失败'),
      });
    }
  };

  const send = async () => {
    if (!channel || (!message.trim() && !attachments.length)) {
      return;
    }
    const content = message.trim() || t('发送了 {value0} 份文件', { value0: attachments.length });
    const refs = [...attachments];
    if (
      await update((current) => ({
        ...current,
        channels: current.channels.map((item) =>
          item.id === channel.id
            ? {
                ...item,
                messages: [
                  ...item.messages,
                  {
                    id: crypto.randomUUID(),
                    author: current.profile.name,
                    content,
                    references: refs.length ? refs : undefined,
                    time: new Intl.DateTimeFormat(language, {
                      hour: '2-digit',
                      minute: '2-digit',
                      timeZone: 'Asia/Shanghai',
                    }).format(new Date()),
                  },
                ],
              }
            : item
        ),
      }))
    ) {
      setMessage('');
      setAttachments([]);
    }
  };

  const canSend = Boolean(message.trim() || attachments.length);

  return (
    <>
      <SidebarSlot title={t('团队沟通')}>
        <Stack gap="sm" px={4}>
          <Button
            variant="default"
            size="xs"
            leftSection={<Plus size={14} />}
            onClick={() => {
              setOpen(true);
              setKind('direct');
              setMembers([]);
              setName('');
            }}
          >
            {t('发起私聊 / 群聊')}
          </Button>
          <TextInput
            aria-label={t('搜索频道')}
            placeholder={t('搜索私聊和群聊')}
            leftSection={<Search size={14} />}
            value={query}
            onChange={(event) => setQuery(event.currentTarget.value)}
          />
          <Text size="xs" c="dimmed" pl={4} mt={2}>
            {t('最近会话 (')}
            {state.channels.length})
          </Text>
          <Stack gap={3}>
            {state.channels
              .filter((item) => item.name.includes(query))
              .map((item) => (
                <UnstyledButton
                  key={item.id}
                  className={classes.channelItem}
                  data-active={selected === item.id}
                  onClick={() => setSelected(item.id)}
                >
                  <Group wrap="nowrap" gap={9}>
                    <Avatar color="gray" radius="md" size={30}>
                      {item.kind === 'group' ? <Users size={15} /> : item.name.slice(0, 1)}
                    </Avatar>
                    <Box flex={1} miw={0}>
                      <Text size="xs" fw={550} truncate>
                        {item.name}
                      </Text>
                      <Text size="xs" c="dimmed" truncate mt={2}>
                        {item.messages.at(-1)?.content ?? t('开始一段新的讨论')}
                      </Text>
                    </Box>
                  </Group>
                </UnstyledButton>
              ))}
          </Stack>
        </Stack>
      </SidebarSlot>
      <div className={classes.channelShell} data-conversation="true">
        <div className={classes.channelMain}>
          {channel ? (
            <>
              <Group
                justify="space-between"
                px={24}
                py={13}
                style={{ borderBottom: '1px solid var(--nex-border)', flexShrink: 0 }}
              >
                <Group gap={10}>
                  <Text size="sm" fw={600}>
                    {channel.name}
                  </Text>
                  <Badge variant="light" color="gray" size="xs">
                    {channel.kind === 'group' ? t('群聊') : t('私聊')}
                  </Badge>
                </Group>
                <Text size="xs" c="dimmed">
                  {channel.members.length + 1}
                  {t('位成员')}
                </Text>
              </Group>
              <Box flex={1} px={28} py={22} style={{ overflowY: 'auto' }}>
                <Stack gap={18} maw={920} mx="auto">
                  {channel.messages.map((item) => {
                    const isSelf = item.author === state.profile.name || item.author === '我';
                    return (
                      <div key={item.id} className={classes.channelBubbleRow} data-self={isSelf}>
                        {!isSelf && (
                          <Avatar size={32} radius="xl" color="gray">
                            {item.author.slice(0, 1)}
                          </Avatar>
                        )}
                        <div className={classes.channelBubbleWrap} data-self={isSelf}>
                          <Group gap={8} mb={5} justify={isSelf ? 'flex-end' : 'flex-start'}>
                            <Text size="xs" fw={550}>
                              {item.author}
                            </Text>
                            <Text size="xs" c="dimmed">
                              {item.time}
                            </Text>
                          </Group>
                          <div className={classes.channelBubble} data-self={isSelf}>
                            {item.content}
                            {!!item.references?.length && (
                              <Stack gap={6} mt={8}>
                                {item.references.map((ref) => (
                                  <Group
                                    key={`${ref.kind}:${ref.id}`}
                                    justify="space-between"
                                    gap="sm"
                                    px={10}
                                    py={7}
                                    style={{
                                      borderRadius: 8,
                                      border: '1px solid var(--nex-border)',
                                      background: 'var(--nex-surface)',
                                    }}
                                  >
                                    <Group gap={7} miw={0} wrap="nowrap">
                                      <FileText size={14} style={{ flexShrink: 0 }} />
                                      <div style={{ minWidth: 0 }}>
                                        <Text size="xs" fw={550} truncate>
                                          {ref.name}
                                        </Text>
                                        <Text size="xs" c="dimmed">
                                          {t(ref.kind)}
                                        </Text>
                                      </div>
                                    </Group>
                                    <Button
                                      size="compact-xs"
                                      variant="subtle"
                                      leftSection={<FolderPlus size={12} />}
                                      onClick={() => void saveAttachmentToSpace(ref)}
                                    >
                                      {t('存入空间')}
                                    </Button>
                                  </Group>
                                ))}
                              </Stack>
                            )}
                          </div>
                        </div>
                        {isSelf && (
                          <Avatar
                            size={32}
                            radius="xl"
                            src={state.profile.avatar || undefined}
                            color="gray"
                          >
                            {state.profile.name.slice(0, 1)}
                          </Avatar>
                        )}
                      </div>
                    );
                  })}
                  {!channel.messages.length && (
                    <Text size="sm" c="dimmed" ta="center" py={48}>
                      {t('发送消息或共享空间文件，开启当前会话。')}
                    </Text>
                  )}
                </Stack>
              </Box>
              <Box px={24} pb={18} pt={8} style={{ flexShrink: 0 }}>
                <div
                  className={composerStyles.composer}
                  style={{ maxWidth: 920, marginInline: 'auto' }}
                >
                  {!!attachments.length && (
                    <Group gap={6} mb="xs" wrap="wrap">
                      {attachments.map((att) => (
                        <Badge
                          key={`${att.kind}:${att.id}`}
                          variant="light"
                          color="blue"
                          size="xs"
                          rightSection={
                            <button
                              type="button"
                              aria-label={t('移除附件 {value0}', { value0: att.name })}
                              onClick={() =>
                                setAttachments((cur) => cur.filter((x) => x.id !== att.id))
                              }
                            >
                              <X size={11} />
                            </button>
                          }
                        >
                          {t(att.kind)} · {att.name}
                        </Badge>
                      ))}
                    </Group>
                  )}
                  <Textarea
                    aria-label={t('频道消息')}
                    variant="unstyled"
                    placeholder={t('输入消息，或点击左下角 + 发送本地/个人空间文件…')}
                    value={message}
                    onChange={(event) => setMessage(event.currentTarget.value)}
                    onKeyDown={(event) => {
                      if (
                        event.key === 'Enter' &&
                        !event.shiftKey &&
                        !event.nativeEvent.isComposing
                      ) {
                        event.preventDefault();
                        void send();
                      }
                    }}
                    minRows={2}
                    autosize
                    maxRows={5}
                  />
                  <Group justify="space-between" pt={4}>
                    <FileButton
                      multiple
                      resetRef={fileReset}
                      onChange={(files) => void uploadLocalFiles(files)}
                    >
                      {(uploadProps) => (
                        <Menu position="top-start" offset={6} width={220}>
                          <Menu.Target>
                            <button
                              type="button"
                              className={composerStyles.composerIconBtn}
                              aria-label={t('发送文件')}
                              title={t('上传或从个人空间发送文件')}
                            >
                              <Plus size={18} strokeWidth={1.7} />
                            </button>
                          </Menu.Target>
                          <Menu.Dropdown>
                            <Menu.Item {...uploadProps} leftSection={<Paperclip size={15} />}>
                              {t('上传本地文件')}
                            </Menu.Item>
                            <Menu.Item
                              leftSection={<Cloud size={15} />}
                              onClick={() => setSpacePickerOpen('cloud')}
                            >
                              {t('从云端空间发送（直发）')}
                            </Menu.Item>
                            <Menu.Item
                              leftSection={<HardDrive size={15} />}
                              onClick={() => setSpacePickerOpen('local')}
                            >
                              {t('从本地文件夹发送（上传后发）')}
                            </Menu.Item>
                          </Menu.Dropdown>
                        </Menu>
                      )}
                    </FileButton>
                    <button
                      type="button"
                      aria-label={t('发送频道消息')}
                      className={composerStyles.composerSendBtn}
                      data-ready={canSend}
                      onClick={() => void send()}
                      disabled={!canSend}
                    >
                      <ArrowUp size={17} strokeWidth={2} />
                    </button>
                  </Group>
                </div>
              </Box>
            </>
          ) : (
            <div className={classes.empty} style={{ flex: 1 }}>
              <Hash size={40} strokeWidth={1.1} />
              <Text size="lg" fw={500} c="var(--nex-text)">
                {t('让协作从沟通开始')}
              </Text>
              <Text size="sm">{t('选择一个会话，或搜索组织成员发起讨论。')}</Text>
              <Button
                variant="default"
                mt="md"
                leftSection={<Plus size={14} />}
                onClick={() => {
                  setKind('direct');
                  setMembers([]);
                  setName('');
                  setOpen(true);
                }}
              >
                {t('发起会话')}
              </Button>
            </div>
          )}
        </div>
      </div>

      <Modal
        opened={spacePickerOpen !== null}
        onClose={() => setSpacePickerOpen(null)}
        title={
          spacePickerOpen === 'cloud'
            ? t('从云端个人空间选择（直接发送）')
            : t('从本地绑定文件夹选择（自动上传发送）')
        }
        centered
      >
        {spacePickerOpen === 'cloud' ? (
          cloudFiles.length ? (
            <Stack gap="xs">
              {cloudFiles.map((file) => {
                const path = personalFilePath(state.personalFiles, file.id);
                return (
                  <Group
                    key={file.id}
                    justify="space-between"
                    px={10}
                    py={8}
                    style={{ border: '1px solid var(--nex-border)', borderRadius: 8 }}
                  >
                    <Group gap={8} miw={0}>
                      <Cloud size={15} />
                      <Text size="sm" truncate>
                        {path}
                      </Text>
                    </Group>
                    <Button
                      size="compact-xs"
                      onClick={() => {
                        setAttachments((cur) => [
                          ...cur,
                          { id: file.id, name: path, kind: '云端空间直发' },
                        ]);
                        setSpacePickerOpen(null);
                      }}
                    >
                      {t('选择直发')}
                    </Button>
                  </Group>
                );
              })}
            </Stack>
          ) : (
            <Text size="sm" c="dimmed">
              {t('云端个人空间暂无文件，请先在「工作空间 → 个人空间」上传或直接上传本地文件。')}
            </Text>
          )
        ) : localFiles.length ? (
          <Stack gap="xs">
            {localFiles.map((file) => (
              <Group
                key={file.path}
                justify="space-between"
                px={10}
                py={8}
                style={{ border: '1px solid var(--nex-border)', borderRadius: 8 }}
              >
                <Group gap={8} miw={0}>
                  <HardDrive size={15} />
                  <Text size="sm" truncate>
                    {file.path}
                  </Text>
                </Group>
                <Button
                  size="compact-xs"
                  onClick={() => void attachFromLocalSpace(file.path, file.name)}
                >
                  {t('上传并发送')}
                </Button>
              </Group>
            ))}
          </Stack>
        ) : (
          <Text size="sm" c="dimmed">
            {t(
              '尚未连接本地文件夹或目录内无文件。请先在「工作空间 → 个人空间」切换到本地文件夹绑定模式并选择目录。'
            )}
          </Text>
        )}
      </Modal>

      <Modal opened={open} onClose={() => setOpen(false)} title={t('发起会话')} centered>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void create();
          }}
        >
          <Stack gap="lg">
            <SegmentedControl
              value={kind}
              onChange={(value) => {
                setKind(value);
                setMembers([]);
              }}
              data={[
                { value: 'direct', label: t('私聊') },
                { value: 'group', label: t('群聊') },
              ]}
            />
            <MultiSelect
              label={t('搜索组织成员')}
              placeholder={t('搜索姓名或部门')}
              searchable
              maxValues={kind === 'direct' ? 1 : undefined}
              data={state.members.map((item) => ({
                value: item.id,
                label: `${item.name} · ${item.department}`,
              }))}
              value={members}
              onChange={setMembers}
              required
            />
            {kind === 'group' && (
              <TextInput
                label={t('群聊名称')}
                required
                value={name}
                onChange={(event) => setName(event.currentTarget.value)}
              />
            )}
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit" disabled={!members.length}>
                {t('创建会话')}
              </Button>
            </Group>
          </Stack>
        </form>
      </Modal>
    </>
  );
}
