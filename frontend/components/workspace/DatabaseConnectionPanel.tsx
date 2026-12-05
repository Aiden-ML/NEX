'use client';

import { useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError, ClientValidationError } from '@/lib/backend';
import type { CatalogVersion, DataAccessRole } from '@/lib/data-catalog';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';

type Connection = {
  configured: boolean;
  host?: string;
  port?: number;
  database?: string;
  username?: string;
  schema?: string;
  relation?: string;
  columns?: string[];
  order_by?: string[];
  sslmode?: string;
  max_rows?: number;
  revision?: number;
  has_password?: boolean;
};
type QueryResult = {
  columns: string[];
  rows: string[][];
  row_count: number;
  truncated: boolean;
  read_only: boolean;
};

/** Configure PostgreSQL once, test its fixed read-only relation, then query under current resource access. */
export function DatabaseConnectionPanel({
  source,
  onClose,
  onCollected,
}: {
  source: { id: string; name: string; access_role?: DataAccessRole };
  onClose: () => void;
  onCollected: (version: CatalogVersion) => void;
}) {
  const t = useUiText();
  const { api } = useBackend();
  const manager = source.access_role === 'manager';
  const editable = manager || source.access_role === 'editor';
  const path = `/v1/data/sources/${encodeURIComponent(source.id)}`;
  const config = useBackendQuery<Connection>(manager ? `${path}/connection` : null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  const [result, setResult] = useState<QueryResult>();
  const [filterColumn, setFilterColumn] = useState('');
  const [filterValue, setFilterValue] = useState('');
  async function perform(action: () => Promise<string>) {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      setFeedback({ text: await action() });
    } catch (error) {
      setResult(undefined);
      setFeedback({ text: describeBackendError(error), error: true });
    } finally {
      setBusy(false);
    }
  }
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const value = (name: string) => String(fields.get(name) ?? '').trim();
    const columns = (name: string) =>
      value(name)
        .split(/[,\n]/)
        .map((item) => item.trim())
        .filter(Boolean);
    void perform(async () => {
      if (!columns('columns').length || !columns('order_by').length) {
        throw new ClientValidationError(t('请填写查询列和唯一排序列。'));
      }
      await api!.put(`${path}/connection`, {
        host: value('host'),
        port: Number(value('port')),
        database: value('database'),
        username: value('username'),
        password: String(fields.get('password') ?? '') || null,
        schema: value('schema'),
        relation: value('relation'),
        columns: columns('columns'),
        order_by: columns('order_by'),
        sslmode: value('sslmode'),
        max_rows: Number(value('max_rows')),
      });
      config.reload();
      setResult(undefined);
      return t('连接配置已保存。请测试连接以确认数据库可读取。');
    });
  }
  const current = config.data;
  const availableColumns = result?.columns ?? current?.columns ?? [];
  return (
    <Paper withBorder p="md">
      <Stack gap="md">
        <Group justify="space-between">
          <Text component="h2" fw={600}>
            {source.name}
            {t('· 数据库连接')}
          </Text>
          <Button variant="subtle" onClick={onClose}>
            {t('关闭连接')}
          </Button>
        </Group>
        <Text size="sm" c="dimmed">
          {t(
            'PostgreSQL · 只读查询已配置的表或视图。岗位数据范围由授权的数据源和数据库视图共同决定。'
          )}
        </Text>
        {feedback && (
          <Alert
            color={feedback.error ? 'red' : 'teal'}
            title={feedback.error ? t('操作失败') : t('操作结果')}
          >
            {feedback.text}
          </Alert>
        )}
        {manager && config.loading && <Text role="status">{t('正在读取连接配置…')}</Text>}
        {config.error && (
          <Alert color="red" title={t('连接配置读取失败')}>
            {config.error}
            <Button variant="subtle" onClick={config.reload}>
              {t('重试')}
            </Button>
          </Alert>
        )}
        {manager && current && (
          <form key={current.revision ?? 0} onSubmit={save}>
            <Stack gap="sm">
              <Group align="end">
                <Input
                  label={t('数据库主机')}
                  name="host"
                  defaultValue={current.host ?? ''}
                  required
                  maxLength={253}
                  disabled={busy}
                />
                <Input
                  label={t('端口')}
                  name="port"
                  type="number"
                  defaultValue={current.port ?? 5432}
                  required
                  min={1}
                  max={65535}
                  disabled={busy}
                />
                <Input
                  label={t('数据库名')}
                  name="database"
                  defaultValue={current.database ?? ''}
                  required
                  maxLength={100}
                  disabled={busy}
                />
              </Group>
              <Group align="end">
                <Input
                  label={t('数据库账号')}
                  name="username"
                  defaultValue={current.username ?? ''}
                  required
                  maxLength={100}
                  autoComplete="off"
                  disabled={busy}
                />
                <Input
                  label={t('数据库密码')}
                  name="password"
                  type="password"
                  autoComplete="new-password"
                  description={
                    current.has_password
                      ? t('已保存；留空保留原密码。')
                      : t('仅发送到服务器，不保存在浏览器。')
                  }
                  maxLength={1000}
                  disabled={busy}
                />
                <label>
                  {t('TLS 模式')}{' '}
                  <select name="sslmode" defaultValue={current.sslmode ?? 'prefer'} disabled={busy}>
                    <option value="prefer">{t('优先 TLS')}</option>
                    <option value="require">{t('要求 TLS')}</option>
                    <option value="verify-ca">{t('验证证书机构')}</option>
                    <option value="verify-full">{t('验证证书与主机')}</option>
                  </select>
                </label>
              </Group>
              <Group align="end">
                <Input
                  label="Schema"
                  name="schema"
                  defaultValue={current.schema ?? 'public'}
                  required
                  maxLength={63}
                  disabled={busy}
                />
                <Input
                  label={t('表或视图')}
                  name="relation"
                  defaultValue={current.relation ?? ''}
                  required
                  maxLength={63}
                  disabled={busy}
                />
                <Input
                  label={t('最大读取行数')}
                  name="max_rows"
                  type="number"
                  defaultValue={current.max_rows ?? 1000}
                  required
                  min={1}
                  max={1000}
                  disabled={busy}
                />
              </Group>
              <Textarea
                label={t('查询列')}
                name="columns"
                defaultValue={current.columns?.join(', ') ?? ''}
                required
                description={t('用逗号或换行分隔，只开放业务需要的列。')}
                disabled={busy}
              />
              <Input
                label={t('唯一排序列')}
                name="order_by"
                defaultValue={current.order_by?.join(', ') ?? ''}
                required
                description={t('须属于查询列，值唯一且非空；多列用逗号分隔。')}
                disabled={busy}
              />
              <Group>
                <Button type="submit" loading={busy}>
                  {t('保存连接配置')}
                </Button>
                <Button
                  variant="outline"
                  disabled={busy || !current.configured}
                  onClick={() =>
                    void perform(async () => {
                      const tested = await api!.post<{ connected: boolean; row_count: number }>(
                        `${path}/connection/test`,
                        {}
                      );
                      return t('连接成功，已验证只读查询；当前视图 {value0} 行。', {
                        value0: tested.row_count,
                      });
                    })
                  }
                >
                  {t('测试数据库连接')}
                </Button>
              </Group>
            </Stack>
          </form>
        )}
        <Group align="end">
          <label>
            {t('筛选列')}{' '}
            <select
              aria-label={t('筛选列')}
              value={filterColumn}
              onChange={(event) => setFilterColumn(event.target.value)}
              disabled={busy}
            >
              <option value="">{t('全部记录')}</option>
              {availableColumns.map((column) => (
                <option key={column} value={column}>
                  {column}
                </option>
              ))}
            </select>
          </label>
          {filterColumn && (
            <Input
              label={t('匹配值')}
              value={filterValue}
              maxLength={2000}
              onChange={(event) => setFilterValue(event.target.value)}
              disabled={busy}
            />
          )}
          <Button
            disabled={busy || (manager && !current?.configured)}
            onClick={() =>
              void perform(async () => {
                const next = await api!.post<QueryResult>(`${path}/query`, {
                  limit: 50,
                  filters: filterColumn ? { [filterColumn]: filterValue } : {},
                });
                setResult(next);
                return t('已查询 {value0} 行{value1}。', {
                  value0: next.rows.length,
                  value1: next.truncated ? `，共 ${next.row_count} 行匹配` : '',
                });
              })
            }
          >
            {t('查询数据库')}
          </Button>
          {editable && (
            <Button
              variant="outline"
              disabled={busy || (manager && !current?.configured)}
              onClick={() =>
                void perform(async () => {
                  const receipt = await api!.post<{ version: CatalogVersion; job_id: string }>(
                    `${path}/collect`,
                    {}
                  );
                  onCollected(receipt.version);
                  return t('已采集数据库快照，可在文档目录处理并发布。');
                })
              }
            >
              {t('采集为知识库资料')}
            </Button>
          )}
        </Group>
        {result && (
          <DataTable
            records={result.rows.map((cells, index) => ({ id: String(index), cells }))}
            columns={result.columns.map((column, index) => ({
              accessor: column,
              title: column,
              render: (row: { cells: string[] }) => row.cells[index],
            }))}
            noRecordsText={t('查询成功，没有匹配记录。')}
          />
        )}
      </Stack>
    </Paper>
  );
}
