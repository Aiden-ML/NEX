'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group, SimpleGrid, Stack, Text } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import { Alert, Avatar, Paper } from '@/components/ui/AppSurface';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';

type Model = {
  id: string;
  model: string;
  attempts: number;
  input_tokens: number;
  output_tokens: number;
  unknown_usage: number;
  completed: number;
};
type Member = Omit<Model, 'model' | 'completed'> & {
  username: string;
  name: string;
  position: string;
  avatar: string;
  messages: number;
};
type Tool = {
  id: string;
  name: string;
  calls: number;
  success: number;
  partial: number;
  pending: number;
  unknown: number;
  failed: number;
  p95_ms: number | null;
};
type Analytics = {
  days: number;
  timezone: string;
  start: string;
  end: string;
  sample_limited: boolean;
  summary: {
    attempts: number;
    messages: number;
    succeeded: number;
    partial: number;
    failed: number;
    model_attempts: number;
    input_tokens: number;
    output_tokens: number;
    unknown_usage: number;
    active_members: number;
    p95_ms: number | null;
  };
  models: Model[];
  members: Member[];
  tools: Tool[];
  daily: { date: string; messages: number; model_attempts: number; tokens: number }[];
};

/** Time, member, model and tool views over real tenant aggregates, following the existing admin layout. */
export function ConnectedAnalytics() {
  const t = useUiText();
  const language = useUiLanguage();
  const number = (value: number) => value.toLocaleString(language);
  const duration = (value: number | null) => (value === null ? '—' : `${number(value)} ms`);
  const { session } = useBackend();
  const [days, setDays] = useState('30');
  const [member, setMember] = useState('');
  const [tab, setTab] = useState('overview');
  const query = useBackendQuery<Analytics>(
    session?.role === 'admin'
      ? `/v1/workspace/admin/analytics?days=${days}${member ? `&user_id=${encodeURIComponent(member)}` : ''}`
      : null
  );
  // Keep the full selector when the report is narrowed to one member.
  const directory = useBackendQuery<{ id: string; name: string; username: string }[]>(
    '/v1/workspace/member-profiles'
  );
  const data = query.data;
  if (session?.role !== 'admin') {
    return <Alert color="red">{t('仅管理员可查看企业分析。')}</Alert>;
  }
  return (
    <Stack gap="lg">
      <PageHeading
        title={t('分析')}
        description={t('查看当前组织的真实消息、模型用量、成员活动与工具执行。')}
      />
      <Group>
        <label>
          {t('统计范围')}{' '}
          <select
            aria-label={t('分析统计范围')}
            value={days}
            onChange={(event) => setDays(event.currentTarget.value)}
          >
            <option value="7">{t('最近 7 天')}</option>
            <option value="30">{t('最近 30 天')}</option>
            <option value="90">{t('最近 90 天')}</option>
          </select>
        </label>
        <label>
          {t('成员筛选')}{' '}
          <select
            aria-label={t('分析成员筛选')}
            value={member}
            onChange={(event) => setMember(event.currentTarget.value)}
          >
            <option value="">{t('全部成员')}</option>
            {directory.data?.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name || item.username} · @{item.username}
              </option>
            ))}
          </select>
        </label>
        <Button size="xs" variant="subtle" onClick={query.reload}>
          {t('刷新分析')}
        </Button>
      </Group>
      <AppSegments
        aria-label={t('分析分区')}
        value={tab}
        onChange={setTab}
        data={[
          { value: 'overview', label: t('总览') },
          { value: 'models', label: t('模型用量') },
          { value: 'members', label: t('成员活动') },
          { value: 'tools', label: t('工具调用') },
        ]}
      />
      {query.error && (
        <Alert color="red" title={t('分析读取失败')}>
          {t(query.error)}
        </Alert>
      )}
      {query.loading && !data && <Text>{t('正在读取真实分析…')}</Text>}
      {data && (
        <>
          <Text size="xs" c="dimmed">
            {t('{start} 至 {end}', {
              start: new Date(data.start).toLocaleString(language),
              end: new Date(data.end).toLocaleString(language),
            })}{' '}
            · {data.timezone}
          </Text>
          {data.sample_limited && (
            <Alert color="yellow">
              {t(
                '本时段超过 10000 条明细。总调用及 Token 来自完整 SQL 汇总；趋势、活跃成员和工具耗时仅统计最近 10000 条，请缩短时段。'
              )}
            </Alert>
          )}
          {tab === 'overview' && (
            <>
              <SimpleGrid cols={{ base: 2, lg: 4 }}>
                {[
                  [t('对话消息'), number(data.summary.messages)],
                  [t('模型执行'), number(data.summary.model_attempts)],
                  [
                    t('已记录 Token'),
                    number(data.summary.input_tokens + data.summary.output_tokens),
                  ],
                  [t('活跃成员'), number(data.summary.active_members)],
                ].map(([label, value]) => (
                  <Paper key={label} withBorder p="md">
                    <Text size="xs" c="dimmed">
                      {label}
                    </Text>
                    <Text size="xl" fw={600}>
                      {value}
                    </Text>
                  </Paper>
                ))}
              </SimpleGrid>
              <Text size="sm">
                {t(
                  '工作空间执行：成功 {succeeded} · 部分完成 {partial} · 失败或中断 {failed}；端到端 P95 {duration}（含排队与工具）。',
                  {
                    succeeded: data.summary.succeeded,
                    partial: data.summary.partial,
                    failed: data.summary.failed,
                    duration: duration(data.summary.p95_ms),
                  }
                )}
              </Text>
              <Paper withBorder p="md">
                <Text component="h2" fw={600}>
                  {t('每日活动')}
                </Text>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'end',
                    gap: 4,
                    overflowX: 'auto',
                    height: 160,
                    paddingTop: 10,
                  }}
                  aria-label={t('每日消息趋势')}
                >
                  {data.daily.map((day) => (
                    <div
                      key={day.date}
                      title={t('{date} · {messages} 条消息 · {tokens} Token', {
                        date: day.date,
                        messages: day.messages,
                        tokens: day.tokens,
                      })}
                      style={{
                        flex: 1,
                        minWidth: 12,
                        display: 'flex',
                        flexDirection: 'column',
                        justifyContent: 'end',
                        height: '100%',
                      }}
                    >
                      <span
                        style={{
                          display: 'block',
                          minHeight: 2,
                          height: `${Math.max(2, (day.messages / Math.max(1, ...data.daily.map((row) => row.messages))) * 100)}%`,
                          background: 'var(--nex-accent)',
                          borderRadius: 3,
                        }}
                      />
                      <span style={{ fontSize: 9 }}>{day.date.slice(8)}</span>
                    </div>
                  ))}
                </div>
              </Paper>
              <DataTable
                records={data.daily.map((day) => ({ ...day, id: day.date }))}
                noRecordsText={t('该时段暂无活动')}
                columns={[
                  { accessor: 'date', title: t('日期') },
                  { accessor: 'messages', title: t('对话消息') },
                  { accessor: 'model_attempts', title: t('模型执行') },
                  { accessor: 'tokens', title: t('已记录 Token') },
                ]}
              />
            </>
          )}
          {tab === 'models' && (
            <DataTable
              records={data.models}
              noRecordsText={t('该时段尚无已计量模型执行')}
              columns={[
                { accessor: 'model', title: t('实际模型') },
                { accessor: 'attempts', title: t('执行次数') },
                { accessor: 'input_tokens', title: t('输入 Token') },
                { accessor: 'output_tokens', title: t('输出 Token') },
                { accessor: 'unknown_usage', title: t('用量不完整') },
                { accessor: 'completed', title: t('正常停止') },
              ]}
            />
          )}
          {tab === 'members' && (
            <DataTable
              records={data.members}
              noRecordsText={t('暂无成员')}
              columns={[
                {
                  accessor: 'name',
                  title: t('成员'),
                  render: (item) => (
                    <Group gap="xs">
                      <Avatar size={26} radius="xl" src={item.avatar || undefined}>
                        {item.name.slice(0, 1)}
                      </Avatar>
                      <span>
                        {item.name} · @{item.username}
                      </span>
                    </Group>
                  ),
                },
                { accessor: 'position', title: t('职位') },
                { accessor: 'messages', title: t('对话消息') },
                { accessor: 'attempts', title: t('模型执行') },
                {
                  accessor: 'tokens',
                  title: t('已记录 Token'),
                  render: (item) => number(item.input_tokens + item.output_tokens),
                },
                { accessor: 'unknown_usage', title: t('用量不完整') },
              ]}
            />
          )}
          {tab === 'tools' && (
            <DataTable
              records={data.tools}
              noRecordsText={t('该时段尚无工作空间工具调用')}
              columns={[
                { accessor: 'name', title: t('工具 / 服务') },
                { accessor: 'calls', title: t('调用次数') },
                { accessor: 'success', title: t('成功') },
                { accessor: 'partial', title: t('部分完成') },
                { accessor: 'pending', title: t('待确认') },
                { accessor: 'unknown', title: t('结果待核实') },
                { accessor: 'failed', title: t('失败') },
                { accessor: 'p95_ms', title: 'P95', render: (item) => duration(item.p95_ms) },
              ]}
            />
          )}
          <Text size="xs" c="dimmed">
            {t(
              '模型 Token 来自计量启用后的服务端观测，包含子代理；{count} 次用量不完整。工具与消息统计来自已留存的对话/定时任务回执。未采集的费用、满意度、配额和业务场景归因不作估算。连接测试和旧模型调用未回填。',
              { count: data.summary.unknown_usage }
            )}
          </Text>
        </>
      )}
    </Stack>
  );
}
