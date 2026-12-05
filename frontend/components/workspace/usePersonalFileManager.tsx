'use client';

import { useEffect, useRef, useState, type DragEvent, type MouseEvent } from 'react';
import {
  FolderSync,
  MoreHorizontal,
  Download,
  Trash2,
  FolderInput,
  Pencil,
  RotateCcw,
} from 'lucide-react';
import { AppActionIcon as ActionIcon } from '@/components/ui/AppButton';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import {
  bindLocalSpaceFolder,
  clearLocalSpaceBinding,
  createLocalSpaceWriter,
  getBoundLocalHandle,
  refreshLocalSpace,
  useLocalSpace,
  type LocalSpaceWriter,
} from '@/lib/local-space';
import { notifications } from '@/lib/notifications';
import {
  checkPersonalName,
  movePersonalEntries,
  personalFilePath,
  restorePersonalEntry,
} from '@/lib/personal-space';
import {
  formatStorageQuota,
  resolveMemberStorageQuotaMb,
  type PersonalEntry,
} from '@/lib/platform';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useFiles } from '@/lib/use-files';
import { usePlatform } from '../platform/PlatformProvider';

type Options = { focusFile?: string | null };

type Editor = { entry: PersonalEntry | null; name: string; content: string };

/** Own file navigation, uploads, edits and local-folder operations for one mounted drive.
 * Preserve per-account provider checks and binding revisions in the existing storage adapters.
 */
export function usePersonalFileManager({ focusFile }: Options) {
  const t = useUiText();
  const language = useUiLanguage();
  const { state, update, personalSpace } = usePlatform();
  const { downloadFile, readFile, saveFile } = useFiles();
  const [opened, setOpened] = useState(false);
  const [folderId, setFolderId] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [trash, setTrash] = useState(false);
  const [selected, setSelected] = useState<PersonalEntry[]>([]);
  const selectionAnchor = useRef<string | null>(null);
  const dragging = useRef<string[]>([]);
  const [dropTarget, setDropTarget] = useState<string | null | undefined>();
  const [busy, setBusy] = useState(false);
  const [editor, setEditor] = useState<Editor | null>(null);
  const [rename, setRename] = useState<PersonalEntry | 'folder' | null>(null);
  const [name, setName] = useState('');
  const [moving, setMoving] = useState<string[]>([]);
  const [target, setTarget] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string[]>([]);
  const [syncingLocal, setSyncingLocal] = useState(false);
  const [localSubPath, setLocalSubPath] = useState('');
  const [localPreview, setLocalPreview] = useState<{ path: string; name: string } | null>(null);
  const localSpace = useLocalSpace();
  const entries = state.personalFiles;
  const storageMode = state.preferences.personalSpaceMode ?? 'cloud';
  const boundFolderName = localSpace.connected ? localSpace.folderName : '';
  const previousFolderName = state.preferences.localFolderName || '';
  const quotaMb = personalSpace?.snapshot
    ? personalSpace.snapshot.quota_bytes / 1024 / 1024
    : resolveMemberStorageQuotaMb(state).mb;
  const quotaBytes = quotaMb * 1024 * 1024;
  const usedBytes =
    personalSpace?.snapshot?.used_bytes ??
    entries
      .filter((entry) => entry.kind === 'file' && !entry.trashed)
      .reduce((sum, entry) => sum + Math.max(0, entry.size), 0);
  const usedPercent = Math.min(100, Math.round((usedBytes / Math.max(1, quotaBytes)) * 100));
  const didOpenFocus = useRef(false);
  useEffect(() => {
    if (!focusFile || didOpenFocus.current) {
      return;
    }
    const file = entries.find(
      (entry) => entry.id === focusFile && !entry.trashed && entry.kind === 'file'
    );
    if (file) {
      didOpenFocus.current = true;
      selectionAnchor.current = file.id;
      setSelected([file]);
      setFolderId(file.parentId);
      setOpened(true);
    }
  }, [entries, focusFile]);
  const active = entries.filter((entry) => !entry.trashed);
  const files = active.filter((entry) => entry.kind === 'file');
  const folders = active.filter((entry) => entry.kind === 'folder');
  const visibleFiles =
    storageMode === 'local'
      ? localSpace.entries
          .filter((entry) => entry.kind === 'file')
          .map((entry) => ({ ...entry, id: entry.path }))
      : files;
  const visibleFolders =
    storageMode === 'local'
      ? localSpace.entries.filter((entry) => entry.kind === 'folder')
      : folders;
  const report = (error: unknown) =>
    notifications.show({
      color: 'red',
      message: error instanceof Error ? error.message : t('操作未完成'),
    });
  const navigate = (id: string | null) => {
    setFolderId(id);
    setTrash(false);
    setSelected([]);
    selectionAnchor.current = null;
    setQuery('');
  };
  const records = entries
    .filter((entry) =>
      trash
        ? entry.trashed && entry.trashRoot === entry.id
        : !entry.trashed && entry.parentId === folderId
    )
    .filter((entry) => entry.name.toLowerCase().includes(query.toLowerCase()))
    .sort(
      (left, right) =>
        Number(right.kind === 'folder') - Number(left.kind === 'folder') ||
        left.name.localeCompare(right.name, language)
    );

  const selectEntry = (record: PersonalEntry, index: number, event: MouseEvent) => {
    const anchorIndex = records.findIndex((entry) => entry.id === selectionAnchor.current);
    const isAdding = event.ctrlKey || event.metaKey;
    if (event.shiftKey && anchorIndex >= 0) {
      const range = records.slice(Math.min(anchorIndex, index), Math.max(anchorIndex, index) + 1);
      setSelected((current) =>
        isAdding
          ? [...new Map([...current, ...range].map((entry) => [entry.id, entry])).values()]
          : range
      );
      return;
    }
    selectionAnchor.current = record.id;
    if (!isAdding) {
      setSelected([record]);
      return;
    }
    setSelected((current) =>
      current.some((entry) => entry.id === record.id)
        ? current.filter((entry) => entry.id !== record.id)
        : [...current, record]
    );
  };

  const resetDrag = () => {
    dragging.current = [];
    setDropTarget(undefined);
  };

  // Folder rows accept moves into them. Breadcrumbs accept moves to any visible ancestor.
  const dropProps = (destination: string | null) => ({
    'data-drop-target': dropTarget === destination,
    onDragOver: (event: DragEvent<HTMLElement>) => {
      if (
        !dragging.current.length ||
        destination === folderId ||
        dragging.current.includes(destination ?? '')
      ) {
        return;
      }
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      setDropTarget(destination);
    },
    onDragLeave: (event: DragEvent<HTMLElement>) => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
        setDropTarget((current) => (current === destination ? undefined : current));
      }
    },
    onDrop: async (event: DragEvent<HTMLElement>) => {
      const ids = dragging.current;
      if (!ids.length) {
        return;
      }
      event.preventDefault();
      resetDrag();
      if (ids.includes(destination ?? '') || destination === folderId) {
        return;
      }
      if (await update((current) => movePersonalEntries(current, ids, destination))) {
        setSelected([]);
        selectionAnchor.current = null;
        notifications.show({ message: t('已移动 {value0} 项', { value0: ids.length }) });
      }
    },
  });
  const ancestors: PersonalEntry[] = [];
  let ancestor = entries.find((entry) => entry.id === folderId);
  while (ancestor && !ancestors.some((entry) => entry.id === ancestor?.id)) {
    ancestors.unshift(ancestor);
    ancestor = entries.find((entry) => entry.id === ancestor?.parentId);
  }
  const bindLocalFolder = async () => {
    try {
      const handle = await bindLocalSpaceFolder();
      if (!handle) {
        return;
      }
      setLocalSubPath('');
      setLocalPreview(null);
      await update((current) => ({
        ...current,
        preferences: {
          ...current.preferences,
          personalSpaceMode: 'local',
          localFolderName: handle.name,
        },
      }));
      notifications.show({
        message: t('已绑定本地文件夹「{value0}」，文件将直接落盘本地，不占云端空间', {
          value0: handle.name,
        }),
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        return;
      }
      report(error);
    }
  };

  const unbindLocalFolder = async () => {
    clearLocalSpaceBinding();
    setLocalSubPath('');
    await update((current) => ({
      ...current,
      preferences: {
        ...current.preferences,
        personalSpaceMode: 'cloud',
        localFolderName: '',
      },
    }));
    notifications.show({ message: t('已解除本地文件夹绑定，切换为云端空间模式') });
  };

  const writeEntryToLocal = async (entry: PersonalEntry, writeToFolder: LocalSpaceWriter) => {
    const relPath = personalFilePath(entries, entry.id);
    const segments = relPath.split('/').filter(Boolean);
    const blob = await readFile(entry.storageId ?? entry.id);
    await writeToFolder(entry.name, blob, segments.slice(0, -1).join('/'));
  };

  const syncToLocalFolder = async (targets?: PersonalEntry[]) => {
    let handle = getBoundLocalHandle();
    let writeToFolder = handle ? createLocalSpaceWriter() : null;
    if (!handle) {
      try {
        handle = await bindLocalSpaceFolder();
        if (!handle) {
          return;
        }
        writeToFolder = createLocalSpaceWriter();
        await update((current) => ({
          ...current,
          preferences: {
            ...current.preferences,
            personalSpaceMode: 'local',
            localFolderName: handle!.name,
          },
        }));
      } catch (error) {
        if (error instanceof DOMException && error.name === 'AbortError') {
          return;
        }
        report(error);
        return;
      }
    }
    const list = (targets ?? files).filter((item) => item.kind === 'file' && !item.trashed);
    if (!list.length) {
      notifications.show({ message: t('当前没有可落盘的文件') });
      return;
    }
    setSyncingLocal(true);
    try {
      let synced = 0;
      for (const item of list) {
        await writeEntryToLocal(item, writeToFolder!);
        synced += 1;
      }
      await refreshLocalSpace();
      notifications.show({
        message: t('已将 {value0} 个文件写入本地文件夹「{value1}」', {
          value0: synced,
          value1: handle.name,
        }),
      });
    } catch (error) {
      report(error);
    } finally {
      setSyncingLocal(false);
    }
  };

  const upload = async (incoming: File[]) => {
    if (storageMode === 'local') {
      if (!getBoundLocalHandle()) {
        notifications.show({
          color: 'orange',
          message: t('请先选择并授权本地文件夹后再直接写入本地'),
        });
        return;
      }
      setBusy(true);
      try {
        const writeToFolder = createLocalSpaceWriter();
        for (const file of incoming) {
          await writeToFolder(file.name, file, localSubPath);
        }
        notifications.show({
          message: t('已直接落盘 {value0} 个文件到本地文件夹（未占用云端空间）', {
            value0: incoming.length,
          }),
        });
      } catch (error) {
        report(error);
      } finally {
        setBusy(false);
      }
      return;
    }
    const addedBytes = incoming.reduce((sum, file) => sum + file.size, 0);
    if (usedBytes + addedBytes > quotaBytes) {
      notifications.show({
        color: 'red',
        message: t('超出云端个人空间配额（{value0}），请清理空间或绑定本地文件夹。', {
          value0: formatStorageQuota(quotaMb),
        }),
      });
      return;
    }
    setBusy(true);
    try {
      for (const file of incoming) {
        const validName = checkPersonalName(entries, file.name, folderId);
        const id = crypto.randomUUID();
        await saveFile(id, file);
        if (
          !(await update((current) => {
            checkPersonalName(current.personalFiles, validName, folderId);
            return {
              ...current,
              personalFiles: [
                ...current.personalFiles,
                {
                  id,
                  name: validName,
                  kind: 'file',
                  parentId: folderId,
                  size: file.size,
                  type: file.type,
                  updatedAt: new Date().toISOString(),
                },
              ],
            };
          }))
        ) {
          break;
        }
      }
    } catch (error) {
      report(error);
    } finally {
      setBusy(false);
    }
  };
  const openFile = async (entry: PersonalEntry) => {
    if (entry.kind === 'folder') {
      navigate(entry.id);
      return;
    }
    if (
      !/\.(md|txt|json|csv|py|js|ts|tsx|jsx|css|html|xml|yaml|yml|toml|log|sql)$/i.test(
        entry.name
      ) &&
      !entry.type.startsWith('text/')
    ) {
      notifications.show({ message: t('此类文件请通过下载查看，文本和代码文件可以直接编辑。') });
      return;
    }
    if (entry.size > 2 * 1024 * 1024) {
      notifications.show({ message: t('此文件较大，请下载后编辑。') });
      return;
    }
    setBusy(true);
    try {
      const blob = await readFile(entry.storageId ?? entry.id);
      setEditor({ entry, name: entry.name, content: await blob.text() });
    } catch (error) {
      report(error);
    } finally {
      setBusy(false);
    }
  };
  const saveEditor = async () => {
    if (!editor) {
      return;
    }
    setBusy(true);
    try {
      const parentId = editor.entry?.parentId ?? folderId;
      const validName = checkPersonalName(entries, editor.name, parentId, editor.entry?.id);
      const id = editor.entry?.id ?? crypto.randomUUID();
      const storageId = crypto.randomUUID();
      const file = new File([editor.content], validName, {
        type: editor.entry?.type || 'text/plain;charset=utf-8',
      });
      await saveFile(storageId, file);
      if (
        await update((current) => {
          checkPersonalName(current.personalFiles, validName, parentId, editor.entry?.id);
          const record: PersonalEntry = {
            id,
            storageId,
            name: validName,
            kind: 'file',
            parentId,
            size: file.size,
            type: file.type,
            updatedAt: new Date().toISOString(),
          };
          return {
            ...current,
            personalFiles: current.personalFiles.some((entry) => entry.id === id)
              ? current.personalFiles.map((entry) => (entry.id === id ? record : entry))
              : [...current.personalFiles, record],
          };
        })
      ) {
        setEditor(null);
        notifications.show({ message: t('文件已保存到个人空间') });
      }
    } catch (error) {
      report(error);
    } finally {
      setBusy(false);
    }
  };
  const saveName = async () => {
    if (!rename) {
      return;
    }
    if (
      await update((current) => {
        const parentId = rename === 'folder' ? folderId : rename.parentId;
        const validName = checkPersonalName(
          current.personalFiles,
          name,
          parentId,
          rename === 'folder' ? undefined : rename.id
        );
        return {
          ...current,
          personalFiles:
            rename === 'folder'
              ? [
                  ...current.personalFiles,
                  {
                    id: crypto.randomUUID(),
                    name: validName,
                    kind: 'folder',
                    parentId,
                    size: 0,
                    type: '',
                    updatedAt: new Date().toISOString(),
                  },
                ]
              : current.personalFiles.map((entry) =>
                  entry.id === rename.id
                    ? { ...entry, name: validName, updatedAt: new Date().toISOString() }
                    : entry
                ),
        };
      })
    ) {
      setRename(null);
    }
  };
  const itemMenu = (entry: PersonalEntry) => (
    <Menu position="bottom-end">
      <Menu.Target>
        <ActionIcon
          variant="subtle"
          color="gray"
          aria-label={t('{value0}的文件操作', { value0: entry.name })}
          onClick={(event) => event.stopPropagation()}
          onDoubleClick={(event) => event.stopPropagation()}
        >
          <MoreHorizontal size={16} />
        </ActionIcon>
      </Menu.Target>
      <Menu.Dropdown onClick={(event) => event.stopPropagation()}>
        {trash ? (
          <Menu.Item
            leftSection={<RotateCcw size={14} />}
            onClick={async () => await update((current) => restorePersonalEntry(current, entry.id))}
          >
            {t('恢复')}
          </Menu.Item>
        ) : (
          <>
            <Menu.Item leftSection={<Pencil size={14} />} onClick={() => openFile(entry)}>
              {entry.kind === 'folder' ? t('打开文件夹') : t('打开 / 编辑')}
            </Menu.Item>
            <Menu.Item
              onClick={() => {
                setName(entry.name);
                setRename(entry);
              }}
            >
              {t('重命名')}
            </Menu.Item>
            <Menu.Item
              leftSection={<FolderInput size={14} />}
              onClick={() => {
                setMoving([entry.id]);
                setTarget(entry.parentId);
              }}
            >
              {t('移动到')}
            </Menu.Item>
            {entry.kind === 'file' && (
              <>
                <Menu.Item
                  leftSection={<Download size={14} />}
                  onClick={() => {
                    downloadFile(entry.storageId ?? entry.id, entry.name).catch(report);
                  }}
                >
                  {t('下载到本地')}
                </Menu.Item>
                <Menu.Item
                  leftSection={<FolderSync size={14} />}
                  onClick={() => void syncToLocalFolder([entry])}
                >
                  {t('写入绑定目录')}
                </Menu.Item>
              </>
            )}
            <Menu.Divider />
            <Menu.Item
              color="red"
              leftSection={<Trash2 size={14} />}
              onClick={() => setDeleting([entry.id])}
            >
              {t('移至回收站')}
            </Menu.Item>
          </>
        )}
      </Menu.Dropdown>
    </Menu>
  );

  return {
    ancestors,
    bindLocalFolder,
    boundFolderName,
    busy,
    deleting,
    dragging,
    dropProps,
    editor,
    entries,
    folderId,
    folders,
    itemMenu,
    language,
    localPreview,
    localSpace,
    localSubPath,
    moving,
    name,
    navigate,
    openFile,
    opened,
    previousFolderName,
    query,
    quotaMb,
    records,
    rename,
    resetDrag,
    saveEditor,
    saveName,
    selectEntry,
    selected,
    selectionAnchor,
    setDeleting,
    setEditor,
    setLocalPreview,
    setLocalSubPath,
    setMoving,
    setName,
    setOpened,
    setQuery,
    setRename,
    setSelected,
    setTarget,
    setTrash,
    storageMode,
    syncToLocalFolder,
    syncingLocal,
    t,
    target,
    trash,
    unbindLocalFolder,
    update,
    upload,
    usedBytes,
    usedPercent,
    visibleFiles,
    visibleFolders,
  };
}
