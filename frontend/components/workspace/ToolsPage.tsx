'use client';

import { useState } from 'react';
import { Bot, LayoutGrid, List, MoreHorizontal, Plug, Plus, Search } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { Group, SimpleGrid, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSegments as SegmentedControl } from '@/components/ui/AppSegments';
import { canEditResource, type Resource, type Service } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import { EmptyView, PageHeading } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import { ConnectedCapabilities } from './ConnectedCapabilities';
import { McpConfigEditor } from './McpConfigEditor';
import { SubagentEditor } from './SubagentEditor';
import classes from '../platform/platform.module.css';

type Editor = { kind: 'MCP'; resource?: Resource } | { kind: 'agent'; service?: Service };

/** Workspace for registered backend capabilities and local tool configuration. */
export function ToolsPage() {
  const t = useUiText();
  const { state, update } = usePlatform();
  const { session } = useBackend();
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [layout, setLayout] = useState('list');
  const [editor, setEditor] = useState<Editor | null>(null);
  const [deleting, setDeleting] = useState<{ id: string; kind: string; name: string } | null>(null);
  const tools = [
    ...state.resources
      .filter((item) => item.section === 'tools' && item.kind === 'MCP')
      .map((item) => ({
        ...item,
        type: item.kind,
        editable: canEditResource(state, item),
        agent: false,
      })),
    ...state.services
      .filter((item) => item.kind === 'agent')
      .map((item) => ({ ...item, type: 'Subagent', editable: true, agent: true })),
  ].filter(
    (item) =>
      (filter === 'all' || (filter === 'agent' ? item.agent : item.type === 'MCP')) &&
      `${item.name} ${item.description}`.toLowerCase().includes(query.toLowerCase())
  );
  const open = (id: string, agent: boolean) => {
    if (agent) {
      const service = state.services.find((item) => item.id === id && item.kind === 'agent');
      if (service) {
        setEditor({ kind: 'agent', service });
      }
      return;
    }
    const resource = state.resources.find((item) => item.id === id && item.kind === 'MCP');
    if (resource) {
      setEditor({ kind: 'MCP', resource });
    }
  };
  const remove = async () => {
    if (!deleting) {
      return;
    }
    const original =
      deleting.kind === 'Subagent'
        ? state.services.find((item) => item.id === deleting.id)
        : state.resources.find((item) => item.id === deleting.id);
    if (!original) {
      return;
    }
    if (
      await update((current) =>
        deleting.kind === 'Subagent'
          ? { ...current, services: current.services.filter((item) => item.id !== deleting.id) }
          : { ...current, resources: current.resources.filter((item) => item.id !== deleting.id) }
      )
    ) {
      setDeleting(null);
    }
  };
  const toolMenu = (item: (typeof tools)[number]) => (
    <Menu>
      <Menu.Target>
        <ActionIcon
          className={classes.cardMenu}
          variant="subtle"
          color="gray"
          onClick={(event) => event.stopPropagation()}
          aria-label={t('{value0}的工具操作', { value0: item.name })}
        >
          <MoreHorizontal size={17} />
        </ActionIcon>
      </Menu.Target>
      <Menu.Dropdown onClick={(event) => event.stopPropagation()}>
        <Menu.Item onClick={() => open(item.id, item.agent)}>
          {item.editable && (item.agent || item.type === 'MCP') ? t('编辑') : t('查看详情')}
        </Menu.Item>
        {item.editable && (item.agent || ('scope' in item && item.scope === 'personal')) && (
          <Menu.Item
            color="red"
            onClick={() => setDeleting({ id: item.id, name: item.name, kind: item.type })}
          >
            {t('删除工具')}
          </Menu.Item>
        )}
      </Menu.Dropdown>
    </Menu>
  );
  if (editor?.kind === 'agent') {
    return <SubagentEditor service={editor.service} onClose={() => setEditor(null)} />;
  }
  return (
    <div className={classes.page}>
      <PageHeading
        title={t('工具')}
        description={
          session
            ? t('执行业务能力，管理 MCP 服务和 Subagent 配置。')
            : t('管理 MCP 服务和对话中可选的 Subagent。')
        }
        action={
          <Menu>
            <Menu.Target>
              <Button leftSection={<Plus size={15} />}>{t('添加工具')}</Button>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Item
                leftSection={<Plug size={15} />}
                onClick={() => setEditor({ kind: 'MCP' })}
              >
                {t('添加 MCP 服务')}
              </Menu.Item>
              <Menu.Item
                leftSection={<Bot size={15} />}
                onClick={() => setEditor({ kind: 'agent' })}
              >
                {t('创建 Subagent')}
              </Menu.Item>
            </Menu.Dropdown>
          </Menu>
        }
      />
      {session && (
        <>
          <ConnectedCapabilities />
          <Text component="h2" size="lg" fw={600} mb={12}>
            {t('工具配置')}
          </Text>
        </>
      )}
      <Group justify="space-between" mb={25}>
        <TextInput
          aria-label={t('搜索工具')}
          placeholder={t('搜索工具')}
          leftSection={<Search size={15} />}
          value={query}
          onChange={(event) => setQuery(event.currentTarget.value)}
          maw="100%"
        />
        <Group gap={8}>
          <SegmentedControl
            aria-label={t('工具类型')}
            value={filter}
            onChange={setFilter}
            data={[
              { value: 'all', label: t('全部') },
              { value: 'mcp', label: 'MCP' },
              { value: 'agent', label: 'Subagent' },
            ]}
          />
          <ActionIcon
            variant={layout === 'grid' ? 'light' : 'subtle'}
            color="gray"
            aria-label={t('工具卡片视图')}
            aria-pressed={layout === 'grid'}
            onClick={() => setLayout('grid')}
          >
            <LayoutGrid size={17} />
          </ActionIcon>
          <ActionIcon
            variant={layout === 'list' ? 'light' : 'subtle'}
            color="gray"
            aria-label={t('工具列表视图')}
            aria-pressed={layout === 'list'}
            onClick={() => setLayout('list')}
          >
            <List size={17} />
          </ActionIcon>
        </Group>
      </Group>
      {tools.length > 0 &&
        (layout === 'list' ? (
          <div className={classes.tableBox}>
            <DataTable
              records={tools}
              highlightOnHover
              verticalSpacing="sm"
              onRowClick={({ record }) => open(record.id, record.agent)}
              columns={[
                {
                  accessor: 'name',
                  title: t('名称'),
                  render: (item) => (
                    <UnstyledButton onClick={() => open(item.id, item.agent)}>
                      <Group gap={10} wrap="nowrap">
                        {item.agent ? <Bot size={17} /> : <Plug size={17} />}
                        <div>
                          <Text size="sm" fw={550}>
                            {item.name}
                          </Text>
                          <Text size="xs" c="dimmed" lineClamp={1}>
                            {item.description}
                          </Text>
                        </div>
                      </Group>
                    </UnstyledButton>
                  ),
                },
                { accessor: 'type', title: t('类型'), width: 120 },
                { accessor: 'actions', title: '', width: 48, render: toolMenu },
              ]}
            />
          </div>
        ) : (
          <SimpleGrid cols={{ base: 1, sm: 2, xl: 3 }} spacing={18}>
            {tools.map((item) => (
              <div key={item.id} className={classes.resourceCard}>
                <Group justify="space-between" mb={21}>
                  <div className={classes.iconTile}>
                    {item.agent ? (
                      <Bot size={22} strokeWidth={1.5} />
                    ) : (
                      <Plug size={22} strokeWidth={1.5} />
                    )}
                  </div>
                  {toolMenu(item)}
                </Group>
                <UnstyledButton
                  className={classes.cardOpen}
                  onClick={() => open(item.id, item.agent)}
                  w="100%"
                >
                  <Text className={classes.resourceTitle}>{item.name}</Text>
                  <Text size="xs" c="dimmed" lh={1.9} mt={9} mih={43} lineClamp={2}>
                    {item.description || t('添加描述，说明工具的能力与适用场景。')}
                  </Text>
                </UnstyledButton>
                <Group mt={18}>
                  <Badge variant="light" color="gray" fw={400} size="xs">
                    {item.type}
                  </Badge>
                  <Text size="xs" c="dimmed">
                    {'scope' in item && item.scope === 'enterprise'
                      ? item.editable
                        ? t('企业 · 可编辑')
                        : t('企业 · 只读')
                      : t('个人配置')}
                  </Text>
                </Group>
              </div>
            ))}
          </SimpleGrid>
        ))}
      {!tools.length && (
        <EmptyView
          title={t('还没有匹配的工具')}
          description={t('添加 MCP 服务或创建 Subagent。')}
        />
      )}
      {editor?.kind === 'MCP' && (
        <McpConfigEditor resource={editor.resource} onClose={() => setEditor(null)} />
      )}
      <Modal opened={!!deleting} onClose={() => setDeleting(null)} title={t('删除工具')} centered>
        <Text size="sm">
          {t('删除“')}
          {deleting?.name}
          {t('”的配置？不会操作外部服务。')}
        </Text>
        <Group justify="flex-end" mt="xl">
          <Button variant="default" onClick={() => setDeleting(null)}>
            {t('取消')}
          </Button>
          <Button color="red" onClick={remove}>
            {t('删除')}
          </Button>
        </Group>
      </Modal>
    </div>
  );
}
