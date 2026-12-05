'use client';

import { useState, type FormEvent } from 'react';
import {
  Activity,
  BookOpen,
  Database,
  FilePlus2,
  Play,
  Plus,
  RefreshCw,
  Search,
  Shield,
  Trash2,
} from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { NumberInput } from '@/components/ui/AppInputs';
import { Group, SimpleGrid, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { Paper } from '@/components/ui/AppSurface';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import { notifications } from '@/lib/notifications';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { ResizableDrawer } from '../platform/ResizableDrawer';

type ManagedKb = {
  id: string;
  name: string;
  description: string;
  embeddingModel: string;
  chunkSize: number;
  chunkOverlap: number;
  docCount: number;
  chunkCount: number;
  aclRoles: string[];
  status: 'ready' | 'indexing' | 'paused';
  updatedAt: string;
};

const initialKbs: ManagedKb[] = [
  {
    id: 'kb-finance-2026',
    name: '2025-2026 财报与投研年报库',
    description: '上市公司年报、季度财务披露与投研摘要，支持数值精准引用。',
    embeddingModel: 'BGE-M3 + Reranker',
    chunkSize: 512,
    chunkOverlap: 64,
    docCount: 48,
    chunkCount: 22410,
    aclRoles: ['工程师', '数据维护师', '财务投研'],
    status: 'ready',
    updatedAt: '2026-11-29 18:10',
  },
  {
    id: 'kb-company-policy',
    name: '企业制度流程与法务条款库',
    description: '员工手册、研发发布流程、合同合规基线与安全规范。',
    embeddingModel: 'BGE-M3',
    chunkSize: 600,
    chunkOverlap: 80,
    docCount: 32,
    chunkCount: 8940,
    aclRoles: ['全员只读'],
    status: 'ready',
    updatedAt: '2026-11-29 16:40',
  },
  {
    id: 'kb-rd-specs',
    name: '产品研发规范与架构设计库',
    description: 'PRD 需求文档、接口契约、前端设计规范与事故复盘文档。',
    embeddingModel: 'BGE-M3 + Reranker',
    chunkSize: 512,
    chunkOverlap: 64,
    docCount: 64,
    chunkCount: 14820,
    aclRoles: ['工程师'],
    status: 'ready',
    updatedAt: '2026-11-29 14:20',
  },
];

type ManagedDb = {
  id: string;
  name: string;
  engine: 'PostgreSQL' | 'ClickHouse' | 'MySQL';
  host: string;
  database: string;
  readOnly: boolean;
  status: 'online' | 'testing' | 'disabled';
  tables: { name: string; rows: string; authorized: boolean; maskedCols: string }[];
  lastCheck: string;
};

const initialDbs: ManagedDb[] = [
  {
    id: 'db-biz-pg',
    name: '企业经营核心数仓 (PG)',
    engine: 'PostgreSQL',
    host: 'pg-warehouse.intranet:5432',
    database: 'rag_warehouse',
    readOnly: true,
    status: 'online',
    lastCheck: '18 ms · 正常',
    tables: [
      { name: 'financial_metrics_fact', rows: '142K', authorized: true, maskedCols: '无' },
      { name: 'knowledge_chunks', rows: '81.6K', authorized: true, maskedCols: 'raw_secret' },
      {
        name: 'department_budget_view',
        rows: '4.2K',
        authorized: true,
        maskedCols: 'approver_phone',
      },
      { name: 'hr_payroll_private', rows: '1.8K', authorized: false, maskedCols: '全部禁止' },
    ],
  },
  {
    id: 'db-log-ck',
    name: '调用日志与评测明细仓 (ClickHouse)',
    engine: 'ClickHouse',
    host: 'ck-analytics.intranet:8123',
    database: 'nex_telemetry',
    readOnly: true,
    status: 'online',
    lastCheck: '24 ms · 正常',
    tables: [
      { name: 'agent_trace_spans', rows: '2.4M', authorized: true, maskedCols: 'user_ip' },
      { name: 'eval_run_scores', rows: '186K', authorized: true, maskedCols: '无' },
      { name: 'model_token_usage_daily', rows: '64K', authorized: true, maskedCols: '无' },
    ],
  },
];

/** Dedicated Enterprise Knowledge Base Management Console inside Data Center. */
export function KnowledgeBaseManager() {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const [kbs, setKbs] = useState<ManagedKb[]>(initialKbs);
  const [query, setQuery] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [editing, setEditing] = useState<ManagedKb | null>(null);
  const [recallKb, setRecallKb] = useState<ManagedKb | null>(null);
  const [recallQuery, setRecallQuery] = useState('2026 年研发费用率同比变化是多少？');
  const [recallHits, setRecallHits] = useState<{ chunk: string; score: number; doc: string }[]>([]);
  const [form, setForm] = useState({
    name: '',
    description: '',
    embeddingModel: 'BGE-M3 + Reranker',
    chunkSize: 512,
    chunkOverlap: 64,
    aclRole: '全员只读',
  });

  const visible = kbs.filter((kb) =>
    `${kb.name} ${kb.description} ${kb.aclRoles.join(' ')}`
      .toLowerCase()
      .includes(query.trim().toLowerCase())
  );

  const submitCreate = (event: FormEvent) => {
    event.preventDefault();
    if (!form.name.trim()) {
      return;
    }
    const now = new Date().toLocaleString(locale, { hour12: false });
    if (editing) {
      setKbs((prev) =>
        prev.map((item) =>
          item.id === editing.id
            ? {
                ...item,
                name: form.name.trim(),
                description: form.description.trim(),
                embeddingModel: form.embeddingModel,
                chunkSize: form.chunkSize,
                chunkOverlap: form.chunkOverlap,
                aclRoles: [form.aclRole],
                updatedAt: now,
              }
            : item
        )
      );
      notifications.show({ message: t('已更新知识库「{v0}」配置', { v0: form.name.trim() }) });
    } else {
      setKbs((prev) => [
        {
          id: `kb-${crypto.randomUUID().slice(0, 6)}`,
          name: form.name.trim(),
          description: form.description.trim() || t('新建企业受控知识库'),
          embeddingModel: form.embeddingModel,
          chunkSize: form.chunkSize,
          chunkOverlap: form.chunkOverlap,
          docCount: 0,
          chunkCount: 0,
          aclRoles: [form.aclRole],
          status: 'ready',
          updatedAt: now,
        },
        ...prev,
      ]);
      notifications.show({ message: t('已创建企业知识库「{v0}」', { v0: form.name.trim() }) });
    }
    setCreateOpen(false);
    setEditing(null);
  };

  const reindexKb = (kb: ManagedKb) => {
    setKbs((prev) =>
      prev.map((item) => (item.id === kb.id ? { ...item, status: 'indexing' } : item))
    );
    setTimeout(() => {
      setKbs((prev) =>
        prev.map((item) =>
          item.id === kb.id
            ? {
                ...item,
                status: 'ready',
                updatedAt: new Date().toLocaleString(locale, { hour12: false }),
              }
            : item
        )
      );
      notifications.show({ message: t('知识库「{v0}」向量索引重建完成', { v0: kb.name }) });
    }, 520);
  };

  const runRecallTest = () => {
    if (!recallKb || !recallQuery.trim()) {
      return;
    }
    setRecallHits([
      {
        doc: `${recallKb.name} / 2026_年度报告.pdf (P42)`,
        score: 0.946,
        chunk:
          '2026 年度公司研发投入 18.40 亿元，占营业总收入 14.3%，较上年同期 12.1% 提升 2.2 个百分点。',
      },
      {
        doc: `${recallKb.name} / 经营分析摘要.md (#section-3)`,
        score: 0.892,
        chunk:
          '新增研发预算重点投向企业多模态 RAG 检索管线、Cube 语义治理及 TruLens 自动化评测体系。',
      },
    ]);
  };

  return (
    <Stack gap="md">
      <Group justify="space-between" wrap="wrap" gap="sm">
        <Input
          aria-label={t('搜索企业知识库')}
          placeholder={t('搜索知识库名称、用途或授权角色…')}
          leftSection={<Search size={14} />}
          w={300}
          value={query}
          onChange={(event) => setQuery(event.currentTarget.value)}
        />
        <Button
          size="sm"
          leftSection={<Plus size={15} />}
          onClick={() => {
            setEditing(null);
            setForm({
              name: '',
              description: '',
              embeddingModel: 'BGE-M3 + Reranker',
              chunkSize: 512,
              chunkOverlap: 64,
              aclRole: '全员只读',
            });
            setCreateOpen(true);
          }}
        >
          {t('新建企业知识库')}
        </Button>
      </Group>

      <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="md">
        {visible.map((kb) => (
          <Paper key={kb.id} withBorder p="md" radius="md">
            <Stack gap="sm">
              <Group justify="space-between" align="flex-start" wrap="nowrap">
                <Group gap="sm" wrap="nowrap" miw={0} flex={1}>
                  <BookOpen size={18} style={{ color: 'var(--nex-accent)', flexShrink: 0 }} />
                  <div style={{ minWidth: 0 }}>
                    <Group gap={6} wrap="wrap">
                      <Text size="sm" fw={600} truncate>
                        {kb.name}
                      </Text>
                      <Badge
                        size="xs"
                        variant="light"
                        color={
                          kb.status === 'ready'
                            ? 'green'
                            : kb.status === 'indexing'
                              ? 'blue'
                              : 'gray'
                        }
                      >
                        {kb.status === 'ready'
                          ? t('已就绪')
                          : kb.status === 'indexing'
                            ? t('重建索引中')
                            : t('已停用')}
                      </Badge>
                    </Group>
                    <Text size="xs" c="dimmed" mt={2}>
                      {kb.description}
                    </Text>
                  </div>
                </Group>
                <Switch
                  aria-label={t('启用 {v0}', { v0: kb.name })}
                  checked={kb.status !== 'paused'}
                  onCheckedChange={(checked) =>
                    setKbs((prev) =>
                      prev.map((item) =>
                        item.id === kb.id ? { ...item, status: checked ? 'ready' : 'paused' } : item
                      )
                    )
                  }
                />
              </Group>

              <Group gap={6} wrap="wrap">
                <Badge size="xs" variant="outline" color="gray">
                  {t('文档')}
                  {kb.docCount}
                  {t('份')}
                </Badge>
                <Badge size="xs" variant="outline" color="gray">
                  {t('切片')}
                  {kb.chunkCount.toLocaleString(locale)}
                </Badge>
                <Badge size="xs" variant="outline" color="gray">
                  {t('向量')}
                  {kb.embeddingModel}
                </Badge>
                <Badge size="xs" variant="outline" color="gray">
                  {t('分块')}
                  {kb.chunkSize}/{kb.chunkOverlap}
                </Badge>
                <Badge size="xs" variant="light" color="blue">
                  {t('权限：')}
                  {kb.aclRoles.join('、')}
                </Badge>
              </Group>

              <Group
                justify="space-between"
                pt={6}
                style={{ borderTop: '1px solid var(--nex-border)' }}
              >
                <Group gap={4}>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    leftSection={<FilePlus2 size={12} />}
                    onClick={() => {
                      setKbs((prev) =>
                        prev.map((item) =>
                          item.id === kb.id
                            ? {
                                ...item,
                                docCount: item.docCount + 1,
                                chunkCount: item.chunkCount + 184,
                              }
                            : item
                        )
                      );
                      notifications.show({
                        message: t('已向「{v0}」导入 1 份新文档并切片入库', { v0: kb.name }),
                      });
                    }}
                  >
                    {t('导入文档')}
                  </Button>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    color="gray"
                    leftSection={<RefreshCw size={12} />}
                    loading={kb.status === 'indexing'}
                    onClick={() => reindexKb(kb)}
                  >
                    {t('重建索引')}
                  </Button>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    color="gray"
                    leftSection={<Search size={12} />}
                    onClick={() => {
                      setRecallKb(kb);
                      setRecallHits([]);
                    }}
                  >
                    {t('召回测试')}
                  </Button>
                </Group>
                <Group gap={4}>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    color="gray"
                    onClick={() => {
                      setEditing(kb);
                      setForm({
                        name: kb.name,
                        description: kb.description,
                        embeddingModel: kb.embeddingModel,
                        chunkSize: kb.chunkSize,
                        chunkOverlap: kb.chunkOverlap,
                        aclRole: kb.aclRoles[0] ?? t('全员只读'),
                      });
                      setCreateOpen(true);
                    }}
                  >
                    {t('编辑')}
                  </Button>
                  <ActionIcon
                    size="xs"
                    variant="subtle"
                    color="gray"
                    aria-label={t('删除 {v0}', { v0: kb.name })}
                    onClick={() => {
                      setKbs((prev) => prev.filter((item) => item.id !== kb.id));
                      notifications.show({ message: t('已删除知识库「{v0}」', { v0: kb.name }) });
                    }}
                  >
                    <Trash2 size={13} />
                  </ActionIcon>
                </Group>
              </Group>
            </Stack>
          </Paper>
        ))}
      </SimpleGrid>

      <Modal
        opened={createOpen}
        onClose={() => setCreateOpen(false)}
        title={editing ? t('编辑企业知识库') : t('新建企业知识库')}
        centered
      >
        <form onSubmit={submitCreate}>
          <Stack gap="md">
            <Input
              label={t('知识库名称')}
              required
              placeholder={t('例如：2026 销售方案与客户案例库')}
              value={form.name}
              onChange={(event) => setForm({ ...form, name: event.currentTarget.value })}
            />
            <Textarea
              label={t('描述与收录范围')}
              minRows={2}
              value={form.description}
              onChange={(event) => setForm({ ...form, description: event.currentTarget.value })}
            />
            <SimpleGrid cols={2} spacing="sm">
              <Select
                label={t('向量化模型')}
                value={form.embeddingModel}
                allowDeselect={false}
                data={['BGE-M3 + Reranker', 'BGE-M3', 'text-embedding-3-large']}
                onChange={(value) => value && setForm({ ...form, embeddingModel: value })}
              />
              <Select
                label={t('默认访问角色')}
                value={form.aclRole}
                allowDeselect={false}
                data={[
                  { value: '全员只读', label: t('全员只读') },
                  { value: '工程师', label: t('工程师') },
                  { value: '数据维护师', label: t('数据维护师') },
                  { value: '财务投研', label: t('财务投研') },
                  { value: '仅管理员', label: t('仅管理员') },
                ]}
                onChange={(value) => value && setForm({ ...form, aclRole: value })}
              />
            </SimpleGrid>
            <SimpleGrid cols={2} spacing="sm">
              <NumberInput
                label={t('分块长度 (tokens)')}
                min={128}
                max={2048}
                value={form.chunkSize}
                onChange={(v) => setForm({ ...form, chunkSize: Number(v) || 512 })}
              />
              <NumberInput
                label={t('分块重叠 (tokens)')}
                min={0}
                max={512}
                value={form.chunkOverlap}
                onChange={(v) => setForm({ ...form, chunkOverlap: Number(v) || 64 })}
              />
            </SimpleGrid>
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setCreateOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit">{editing ? t('保存修改') : t('创建知识库')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>

      <ResizableDrawer
        paneId="kb-recall-test"
        defaultWidth={520}
        opened={Boolean(recallKb)}
        onClose={() => setRecallKb(null)}
        title={t('向量召回测试 · {v0}', { v0: recallKb?.name ?? '' })}
      >
        <Stack gap="md">
          <Group gap="xs" wrap="nowrap">
            <Input
              flex={1}
              value={recallQuery}
              onChange={(event) => setRecallQuery(event.currentTarget.value)}
              placeholder={t('输入测试问题验证知识库切片召回效果…')}
            />
            <Button size="sm" leftSection={<Play size={13} />} onClick={runRecallTest}>
              {t('执行召回')}
            </Button>
          </Group>
          {recallHits.length ? (
            recallHits.map((hit, idx) => (
              <Paper key={hit.doc} withBorder p="sm" radius="md">
                <Group justify="space-between" mb={6}>
                  <Text size="xs" fw={600}>
                    Top {idx + 1} · {hit.doc}
                  </Text>
                  <Badge size="xs" variant="light" color="green">
                    {t('相似度')}
                    {hit.score.toFixed(3)}
                  </Badge>
                </Group>
                <Text size="xs" lh={1.65}>
                  {hit.chunk}
                </Text>
              </Paper>
            ))
          ) : (
            <Text size="xs" c="dimmed">
              {t('点击「执行召回」预览当前分块与向量模型返回的 Top-K 切片与相似度得分。')}
            </Text>
          )}
        </Stack>
      </ResizableDrawer>
    </Stack>
  );
}

/** Dedicated Enterprise Database & Table ACL Management Console inside Data Center. */
export function DatabaseManager() {
  const t = useUiText();
  const [dbs, setDbs] = useState<ManagedDb[]>(initialDbs);
  const [createOpen, setCreateOpen] = useState(false);
  const [inspectDb, setInspectDb] = useState<ManagedDb | null>(null);
  const [newDb, setNewDb] = useState({
    name: '',
    engine: 'PostgreSQL' as ManagedDb['engine'],
    host: '',
    database: '',
  });

  const activeInspectDb = dbs.find((item) => item.id === inspectDb?.id) ?? null;

  const createDb = (event: FormEvent) => {
    event.preventDefault();
    if (!newDb.name.trim() || !newDb.host.trim()) {
      return;
    }
    setDbs((prev) => [
      {
        id: `db-${crypto.randomUUID().slice(0, 6)}`,
        name: newDb.name.trim(),
        engine: newDb.engine,
        host: newDb.host.trim(),
        database: newDb.database.trim() || 'public',
        readOnly: true,
        status: 'online',
        lastCheck: '21 ms · 正常',
        tables: [
          { name: 'sample_business_view', rows: '12.4K', authorized: true, maskedCols: '无' },
        ],
      },
      ...prev,
    ]);
    setNewDb({ name: '', engine: 'PostgreSQL', host: '', database: '' });
    setCreateOpen(false);
    notifications.show({ message: t('数据库连接已创建并通过只读连通校验') });
  };

  const toggleTableAuth = (dbId: string, tableName: string, authorized: boolean) => {
    setDbs((prev) =>
      prev.map((db) =>
        db.id === dbId
          ? {
              ...db,
              tables: db.tables.map((t) => (t.name === tableName ? { ...t, authorized } : t)),
            }
          : db
      )
    );
  };

  return (
    <Stack gap="md">
      <Group justify="flex-end" wrap="wrap" gap="sm">
        <Button size="sm" leftSection={<Plus size={15} />} onClick={() => setCreateOpen(true)}>
          {t('新建数据库连接')}
        </Button>
      </Group>

      <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="md">
        {dbs.map((db) => (
          <Paper key={db.id} withBorder p="md" radius="md">
            <Stack gap="sm">
              <Group justify="space-between" align="flex-start" wrap="nowrap">
                <Group gap="sm" wrap="nowrap">
                  <Database size={18} style={{ color: 'var(--nex-accent)' }} />
                  <div>
                    <Group gap={6}>
                      <Text size="sm" fw={600}>
                        {db.name}
                      </Text>
                      <Badge size="xs" variant="light" color="blue">
                        {db.engine}
                      </Badge>
                      <Badge
                        size="xs"
                        variant="light"
                        color={db.status === 'online' ? 'green' : 'gray'}
                      >
                        {db.status === 'online' ? db.lastCheck : t('已停用')}
                      </Badge>
                    </Group>
                    <Text size="xs" c="dimmed" mt={2}>
                      {db.host} / {db.database} · {db.readOnly ? t('严格只读模式') : t('读写模式')}
                    </Text>
                  </div>
                </Group>
                <Switch
                  aria-label={t('启用 {v0}', { v0: db.name })}
                  checked={db.status !== 'disabled'}
                  onCheckedChange={(checked) =>
                    setDbs((prev) =>
                      prev.map((item) =>
                        item.id === db.id
                          ? { ...item, status: checked ? 'online' : 'disabled' }
                          : item
                      )
                    )
                  }
                />
              </Group>

              <Group gap={6}>
                <Badge size="xs" variant="outline" color="gray">
                  {t('已授权表')}
                  {db.tables.filter((t) => t.authorized).length} / {db.tables.length}
                </Badge>
                <Badge size="xs" variant="outline" color="gray">
                  {t('Cube SQL 可映射')}
                </Badge>
              </Group>

              <Group
                justify="space-between"
                pt={6}
                style={{ borderTop: '1px solid var(--nex-border)' }}
              >
                <Group gap={4}>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    leftSection={<Shield size={12} />}
                    onClick={() => setInspectDb(db)}
                  >
                    {t('表级授权与脱敏')}
                  </Button>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    color="gray"
                    leftSection={<Activity size={12} />}
                    onClick={() =>
                      notifications.show({
                        message: t('数据库「{v0}」连通性正常（19 ms）', { v0: db.name }),
                      })
                    }
                  >
                    {t('测试连接')}
                  </Button>
                </Group>
                <ActionIcon
                  size="xs"
                  variant="subtle"
                  color="gray"
                  aria-label={t('删除 {v0}', { v0: db.name })}
                  onClick={() => {
                    setDbs((prev) => prev.filter((item) => item.id !== db.id));
                    notifications.show({ message: t('已移除数据库连接「{v0}」', { v0: db.name }) });
                  }}
                >
                  <Trash2 size={13} />
                </ActionIcon>
              </Group>
            </Stack>
          </Paper>
        ))}
      </SimpleGrid>

      <Modal
        opened={createOpen}
        onClose={() => setCreateOpen(false)}
        title={t('新建企业数据库连接')}
        centered
      >
        <form onSubmit={createDb}>
          <Stack gap="md">
            <Input
              label={t('连接名称')}
              required
              placeholder={t('例如：生产订单只读从库')}
              value={newDb.name}
              onChange={(event) => setNewDb({ ...newDb, name: event.currentTarget.value })}
            />
            <Select
              label={t('数据库引擎')}
              value={newDb.engine}
              allowDeselect={false}
              data={['PostgreSQL', 'ClickHouse', 'MySQL']}
              onChange={(value) =>
                value && setNewDb({ ...newDb, engine: value as ManagedDb['engine'] })
              }
            />
            <Input
              label={t('主机与端口')}
              required
              placeholder="pg-readonly.intranet:5432"
              value={newDb.host}
              onChange={(event) => setNewDb({ ...newDb, host: event.currentTarget.value })}
            />
            <Input
              label={t('默认数据库 / Schema')}
              placeholder="analytics"
              value={newDb.database}
              onChange={(event) => setNewDb({ ...newDb, database: event.currentTarget.value })}
            />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setCreateOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit">{t('测试并保存')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>

      <ResizableDrawer
        paneId="db-table-acl"
        defaultWidth={560}
        opened={Boolean(activeInspectDb)}
        onClose={() => setInspectDb(null)}
        title={t('表级授权管理 · {v0}', { v0: activeInspectDb?.name ?? '' })}
      >
        {activeInspectDb && (
          <Stack gap="md">
            <Text size="xs" c="dimmed">
              {t('勾选允许 AI Agent 与 Cube 语义层查询的只读表；未勾选的表将在网关层彻底阻断。')}
            </Text>
            <DataTable
              records={activeInspectDb.tables.map((t) => ({ id: t.name, ...t }))}
              columns={[
                { accessor: 'name', title: t('数据表 / 视图名') },
                { accessor: 'rows', title: t('预估行数') },
                { accessor: 'maskedCols', title: t('脱敏字段') },
                {
                  accessor: 'authorized',
                  title: t('允许查询'),
                  render: (row) => (
                    <Switch
                      aria-label={t('授权表 {v0}', { v0: row.name })}
                      checked={row.authorized}
                      onCheckedChange={(checked) =>
                        toggleTableAuth(activeInspectDb.id, row.name, checked)
                      }
                    />
                  ),
                },
              ]}
            />
          </Stack>
        )}
      </ResizableDrawer>
    </Stack>
  );
}
