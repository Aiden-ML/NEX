'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import { AdminRequired, PageHeading } from '../platform/Common';
import { SidebarSlot } from '../platform/SidebarSlot';
import { ConnectedData } from './ConnectedData';
import { DataGovernanceManager } from './DataGovernanceManager';
import { SemanticWorkbench } from './SemanticWorkbench';
import { SourceSyncManager } from './SourceSyncManager';
import classes from '../platform/platform.module.css';

const modules = [
  ['overview', '控制台总览'],
  ['knowledge', '知识库管理'],
  ['databases', '数据库管理'],
  ['catalog', '资产目录与血缘'],
  ['cleaning', '数据清洗'],
  ['jobs', '入库任务与队列'],
  ['connectors', '同步连接器'],
  ['models', '语义模型与聚合'],
  ['explore', '交互查询'],
  ['governance', '权限边界与脱敏审计'],
] as const;
type Module = (typeof modules)[number][0];
type Overview = {
  source_counts: Record<string, number>;
  documents: {
    items: { id: string; name: string; status: string; job: { status: string } | null }[];
    next_after_key: string | null;
  };
};
type Runtime = {
  cleaning_backend: string;
  publication_configured: boolean;
  cube_configured: boolean;
};
type Cleaned = {
  text: string;
  report: {
    policy_version: string;
    input_chars: number;
    output_chars: number;
    redacted_chars: number;
    findings: unknown[];
    [key: string]: unknown;
  };
};

/** Use actual authorized catalog records; unconfigured integrations never display sample health. */
export function ConnectedDataCenter() {
  const t = useUiText();
  const { session, api } = useBackend();
  const [active, setActive] = useState<Module>('overview');
  const overview = useBackendQuery<Overview>(
    session?.role === 'admin' ? '/v1/workspace/admin/data' : null
  );
  const runtime = useBackendQuery<Runtime>(
    session?.role === 'admin' ? '/v1/workspace/admin/data/runtime' : null
  );
  const [sample, setSample] = useState('');
  const [cleaned, setCleaned] = useState<Cleaned | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  if (session?.role !== 'admin') {
    return <AdminRequired />;
  }
  const page = overview.data?.documents.items ?? [];
  const counts = overview.data?.source_counts ?? {};
  async function clean() {
    setBusy(true);
    setError('');
    setCleaned(null);
    try {
      setCleaned(await api!.post<Cleaned>('/v1/workspace/admin/data/clean', { text: sample }));
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className={classes.page}>
      <SidebarSlot title={t('数据中台')}>
        <Stack gap={5} px={4}>
          {modules.map(([id, label]) => (
            <Button
              key={id}
              size="xs"
              variant={active === id ? 'light' : 'subtle'}
              onClick={() => setActive(id)}
            >
              {t(label)}
            </Button>
          ))}
        </Stack>
      </SidebarSlot>
      <PageHeading
        title={t(modules.find(([id]) => id === active)![1])}
        description={t('使用当前组织及账号获授权的服务端数据。')}
      />
      {(overview.error || runtime.error || error) && (
        <Alert color="red">{t(overview.error || runtime.error || error || '')}</Alert>
      )}
      {active === 'overview' && (
        <Stack gap="lg">
          <Group>
            <Button
              variant="default"
              onClick={() => {
                overview.reload();
                runtime.reload();
              }}
            >
              {t('刷新总览')}
            </Button>
            <Button onClick={() => setActive('knowledge')}>{t('管理知识库')}</Button>
            <Button onClick={() => setActive('databases')}>{t('管理数据库')}</Button>
          </Group>
          {overview.loading ? (
            <Text>{t('正在读取服务器目录…')}</Text>
          ) : (
            <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
              <Paper withBorder p="md">
                <Text c="dimmed">{t('可访问数据源')}</Text>
                <Text size="xl" fw={650}>
                  {Object.values(counts).reduce((sum, count) => sum + count, 0)}
                </Text>
              </Paper>
              <Paper withBorder p="md">
                <Text c="dimmed">{t('当前目录页文档')}</Text>
                <Text size="xl" fw={650}>
                  {page.length}
                </Text>
              </Paper>
              <Paper withBorder p="md">
                <Text c="dimmed">{t('本页已发布文档')}</Text>
                <Text size="xl" fw={650}>
                  {page.filter((item) => item.status === 'published').length}
                </Text>
              </Paper>
              <Paper withBorder p="md">
                <Text c="dimmed">{t('本页失败任务')}</Text>
                <Text size="xl" fw={650}>
                  {page.filter((item) => item.job?.status === 'failed').length}
                </Text>
              </Paper>
            </div>
          )}
          <Text size="xs" c="dimmed">
            {t('文档统计基于当前最多 20 项可见目录记录')}
            {overview.data?.documents.next_after_key ? t('，更多资产请打开目录查看') : ''}
            {t('。')}
          </Text>
          <Paper withBorder p="md">
            <Stack gap="sm">
              <Text fw={600}>{t('服务配置')}</Text>
              <Text>
                {t('清洗：')}
                {runtime.data
                  ? runtime.data.cleaning_backend === 'data_juicer'
                    ? t('Data-Juicer 已配置，需执行清洗验证')
                    : t('服务端标准清洗策略')
                  : t('正在读取')}
              </Text>
              <Text>
                {t('企业发布：')}
                {runtime.data?.publication_configured
                  ? t('已配置，发布结果以实际任务为准')
                  : t('未配置远程发布服务')}
              </Text>
              <Text>{t('语义查询：PostgreSQL 只读快照聚合')}</Text>
            </Stack>
          </Paper>
        </Stack>
      )}
      {(active === 'knowledge' ||
        active === 'databases' ||
        active === 'catalog' ||
        active === 'jobs') && (
        <ConnectedData
          key={active}
          embedded
          mode={
            active === 'knowledge' ? 'knowledge' : active === 'databases' ? 'databases' : 'data'
          }
          initialView={active === 'jobs' ? 'jobs' : 'assets'}
        />
      )}
      {active === 'connectors' && <SourceSyncManager />}
      {active === 'cleaning' && (
        <Stack gap="md">
          <Text>{t('使用当前文档处理任务相同的清洗器运行样本，显示真实结果和报告。')}</Text>
          <Textarea
            label={t('清洗样本文本')}
            autosize
            minRows={5}
            maxRows={12}
            maxLength={20000}
            value={sample}
            onChange={(event) => setSample(event.currentTarget.value)}
          />
          <Button disabled={busy || !sample.trim()} onClick={() => void clean()}>
            {t('执行真实清洗')}
          </Button>
          {cleaned && (
            <>
              <Text fw={600}>{t('清洗结果')}</Text>
              <pre className="whitespace-pre-wrap break-words text-sm">{cleaned.text}</pre>
              <Text fw={600}>{t('清洗报告')}</Text>
              <pre className="whitespace-pre-wrap break-words text-xs">
                {JSON.stringify(cleaned.report, null, 2)}
              </pre>
            </>
          )}
        </Stack>
      )}
      {(active === 'models' || active === 'explore') && (
        <SemanticWorkbench key={active} mode={active === 'models' ? 'models' : 'query'} />
      )}
      {active === 'governance' && <DataGovernanceManager />}
    </div>
  );
}
