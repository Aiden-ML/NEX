'use client';

import { useRef, useState, type FormEvent } from 'react';
import Link from 'next/link';
import { FileText, Upload } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { AppSegments } from '@/components/ui/AppSegments';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { useConfirmation } from '@/components/ui/useConfirmation';
import { ClientValidationError, describeBackendError } from '@/lib/backend';
import {
  dataStatus as statuses,
  type CatalogVersion as Version,
  type DataAccessRole,
} from '@/lib/data-catalog';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { cn } from '@/lib/utils';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { DatabaseConnectionPanel } from './DatabaseConnectionPanel';
import { DocumentDetails } from './DocumentDetails';
import { DocumentPreview } from './DocumentPreview';
import { PersonalFiles } from './PersonalFiles';
import { ResourceGrants } from './ResourceGrants';
import classes from '../platform/platform.module.css';
import knowledgeStyles from './knowledgeWorkspace.module.css';
import workbench from './workbench.module.css';

const base = '/v1/data';
const access = '/v1/workspace/access';
type Source = {
  id: string;
  name: string;
  kind: string;
  read_only: boolean;
  scope: 'personal' | 'enterprise';
  access_role?: DataAccessRole;
};
type Page = { items: Version[]; next_after_key: string | null };
type Overview = { source_counts: Record<string, number>; documents: Page };
const sourceLabels: Record<string, string> = {
  file: '文件知识库',
  database: '数据库',
  web: '网页',
  enterprise_system: '企业系统',
};

const statusColors: Record<string, string> = {
  published: 'teal',
  passed: 'teal',
  succeeded: 'teal',
  failed: 'red',
  rejected: 'red',
  running: 'blue',
};

function DataStatus({ status }: { status: string }) {
  const t = useUiText();
  return <Badge color={statusColors[status]}>{t(statuses[status] ?? status)}</Badge>;
}
/** Read and operate on the authorized catalog, with upstream jobs kept visible after failure. */
export function ConnectedData({
  mode,
  embedded = false,
  initialView = 'assets',
  focusPersonalFile,
  onClosePersonalFile,
}: {
  mode: 'data' | 'knowledge' | 'databases';
  embedded?: boolean;
  initialView?: 'assets' | 'sources' | 'jobs';
  focusPersonalFile?: string | null;
  onClosePersonalFile?: () => void;
}) {
  const t = useUiText();
  const { api, session } = useBackend();
  const { confirm, dialog } = useConfirmation();
  const sources = useBackendQuery<Source[]>(`${base}/sources`);
  const overview = useBackendQuery<Overview>(mode === 'data' ? '/v1/workspace/admin/data' : null);
  const [sourceFilter, setSourceFilter] = useState('');
  const [libraryScope, setLibraryScope] = useState('all');
  const [view, setView] = useState<string>(initialView);
  const [jobStatus, setJobStatus] = useState('failed');
  const [showUpload, setShowUpload] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [afterKey, setAfterKey] = useState<string | null>(null);
  const [selected, setSelected] = useState<Version | null>(null);
  const [preview, setPreview] = useState<Version | null>(null);
  const [name, setName] = useState('');
  const [kind, setKind] = useState(mode === 'databases' ? 'database' : 'file');
  const [scope, setScope] = useState<'personal' | 'enterprise'>(
    embedded && session?.role === 'admin' ? 'enterprise' : 'personal'
  );
  const [uploadSource, setUploadSource] = useState('');
  const [grantSource, setGrantSource] = useState('');
  const [databaseSource, setDatabaseSource] = useState('');
  const [searchInput, setSearchInput] = useState('');
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  const [busy, setBusy] = useState(false);
  const params = new URLSearchParams({ limit: '20' });
  if (sourceFilter) {
    params.set('source_id', sourceFilter);
  }
  if (afterKey) {
    params.set('after_key', afterKey);
  }
  if (mode !== 'data') {
    params.set('source_category', mode);
  }
  if (query) {
    params.set('query', query);
  }
  if (status) {
    params.set('status', status);
  }
  if (mode === 'data' && view === 'jobs') {
    params.delete('status');
    params.set('job_status', jobStatus);
  }
  const catalog = useBackendQuery<Page>(`${base}/documents?${params}`);
  // A list action can publish the open version; refresh its details with the new lifecycle state.
  const selectedVersion = catalog.data?.items.find((item) => item.id === selected?.id) ?? selected;
  const sourceItems = (sources.data ?? []).filter(
    (source) => mode === 'data' || (mode === 'databases') === (source.kind === 'database')
  );
  const visibleSources =
    mode === 'knowledge' && libraryScope !== 'all'
      ? sourceItems.filter((source) => source.scope === libraryScope)
      : sourceItems;
  const activeSource = sourceItems.find((source) => source.id === sourceFilter);
  const editable = (source: Source) =>
    source.access_role === 'manager' || source.access_role === 'editor';
  const title = { data: t('数据中台'), knowledge: t('知识库'), databases: t('数据库') }[mode];
  const isData = mode === 'data';
  const isSources = isData && view === 'sources';
  const isJobs = isData && view === 'jobs';

  async function perform(event: FormEvent | null, action: () => Promise<string>) {
    event?.preventDefault();
    if (busy) {
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      setFeedback({ text: await action() });
    } catch (error) {
      setFeedback({ text: describeBackendError(error), error: true });
    } finally {
      sources.reload();
      overview.reload();
      catalog.reload();
      setBusy(false);
    }
  }

  return (
    <div className={cn(!embedded && classes.page, workbench.page)}>
      <PageHeading
        title={title}
        description={
          mode === 'data'
            ? t('管理数据接入、文档资产和索引处理。')
            : mode === 'knowledge'
              ? t('选择知识库查看文件，或打开个人空间管理自己的文件。')
              : t('查看当前账号有权访问的数据源及其文档。')
        }
        action={
          mode !== 'data' && (
            <Group>
              <Button onClick={() => setShowCreate(!showCreate)} aria-expanded={showCreate}>
                {showCreate
                  ? t('取消新建')
                  : mode === 'knowledge'
                    ? t('新建知识库')
                    : t('添加数据库')}
              </Button>
              {mode === 'knowledge' && sourceFilter && (
                <Button
                  variant="outline"
                  disabled={!activeSource || !editable(activeSource)}
                  onClick={() => {
                    setUploadSource(sourceFilter);
                    setShowUpload(!showUpload);
                  }}
                  aria-expanded={showUpload}
                >
                  {showUpload ? t('收起上传') : t('上传文件')}
                </Button>
              )}
            </Group>
          )
        }
      />
      <Stack gap="md">
        {dialog}
        {isData && (
          <div className={workbench.toolbar}>
            <AppSegments
              aria-label={t('数据中台视图')}
              value={view}
              onChange={(nextView) => {
                setView(nextView);
                setAfterKey(null);
                setSelected(null);
              }}
              data={[
                { value: 'assets', label: t('数据资产') },
                { value: 'sources', label: t('数据源') },
                { value: 'jobs', label: t('处理任务') },
              ]}
            />
            {view === 'assets' && (
              <Button
                variant="outline"
                onClick={() => setShowUpload(!showUpload)}
                aria-expanded={showUpload}
                leftSection={<Upload size={16} strokeWidth={1.75} aria-hidden />}
              >
                {showUpload ? t('收起上传') : t('上传文档')}
              </Button>
            )}
          </div>
        )}
        {mode === 'knowledge' && !embedded && (
          <PersonalFiles
            key={focusPersonalFile}
            compact
            focusFile={focusPersonalFile}
            onCloseFocus={onClosePersonalFile}
          />
        )}
        {feedback && (
          <Alert
            title={feedback.error ? t('操作失败') : t('操作成功')}
            color={feedback.error ? 'red' : 'teal'}
          >
            {t(feedback.text)}
          </Alert>
        )}
        {(sources.error || catalog.error || overview.error) && (
          <Alert title={t('加载失败')} color="red">
            {t(sources.error || catalog.error || overview.error || '')}
          </Alert>
        )}
        {isSources && overview.data && (
          <dl className={workbench.overview}>
            {Object.entries(overview.data.source_counts).map(([key, value]) => (
              <div key={key}>
                <dt>{t(sourceLabels[key] ?? key)}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        )}
        {(isSources || (!isData && showCreate)) && (
          <Paper withBorder p="md">
            <form
              onSubmit={(event) =>
                void perform(event, async () => {
                  const created = await api!.post<Source>(`${base}/sources`, {
                    name: name.trim(),
                    kind,
                    scope,
                  });
                  setName('');
                  setShowCreate(false);
                  setSourceFilter(created.id);
                  setAfterKey(null);
                  setUploadSource(created.id);
                  if (created.kind === 'database') {
                    setDatabaseSource(created.id);
                  }
                  setShowUpload(mode === 'knowledge');
                  return scope === 'enterprise'
                    ? t('企业资源已创建，可在成员授权中下发，也可由员工申请访问。')
                    : t('个人资源已创建，默认仅你可访问。');
                })
              }
            >
              <Group align="end">
                <Input
                  label={
                    isData
                      ? t('数据源名称')
                      : mode === 'knowledge'
                        ? t('知识库名称')
                        : t('数据库名称')
                  }
                  required
                  maxLength={200}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
                {session?.role === 'admin' && (
                  <label>
                    {t('资源归属')}{' '}
                    <select
                      value={scope}
                      onChange={(event) =>
                        setScope(event.target.value as 'personal' | 'enterprise')
                      }
                    >
                      <option value="personal">{t('个人')}</option>
                      <option value="enterprise">{t('企业')}</option>
                    </select>
                  </label>
                )}
                {mode === 'data' && (
                  <label>
                    {t('数据源类型')}{' '}
                    <select value={kind} onChange={(event) => setKind(event.target.value)}>
                      {Object.entries(sourceLabels).map(([id, label]) => (
                        <option key={id} value={id}>
                          {t(label)}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <Button type="submit" loading={busy} disabled={!name.trim()}>
                  {isData
                    ? t('创建数据源')
                    : mode === 'knowledge'
                      ? t('创建知识库')
                      : t('创建数据库')}
                </Button>
              </Group>
            </form>
          </Paper>
        )}
        {mode === 'knowledge' && !sourceFilter && (
          <AppSegments
            aria-label={t('知识库归属')}
            value={libraryScope}
            onChange={(next) => {
              setLibraryScope(next);
              setShowUpload(false);
              setSelected(null);
            }}
            data={[
              { value: 'all', label: t('全部知识库') },
              { value: 'enterprise', label: t('企业知识库') },
              { value: 'personal', label: t('个人知识库') },
            ]}
          />
        )}
        {((!isData && (mode !== 'knowledge' || !sourceFilter)) || isSources) &&
          (sources.loading ? (
            <Text role="status">{t('正在读取数据源…')}</Text>
          ) : (
            <DataTable
              records={visibleSources}
              noRecordsText={
                mode === 'knowledge'
                  ? t('暂无可访问的知识库，可新建个人库或申请企业库权限。')
                  : t('暂无可访问的数据源')
              }
              columns={[
                {
                  accessor: 'name',
                  title: mode === 'knowledge' ? t('知识库') : t('数据源'),
                  render:
                    mode === 'knowledge'
                      ? (item) => (
                          <button
                            type="button"
                            className={knowledgeStyles.libraryName}
                            onClick={() => {
                              setSourceFilter(item.id);
                              setAfterKey(null);
                              setSelected(null);
                              setQuery('');
                              setSearchInput('');
                              setStatus('');
                            }}
                          >
                            {item.name}
                          </button>
                        )
                      : undefined,
                },
                {
                  accessor: 'scope',
                  title: t('归属'),
                  render: (item) => (item.scope === 'enterprise' ? t('企业') : t('个人')),
                },
                ...(mode === 'knowledge'
                  ? []
                  : [
                      {
                        accessor: 'kind',
                        title: t('类型'),
                        render: (item: Source) => t(sourceLabels[item.kind] ?? item.kind),
                      },
                    ]),
                {
                  accessor: 'action',
                  title: t('操作'),
                  render: (item) => (
                    <Group>
                      <Button
                        variant="subtle"
                        aria-label={t('查看 {name} 的文档', { name: item.name })}
                        onClick={() => {
                          setSourceFilter(item.id);
                          setAfterKey(null);
                          setSelected(null);
                          setStatus('');
                          setQuery('');
                          setSearchInput('');
                          setView('assets');
                        }}
                      >
                        {mode === 'knowledge' ? t('查看文件') : t('查看文档')}
                      </Button>
                      {mode === 'knowledge' && editable(item) && (
                        <Button
                          variant="subtle"
                          aria-label={t('上传文件到 {name}', { name: item.name })}
                          onClick={() => {
                            setUploadSource(item.id);
                            setSourceFilter(item.id);
                            setAfterKey(null);
                            setShowUpload(true);
                          }}
                        >
                          {t('上传文件')}
                        </Button>
                      )}
                      {item.kind === 'database' && (
                        <Button variant="subtle" onClick={() => setDatabaseSource(item.id)}>
                          {item.access_role === 'manager' ? t('连接与查询') : t('只读查询')}
                        </Button>
                      )}
                      {mode === 'data' && editable(item) && item.kind !== 'file' && (
                        <Button
                          variant="subtle"
                          disabled={busy}
                          onClick={() =>
                            void perform(null, async () => {
                              const intake = await api!.post<{ version: Version; job_id: string }>(
                                `${base}/sources/${item.id}/collect`,
                                {}
                              );
                              setSourceFilter(item.id);
                              setAfterKey(null);
                              setStatus('');
                              setQuery('');
                              setSearchInput('');
                              setSelected(intake.version);
                              setView('assets');
                              return t('已提交采集，处理任务 {job}。', { job: intake.job_id });
                            })
                          }
                        >
                          {t('采集')}
                        </Button>
                      )}
                      {(item.access_role === 'manager' ||
                        (session?.role === 'admin' && item.scope === 'enterprise')) && (
                        <Menu position="bottom-end">
                          <Menu.Target>
                            <Button
                              variant="subtle"
                              aria-label={t('管理 {name}', { name: item.name })}
                            >
                              {t('管理')}
                            </Button>
                          </Menu.Target>
                          <Menu.Dropdown>
                            {item.access_role === 'manager' && (
                              <Menu.Item
                                onClick={() => {
                                  setGrantSource(item.id);
                                }}
                              >
                                {t('成员授权')}
                              </Menu.Item>
                            )}
                            {session?.role === 'admin' &&
                              (item.access_role === 'manager' || item.scope === 'enterprise') && (
                                <Menu.Item
                                  disabled={busy}
                                  onClick={() => {
                                    const path = `${access}/sources/${item.id}`;
                                    if (item.scope === 'enterprise') {
                                      confirm(
                                        t(
                                          '关闭「{name}」的申请并撤销由角色和审批取得的访问权限？',
                                          { name: item.name }
                                        ),
                                        () => {
                                          void perform(null, async () => {
                                            await api!.delete(path);
                                            return t('已关闭申请。');
                                          });
                                        }
                                      );
                                    } else {
                                      void perform(null, async () => {
                                        await api!.request(path, { method: 'PUT' });
                                        return t('已开放企业资源申请。');
                                      });
                                    }
                                  }}
                                >
                                  {item.scope === 'enterprise'
                                    ? t('关闭企业申请')
                                    : t('开放企业申请')}
                                </Menu.Item>
                              )}
                          </Menu.Dropdown>
                        </Menu>
                      )}
                    </Group>
                  ),
                },
              ]}
            />
          ))}
        {databaseSource && sourceItems.some((source) => source.id === databaseSource) && (
          <DatabaseConnectionPanel
            key={databaseSource}
            source={sourceItems.find((source) => source.id === databaseSource)!}
            onClose={() => setDatabaseSource('')}
            onCollected={(version) => {
              setSourceFilter(databaseSource);
              setAfterKey(null);
              setSelected(version);
              catalog.reload();
            }}
          />
        )}
        {grantSource && (
          <ResourceGrants
            key={grantSource}
            resourceType="sources"
            resourceId={grantSource}
            name={sourceItems.find(({ id }) => id === grantSource)?.name ?? grantSource}
            onClose={() => setGrantSource('')}
          />
        )}
        {showUpload &&
          ((isData && view === 'assets') || (!isData && sourceItems.some(editable))) && (
            <Paper withBorder p="md">
              <form
                onSubmit={(event) =>
                  void perform(event, async () => {
                    if (!file) {
                      throw new ClientValidationError(t('请选择文件。'));
                    }
                    const query = new URLSearchParams({
                      source_id: uploadSource,
                      document_key: crypto.randomUUID(),
                      name: file.name,
                    });
                    const intake = await api!.request<{ version: Version; job_id: string }>(
                      `${base}/documents/file?${query}`,
                      {
                        method: 'POST',
                        body: file,
                        headers: { 'Content-Type': file.type || 'application/octet-stream' },
                      }
                    );
                    setSelected(intake.version);
                    setSourceFilter(uploadSource);
                    setAfterKey(null);
                    setFile(null);
                    if (fileInput.current) {
                      fileInput.current.value = '';
                    }
                    return t('文件已入库，任务 {job}。可在文档目录查看或处理任务。', {
                      job: intake.job_id,
                    });
                  })
                }
              >
                <Stack gap="sm">
                  <label>
                    {t('上传目标')}{' '}
                    <select
                      value={uploadSource}
                      required
                      onChange={(event) => setUploadSource(event.target.value)}
                    >
                      <option value="">{t('选择可编辑的数据源')}</option>
                      {sourceItems.filter(editable).map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    {t('选择入库文件')}{' '}
                    <input
                      ref={fileInput}
                      type="file"
                      required
                      onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                    />
                  </label>
                  <Button type="submit" loading={busy} disabled={!uploadSource || !file}>
                    {t('上传入库')}
                  </Button>
                </Stack>
              </form>
            </Paper>
          )}
        {!isSources && (mode !== 'knowledge' || sourceFilter) && (
          <>
            <Group justify="space-between">
              <Text component="h2" fw={600} className={workbench.sectionHeader}>
                {isJobs
                  ? t('最新文档版本的处理任务')
                  : mode === 'knowledge'
                    ? t('{name} · 文件', { name: activeSource?.name ?? t('知识库') })
                    : t('文档目录')}
              </Text>
              <Group>
                {sourceFilter && (
                  <Button
                    variant="subtle"
                    onClick={() => {
                      setSourceFilter('');
                      setAfterKey(null);
                      setShowUpload(false);
                      setSelected(null);
                    }}
                  >
                    {mode === 'knowledge' ? t('返回知识库') : t('全部数据源')}
                  </Button>
                )}
                <Button variant="outline" onClick={catalog.reload}>
                  {t('刷新目录')}
                </Button>
              </Group>
            </Group>
            <form
              onSubmit={(event) => {
                event.preventDefault();
                setQuery(searchInput.trim());
                setAfterKey(null);
              }}
            >
              <Group align="end">
                <Input
                  label={t('搜索文档')}
                  maxLength={200}
                  value={searchInput}
                  onChange={(event) => setSearchInput(event.target.value)}
                />
                {isData && (
                  <label>
                    {t('数据源')}{' '}
                    <select
                      value={sourceFilter}
                      onChange={(event) => {
                        setSourceFilter(event.target.value);
                        setAfterKey(null);
                        setSelected(null);
                      }}
                    >
                      <option value="">{t('全部数据源')}</option>
                      {sourceItems.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.name}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {isJobs ? (
                  <label>
                    {t('任务状态')}{' '}
                    <select
                      value={jobStatus}
                      onChange={(event) => {
                        setJobStatus(event.target.value);
                        setAfterKey(null);
                        setSelected(null);
                      }}
                    >
                      {['failed', 'queued', 'running', 'succeeded', 'cancelled'].map((value) => (
                        <option key={value} value={value}>
                          {t(statuses[value])}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : (
                  <label>
                    {t('文档状态')}{' '}
                    <select
                      value={status}
                      onChange={(event) => {
                        setStatus(event.target.value);
                        setAfterKey(null);
                      }}
                    >
                      <option value="">{t('全部状态')}</option>
                      <option value="published">{t('已发布')}</option>
                      <option value="draft">{t('待处理')}</option>
                      <option value="deleted">{t('已删除')}</option>
                    </select>
                  </label>
                )}
                <Button type="submit" variant="outline">
                  {t('搜索目录')}
                </Button>
              </Group>
            </form>
            {catalog.loading ? (
              <Text role="status">{t('正在读取文档…')}</Text>
            ) : (
              <DataTable
                records={catalog.data?.items ?? []}
                noRecordsText={isJobs ? t('当前筛选下没有处理任务') : t('当前筛选下没有文档')}
                columns={[
                  {
                    accessor: 'name',
                    title: t('文档名称'),
                    render: (item) => (
                      <span className={workbench.assetName}>
                        <FileText size={16} strokeWidth={1.75} aria-hidden />
                        {item.name}
                      </span>
                    ),
                  },
                  {
                    accessor: 'source_id',
                    title: t('数据源'),
                    render: (item) =>
                      sourceItems.find(({ id }) => id === item.source_id)?.name ?? item.source_id,
                  },
                  { accessor: 'version', title: t('版本') },
                  {
                    accessor: 'status',
                    title: t('文档状态'),
                    render: (item) => <DataStatus status={item.status} />,
                  },
                  {
                    accessor: 'quality_status',
                    title: t('清洗质量'),
                    render: (item) =>
                      item.quality_status ? <DataStatus status={item.quality_status} /> : '—',
                  },
                  {
                    accessor: 'job',
                    title: t('处理任务'),
                    render: (item) => (item.job ? <DataStatus status={item.job.status} /> : '—'),
                  },
                  {
                    accessor: 'actions',
                    title: t('操作'),
                    render: (item) => (
                      <Group>
                        {item.status === 'published' && (
                          <Button
                            variant="subtle"
                            aria-label={t('预览 {name}', { name: item.name })}
                            onClick={() => setPreview(item)}
                          >
                            {t('预览文件')}
                          </Button>
                        )}
                        <Button
                          variant="subtle"
                          aria-label={t('查看 {name} 的处理详情', { name: item.name })}
                          aria-pressed={selected?.id === item.id}
                          onClick={() => setSelected(item)}
                        >
                          {t('处理详情')}
                        </Button>
                        {item.job && item.status === 'draft' && item.can_edit === true && (
                          <Button
                            variant="outline"
                            disabled={busy || item.job.status === 'running'}
                            onClick={() =>
                              void perform(null, async () => {
                                if (item.job!.status === 'failed') {
                                  await api!.post(`${base}/jobs/${item.job!.id}/retry`, {});
                                }
                                const result = await api!.post<Version>(
                                  `${base}/documents/${item.id}/process`,
                                  { job_id: item.job!.id }
                                );
                                return result.status === 'published'
                                  ? t('文档已发布。')
                                  : t('当前文档状态：{status}', {
                                      status: t(statuses[result.status] ?? result.status),
                                    });
                              })
                            }
                          >
                            {item.job.status === 'failed' ? t('重试处理') : t('处理文档')}
                          </Button>
                        )}
                      </Group>
                    ),
                  },
                ]}
              />
            )}
            <Group>
              {afterKey && (
                <Button variant="subtle" onClick={() => setAfterKey(null)}>
                  {t('返回第一页')}
                </Button>
              )}
              {catalog.data?.next_after_key && (
                <Button variant="outline" onClick={() => setAfterKey(catalog.data!.next_after_key)}>
                  {t('下一页')}
                </Button>
              )}
            </Group>
          </>
        )}
        {selectedVersion && (
          <DocumentDetails
            key={`details:${selectedVersion.id}`}
            version={selectedVersion}
            onSelect={setSelected}
            onChanged={catalog.reload}
            onClose={() => setSelected(null)}
          />
        )}
        {preview && (
          <DocumentPreview
            key={`preview:${preview.id}`}
            version={preview}
            onClose={() => setPreview(null)}
          />
        )}
        {mode !== 'data' && (
          <Button component={Link} href="/workspace/permissions" variant="outline">
            {t('申请企业资源权限')}
          </Button>
        )}
      </Stack>
    </div>
  );
}
