'use client';

import { type DragEvent } from 'react';
import {
  ArrowUpRight,
  Cloud,
  Folder,
  FolderSync,
  FileText,
  HardDrive,
  Upload,
  Plus,
  Trash2,
  ChevronRight,
  Home,
  Search,
  LockKeyhole,
  Unlink,
} from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { Group, Stack, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSegments } from '@/components/ui/AppSegments';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { Breadcrumbs, Card, FileButton, Paper } from '@/components/ui/AppSurface';
import { refreshLocalSpace } from '@/lib/local-space';
import { movePersonalEntries, personalFilePath, trashPersonalEntry } from '@/lib/personal-space';
import { dateLabel, fileSize, formatStorageQuota } from '@/lib/platform';
import { CodeEditor } from '../platform/CodeEditor';
import { ResizableDrawer } from '../platform/ResizableDrawer';
import { LocalFilePreview } from './LocalFilePreview';
import { PersonalSpaceLauncher } from './PersonalSpaceLauncher';
import { PersonalSpaceStatus } from './PersonalSpaceStatus';
import { usePersonalFileManager } from './usePersonalFileManager';
import classes from '../platform/platform.module.css';
import gallery from './resourceGallery.module.css';

/** Render the personal drive using its scoped file manager and storage adapters. */
export function PersonalFiles({
  focusFile,
  onCloseFocus,
  featured = false,
  compact = false,
}: {
  focusFile?: string | null;
  onCloseFocus?: () => void;
  featured?: boolean;
  compact?: boolean;
}) {
  const {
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
  } = usePersonalFileManager({ focusFile });
  return (
    <>
      {compact ? (
        <PersonalSpaceLauncher
          onOpen={() => setOpened(true)}
          files={visibleFiles.length}
          folders={visibleFolders.length}
        />
      ) : (
        <Card
          component="button"
          type="button"
          padding={18}
          radius={12}
          withBorder
          className={
            featured
              ? gallery.personalDrive
              : `${classes.resourceCard} ${classes.personalSpaceCard}`
          }
          onClick={() => setOpened(true)}
          w="100%"
          aria-label={t('打开个人空间')}
        >
          {featured ? (
            <>
              <div className={gallery.driveContent}>
                <div className={gallery.driveHeading}>
                  <Cloud size={24} strokeWidth={1.5} />
                  <h2>{t('个人空间')}</h2>
                  <LockKeyhole size={14} />
                </div>
                <p>
                  {t('常用文件与助手产物，在这里有序归档。')}
                  <br />
                  {t('随时打开、编辑，或带入下一段对话。')}
                </p>
                <Group gap={6}>
                  <Badge color="gray" variant="outline" size="xs" fw={400}>
                    {storageMode === 'local'
                      ? boundFolderName
                        ? t('已绑定目录：{value0}', { value0: boundFolderName })
                        : t('本地文件夹尚未授权')
                      : t('云端文件空间')}
                  </Badge>
                  {storageMode === 'cloud' && (
                    <Badge color="blue" variant="light" size="xs" fw={500}>
                      {t('已用')}
                      {fileSize(usedBytes)} / {formatStorageQuota(quotaMb)}
                    </Badge>
                  )}
                </Group>
                <div className={gallery.driveFooter}>
                  <span>
                    {visibleFiles.length}
                    {t('个文件 /')}
                    {visibleFolders.length}
                    {t('个文件夹')}
                  </span>
                  <span>
                    {t('打开空间')}
                    <ArrowUpRight size={16} />
                  </span>
                </div>
              </div>
              <div className={gallery.drivePreview} aria-hidden="true">
                {visibleFiles.slice(0, 3).map((file, index) => (
                  <div key={file.id} className={gallery.document} data-position={index}>
                    <FileText size={23} strokeWidth={1.4} />
                    <strong>{file.name}</strong>
                    <span>
                      {file.name.split('.').at(-1)?.toUpperCase()} · {fileSize(file.size)}
                    </span>
                    <i />
                    <i />
                    <i />
                  </div>
                ))}
                {!visibleFiles.length && <Folder size={96} strokeWidth={1} />}
              </div>
            </>
          ) : (
            <>
              <Group gap={12} wrap="nowrap" mb={12}>
                <div className={classes.iconTile}>
                  <Cloud size={19} strokeWidth={1.6} />
                </div>
                <Text className={classes.resourceTitle} flex={1}>
                  {t('个人空间')}
                </Text>
                <Badge variant="light" color="gray" size="xs" fw={500}>
                  {t('固定')}
                </Badge>
              </Group>
              <Text size="sm" c="dimmed" lh={1.65} mih={43}>
                {t('存放常用文件与助手产物，按文件夹整理，随时引用和编辑。')}
              </Text>
              <Group mt={12} mb={16} gap={6}>
                <Badge variant="light" color="gray" fw={400} size="xs">
                  {t('文件空间')}
                </Badge>
                <Badge variant="light" color="gray" fw={400} size="xs">
                  {t('仅自己')}
                </Badge>
              </Group>
              <Card.Section withBorder inheritPadding py={12} mt="auto">
                <Group justify="space-between">
                  <Text size="xs" c="dimmed">
                    {visibleFiles.length}
                    {t('个文件 ·')}
                    {visibleFolders.length}
                    {t('个文件夹')}
                  </Text>
                  <LockKeyhole size={12} color="var(--nex-muted)" />
                </Group>
              </Card.Section>
            </>
          )}
        </Card>
      )}
      <ResizableDrawer
        paneId="personal-files"
        defaultWidth={860}
        opened={opened}
        onClose={() => {
          setOpened(false);
          if (focusFile) {
            onCloseFocus?.();
          }
        }}
        title={t('个人空间')}
      >
        <Stack gap="lg">
          <Paper withBorder p="md" radius="md">
            <Stack gap="sm">
              <Group justify="space-between" wrap="wrap" gap="sm">
                <Group gap="sm">
                  <AppSegments
                    aria-label={t('个人空间存储模式')}
                    value={storageMode}
                    onChange={(next) => {
                      const mode = next === 'local' ? 'local' : 'cloud';
                      void update((current) => ({
                        ...current,
                        preferences: { ...current.preferences, personalSpaceMode: mode },
                      }));
                    }}
                    data={[
                      { value: 'cloud', label: t('云端空间') },
                      { value: 'local', label: t('本地文件夹绑定') },
                    ]}
                  />
                  {storageMode === 'local' && (
                    <Group gap={6}>
                      <Button
                        size="compact-xs"
                        variant="default"
                        leftSection={<HardDrive size={13} />}
                        onClick={() => void bindLocalFolder()}
                      >
                        {boundFolderName
                          ? t('更换目录（{value0}）', { value0: boundFolderName })
                          : previousFolderName
                            ? t('重新授权目录（{name}）', { name: previousFolderName })
                            : t('选择本地文件夹')}
                      </Button>
                      {boundFolderName && (
                        <>
                          <ActionIcon
                            size="xs"
                            variant="subtle"
                            color="gray"
                            aria-label={t('解除本地文件夹绑定')}
                            onClick={() => void unbindLocalFolder()}
                          >
                            <Unlink size={13} />
                          </ActionIcon>
                        </>
                      )}
                    </Group>
                  )}
                </Group>
                {storageMode === 'cloud' && (
                  <>
                    {localSpace.connected && (
                      <Button
                        size="compact-xs"
                        loading={syncingLocal}
                        leftSection={<FolderSync size={13} />}
                        onClick={() => void syncToLocalFolder()}
                      >
                        {t('将云端文件全部复制到绑定目录')}
                      </Button>
                    )}
                    <Button
                      variant={trash ? 'light' : 'subtle'}
                      color="gray"
                      size="xs"
                      leftSection={<Trash2 size={13} />}
                      onClick={() => {
                        setTrash(!trash);
                        setSelected([]);
                        selectionAnchor.current = null;
                        setQuery('');
                      }}
                    >
                      {trash ? t('返回文件') : t('回收站')}
                    </Button>
                  </>
                )}
              </Group>
              <Group justify="space-between" gap="xs">
                <Text size="xs" c="dimmed">
                  {storageMode === 'local'
                    ? boundFolderName
                      ? t('本地直存目录「{value0}」· 直接落盘本地，不占用云端 1 GB 空间', {
                          value0: boundFolderName,
                        })
                      : t('绑定本地文件夹后，文件直接落盘本地，不占用云端空间配额')
                    : t('云端空间：对话与群聊中可直接引用或发送')}
                </Text>
                {storageMode === 'cloud' ? (
                  <Text size="xs" fw={550}>
                    {t('云端容量 {used} / {quota}（{percent}%）', {
                      used: fileSize(usedBytes),
                      quota: formatStorageQuota(quotaMb),
                      percent: usedPercent,
                    })}
                  </Text>
                ) : (
                  <Badge size="xs" variant="light" color="green">
                    {t('本地直存 · 不占云端配额')}
                  </Badge>
                )}
              </Group>
              {storageMode === 'cloud' && (
                <div
                  role="progressbar"
                  aria-label={t('个人空间容量使用比例')}
                  aria-valuenow={usedPercent}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  style={{
                    height: 6,
                    borderRadius: 999,
                    background: 'var(--nex-subtle)',
                    overflow: 'hidden',
                  }}
                >
                  <div
                    style={{
                      width: `${Math.max(usedPercent, usedBytes > 0 ? 2 : 0)}%`,
                      height: '100%',
                      borderRadius: 999,
                      background:
                        usedPercent >= 90 ? '#ef4444' : usedPercent >= 75 ? '#f59e0b' : '#22c55e',
                      transition: 'width 160ms ease',
                    }}
                  />
                </div>
              )}
              {storageMode === 'local' && !localSpace.connected && (
                <Text role="status" size="sm">
                  {t('请先选择并授权本地文件夹。云端文件不会显示在本地模式中。')}
                </Text>
              )}
              {storageMode === 'local' && localSpace.connected && (
                <Stack gap="xs" pt="xs" style={{ borderTop: '1px solid var(--nex-border)' }}>
                  <Group justify="space-between">
                    <Group gap={6}>
                      <Button
                        size="compact-xs"
                        variant="subtle"
                        color="gray"
                        disabled={!localSubPath}
                        onClick={() =>
                          setLocalSubPath((cur) => cur.split('/').slice(0, -1).join('/'))
                        }
                      >
                        {t('上一级')}
                      </Button>
                      <Text size="xs" fw={550}>
                        {boundFolderName}
                        {localSubPath ? ` / ${localSubPath}` : ''}
                      </Text>
                    </Group>
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      color="gray"
                      onClick={() => void refreshLocalSpace()}
                    >
                      {t('刷新目录')}
                    </Button>
                  </Group>
                  <FileButton multiple onChange={upload}>
                    {(props) => (
                      <Button {...props} loading={busy} leftSection={<Upload size={14} />}>
                        {t('上传文件到当前本地目录')}
                      </Button>
                    )}
                  </FileButton>
                  {localSpace.truncated && (
                    <Text role="status" size="xs" c="orange">
                      {t(
                        '目录扫描只显示前 200 项及前 4 层内容，部分文件可能未列出。请缩小绑定范围后重试。'
                      )}
                    </Text>
                  )}
                  {localSpace.entries.filter((item) => item.parentPath === localSubPath).length ? (
                    <Stack gap={4}>
                      {localSpace.entries
                        .filter((item) => item.parentPath === localSubPath)
                        .map((item) => (
                          <Group
                            key={item.path}
                            justify="space-between"
                            px={8}
                            py={5}
                            style={{ borderRadius: 7, background: 'var(--nex-subtle)' }}
                          >
                            <UnstyledButton
                              onClick={() => {
                                if (item.kind === 'folder') {
                                  setLocalSubPath(item.path);
                                } else {
                                  setLocalPreview(item);
                                }
                              }}
                              style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}
                            >
                              {item.kind === 'folder' ? (
                                <Folder size={14} />
                              ) : (
                                <FileText size={14} />
                              )}
                              <Text size="xs" fw={item.kind === 'folder' ? 600 : 400} truncate>
                                {item.name}
                              </Text>
                            </UnstyledButton>
                            <Text size="xs" c="dimmed">
                              {item.kind === 'folder' ? t('本地文件夹') : fileSize(item.size)}
                            </Text>
                          </Group>
                        ))}
                    </Stack>
                  ) : (
                    <Text size="xs" c="dimmed">
                      {localSpace.truncated
                        ? t('此目录暂无已扫描条目；扫描范围有限，不能确认目录为空。')
                        : t('当前本地目录为空，上传的文件将直接落盘至此目录。')}
                    </Text>
                  )}
                </Stack>
              )}
            </Stack>
          </Paper>
          {storageMode === 'cloud' && (
            <>
              {trash ? (
                <Text fw={550}>{t('回收站')}</Text>
              ) : (
                <Breadcrumbs separator={<ChevronRight size={13} />}>
                  <UnstyledButton
                    className={classes.fileBreadcrumb}
                    {...dropProps(null)}
                    onClick={() => navigate(null)}
                    aria-label={t('返回个人空间根目录')}
                  >
                    <Group gap={6}>
                      <Home size={14} />
                      <Text size="sm">{t('个人空间')}</Text>
                    </Group>
                  </UnstyledButton>
                  {ancestors.map((entry) => (
                    <UnstyledButton
                      key={entry.id}
                      className={classes.fileBreadcrumb}
                      {...dropProps(entry.id)}
                      onClick={() => navigate(entry.id)}
                    >
                      <Text size="sm">{entry.name}</Text>
                    </UnstyledButton>
                  ))}
                </Breadcrumbs>
              )}
              <PersonalSpaceStatus />
              <Group justify="space-between" gap="sm">
                <TextInput
                  aria-label={t('搜索个人文件')}
                  placeholder={t('搜索当前文件夹')}
                  leftSection={<Search size={14} />}
                  value={query}
                  onChange={(event) => setQuery(event.currentTarget.value)}
                  style={{ flex: 1, minWidth: 150 }}
                />
                {!trash && (
                  <Group gap={7}>
                    <Menu>
                      <Menu.Target>
                        <Button variant="default" leftSection={<Plus size={14} />}>
                          {t('新建')}
                        </Button>
                      </Menu.Target>
                      <Menu.Dropdown>
                        <Menu.Item
                          onClick={() => {
                            setName('');
                            setRename('folder');
                          }}
                        >
                          {t('文件夹')}
                        </Menu.Item>
                        <Menu.Item
                          onClick={() =>
                            setEditor({ entry: null, name: t('未命名.md'), content: '' })
                          }
                        >
                          {t('文本 / 代码文件')}
                        </Menu.Item>
                      </Menu.Dropdown>
                    </Menu>
                    <FileButton multiple onChange={upload}>
                      {(props) => (
                        <Button {...props} loading={busy} leftSection={<Upload size={14} />}>
                          {t('上传文件')}
                        </Button>
                      )}
                    </FileButton>
                  </Group>
                )}
              </Group>
              <div className={classes.tableBox}>
                <DataTable
                  records={records}
                  minHeight={320}
                  noRecordsText={trash ? t('回收站为空') : t('这个文件夹还没有文件')}
                  verticalSpacing="md"
                  highlightOnHover
                  rowClassName={classes.fileRow}
                  onRowClick={({ record, index, event }) =>
                    !trash && selectEntry(record, index, event)
                  }
                  onRowDoubleClick={({ record }) => !trash && openFile(record)}
                  customRowAttributes={(entry) => ({
                    tabIndex: trash ? undefined : 0,
                    'aria-selected': !trash && selected.some((record) => record.id === entry.id),
                    'data-file-selected':
                      !trash && selected.some((record) => record.id === entry.id),
                    draggable: !trash,
                    onKeyDown: (event: React.KeyboardEvent) => {
                      if (trash || event.target !== event.currentTarget) {
                        return;
                      }
                      if (event.key === 'Enter') {
                        openFile(entry);
                      } else if (event.key === ' ') {
                        event.preventDefault();
                        setSelected([entry]);
                        selectionAnchor.current = entry.id;
                      }
                    },
                    onDragStart: (event: DragEvent) => {
                      const isSelected = selected.some((record) => record.id === entry.id);
                      dragging.current = isSelected
                        ? selected.map((record) => record.id)
                        : [entry.id];
                      event.dataTransfer.effectAllowed = 'move';
                      event.dataTransfer.setData('application/x-nex-personal-files', entry.id);
                      if (!isSelected) {
                        setSelected([entry]);
                        selectionAnchor.current = entry.id;
                      }
                    },
                    onDragEnd: resetDrag,
                    ...(!trash && entry.kind === 'folder' ? dropProps(entry.id) : {}),
                  })}
                  columns={[
                    {
                      accessor: 'name',
                      title: t('名称'),
                      render: (entry) => (
                        <Group gap={9} wrap="nowrap">
                          {entry.kind === 'folder' ? (
                            <Folder size={18} color="var(--nex-accent)" />
                          ) : (
                            <FileText size={18} color="var(--nex-muted)" />
                          )}
                          <Text size="sm" truncate>
                            {entry.name}
                          </Text>
                        </Group>
                      ),
                    },
                    {
                      accessor: 'size',
                      title: t('大小'),
                      width: 95,
                      render: (entry) =>
                        entry.kind === 'folder' ? t('文件夹') : fileSize(entry.size),
                    },
                    {
                      accessor: 'updatedAt',
                      title: t('更新'),
                      width: 110,
                      visibleMediaQuery: '(min-width: 650px)',
                      render: (entry) =>
                        entry.updatedAt ? dateLabel(entry.updatedAt, language) : '—',
                    },
                    { accessor: 'actions', title: '', width: 45, render: itemMenu },
                  ]}
                />
              </div>
              {!trash && selected.length > 0 && (
                <Group>
                  <Text size="sm">
                    {t('已选')}
                    {selected.length}
                    {t('项')}
                  </Text>
                  <Button
                    size="compact-xs"
                    variant="light"
                    color="gray"
                    onClick={() => {
                      setMoving(selected.map((entry) => entry.id));
                      setTarget(folderId);
                    }}
                  >
                    {t('移动')}
                  </Button>
                  <Button
                    size="compact-xs"
                    variant="light"
                    color="red"
                    onClick={() => setDeleting(selected.map((entry) => entry.id))}
                  >
                    {t('移至回收站')}
                  </Button>
                </Group>
              )}
            </>
          )}
        </Stack>
      </ResizableDrawer>
      <Modal
        opened={storageMode === 'cloud' && !!rename}
        onClose={() => setRename(null)}
        title={rename === 'folder' ? t('新建文件夹') : t('重命名')}
        centered
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            saveName();
          }}
        >
          <TextInput
            autoFocus
            label={t('名称')}
            required
            value={name}
            onChange={(event) => setName(event.currentTarget.value)}
          />
          <Group justify="flex-end" mt="xl">
            <Button variant="default" onClick={() => setRename(null)}>
              {t('取消')}
            </Button>
            <Button type="submit">{t('保存')}</Button>
          </Group>
        </form>
      </Modal>
      <Modal
        opened={storageMode === 'cloud' && !!editor}
        onClose={() => setEditor(null)}
        title={editor?.entry ? t('编辑文件') : t('新建文件')}
        size="min(1120px, calc(100vw - 40px))"
        centered
      >
        {editor && (
          <Stack gap={20}>
            <TextInput
              label={t('文件名称')}
              value={editor.name}
              onChange={(event) => setEditor({ ...editor, name: event.currentTarget.value })}
            />
            <CodeEditor
              value={editor.content}
              language={
                editor.name.endsWith('.json')
                  ? 'json'
                  : editor.name.endsWith('.py')
                    ? 'python'
                    : 'markdown'
              }
              onChange={(content) => setEditor({ ...editor, content })}
            />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setEditor(null)}>
                {t('取消')}
              </Button>
              <Button loading={busy} onClick={saveEditor}>
                {t('保存文件')}
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>
      {storageMode === 'local' && localSpace.connected && localPreview && (
        <LocalFilePreview
          key={localPreview.path}
          file={localPreview}
          onClose={() => setLocalPreview(null)}
        />
      )}
      <Modal
        opened={storageMode === 'cloud' && moving.length > 0}
        onClose={() => setMoving([])}
        title={t('移动到文件夹')}
        centered
      >
        <Stack>
          <Select
            label={t('目标文件夹')}
            searchable
            allowDeselect={false}
            value={target ?? 'root'}
            onChange={(value) => setTarget(value === 'root' ? null : value)}
            data={[
              { value: 'root', label: t('个人空间 / 根目录') },
              ...folders
                .filter((entry) => !moving.includes(entry.id))
                .map((entry) => ({ value: entry.id, label: personalFilePath(entries, entry.id) })),
            ]}
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setMoving([])}>
              {t('取消')}
            </Button>
            <Button
              onClick={async () => {
                if (await update((current) => movePersonalEntries(current, moving, target))) {
                  setMoving([]);
                  setSelected([]);
                }
              }}
            >
              {t('移动')}
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal
        opened={storageMode === 'cloud' && deleting.length > 0}
        onClose={() => setDeleting([])}
        title={t('移至回收站')}
        centered
      >
        <Text size="sm">
          {t('将选中的')}
          {deleting.length}
          {t('项移至回收站？文件夹中的内容会一起移入，之后可恢复。')}
        </Text>
        <Group justify="flex-end" mt="xl">
          <Button variant="default" onClick={() => setDeleting([])}>
            {t('取消')}
          </Button>
          <Button
            color="red"
            onClick={async () => {
              if (await update((current) => deleting.reduce(trashPersonalEntry, current))) {
                setDeleting([]);
                setSelected([]);
              }
            }}
          >
            {t('移至回收站')}
          </Button>
        </Group>
      </Modal>
    </>
  );
}
