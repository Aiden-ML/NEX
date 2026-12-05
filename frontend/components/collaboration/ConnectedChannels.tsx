'use client';

import { useEffect, useRef, useState } from 'react';
import { ArrowUp, AtSign, Paperclip, Plus } from 'lucide-react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Box, Group, Stack, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppMultiSelect as MultiSelect } from '@/components/ui/AppMultiSelect';
import { AppSegments as Segments } from '@/components/ui/AppSegments';
import { Alert, Avatar } from '@/components/ui/AppSurface';
import { ClientValidationError, describeBackendError } from '@/lib/backend';
import {
  collaborationPath,
  conversationPath,
  type Conversation,
  type ConversationMember,
  type ConversationMessage,
  type MessagePage,
  type SharedFile,
  type SharedEntry,
} from '@/lib/collaboration';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import { SidebarSlot } from '../platform/SidebarSlot';
import classes from '../platform/platform.module.css';

function olderCursor(page: MessagePage) {
  const first = page.items[0];
  return page.before !== null && first ? { time: page.before, id: first.id } : null;
}

/** Cross-account messaging backed by consent, membership and immutable shared originals. */
export function ConnectedChannels() {
  const t = useUiText();
  const language = useUiLanguage();
  const { api, session } = useBackend();
  const directory = useBackendQuery<ConversationMember[]>(`${collaborationPath}/members`);
  const [channels, setChannels] = useState<Conversation[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [before, setBefore] = useState<ReturnType<typeof olderCursor>>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [content, setContent] = useState('');
  const [drafts, setDrafts] = useState<SharedFile[]>([]);
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState('direct');
  const [name, setName] = useState('');
  const [members, setMembers] = useState<string[]>([]);
  const [sharePicker, setSharePicker] = useState<
    'personal' | 'knowledge' | 'personal_folder' | 'knowledge_base' | null
  >(null);
  const [bundle, setBundle] = useState<{
    file: SharedFile;
    entries: SharedEntry[];
  } | null>(null);
  const [preview, setPreview] = useState<{
    name: string;
    text?: string;
    blob: Blob;
  } | null>(null);
  const uploadInput = useRef<HTMLInputElement>(null);
  const nonce = useRef<string | null>(null);
  const loadedOlder = useRef(false);
  const channel = channels.find((item) => item.id === selected);
  const roster = directory.data ?? [];
  const memberName = (id: string) => {
    const member = roster.find((person) => person.id === id);
    return member?.name || member?.username || t('成员');
  };
  const active = channel?.status === 'active';
  const base = selected ? conversationPath(selected) : null;
  const personal = useBackendQuery<{
    entries: {
      id: string;
      name: string;
      kind: string;
      trashed?: boolean;
    }[];
  }>(
    sharePicker === 'personal' || sharePicker === 'personal_folder'
      ? '/v1/workspace/personal-space'
      : null
  );
  const sources = useBackendQuery<
    {
      id: string;
      name: string;
      kind: string;
    }[]
  >(sharePicker === 'knowledge_base' ? '/v1/data/sources' : null);
  const knowledge = useBackendQuery<{
    items: {
      id: string;
      name: string;
    }[];
  }>(sharePicker === 'knowledge' ? '/v1/workspace/reference-documents?limit=100' : null);
  // Poll only the current identity's server scope. Superseded requests cannot update the view.
  useEffect(() => {
    if (!api) {
      return;
    }
    let stopped = false;
    let running = false;
    const controller = new AbortController();
    async function refresh() {
      if (running) {
        return;
      }
      running = true;
      try {
        const list = await api!.request<Conversation[]>(`${collaborationPath}/channels`, {
          signal: controller.signal,
        });
        if (stopped) {
          return;
        }
        setChannels(list);
        const current = list.find((item) => item.id === selected);
        if (current?.status === 'active') {
          const page = await api!.request<MessagePage>(`${conversationPath(current.id)}/messages`, {
            signal: controller.signal,
          });
          if (!stopped) {
            const earliest = page.items[0];
            setMessages((previous) => [
              ...previous.filter(
                (item) =>
                  earliest &&
                  (item.created_at < earliest.created_at ||
                    (item.created_at === earliest.created_at && item.id < earliest.id))
              ),
              ...page.items,
            ]);
            if (!loadedOlder.current) {
              setBefore(olderCursor(page));
            }
          }
        }
      } catch (failure) {
        if (!stopped) {
          setError(describeBackendError(failure));
        }
      } finally {
        running = false;
      }
    }
    void refresh();
    const timer = setInterval(() => void refresh(), 2000);
    return () => {
      stopped = true;
      controller.abort();
      clearInterval(timer);
    };
  }, [api, selected]);
  function select(id: string) {
    loadedOlder.current = false;
    setSelected(id);
    setMessages([]);
    setBefore(null);
    setDrafts([]);
    setContent('');
    setError('');
    nonce.current = null;
  }
  async function perform(action: () => Promise<void>) {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }
  async function create() {
    await perform(async () => {
      const created = await api!.post<Conversation>(`${collaborationPath}/channels`, {
        kind,
        name,
        members,
      });
      setChannels((items) => [created, ...items.filter((item) => item.id !== created.id)]);
      select(created.id);
      setOpen(false);
    });
  }
  async function decide(accepted: boolean) {
    await perform(async () => {
      const changed = await api!.post<Conversation>(`${base}/decision`, { accepted });
      setChannels((items) => items.map((item) => (item.id === changed.id ? changed : item)));
    });
  }
  async function send() {
    if (!active || !base || (!content.trim() && !drafts.length)) {
      return;
    }
    await perform(async () => {
      nonce.current ??= crypto.randomUUID();
      const mentions = roster
        .filter(
          (member) =>
            channel!.members.includes(member.id) && content.includes(`@${member.username}`)
        )
        .map((member) => member.id);
      const saved = await api!.post<ConversationMessage>(`${base}/messages`, {
        content,
        mentions,
        files: drafts.map((file) => file.id),
        nonce: nonce.current,
      });
      setMessages((items) => [...items.filter((item) => item.id !== saved.id), saved]);
      setContent('');
      setDrafts([]);
      nonce.current = null;
    });
  }
  async function upload(file: File) {
    if (!base || drafts.length >= 4) {
      return;
    }
    await perform(async () => {
      if (file.size > 8 * 1024 * 1024) {
        throw new ClientValidationError(t('单个文件不能超过 8 MiB。'));
      }
      const saved = await api!.request<SharedFile>(
        `${base}/files?name=${encodeURIComponent(file.name)}`,
        {
          method: 'POST',
          headers: { 'Content-Type': file.type || 'application/octet-stream' },
          body: file,
        }
      );
      setDrafts((items) => [...items, saved]);
      nonce.current = null;
    });
  }
  async function share(resourceId: string) {
    if (!base || !sharePicker || drafts.length >= 4) {
      return;
    }
    await perform(async () => {
      const saved = await api!.post<SharedFile>(`${base}/shares`, {
        kind: sharePicker,
        resource_id: resourceId,
      });
      setDrafts((items) => [...items, saved]);
      nonce.current = null;
      setSharePicker(null);
    });
  }
  async function view(file: SharedFile, entry?: SharedEntry) {
    await perform(async () => {
      const path = `${base}/files/${encodeURIComponent(file.id)}`;
      if (!entry && (file.kind === 'personal_folder' || file.kind === 'knowledge_base')) {
        const entries = await api!.request<SharedEntry[]>(`${path}/entries`);
        setBundle({ file, entries });
        return;
      }
      const blob = await api!.download(entry ? `${path}/entries/${entry.index}` : path);
      const name = entry?.path ?? file.name;
      const text =
        blob.size <= 1024 * 1024 &&
        (/^(text\/|application\/(json|xml))/.test(blob.type) || /\.(md|txt|csv|json)$/i.test(name))
          ? await blob.text()
          : undefined;
      setPreview({ name, text, blob });
    });
  }
  function download() {
    if (!preview) {
      return;
    }
    const url = URL.createObjectURL(preview.blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = preview.name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  async function older() {
    if (!before || !base) {
      return;
    }
    const query = new URLSearchParams({ before: String(before.time), before_id: before.id });
    await perform(async () => {
      const page = await api!.get<MessagePage>(`${base}/messages?${query}`);
      loadedOlder.current = true;
      setMessages((items) => [
        ...page.items,
        ...items.filter((item) => !page.items.some((old) => old.id === item.id)),
      ]);
      setBefore(olderCursor(page));
    });
  }
  function start() {
    setKind('direct');
    setMembers([]);
    setName('');
    setOpen(true);
  }
  return (
    <>
      <SidebarSlot title={t('团队沟通')}>
        <Stack gap="sm" px={4}>
          <Button size="xs" variant="default" leftSection={<Plus size={14} />} onClick={start}>
            {t('发起私聊 / 群聊')}
          </Button>
          <Input
            aria-label={t('搜索频道')}
            placeholder={t('搜索私聊和群聊')}
            value={query}
            onChange={(event) => setQuery(event.currentTarget.value)}
          />
          <Text size="xs" c="dimmed">
            {t('组织会话（{count}）', { count: channels.length })}
          </Text>
          {channels
            .filter((item) => item.name.includes(query))
            .map((item) => (
              <UnstyledButton
                key={item.id}
                disabled={busy}
                className={classes.channelItem}
                data-active={selected === item.id}
                onClick={() => select(item.id)}
              >
                <Stack gap={3}>
                  <Text size="sm" fw={550}>
                    {item.name}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {item.status === 'pending'
                      ? item.recipient_id === session?.user_id
                        ? t('新的私聊申请')
                        : t('等待对方同意')
                      : item.status === 'declined'
                        ? t('对方已拒绝')
                        : item.kind === 'group'
                          ? t('群聊 · {value0} 位成员', {
                              value0: item.members.length,
                            })
                          : t('私聊')}
                  </Text>
                </Stack>
              </UnstyledButton>
            ))}
        </Stack>
      </SidebarSlot>
      <div className={classes.channelShell} data-conversation="true">
        <div className={classes.channelMain}>
          {(error || directory.error) && (
            <Alert color="red" title={t('操作未完成')}>
              {error || directory.error}
            </Alert>
          )}
          {!channel ? (
            <Stack align="center" justify="center" h="100%">
              <Text>{t('选择会话或向组织成员发送私聊申请。')}</Text>
              <Button onClick={start}>{t('发起会话')}</Button>
            </Stack>
          ) : (
            <>
              <Group
                justify="space-between"
                px={24}
                py={14}
                style={{ borderBottom: '1px solid var(--nex-border)' }}
              >
                <Stack gap={3}>
                  <Text fw={600}>{channel.name}</Text>
                  <Text size="xs" c="dimmed">
                    {channel.members.map(memberName).join('、')}
                  </Text>
                </Stack>
                <Text size="xs">{channel.kind === 'group' ? t('群聊') : t('私聊')}</Text>
              </Group>
              {channel.status !== 'active' ? (
                <Stack p="xl" gap="md">
                  <Text>
                    {channel.status === 'declined'
                      ? t('私聊申请已拒绝。')
                      : channel.recipient_id === session?.user_id
                        ? t('{value0} 请求与你私聊。同意后才能互发消息和文件。', {
                            value0: memberName(channel.creator_id),
                          })
                        : t('私聊申请已发送，等待对方同意。')}
                  </Text>
                  {channel.status === 'pending' && channel.recipient_id === session?.user_id && (
                    <Group>
                      <Button disabled={busy} onClick={() => void decide(true)}>
                        {t('同意私聊')}
                      </Button>
                      <Button disabled={busy} variant="default" onClick={() => void decide(false)}>
                        {t('拒绝私聊')}
                      </Button>
                    </Group>
                  )}
                </Stack>
              ) : (
                <>
                  <Box flex={1} px={28} py={22} style={{ overflowY: 'auto' }}>
                    <Stack gap={18} maw={920} mx="auto">
                      {before && (
                        <Button variant="subtle" onClick={() => void older()} disabled={busy}>
                          {t('加载更早消息')}
                        </Button>
                      )}
                      {!messages.length && (
                        <Text c="dimmed">{t('会话已建立，可以发送第一条消息。')}</Text>
                      )}
                      {messages.map((item) => (
                        <div
                          key={item.id}
                          className={classes.channelBubbleRow}
                          data-self={item.author_id === session?.user_id}
                        >
                          <Avatar
                            src={
                              roster.find((person) => person.id === item.author_id)?.avatar ||
                              undefined
                            }
                            size={30}
                            radius="xl"
                          >
                            {memberName(item.author_id).slice(0, 1)}
                          </Avatar>
                          <div
                            className={classes.channelBubbleWrap}
                            data-self={item.author_id === session?.user_id}
                          >
                            <Text size="xs" c="dimmed">
                              {memberName(item.author_id)} ·{' '}
                              {new Date(item.created_at * 1000).toLocaleString(language)}
                            </Text>
                            <div
                              className={classes.channelBubble}
                              data-self={item.author_id === session?.user_id}
                            >
                              <Text style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                                {item.content}
                              </Text>
                              {item.mentions.includes(session!.user_id) && (
                                <Text size="xs" fw={600}>
                                  {t('有人 @ 了你')}
                                </Text>
                              )}
                              {item.files.map((file) => (
                                <Group key={file.id} mt={8} gap="sm">
                                  <Text size="xs">
                                    {file.name} · {file.size_bytes}
                                    {t('字节 ·')}{' '}
                                    {file.kind === 'personal_folder'
                                      ? t('目录快照')
                                      : file.kind === 'knowledge_base'
                                        ? t('知识库快照')
                                        : file.kind === 'knowledge'
                                          ? t('知识库文本')
                                          : file.kind === 'personal'
                                            ? t('个人空间')
                                            : t('上传文件')}{' '}
                                    {t('· 只读分享')}
                                  </Text>
                                  <Button
                                    size="xs"
                                    variant="default"
                                    disabled={busy}
                                    onClick={() => void view(file)}
                                  >
                                    {t('查看')} {file.name}
                                  </Button>
                                </Group>
                              ))}
                            </div>
                          </div>
                        </div>
                      ))}
                    </Stack>
                  </Box>
                  <Stack
                    px={24}
                    py={16}
                    gap="sm"
                    style={{ borderTop: '1px solid var(--nex-border)' }}
                  >
                    <Group gap="xs">
                      <Button
                        size="xs"
                        variant="subtle"
                        leftSection={<Paperclip size={14} />}
                        disabled={busy || drafts.length >= 4}
                        onClick={() => uploadInput.current?.click()}
                      >
                        {t('发送文件')}
                      </Button>
                      <Button
                        size="xs"
                        variant="subtle"
                        disabled={busy || drafts.length >= 4}
                        onClick={() => setSharePicker('personal')}
                      >
                        {t('共享个人空间文件')}
                      </Button>
                      <Button
                        size="xs"
                        variant="subtle"
                        disabled={busy || drafts.length >= 4}
                        onClick={() => setSharePicker('knowledge')}
                      >
                        {t('共享知识库文件')}
                      </Button>
                      <Button
                        size="xs"
                        variant="subtle"
                        disabled={busy || drafts.length >= 4}
                        onClick={() => setSharePicker('personal_folder')}
                      >
                        {t('共享个人空间目录')}
                      </Button>
                      <Button
                        size="xs"
                        variant="subtle"
                        disabled={busy || drafts.length >= 4}
                        onClick={() => setSharePicker('knowledge_base')}
                      >
                        {t('共享整个知识库')}
                      </Button>
                    </Group>
                    <input
                      ref={uploadInput}
                      type="file"
                      hidden
                      onChange={(event) => {
                        const file = event.currentTarget.files?.[0];
                        event.currentTarget.value = '';
                        if (file) {
                          void upload(file);
                        }
                      }}
                    />
                    {!!drafts.length && (
                      <Text size="xs">
                        {t('待发送：')}
                        {drafts.map((file) => file.name).join('、')}{' '}
                        <button type="button" onClick={() => setDrafts([])}>
                          {t('清空附件')}
                        </button>
                      </Text>
                    )}
                    <Group gap={5}>
                      <AtSign size={14} />
                      {roster
                        .filter(
                          (member) =>
                            channel.members.includes(member.id) && member.id !== session?.user_id
                        )
                        .map((member) => (
                          <Button
                            key={member.id}
                            size="xs"
                            variant="subtle"
                            onClick={() => setContent((text) => `${text}@${member.username} `)}
                          >
                            @{member.username}
                          </Button>
                        ))}
                    </Group>
                    <Group align="end" wrap="nowrap">
                      <Textarea
                        aria-label={t('频道消息')}
                        disabled={busy}
                        placeholder={t('输入消息，可点击成员进行 @')}
                        autosize
                        minRows={2}
                        maxRows={6}
                        value={content}
                        onChange={(event) => {
                          setContent(event.currentTarget.value);
                          nonce.current = null;
                        }}
                        style={{ flex: 1 }}
                      />
                      <Button
                        aria-label={t('发送消息')}
                        disabled={busy || (!content.trim() && !drafts.length)}
                        onClick={() => void send()}
                      >
                        <ArrowUp size={16} />
                      </Button>
                    </Group>
                  </Stack>
                </>
              )}
            </>
          )}
        </div>
      </div>
      <Modal opened={open} onClose={() => setOpen(false)} title={t('发起会话')}>
        <Stack gap="md">
          <Segments
            value={kind}
            onChange={(value) => {
              setKind(value);
              setMembers([]);
            }}
            data={[
              { label: t('私聊'), value: 'direct' },
              { label: t('群聊'), value: 'group' },
            ]}
          />
          <MultiSelect
            label={t('搜索组织成员')}
            searchable
            required
            maxValues={kind === 'direct' ? 1 : 49}
            value={members}
            onChange={setMembers}
            data={roster
              .filter((member) => member.id !== session?.user_id)
              .map((member) => ({
                value: member.id,
                label: `${member.name || member.username} · @${member.username} · ${member.position || (member.role === 'admin' ? t('管理员') : t('员工'))}`,
              }))}
          />
          {roster
            .filter((member) => members.includes(member.id))
            .map((member) => (
              <Group key={member.id} align="start" gap="sm">
                <Avatar src={member.avatar || undefined} size={40} radius="xl">
                  {(member.name || member.username).slice(0, 1)}
                </Avatar>
                <Stack gap={3}>
                  <Text fw={600}>
                    {member.name || member.username} · @{member.username}
                  </Text>
                  <Text size="xs">{member.position || t('未填写职位')}</Text>
                  <Text size="sm" c="dimmed">
                    {member.bio || t('未填写个人简介')}
                  </Text>
                </Stack>
              </Group>
            ))}
          {kind === 'group' && (
            <Input
              label={t('群聊名称')}
              required
              value={name}
              onChange={(event) => setName(event.currentTarget.value)}
            />
          )}
          <Text size="xs" c="dimmed">
            {t('私聊需要对方同意；群聊成员可以查看群内发送的消息与分享文件。')}
          </Text>
          <Button
            disabled={busy || !members.length || (kind === 'group' && !name.trim())}
            onClick={() => void create()}
          >
            {kind === 'direct' ? t('发送私聊申请') : t('创建群聊')}
          </Button>
          {error && <Alert color="red">{error}</Alert>}
        </Stack>
      </Modal>
      <Modal
        opened={!!sharePicker}
        onClose={() => setSharePicker(null)}
        title={
          sharePicker === 'personal_folder'
            ? t('共享个人空间目录')
            : sharePicker === 'knowledge_base'
              ? t('共享整个知识库')
              : sharePicker === 'personal'
                ? t('共享个人空间文件')
                : t('共享知识库文件')
        }
      >
        <Stack gap="sm">
          <Text size="sm">
            {t(
              '发送后，会话成员可查看所选内容的只读副本，不会获得原资源权限。目录包含当前未删除的子目录与文件；知识库包含当前可读的已发布文本。每份最多100项、8 MiB，超过限制不会截断分享。后续修改不会更新已发送副本。'
            )}
          </Text>
          {(error || personal.error || knowledge.error || sources.error) && (
            <Alert color="red">{error || personal.error || knowledge.error || sources.error}</Alert>
          )}
          {(sharePicker === 'personal' || sharePicker === 'personal_folder'
            ? personal.loading
            : sharePicker === 'knowledge_base'
              ? sources.loading
              : knowledge.loading) && <Text>{t('正在读取文件列表…')}</Text>}
          {(sharePicker === 'knowledge_base'
            ? sources.data?.filter((item) => item.kind !== 'database')
            : sharePicker === 'personal' || sharePicker === 'personal_folder'
              ? personal.data?.entries.filter(
                  (item) =>
                    item.kind === (sharePicker === 'personal_folder' ? 'folder' : 'file') &&
                    !item.trashed
                )
              : knowledge.data?.items
          )?.map((item) => (
            <Button
              variant="default"
              key={item.id}
              disabled={busy}
              onClick={() => void share(item.id)}
            >
              {item.name}
            </Button>
          ))}
          {sharePicker === 'personal' &&
            personal.data?.entries.filter((item) => item.kind === 'file' && !item.trashed)
              .length === 0 && (
              <Text>{t('云端个人空间暂无文件。绑定的本地文件可通过“发送文件”选择后发送。')}</Text>
            )}
          {sharePicker === 'knowledge' && knowledge.data?.items.length === 0 && (
            <Text>{t('当前没有可分享的已发布知识库文件。')}</Text>
          )}
          {sharePicker === 'personal_folder' &&
            personal.data?.entries.filter((item) => item.kind === 'folder' && !item.trashed)
              .length === 0 && (
              <Text>{t('云端个人空间暂无目录。绑定的本地目录尚需选择其中的文件发送。')}</Text>
            )}
          {sharePicker === 'knowledge_base' &&
            sources.data?.filter((item) => item.kind !== 'database').length === 0 && (
              <Text>{t('当前没有可分享的知识库。')}</Text>
            )}
        </Stack>
      </Modal>
      <Modal
        opened={!!bundle}
        onClose={() => setBundle(null)}
        title={bundle?.file.name ?? t('分享目录')}
        size="xl"
      >
        <Stack gap="sm">
          <Text size="sm">
            {t('只读副本 ·')}
            {bundle?.entries.length ?? 0}
            {t('项。点击文件查看内容；原资源的后续修改不会改变此副本。')}
          </Text>
          {error && <Alert color="red">{error}</Alert>}
          {bundle?.entries.length === 0 && <Text>{t('此快照没有文件。')}</Text>}
          {bundle?.entries.map((entry) =>
            entry.is_directory ? (
              <Text key={entry.index}>
                {t('目录：')}
                {entry.path}
              </Text>
            ) : (
              <Button
                key={entry.index}
                variant="default"
                disabled={busy}
                onClick={() => void view(bundle.file, entry)}
              >
                {t('查看分享文件')} {entry.path} · {entry.size_bytes}
                {t('字节')}
              </Button>
            )
          )}
        </Stack>
      </Modal>
      <Modal
        opened={!!preview}
        onClose={() => setPreview(null)}
        title={preview?.name ?? t('文件预览')}
        size="xl"
      >
        <Stack>
          {preview?.text !== undefined ? (
            <pre className="whitespace-pre-wrap break-words text-sm">{preview.text}</pre>
          ) : (
            <Text>{t('此格式暂不支持文本预览，可下载原件查看。')}</Text>
          )}
          <Button onClick={download}>{t('下载分享文件')}</Button>
        </Stack>
      </Modal>
    </>
  );
}
