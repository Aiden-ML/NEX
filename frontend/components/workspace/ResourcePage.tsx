'use client';

import { useEffect, useRef, useState } from 'react';
import {
  BookOpen,
  Braces,
  Database,
  FileText,
  LayoutGrid,
  List,
  MoreHorizontal,
  Plus,
  Search,
  ShieldCheck,
  Upload,
  Wrench,
  X,
} from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { Dropzone } from '@/components/ui/AppDropzone';
import { AppTextarea as Textarea, AppInput as TextInput } from '@/components/ui/AppField';
import { Box, Group, SimpleGrid, Stack, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { AppModal as Modal } from '@/components/ui/AppModal';
import {
  AppMultiSelect as MultiSelect,
  AppTagsInput as TagsInput,
} from '@/components/ui/AppMultiSelect';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { Card, Divider, FileButton } from '@/components/ui/AppSurface';
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group';
import { notifications } from '@/lib/notifications';
import {
  canEditResource,
  canViewResource,
  dateLabel,
  fileSize,
  sections,
  type Resource,
  type WorkspaceSection,
} from '@/lib/platform';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { CodeEditor } from '../platform/CodeEditor';
import { EmptyView, PageHeading, PreviewNotice } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import { ResizableDrawer } from '../platform/ResizableDrawer';
import { KnowledgeCard } from './KnowledgeCard';
import { PersonalFiles } from './PersonalFiles';
import { ScopeSelect } from './ScopeSelect';
import classes from '../platform/platform.module.css';
import gallery from './resourceGallery.module.css';

const icons = { knowledge: BookOpen, databases: Database, skills: Braces, tools: Wrench };
const descriptions = {
  knowledge: '让资料有序沉淀，让知识随时可用。',
  databases: '管理个人数据连接，查阅获授权的企业数据。',
  skills: '把工作方法整理成可复用的技能。',
  tools: '连接工具，为助手扩展工作能力。',
};
const kinds = {
  knowledge: ['文件知识库'],
  databases: ['PostgreSQL', 'MySQL', 'SQLite'],
  skills: ['Skill'],
  tools: ['MCP', 'HTTP', 'Python'],
};

/** Resource catalogue and complete edit/details drawers. Files are metadata previews; no content is uploaded. */
export function ResourcePage({
  section,
  enterprise = false,
  embedded = false,
  focusResource,
  focusFile,
  focusPersonalFile,
  onCloseFocus,
}: {
  section: WorkspaceSection;
  enterprise?: boolean;
  embedded?: boolean;
  focusResource?: string | null;
  focusFile?: string | null;
  focusPersonalFile?: string | null;
  onCloseFocus?: () => void;
}) {
  const t = useUiText();
  const language = useUiLanguage();
  const { state, update } = usePlatform();
  const Icon = icons[section];
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState('all');
  const [layout, setLayout] = useState('grid');
  const [sort, setSort] = useState('updated');
  const [draft, setDraft] = useState<Resource | null>(null);
  const [deleting, setDeleting] = useState<Resource | null>(null);
  const [fileQuery, setFileQuery] = useState('');
  const [previewFile, setPreviewFile] = useState<Resource['files'][number] | null>(null);
  const didOpenFocus = useRef(false);
  useEffect(() => {
    if (!focusResource || didOpenFocus.current) {
      return;
    }
    const target = state.resources.find(
      (item) =>
        item.id === focusResource && item.section === section && canViewResource(state, item)
    );
    if (target) {
      didOpenFocus.current = true;
      setDraft(structuredClone(target));
      setPreviewFile(target.files.find((file) => file.id === focusFile) ?? null);
    }
  }, [focusResource, focusFile, state, section]);
  const closeResource = () => {
    setDraft(null);
    setPreviewFile(null);
    if (focusResource) {
      onCloseFocus?.();
    }
  };
  const canEdit =
    !draft ||
    canEditResource(
      state,
      state.resources.find((item) => item.id === draft.id) ?? draft,
      enterprise
    );
  const showPersonalSpace = section === 'knowledge' && !enterprise;
  const isKnowledgeGallery = section === 'knowledge' && !embedded;
  const isReadOnlyCatalogue = !canEdit && (section === 'knowledge' || section === 'databases');
  const allResources = state.resources.filter(
    (item) =>
      item.section === section &&
      canViewResource(state, item) &&
      (!enterprise || item.scope === 'enterprise')
  );
  const resources = allResources
    .filter(
      (item) =>
        `${item.name} ${item.description} ${item.tags.join(' ')}`
          .toLocaleLowerCase()
          .includes(query.trim().toLocaleLowerCase()) &&
        (scope === 'all' || item.scope === scope)
    )
    .sort((left, right) =>
      sort === 'name'
        ? left.name.localeCompare(right.name, language)
        : right.updatedAt.localeCompare(left.updatedAt)
    );
  const create = () => {
    setFileQuery('');
    setDraft({
      id: '',
      section,
      name: '',
      description: '',
      scope: enterprise ? 'enterprise' : 'personal',
      tags: [],
      kind: kinds[section][0],
      content: '',
      endpoint: '',
      updatedAt: new Date().toISOString(),
      files: [],
    });
  };
  const open = (item: Resource) => {
    setFileQuery('');
    setDraft(structuredClone(item));
  };
  const save = async () => {
    if (!draft || !canEdit || !draft.name.trim()) {
      return;
    }
    const record = {
      ...draft,
      id: draft.id || crypto.randomUUID(),
      name: draft.name.trim(),
      updatedAt: new Date().toISOString(),
    };
    if (
      await update((current) => {
        const existing = current.resources.find((item) => item.id === record.id);
        if (existing && !canEditResource(current, existing, enterprise)) {
          throw new Error(t('编辑授权已变更，请重新打开资源'));
        }
        return {
          ...current,
          resources: existing
            ? current.resources.map((item) => (item.id === record.id ? record : item))
            : [...current.resources, record],
        };
      })
    ) {
      closeResource();
      notifications.show({ message: t('资源配置已保存到本机预览') });
    }
  };
  const duplicate = async (item: Resource) => {
    if (item.scope !== 'personal') {
      return;
    }
    const copy = {
      ...structuredClone(item),
      id: crypto.randomUUID(),
      name: t('{value0}（副本）', { value0: item.name }),
      scope: 'personal' as const,
      updatedAt: new Date().toISOString(),
    };
    if (await update((current) => ({ ...current, resources: [...current.resources, copy] }))) {
      notifications.show({ message: t('已创建个人资源副本') });
    }
  };
  const remove = async () => {
    if (!deleting) {
      return;
    }
    const original = deleting;
    if (original.scope === 'enterprise' && !(enterprise && state.profile.role === 'admin')) {
      return;
    }
    if (
      await update((current) => ({
        ...current,
        resources: current.resources.filter((item) => item.id !== original.id),
      }))
    ) {
      setDeleting(null);
      notifications.show({
        title: t('已移除资源记录'),
        message: (
          <Group justify="space-between">
            <span>{t('源文件和数据库未被操作。')}</span>
            <Button
              size="compact-xs"
              variant="subtle"
              onClick={async () =>
                await update((current) =>
                  current.resources.some((item) => item.id === original.id)
                    ? current
                    : { ...current, resources: [...current.resources, original] }
                )
              }
            >
              {t('撤销')}
            </Button>
          </Group>
        ),
        autoClose: false,
      });
    }
  };
  const addFiles = (files: File[]) =>
    setDraft((current) =>
      current
        ? {
            ...current,
            files: [
              ...current.files,
              ...files.map((file) => ({
                id: crypto.randomUUID(),
                name: file.name,
                size: file.size,
                type: file.type,
              })),
            ],
          }
        : current
    );
  const resourceMenu = (item: Resource) =>
    canEditResource(state, item, enterprise) && (
      <Menu position="bottom-end" width={165}>
        <Menu.Target>
          <ActionIcon
            className={classes.cardMenu}
            variant="subtle"
            color="gray"
            aria-label={t('{value0}的操作', { value0: item.name })}
            onClick={(event) => event.stopPropagation()}
          >
            <MoreHorizontal size={17} />
          </ActionIcon>
        </Menu.Target>
        <Menu.Dropdown onClick={(event) => event.stopPropagation()}>
          <Menu.Item onClick={() => open(item)}>{t('编辑')}</Menu.Item>
          {item.scope === 'personal' && (
            <Menu.Item onClick={() => duplicate(item)}>{t('创建副本')}</Menu.Item>
          )}
          {(item.scope === 'personal' || (enterprise && state.profile.role === 'admin')) && (
            <Menu.Item color="red" onClick={() => setDeleting(item)}>
              {t('移除资源记录')}
            </Menu.Item>
          )}
        </Menu.Dropdown>
      </Menu>
    );

  return (
    <>
      <div
        className={
          embedded ? undefined : `${classes.page} ${isKnowledgeGallery ? gallery.page : ''}`
        }
      >
        <PageHeading
          title={
            enterprise
              ? t('企业{section}', { section: t(sections[section]) })
              : t(sections[section])
          }
          description={t(descriptions[section])}
          action={
            <Group gap={8}>
              {section === 'skills' && !enterprise && (
                <FileButton
                  accept=".md,.markdown"
                  onChange={async (file) => {
                    if (!file) {
                      return;
                    }
                    try {
                      setDraft({
                        id: '',
                        section: 'skills',
                        kind: 'Skill',
                        name: file.name.replace(/\.md$|\.markdown$/i, ''),
                        description: '',
                        scope: 'personal',
                        tags: ['Skill'],
                        content: await file.text(),
                        endpoint: '',
                        updatedAt: new Date().toISOString(),
                        files: [],
                      });
                    } catch {
                      notifications.show({ color: 'red', message: t('无法读取 Skill 文件') });
                    }
                  }}
                >
                  {(props) => (
                    <Button {...props} variant="default" leftSection={<Upload size={14} />}>
                      {t('导入 Skill')}
                    </Button>
                  )}
                </FileButton>
              )}
              <Button leftSection={<Plus size={15} />} onClick={create}>
                {section === 'databases' || section === 'tools' ? t('添加') : t('新建')}
                {t(sections[section])}
              </Button>
            </Group>
          }
        />
        <Group
          justify="space-between"
          mb={20}
          gap="md"
          className={isKnowledgeGallery ? gallery.toolbar : undefined}
        >
          <Group gap="sm" w={{ base: '100%', sm: 'auto' }}>
            <TextInput
              w={{ base: '100%', sm: 260 }}
              maw="100%"
              aria-label={t('搜索{value0}', { value0: t(sections[section]) })}
              placeholder={t('搜索{value0}', { value0: t(sections[section]) })}
              leftSection={<Search size={15} />}
              value={query}
              onChange={(event) => setQuery(event.currentTarget.value)}
            />
          </Group>
          <Group gap={8}>
            {!enterprise && <ScopeSelect value={scope} onChange={setScope} />}
            <Select
              w={{ base: 112, sm: 125 }}
              aria-label={t('资源排序')}
              value={sort}
              onChange={(value) => setSort(value ?? 'updated')}
              data={[
                { value: 'updated', label: t('最近更新') },
                { value: 'name', label: t('名称排序') },
              ]}
              allowDeselect={false}
            />
            <div role="group" aria-label={t('资源视图')}>
              <ToggleGroup
                type="single"
                value={layout}
                onValueChange={(value) => {
                  if (value === 'grid' || value === 'list') {
                    setLayout(value);
                  }
                }}
              >
                <ToggleGroupItem value="grid" aria-label={t('卡片视图')}>
                  <LayoutGrid size={16} />
                </ToggleGroupItem>
                <ToggleGroupItem value="list" aria-label={t('列表视图')}>
                  <List size={16} />
                </ToggleGroupItem>
              </ToggleGroup>
            </div>
          </Group>
        </Group>
        {resources.length > 0 || showPersonalSpace ? (
          layout === 'grid' ? (
            <SimpleGrid cols={{ base: 1, sm: 2, xl: 3 }} spacing={18}>
              {showPersonalSpace && (
                <PersonalFiles featured focusFile={focusPersonalFile} onCloseFocus={onCloseFocus} />
              )}
              {resources.map((item) =>
                isKnowledgeGallery ? (
                  <KnowledgeCard
                    key={item.id}
                    resource={item}
                    editable={canEditResource(state, item, enterprise)}
                    menu={resourceMenu(item)}
                    onOpen={() => open(item)}
                  />
                ) : (
                  <Card
                    key={item.id}
                    className={classes.resourceCard}
                    padding={18}
                    radius={12}
                    withBorder
                  >
                    <Group gap={12} wrap="nowrap" mb={12}>
                      <div className={classes.iconTile}>
                        <Icon size={19} strokeWidth={1.6} />
                      </div>
                      <Box flex={1} miw={0}>
                        <UnstyledButton
                          className={classes.cardOpen}
                          onClick={() => open(item)}
                          w="100%"
                        >
                          <Text className={classes.resourceTitle} truncate>
                            {item.name}
                          </Text>
                        </UnstyledButton>
                      </Box>
                      {resourceMenu(item)}
                    </Group>
                    <Text size="sm" c="dimmed" lineClamp={2} lh={1.65} mih={43}>
                      {item.description || t('添加描述，说明这份资源的用途。')}
                    </Text>
                    <Group gap={6} mt={12} mb={16}>
                      {item.tags.map((tag) => (
                        <Badge key={tag} variant="light" color="gray" fw={400} size="xs">
                          {tag}
                        </Badge>
                      ))}
                    </Group>
                    <Card.Section withBorder inheritPadding py={12} mt="auto">
                      <Group justify="space-between">
                        <Text size="xs" c="dimmed">
                          {section === 'knowledge'
                            ? t('{value0} 个文件', { value0: item.files.length })
                            : section === 'skills'
                              ? 'Skill'
                              : item.kind}
                        </Text>
                        <Group gap={5}>
                          {item.scope === 'enterprise' ? (
                            <ShieldCheck size={12} color="var(--nex-muted)" />
                          ) : null}
                          <Text size="xs" c="dimmed">
                            {item.scope === 'enterprise'
                              ? canEditResource(state, item, enterprise)
                                ? t('企业 · 可编辑')
                                : t('企业 · 只读')
                              : t('个人')}
                          </Text>
                        </Group>
                      </Group>
                    </Card.Section>
                  </Card>
                )
              )}
            </SimpleGrid>
          ) : (
            <div>
              {showPersonalSpace && (
                <div className={classes.personalListCard}>
                  <PersonalFiles focusFile={focusPersonalFile} onCloseFocus={onCloseFocus} />
                </div>
              )}
              <div className={classes.tableBox}>
                <DataTable
                  minHeight={250}
                  records={resources}
                  highlightOnHover
                  verticalSpacing="md"
                  onRowClick={({ record }) => open(record)}
                  columns={[
                    {
                      accessor: 'name',
                      title: t('名称'),
                      render: (item) => (
                        <Group gap={10}>
                          <Icon size={17} color="var(--nex-muted)" />
                          <Text size="sm" fw={500}>
                            {item.name}
                          </Text>
                        </Group>
                      ),
                    },
                    {
                      accessor: 'scope',
                      title: t('范围'),
                      width: 100,
                      render: (item) => (item.scope === 'personal' ? t('个人') : t('企业授权')),
                    },
                    {
                      accessor: 'updatedAt',
                      title: t('更新于'),
                      width: 110,
                      render: (item) => dateLabel(item.updatedAt, language),
                    },
                    { accessor: 'actions', title: '', width: 48, render: resourceMenu },
                  ]}
                />
              </div>
            </div>
          )
        ) : (
          <EmptyView
            title={t('没有匹配的资源')}
            description={t('试试其他关键词，或新建一份属于你的资源。')}
          />
        )}
        <Group mt={24} gap={6}>
          <Text size="xs" c="dimmed">
            {allResources.length}
            {t('份资源')}
          </Text>
          <Text size="xs" c="dimmed">
            {t('· 示例数据与本机草稿')}
          </Text>
        </Group>
      </div>
      <ResizableDrawer
        paneId="resource-details"
        defaultWidth={720}
        opened={draft !== null}
        onClose={closeResource}
        title={draft?.id ? draft.name : t('新建{value0}', { value0: t(sections[section]) })}
      >
        {draft && (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              save();
            }}
          >
            <Stack gap={24}>
              {!canEdit && !isReadOnlyCatalogue && (
                <PreviewNotice>
                  {t('这是已授权的企业资源，当前页面仅供查阅。企业内容由管理员维护。')}
                </PreviewNotice>
              )}
              {enterprise && state.profile.role === 'admin' && draft.scope === 'enterprise' && (
                <MultiSelect
                  label={t('编辑授权')}
                  description={t(
                    '默认仅可查看。只有这里明确指定的成员可以在工作空间中编辑；权限仍需后端执行。'
                  )}
                  placeholder={t('选择允许编辑的成员')}
                  searchable
                  clearable
                  data={[
                    {
                      value: state.profile.id ?? 'preview-user',
                      label: t('{value0}（当前账号）', { value0: state.profile.name }),
                    },
                    ...state.members
                      .filter((member) => member.id !== state.profile.id)
                      .map((member) => ({ value: member.id, label: member.name })),
                  ]}
                  value={draft.editableBy ?? []}
                  onChange={(editableBy) => setDraft({ ...draft, editableBy })}
                />
              )}
              {!isReadOnlyCatalogue && (
                <>
                  <TextInput
                    label={t('名称')}
                    required
                    readOnly={!canEdit}
                    value={draft.name}
                    onChange={(event) => setDraft({ ...draft, name: event.currentTarget.value })}
                  />
                  <Textarea
                    label={t('描述')}
                    autosize
                    minRows={2}
                    readOnly={!canEdit}
                    value={draft.description}
                    onChange={(event) =>
                      setDraft({ ...draft, description: event.currentTarget.value })
                    }
                  />
                  <TagsInput
                    label={t('标签')}
                    placeholder={t('输入后按回车添加')}
                    readOnly={!canEdit}
                    value={draft.tags}
                    onChange={(tags) => setDraft({ ...draft, tags })}
                  />
                  {kinds[section].length > 1 && (
                    <Select
                      label={t('类型')}
                      data={kinds[section].map((value) => ({ value, label: t(value) }))}
                      value={draft.kind}
                      readOnly={!canEdit}
                      onChange={(kind) => kind && setDraft({ ...draft, kind })}
                    />
                  )}
                </>
              )}
              {section === 'knowledge' && (
                <>
                  <Divider label={t('资料文件')} labelPosition="left" />
                  {canEdit && (
                    <Dropzone
                      aria-label={t('选择知识库文件')}
                      onDrop={addFiles}
                      onReject={() =>
                        notifications.show({
                          color: 'orange',
                          message: t('单个文件请不超过 20 MB'),
                        })
                      }
                      maxSize={20 * 1024 * 1024}
                    >
                      <Group justify="center" gap="md" mih={105} style={{ pointerEvents: 'none' }}>
                        <Upload size={26} strokeWidth={1.4} />
                        <div>
                          <Text size="sm" fw={500}>
                            {t('拖入文件，或点击选择')}
                          </Text>
                          <Text size="xs" c="dimmed" mt={6}>
                            {t('当前仅记录文件信息，不上传文件内容')}
                          </Text>
                        </div>
                      </Group>
                    </Dropzone>
                  )}
                  <TextInput
                    aria-label={t('搜索知识库文件')}
                    placeholder={t('搜索文件名')}
                    leftSection={<Search size={14} />}
                    value={fileQuery}
                    onChange={(event) => setFileQuery(event.currentTarget.value)}
                  />
                  <div className={classes.tableBox}>
                    <DataTable
                      minHeight={180}
                      noRecordsText={t('还没有文件')}
                      records={draft.files.filter((file) => file.name.includes(fileQuery))}
                      verticalSpacing="sm"
                      columns={[
                        {
                          accessor: 'name',
                          title: t('文件名'),
                          render: (file) => (
                            <UnstyledButton onClick={() => setPreviewFile(file)}>
                              <Group gap={8} wrap="nowrap">
                                <FileText size={15} />
                                <Text size="sm" lineClamp={1}>
                                  {file.name}
                                </Text>
                              </Group>
                            </UnstyledButton>
                          ),
                        },
                        {
                          accessor: 'size',
                          title: t('大小'),
                          width: 85,
                          render: (file) => fileSize(file.size),
                        },
                        ...(canEdit
                          ? [
                              {
                                accessor: 'actions',
                                title: '',
                                width: 40,
                                render: (file: Resource['files'][number]) => (
                                  <ActionIcon
                                    variant="subtle"
                                    aria-label={t('移除文件 {value0}', { value0: file.name })}
                                    onClick={() =>
                                      setDraft({
                                        ...draft,
                                        files: draft.files.filter((item) => item.id !== file.id),
                                      })
                                    }
                                  >
                                    <X size={14} />
                                  </ActionIcon>
                                ),
                              },
                            ]
                          : []),
                      ]}
                    />
                  </div>
                </>
              )}
              {section === 'databases' && isReadOnlyCatalogue && (
                <Stack gap="sm">
                  <Text size="sm" fw={550}>
                    {t('获授权的表与视图')}
                  </Text>
                  {draft.content
                    .split('\n')
                    .map((name) => name.trim())
                    .filter(Boolean)
                    .map((name, index) => (
                      <Group key={`${name}-${index}`} gap={8}>
                        <Database size={14} />
                        <Text size="sm">{name}</Text>
                      </Group>
                    ))}
                  {!draft.content.trim() && (
                    <Text size="sm" c="dimmed">
                      {t('暂无可查看的表或视图。')}
                    </Text>
                  )}
                </Stack>
              )}
              {section === 'databases' && canEdit && (
                <>
                  <TextInput
                    label={draft.kind === 'SQLite' ? t('数据库文件标识') : t('连接地址')}
                    description={t('只保存配置草稿，不建立连接、不存储数据库密码。')}
                    placeholder={t('主机:端口/数据库名称')}
                    required
                    readOnly={!canEdit}
                    value={draft.endpoint}
                    onChange={(event) =>
                      setDraft({ ...draft, endpoint: event.currentTarget.value })
                    }
                  />
                  <Textarea
                    label={t('数据范围')}
                    description={t('每行填写一个表或视图，仅用于展示配置范围。')}
                    minRows={5}
                    autosize
                    readOnly={!canEdit}
                    value={draft.content}
                    onChange={(event) => setDraft({ ...draft, content: event.currentTarget.value })}
                  />
                </>
              )}
              {section === 'tools' && draft.kind === 'HTTP' && (
                <TextInput
                  label={t('工具地址')}
                  type="url"
                  required
                  readOnly={!canEdit}
                  value={draft.endpoint}
                  onChange={(event) => setDraft({ ...draft, endpoint: event.currentTarget.value })}
                />
              )}
              {(section === 'skills' || section === 'tools') && (
                <div>
                  <Text size="sm" mb={10}>
                    {section === 'skills'
                      ? 'SKILL.md'
                      : draft.kind === 'Python'
                        ? t('工具代码')
                        : t('请求定义')}
                  </Text>
                  <CodeEditor
                    value={draft.content}
                    readOnly={!canEdit}
                    language={
                      section === 'skills'
                        ? 'markdown'
                        : draft.kind === 'Python'
                          ? 'python'
                          : 'json'
                    }
                    onChange={(content) => setDraft({ ...draft, content })}
                  />
                </div>
              )}
              <Group justify="space-between" pt="md">
                {!isReadOnlyCatalogue && (
                  <Text size="xs" c="dimmed">
                    {t('本机预览配置')}
                  </Text>
                )}
                <Group>
                  <Button variant="default" onClick={closeResource}>
                    {t('关闭')}
                  </Button>
                  {canEdit && <Button type="submit">{t('保存')}</Button>}
                </Group>
              </Group>
            </Stack>
          </form>
        )}
      </ResizableDrawer>
      <Modal
        opened={previewFile !== null}
        onClose={() => setPreviewFile(null)}
        title={previewFile?.name}
        centered
      >
        <Stack>
          <Group>
            <FileText size={28} strokeWidth={1.4} />
            <div>
              <Text size="sm">{previewFile?.name}</Text>
              <Text size="xs" c="dimmed">
                {fileSize(previewFile?.size ?? 0)}
              </Text>
            </div>
          </Group>
          <PreviewNotice>
            {t('这里只保存了文件信息。连接文件服务后，才能预览和下载实际内容。')}
          </PreviewNotice>
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setPreviewFile(null)}>
              {t('关闭')}
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal
        opened={deleting !== null}
        onClose={() => setDeleting(null)}
        title={t('移除资源记录')}
        centered
      >
        <Text size="sm">
          {t('移除“')}
          {deleting?.name}
          {t('”的本机记录？不会操作源文件或数据库。')}
        </Text>
        <Group justify="flex-end" mt="xl">
          <Button variant="default" onClick={() => setDeleting(null)}>
            {t('取消')}
          </Button>
          <Button color="red" variant="light" onClick={remove}>
            {t('移除记录')}
          </Button>
        </Group>
      </Modal>
    </>
  );
}
