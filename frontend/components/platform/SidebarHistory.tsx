'use client';

import { useEffect, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import {
  DndContext,
  DragOverlay,
  MouseSensor,
  TouchSensor,
  KeyboardSensor,
  useSensor,
  useSensors,
  useDraggable,
  useDroppable,
  pointerWithin,
  closestCenter,
} from '@dnd-kit/core';
import {
  Archive,
  ChevronDown,
  ChevronRight,
  Folder,
  FolderInput,
  FolderMinus,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  Plus,
  Search,
  Trash2,
} from 'lucide-react';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { Group, Stack, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { Collapse, ScrollArea } from '@/components/ui/AppSurface';
import { AppTooltip as Tooltip } from '@/components/ui/AppTooltip';
import { useConfirmation } from '@/components/ui/useConfirmation';
import { describeBackendError } from '@/lib/backend';
import { notifications } from '@/lib/notifications';
import { removeGroup, type PlatformState } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import {
  chatHistoryChange,
  serverChatPath,
  workspacePath,
  type ServerChat,
} from '@/lib/workspace-api';
import { useBackend } from './BackendProvider';
import { usePlatform } from './PlatformProvider';
import classes from './platform.module.css';

type Entry = { kind: 'group' | 'chat'; id: string };

const PINNED_ZONE = '__pinned__';
const UNGROUPED_ZONE = '__ungrouped__';

/** Shared drop target for Pinned, each Group, and the Unpinned/Ungrouped Conversations shelf. */
function HistoryDropZone({
  id,
  className,
  children,
}: {
  id: string;
  className?: string;
  children: ReactNode;
}) {
  const { setNodeRef, isOver } = useDroppable({ id });
  return (
    <div
      ref={setNodeRef}
      className={`${classes.dropZone}${className ? ` ${className}` : ''}`}
      data-drop-target={isOver}
    >
      {children}
    </div>
  );
}

function DraggableChat({
  chat,
  nested,
  active,
  groupName,
  navigate,
  menu,
}: {
  chat: PlatformState['chats'][number];
  nested: boolean;
  active: boolean;
  groupName?: string;
  navigate: () => void;
  menu: ReactNode;
}) {
  const { setNodeRef, attributes, listeners, isDragging } = useDraggable({ id: chat.id });
  return (
    <Group
      ref={setNodeRef}
      gap={0}
      wrap="nowrap"
      className={classes.historyRow}
      data-nested={nested}
      data-active={active}
      style={{ opacity: isDragging ? 0.35 : 1 }}
    >
      <Link
        href={`/chat/${chat.id}`}
        className={classes.chatItem}
        data-active={active}
        onClick={navigate}
        style={{ flex: 1, touchAction: 'pan-y' }}
        draggable={false}
        {...attributes}
        {...listeners}
        role="link"
      >
        <span className={classes.chatItemInner}>
          {chat.pinned && <Pin size={11} className={classes.chatPinIcon} aria-hidden />}
          <span className={classes.chatItemTitle}>{chat.name}</span>
          {groupName && <span className={classes.chatGroupTag}>{groupName}</span>}
        </span>
      </Link>
      {menu}
    </Group>
  );
}

/** Pointer/touch drag handles mirror the move/pin menus. Order: Pinned -> Groups -> Conversations. */
export function SidebarHistory({
  navigate,
  onSearch,
}: {
  navigate: () => void;
  onSearch: () => void;
}) {
  const { api } = useBackend();
  return api ? (
    <ConnectedHistory navigate={navigate} />
  ) : (
    <PreviewHistory navigate={navigate} onSearch={onSearch} />
  );
}

function ConnectedHistory({ navigate }: { navigate: () => void }) {
  const t = useUiText();
  const { confirm, dialog } = useConfirmation();
  const { api } = useBackend();
  const router = useRouter();
  const pathname = usePathname();
  const list = useWorkspaceList<ServerChat>(api, `${workspacePath}/chats`);
  const [editing, setEditing] = useState('');
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const onChange = () => list.reload();
    window.addEventListener(chatHistoryChange, onChange);
    return () => window.removeEventListener(chatHistoryChange, onChange);
  }, [list.reload]);
  async function perform(action: () => Promise<void>) {
    if (busy) {
      return;
    }
    setBusy(true);
    try {
      await action();
      list.reload();
    } catch (error) {
      notifications.show({ message: t(describeBackendError(error)), color: 'red' });
    } finally {
      setBusy(false);
    }
  }
  return (
    <ScrollArea flex={1} mt={8} scrollbarSize={4} offsetScrollbars>
      {dialog}
      <Stack p="xs" gap="xs">
        <Text className={classes.sectionLabel}>{t('对话')}</Text>
        {list.error && (
          <Text role="alert" size="xs">
            {list.error}
          </Text>
        )}
        {list.items.map((chat) => (
          <Group key={chat.id} gap={0} wrap="nowrap" className={classes.historyRow}>
            {editing === chat.id ? (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  void perform(async () => {
                    await api!.put(serverChatPath(chat.id), { title });
                    setEditing('');
                  });
                }}
              >
                <TextInput
                  label={t('对话标题')}
                  value={title}
                  required
                  maxLength={160}
                  onChange={(event) => setTitle(event.target.value)}
                />
                <Button type="submit" size="xs" loading={busy}>
                  {t('保存')}
                </Button>
                <Button variant="subtle" size="xs" onClick={() => setEditing('')}>
                  {t('取消')}
                </Button>
              </form>
            ) : (
              <>
                <Link
                  href={`/chat/${chat.id}`}
                  aria-current={pathname === `/chat/${chat.id}` ? 'page' : undefined}
                  className={classes.chatItem}
                  data-active={pathname === `/chat/${chat.id}`}
                  onClick={navigate}
                >
                  {chat.payload.title}
                </Link>
                <Menu position="bottom-end">
                  <Menu.Target>
                    <ActionIcon
                      variant="subtle"
                      size="xs"
                      aria-label={t('管理对话 {title}', { title: chat.payload.title })}
                    >
                      <MoreHorizontal size={14} />
                    </ActionIcon>
                  </Menu.Target>
                  <Menu.Dropdown>
                    <Menu.Item
                      leftSection={<Pencil size={13} />}
                      onClick={() => {
                        setEditing(chat.id);
                        setTitle(chat.payload.title);
                      }}
                    >
                      {t('重命名')}
                    </Menu.Item>
                    <Menu.Divider />
                    <Menu.Item
                      color="red"
                      leftSection={<Trash2 size={13} />}
                      onClick={() => {
                        confirm(t('删除对话「{title}」？', { title: chat.payload.title }), () => {
                          void perform(async () => {
                            await api!.delete(serverChatPath(chat.id));
                            if (pathname === `/chat/${chat.id}`) {
                              router.push('/');
                            }
                          });
                        });
                      }}
                    >
                      {t('删除')}
                    </Menu.Item>
                  </Menu.Dropdown>
                </Menu>
              </>
            )}
          </Group>
        ))}
        {list.hasMore && (
          <Button size="xs" variant="subtle" disabled={list.loading} onClick={list.loadMore}>
            {t('更多对话')}
          </Button>
        )}
      </Stack>
    </ScrollArea>
  );
}

function PreviewHistory({ navigate, onSearch }: { navigate: () => void; onSearch: () => void }) {
  const t = useUiText();
  const { state, update } = usePlatform();
  const pathname = usePathname();
  const router = useRouter();
  const [editor, setEditor] = useState<(Entry & { mode: 'rename' | 'move' }) | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [groupId, setGroupId] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Entry | null>(null);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [pinnedOpen, setPinnedOpen] = useState(true);
  const [groupsOpen, setGroupsOpen] = useState(true);
  const [chatsOpen, setChatsOpen] = useState(true);
  const [folded, setFolded] = useState<string[]>([]);
  const [dragging, setDragging] = useState<string | null>(null);

  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 220, tolerance: 5 } }),
    useSensor(KeyboardSensor, {
      keyboardCodes: { start: ['Space'], cancel: ['Escape'], end: ['Space'] },
    })
  );

  const activeGroups = state.groups.filter((group) => !group.archived);
  const pinnedGroups = activeGroups.filter((group) => group.pinned);
  const regularGroups = activeGroups.filter((group) => !group.pinned);

  const activeChats = state.chats.filter((chat) => !chat.archived);
  const pinnedChats = activeChats.filter((chat) => chat.pinned);
  const unpinnedUngroupedChats = activeChats.filter(
    (chat) =>
      !chat.pinned && (!chat.groupId || !activeGroups.some((group) => group.id === chat.groupId))
  );

  const hasPinnedContent = pinnedGroups.length > 0 || pinnedChats.length > 0;

  const changeEntry = (
    entry: Entry,
    values: { pinned?: boolean; archived?: boolean; name?: string; groupId?: string | null }
  ) =>
    update((current) =>
      entry.kind === 'group'
        ? {
            ...current,
            groups: current.groups.map((item) =>
              item.id === entry.id ? { ...item, ...values } : item
            ),
          }
        : {
            ...current,
            chats: current.chats.map((item) =>
              item.id === entry.id ? { ...item, ...values } : item
            ),
          }
    );

  const openEditor = (entry: Entry, mode: 'rename' | 'move') => {
    const record =
      entry.kind === 'group'
        ? state.groups.find((item) => item.id === entry.id)
        : state.chats.find((item) => item.id === entry.id);
    setName(record?.name ?? '');
    setGroupId(state.chats.find((item) => item.id === entry.id)?.groupId ?? null);
    setEditor({ ...entry, mode });
  };

  const deleteEntry = async () => {
    if (!deleting) {
      return;
    }
    const removedGroups = state.groups.filter(
      (item) => deleting.kind === 'group' && item.id === deleting.id
    );
    const removedChats = state.chats.filter((item) =>
      deleting.kind === 'chat' ? item.id === deleting.id : item.groupId === deleting.id
    );
    if (
      await update((current) =>
        deleting.kind === 'group'
          ? removeGroup(current, deleting.id, true)
          : { ...current, chats: current.chats.filter((item) => item.id !== deleting.id) }
      )
    ) {
      if (removedChats.some((item) => pathname === `/chat/${item.id}`)) {
        router.push('/');
      }
      setDeleting(null);
      notifications.show({
        message: (
          <Group justify="space-between">
            <span>{t('已删除')}</span>
            <Button
              size="compact-xs"
              variant="subtle"
              onClick={() =>
                update((current) => ({
                  ...current,
                  groups: [
                    ...current.groups,
                    ...removedGroups.filter(
                      (group) => !current.groups.some((item) => item.id === group.id)
                    ),
                  ],
                  chats: [
                    ...current.chats,
                    ...removedChats.filter(
                      (chat) => !current.chats.some((item) => item.id === chat.id)
                    ),
                  ],
                }))
              }
            >
              {t('撤销')}
            </Button>
          </Group>
        ),
        autoClose: 10000,
      });
    }
  };

  const entryMenu = (
    entry: Entry,
    record: { name: string; pinned?: boolean; archived?: boolean }
  ) => (
    <Menu position="bottom-end">
      <Menu.Target>
        <ActionIcon
          size="xs"
          variant="subtle"
          color="gray"
          aria-label={t('{name}的操作', { name: record.name })}
        >
          <MoreHorizontal size={14} />
        </ActionIcon>
      </Menu.Target>
      <Menu.Dropdown>
        <Menu.Item
          leftSection={record.pinned ? <PinOff size={13} /> : <Pin size={13} />}
          onClick={() => changeEntry(entry, { pinned: !record.pinned })}
        >
          {record.pinned ? t('取消置顶') : t('置顶')}
        </Menu.Item>
        <Menu.Item leftSection={<Pencil size={13} />} onClick={() => openEditor(entry, 'rename')}>
          {t('重命名')}
        </Menu.Item>
        {entry.kind === 'chat' ? (
          <>
            <Menu.Item
              leftSection={<FolderInput size={13} />}
              onClick={() => openEditor(entry, 'move')}
            >
              {t('移动进入分组')}
            </Menu.Item>
            <Menu.Item
              leftSection={<Archive size={13} />}
              onClick={() => changeEntry(entry, { archived: !record.archived })}
            >
              {record.archived ? t('取消归档') : t('归档')}
            </Menu.Item>
          </>
        ) : (
          <Menu.Item
            leftSection={<FolderMinus size={13} />}
            onClick={() => {
              void update((current) => removeGroup(current, entry.id));
              notifications.show({
                message: t('已解除分组「{name}」，对话已保留', { name: record.name }),
              });
            }}
          >
            {t('解除分组')}
          </Menu.Item>
        )}
        <Menu.Divider />
        <Menu.Item
          color="red"
          leftSection={<Trash2 size={13} />}
          onClick={() => setDeleting(entry)}
        >
          {t('删除')}
        </Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );

  const chatRow = (chat: PlatformState['chats'][number], nested = false, showGroupTag = false) => {
    const groupName = showGroupTag
      ? activeGroups.find((group) => group.id === chat.groupId)?.name
      : undefined;
    return (
      <DraggableChat
        key={chat.id}
        chat={chat}
        nested={nested}
        active={pathname === `/chat/${chat.id}`}
        groupName={groupName}
        navigate={navigate}
        menu={entryMenu({ kind: 'chat', id: chat.id }, chat)}
      />
    );
  };

  const renderGroupBlock = (group: PlatformState['groups'][number]) => {
    const isOpen = !folded.includes(group.id);
    const chats = activeChats.filter((chat) => chat.groupId === group.id && !chat.pinned);
    const listId = `sidebar-group-${group.id}`;
    return (
      <HistoryDropZone key={group.id} id={group.id}>
        <Group gap={0} wrap="nowrap" className={classes.historyRow}>
          <UnstyledButton
            className={`${classes.chatItem} ${classes.groupToggle}`}
            aria-label={group.name}
            aria-controls={listId}
            aria-expanded={isOpen}
            onClick={() =>
              setFolded((current) =>
                current.includes(group.id)
                  ? current.filter((id) => id !== group.id)
                  : [...current, group.id]
              )
            }
          >
            {isOpen ? (
              <ChevronDown size={11} aria-hidden />
            ) : (
              <ChevronRight size={11} aria-hidden />
            )}
            <Folder size={14} aria-hidden />
            <Text component="span" size="xs" truncate flex={1}>
              {group.name}
            </Text>
            {group.pinned && <Pin size={10} className={classes.chatPinIcon} aria-hidden />}
            <Text component="span" size="xs" c="dimmed">
              {chats.length}
            </Text>
          </UnstyledButton>
          {entryMenu({ kind: 'group', id: group.id }, group)}
        </Group>
        <Collapse
          id={listId}
          expanded={isOpen}
          transitionDuration={180}
          transitionTimingFunction="cubic-bezier(0.22, 1, 0.36, 1)"
        >
          {chats.length > 0 ? (
            chats.map((chat) => chatRow(chat, true))
          ) : (
            <div className={classes.groupEmptyHint}>{t('拖入对话到此分组')}</div>
          )}
        </Collapse>
      </HistoryDropZone>
    );
  };

  return (
    <>
      <DndContext
        id="nex-sidebar-history"
        sensors={sensors}
        collisionDetection={(args) =>
          args.pointerCoordinates ? pointerWithin(args) : closestCenter(args)
        }
        accessibility={{
          screenReaderInstructions: {
            draggable: t(
              '按空格开始拖动，方向键移动到置顶区、分组或对话区，再按空格放置，Esc 取消。也可使用右侧菜单操作。'
            ),
          },
          announcements: {
            onDragStart: () => t('正在移动对话'),
            onDragOver: ({ over }) =>
              over?.id === PINNED_ZONE
                ? t('松开以置顶对话')
                : over?.id === UNGROUPED_ZONE
                  ? t('松开以移至普通对话')
                  : over
                    ? t('松开以移入当前分组')
                    : t('尚未进入目标区域'),
            onDragEnd: () => t('移动结束'),
            onDragCancel: () => t('已取消移动'),
          },
        }}
        onDragStart={({ active }) => setDragging(String(active.id))}
        onDragCancel={() => setDragging(null)}
        onDragEnd={({ active, over }) => {
          setDragging(null);
          if (!over) {
            return;
          }
          const chatId = String(active.id);
          const targetId = String(over.id);
          if (targetId === PINNED_ZONE) {
            setPinnedOpen(true);
            void changeEntry({ kind: 'chat', id: chatId }, { pinned: true });
            return;
          }
          if (targetId === UNGROUPED_ZONE) {
            void changeEntry({ kind: 'chat', id: chatId }, { groupId: null, pinned: false });
            return;
          }
          if (activeGroups.some((group) => group.id === targetId)) {
            setFolded((current) => current.filter((id) => id !== targetId));
            void changeEntry({ kind: 'chat', id: chatId }, { groupId: targetId, pinned: false });
          }
        }}
      >
        <ScrollArea flex={1} mt={10} scrollbarSize={4} offsetScrollbars>
          {/* 1. Pinned section (always visible when populated or while dragging) */}
          {(hasPinnedContent || dragging) && (
            <HistoryDropZone id={PINNED_ZONE} className={classes.sidebarSectionZone}>
              <Group gap={0} wrap="nowrap" mb={4} pr={2}>
                <UnstyledButton
                  className={classes.sectionLabel}
                  flex={1}
                  mih={22}
                  aria-expanded={pinnedOpen}
                  onClick={() => setPinnedOpen((current) => !current)}
                >
                  <Group gap={5}>
                    {pinnedOpen ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
                    <Pin size={11} aria-hidden />
                    <span>{t('置顶')}</span>
                  </Group>
                </UnstyledButton>
              </Group>
              <Collapse expanded={pinnedOpen} transitionDuration={180}>
                {pinnedGroups.map(renderGroupBlock)}
                {pinnedChats.map((chat) => chatRow(chat, false, Boolean(chat.groupId)))}
                {!hasPinnedContent && dragging && (
                  <div className={classes.dropHint}>{t('松开即可置顶该对话')}</div>
                )}
              </Collapse>
            </HistoryDropZone>
          )}

          {/* 2. Groups section with + button on right */}
          <div className={classes.sidebarSection}>
            <Group gap={0} wrap="nowrap" mb={4} pr={2}>
              <UnstyledButton
                className={classes.sectionLabel}
                flex={1}
                mih={22}
                aria-expanded={groupsOpen}
                onClick={() => setGroupsOpen((current) => !current)}
              >
                <Group gap={5}>
                  {groupsOpen ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
                  <span>{t('分组')}</span>
                </Group>
              </UnstyledButton>
              <Tooltip label={t('新建分组')} position="right">
                <ActionIcon
                  size="xs"
                  variant="subtle"
                  color="gray"
                  aria-label={t('新建分组')}
                  onClick={() => {
                    setName('');
                    setCreating(true);
                  }}
                >
                  <Plus size={14} />
                </ActionIcon>
              </Tooltip>
            </Group>
            <Collapse expanded={groupsOpen} transitionDuration={180}>
              {regularGroups.length > 0 ? (
                regularGroups.map(renderGroupBlock)
              ) : (
                <Text size="xs" c="dimmed" px={8} py={4}>
                  {t('点击右侧 + 创建分组')}
                </Text>
              )}
            </Collapse>
          </div>

          {/* 3. Conversations section */}
          <HistoryDropZone id={UNGROUPED_ZONE} className={classes.sidebarConversationsZone}>
            <Group justify="space-between" mb={4} pr={2}>
              <UnstyledButton
                className={classes.sectionLabel}
                onClick={() => setChatsOpen(!chatsOpen)}
              >
                <Group gap={5}>
                  {chatsOpen ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
                  <span>{t('对话')}</span>
                </Group>
              </UnstyledButton>
              <Menu position="bottom-end">
                <Menu.Target>
                  <ActionIcon size="xs" variant="subtle" color="gray" aria-label={t('对话管理')}>
                    <MoreHorizontal size={14} />
                  </ActionIcon>
                </Menu.Target>
                <Menu.Dropdown>
                  <Menu.Item leftSection={<Search size={14} />} onClick={onSearch}>
                    {t('搜索对话')}
                  </Menu.Item>
                  <Menu.Item
                    leftSection={<Archive size={14} />}
                    onClick={() => setArchiveOpen(true)}
                  >
                    {t('已归档内容')}
                  </Menu.Item>
                </Menu.Dropdown>
              </Menu>
            </Group>
            <Collapse expanded={chatsOpen} transitionDuration={180}>
              {unpinnedUngroupedChats.length > 0 ? (
                unpinnedUngroupedChats.map((chat) => chatRow(chat))
              ) : (
                <div className={classes.dropHint}>
                  {dragging ? t('松开以移出分组或取消置顶') : t('暂无未分组对话')}
                </div>
              )}
            </Collapse>
          </HistoryDropZone>
        </ScrollArea>
        <DragOverlay>
          {dragging ? (
            <div className={classes.dragPreview}>
              {state.chats.find((chat) => chat.id === dragging)?.name}
            </div>
          ) : null}
        </DragOverlay>
      </DndContext>

      <Modal
        opened={creating || !!editor}
        onClose={() => {
          setCreating(false);
          setEditor(null);
        }}
        title={creating ? t('新建分组') : editor?.mode === 'move' ? t('移动进入分组') : t('重命名')}
        centered
      >
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            if (creating) {
              if (
                name.trim() &&
                (await update((current) => ({
                  ...current,
                  groups: [...current.groups, { id: crypto.randomUUID(), name: name.trim() }],
                })))
              ) {
                setCreating(false);
              }
            } else if (editor && (editor.mode === 'move' || name.trim())) {
              if (
                await changeEntry(
                  editor,
                  editor.mode === 'move' ? { groupId } : { name: name.trim() }
                )
              ) {
                setEditor(null);
              }
            }
          }}
        >
          <Stack>
            {editor?.mode === 'move' ? (
              <Select
                label={t('所属分组')}
                placeholder={t('移出分组（未分组）')}
                clearable
                data={activeGroups.map((group) => ({ value: group.id, label: group.name }))}
                value={groupId}
                onChange={setGroupId}
              />
            ) : (
              <TextInput
                label={t('名称')}
                autoFocus
                required
                value={name}
                onChange={(event) => setName(event.currentTarget.value)}
              />
            )}
            <Group justify="flex-end">
              <Button
                variant="default"
                onClick={() => {
                  setEditor(null);
                  setCreating(false);
                }}
              >
                {t('取消')}
              </Button>
              <Button type="submit">{t('保存')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>
      <Modal opened={!!deleting} onClose={() => setDeleting(null)} title={t('确认删除')} centered>
        <Text size="sm" mb="lg">
          {deleting?.kind === 'group'
            ? t('删除这个分组及其全部对话？如需保留对话，请使用“解除分组”。')
            : t('删除这条对话？删除后可在提示中撤销。')}
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={() => setDeleting(null)}>
            {t('取消')}
          </Button>
          <Button color="red" onClick={deleteEntry}>
            {t('删除')}
          </Button>
        </Group>
      </Modal>
      <Modal
        opened={archiveOpen}
        onClose={() => setArchiveOpen(false)}
        title={t('已归档内容')}
        centered
      >
        <Stack gap="sm">
          {state.groups
            .filter((group) => group.archived)
            .map((group) => (
              <Group key={group.id} justify="space-between">
                <Text size="sm">
                  {t('分组 /')}
                  {group.name}
                </Text>
                {entryMenu({ kind: 'group', id: group.id }, group)}
              </Group>
            ))}
          {state.chats
            .filter((chat) => chat.archived)
            .map((chat) => (
              <Group key={chat.id} justify="space-between">
                <Text size="sm">{chat.name}</Text>
                {entryMenu({ kind: 'chat', id: chat.id }, chat)}
              </Group>
            ))}
          {!state.groups.some((group) => group.archived) &&
            !state.chats.some((chat) => chat.archived) && (
              <Text size="sm" c="dimmed">
                {t('还没有归档内容。')}
              </Text>
            )}
        </Stack>
      </Modal>
    </>
  );
}
