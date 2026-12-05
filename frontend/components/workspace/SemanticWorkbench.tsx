'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input } from '@/components/ui/AppField';
import { NativeSelect as Select } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppMultiSelect as MultiSelect } from '@/components/ui/AppMultiSelect';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { ClientValidationError, describeBackendError } from '@/lib/backend';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import classes from '../platform/platform.module.css';

type Metric = { name: string; operation: string; column: string | null };
type Definition = { name: string; dimensions: string[]; metrics: Metric[] };
type Model = {
  id: string;
  source_id: string;
  definition: Definition;
  enabled: boolean;
  revision: number;
  can_manage: boolean;
};
type Source = { id: string; name: string; kind: string; access_role?: string };
type Result = {
  columns: string[];
  rows: Record<string, string | null>[];
  source_rows: number;
  matched_rows: number;
  cache_hit: boolean;
  computed_at: number;
  complete: boolean;
};
const path = '/v1/data/semantic-models';
const initialMetric = (): Metric => ({ name: 'row_count', operation: 'count', column: null });

/** Model approved database fields and query real grouped values, with explicit cache provenance. */
export function SemanticWorkbench({ mode }: { mode: 'models' | 'query' }) {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const { api } = useBackend();
  const catalog = useBackendQuery<Model[]>(path);
  const sources = useBackendQuery<Source[]>('/v1/data/sources');
  const [selected, setSelected] = useState('');
  const model = catalog.data?.find((item) => item.id === selected);
  const [draft, setDraft] = useState<{
    id: string;
    source_id: string;
    definition: Definition;
    revision?: number;
    enabled: boolean;
  } | null>(null);
  const connection = useBackendQuery<{ configured: boolean; columns?: string[] }>(
    draft?.source_id ? `/v1/data/sources/${encodeURIComponent(draft.source_id)}/connection` : null
  );
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState('');
  const [feedback, setFeedback] = useState('');
  const [busy, setBusy] = useState(false);
  const managed = (sources.data ?? []).filter(
    (source) => source.kind === 'database' && source.access_role === 'manager'
  );
  const columns = connection.data?.columns ?? [];
  async function perform(action: () => Promise<void>) {
    if (busy) {
      return;
    }
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      await action();
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }
  function create() {
    setDraft({
      id: '',
      source_id: managed[0]?.id ?? '',
      definition: { name: '', dimensions: [], metrics: [initialMetric()] },
      enabled: true,
    });
    setError('');
    setResult(null);
  }
  async function save() {
    if (!draft) {
      return;
    }
    await perform(async () => {
      if (!draft.definition.name.trim() || !draft.source_id) {
        throw new ClientValidationError(t('请填写模型名称并选择已配置的数据源。'));
      }
      const payload = {
        source_id: draft.source_id,
        definition: draft.definition,
        enabled: draft.enabled,
        ...(draft.id ? { revision: draft.revision } : {}),
      };
      const saved = draft.id
        ? await api!.put<Model>(`${path}/${draft.id}`, payload)
        : await api!.post<Model>(path, payload);
      catalog.reload();
      setSelected(saved.id);
      setDraft(null);
      setFeedback(t('语义模型已保存到服务器。'));
    });
  }
  async function query(refresh: boolean) {
    if (!model) {
      return;
    }
    await perform(async () => {
      setResult(null);
      const receipt = await api!.post<Result>(`${path}/${model.id}/query`, {
        filters: Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== '')),
        refresh,
      });
      setResult(receipt);
    });
  }
  async function toggle() {
    if (!model) {
      return;
    }
    await perform(async () => {
      await api!.put(`${path}/${model.id}`, {
        source_id: model.source_id,
        definition: model.definition,
        revision: model.revision,
        enabled: !model.enabled,
      });
      catalog.reload();
      setResult(null);
      setFeedback(model.enabled ? t('模型已暂停，后续查询将被拒绝。') : t('模型已启用。'));
    });
  }
  function metric(index: number, changes: Partial<Metric>) {
    if (!draft) {
      return;
    }
    setDraft({
      ...draft,
      definition: {
        ...draft.definition,
        metrics: draft.definition.metrics.map((item, position) =>
          position === index ? { ...item, ...changes } : item
        ),
      },
    });
  }
  return (
    <Stack gap="md">
      <Text size="sm" c="dimmed">
        {t(
          '引擎：PostgreSQL 只读快照聚合。按数据源授权查询，在连接的行数及文件大小限制内计算完整结果。聚合缓存保留 60 秒，可主动刷新。'
        )}
      </Text>
      {(error || catalog.error || sources.error || connection.error) && (
        <Alert color="red">
          {t(error || catalog.error || sources.error || connection.error || '')}
        </Alert>
      )}
      {feedback && <Alert color="blue">{t(feedback || '')}</Alert>}
      <Group>
        <Button variant="default" onClick={catalog.reload}>
          {t('刷新语义模型')}
        </Button>
        {mode === 'models' && (
          <Button disabled={!managed.length || busy} onClick={create}>
            {t('新建语义模型')}
          </Button>
        )}
      </Group>
      {!catalog.loading && !catalog.data?.length && (
        <Text>{t('暂无可访问的语义模型。请先添加数据库连接，再使用获授权字段创建模型。')}</Text>
      )}
      <Select
        label={t('语义模型')}
        placeholder={t('选择模型')}
        value={selected}
        onChange={(value) => {
          setSelected(value ?? '');
          setFilters({});
          setResult(null);
          setError('');
        }}
        data={(catalog.data ?? []).map((item) => ({
          value: item.id,
          label: t('{v0}{v1}', {
            v0: item.definition.name,
            v1: item.enabled ? '' : t('（已暂停）'),
          }),
        }))}
      />
      {model && (
        <Paper withBorder p="md">
          <Stack gap="sm">
            <Text fw={600}>{model.definition.name}</Text>
            <Text size="xs">
              {t('数据源：')}
              {sources.data?.find((source) => source.id === model.source_id)?.name ??
                model.source_id}{' '}
              {t('· 版本')}
              {model.revision} · {model.enabled ? t('已启用') : t('已暂停')}
            </Text>
            <Text size="sm">
              {t('分组：')}
              {model.definition.dimensions.join('、') || t('全部记录')}
            </Text>
            <Text size="sm">
              {t('指标：')}
              {model.definition.metrics
                .map((item) => `${item.name} = ${item.operation}(${item.column ?? '*'})`)
                .join('；')}
            </Text>
            {model.can_manage && mode === 'models' && (
              <Group>
                <Button
                  variant="default"
                  disabled={busy}
                  onClick={() =>
                    setDraft({
                      id: model.id,
                      source_id: model.source_id,
                      definition: structuredClone(model.definition),
                      revision: model.revision,
                      enabled: model.enabled,
                    })
                  }
                >
                  {t('编辑模型')}
                </Button>
                <Button variant="default" disabled={busy} onClick={() => void toggle()}>
                  {model.enabled ? t('暂停模型') : t('启用模型')}
                </Button>
              </Group>
            )}
            {model.definition.dimensions.map((column) => (
              <Input
                key={column}
                label={t('过滤 {v0}（精确匹配）', { v0: column })}
                value={filters[column] ?? ''}
                onChange={(event) =>
                  setFilters({ ...filters, [column]: event.currentTarget.value })
                }
              />
            ))}
            <Group>
              <Button disabled={busy || !model.enabled} onClick={() => void query(false)}>
                {t('执行聚合查询')}
              </Button>
              <Button
                variant="default"
                disabled={busy || !model.enabled}
                onClick={() => void query(true)}
              >
                {t('构建 / 刷新聚合')}
              </Button>
            </Group>
          </Stack>
        </Paper>
      )}
      {draft && (
        <Paper withBorder p="md">
          <Stack gap="md">
            <Text fw={600}>{draft.id ? t('编辑语义模型') : t('新建语义模型')}</Text>
            <Input
              label={t('模型名称')}
              required
              value={draft.definition.name}
              onChange={(event) =>
                setDraft({
                  ...draft,
                  definition: { ...draft.definition, name: event.currentTarget.value },
                })
              }
            />
            <Select
              label={t('模型数据库')}
              disabled={!!draft.id}
              required
              value={draft.source_id}
              onChange={(value) =>
                setDraft({
                  ...draft,
                  source_id: value ?? '',
                  definition: { ...draft.definition, dimensions: [], metrics: [initialMetric()] },
                })
              }
              data={managed.map((source) => ({ value: source.id, label: source.name }))}
            />
            {connection.data && !connection.data.configured && (
              <Alert>{t('该数据源尚未配置数据库连接。')}</Alert>
            )}
            <MultiSelect
              label={t('分组字段')}
              value={draft.definition.dimensions}
              onChange={(dimensions) =>
                setDraft({ ...draft, definition: { ...draft.definition, dimensions } })
              }
              data={columns}
              maxValues={5}
            />
            {draft.definition.metrics.map((item, index) => (
              <Paper key={index} withBorder p="sm">
                <Stack gap="sm">
                  <Input
                    label={t('指标 {v0} 名称', { v0: index + 1 })}
                    value={item.name}
                    onChange={(event) => metric(index, { name: event.currentTarget.value })}
                  />
                  <Select
                    label={t('指标 {v0} 运算', { v0: index + 1 })}
                    value={item.operation}
                    onChange={(value) =>
                      metric(index, {
                        operation: value ?? 'count',
                        column: value === 'count' ? null : item.column,
                      })
                    }
                    data={[
                      { value: 'count', label: t('记录数') },
                      { value: 'sum', label: t('求和') },
                      { value: 'avg', label: t('平均值') },
                      { value: 'min', label: t('最小值') },
                      { value: 'max', label: t('最大值') },
                    ]}
                  />
                  {item.operation !== 'count' && (
                    <Select
                      label={t('指标 {v0} 字段', { v0: index + 1 })}
                      value={item.column}
                      onChange={(value) => metric(index, { column: value })}
                      data={columns}
                    />
                  )}
                  <Button
                    size="xs"
                    variant="subtle"
                    disabled={draft.definition.metrics.length === 1}
                    onClick={() =>
                      setDraft({
                        ...draft,
                        definition: {
                          ...draft.definition,
                          metrics: draft.definition.metrics.filter(
                            (_, position) => position !== index
                          ),
                        },
                      })
                    }
                  >
                    {t('移除此指标')}
                  </Button>
                </Stack>
              </Paper>
            ))}
            <Group>
              <Button
                variant="default"
                disabled={draft.definition.metrics.length >= 10}
                onClick={() =>
                  setDraft({
                    ...draft,
                    definition: {
                      ...draft.definition,
                      metrics: [...draft.definition.metrics, initialMetric()],
                    },
                  })
                }
              >
                {t('添加指标')}
              </Button>
              <Button
                disabled={busy || !connection.data?.configured || !draft.definition.name.trim()}
                onClick={() => void save()}
              >
                {t('保存语义模型')}
              </Button>
              <Button variant="default" onClick={() => setDraft(null)}>
                {t('取消编辑')}
              </Button>
            </Group>
          </Stack>
        </Paper>
      )}
      {result && (
        <Stack gap="sm">
          <Text fw={600}>{t('真实聚合结果')}</Text>
          <Text size="xs">
            {t('读取')}
            {result.source_rows}
            {t('行，过滤后')}
            {result.matched_rows}
            {t('行 ·')} {result.complete ? t('完整快照') : t('不完整')} ·{' '}
            {result.cache_hit ? t('缓存命中') : t('重新计算')} ·{' '}
            {new Date(result.computed_at * 1000).toLocaleString(locale)}
          </Text>
          <div className={classes.tableBox}>
            <table className="w-full text-left text-sm">
              <thead>
                <tr>
                  {result.columns.map((column) => (
                    <th className="p-3" key={column}>
                      {column}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.rows.map((row, index) => (
                  <tr key={index}>
                    {result.columns.map((column) => (
                      <td className="p-3" key={column}>
                        {row[column] ?? 'NULL'}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Stack>
      )}
    </Stack>
  );
}
