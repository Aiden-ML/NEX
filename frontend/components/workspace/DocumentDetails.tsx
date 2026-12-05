'use client';

import { useEffect, useRef, useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { useConfirmation } from '@/components/ui/useConfirmation';
import { describeBackendError } from '@/lib/backend';
import {
  dataStatus,
  type CatalogJob,
  type CatalogVersion,
  type DataAccessRole,
} from '@/lib/data-catalog';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import { DocumentQuality, type CleaningReport } from './DocumentQuality';
import { ResourceGrants } from './ResourceGrants';
import workbench from './workbench.module.css';

type Details = {
  id: string;
  status: string;
  access_role: DataAccessRole;
  cleaning_report?: CleaningReport;
};
type History = { items: CatalogVersion[]; next_before_version: number | null };
type Publication = { publication: { status: string; last_error: string | null } | null };
type LineageEvent = { id: string; event_type: string; created_at: string };

const lineageLabels: Record<string, string> = {
  ingested: '原件入库',
  processed_and_published: '处理并发布',
  cleaning_rejected: '清洗未通过',
  deleted_from_index: '移出索引',
  rebuild_requested: '提交重建',
  delivery_recovery_requested: '请求补投',
};

/** Read current and historical lifecycle state, then use the caller's document permission for actions. */
export function DocumentDetails({
  version,
  onSelect,
  onChanged,
  onClose,
}: {
  version: CatalogVersion;
  onSelect: (version: CatalogVersion) => void;
  onChanged: () => void;
  onClose: () => void;
}) {
  const t = useUiText();
  const language = useUiLanguage();
  const { api } = useBackend();
  const { confirm, dialog } = useConfirmation();
  const [before, setBefore] = useState<number | null>(null);
  const [showGrants, setShowGrants] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ error: boolean; text: string }>();
  const path = `/v1/data/documents/${encodeURIComponent(version.id)}`;
  const details = useBackendQuery<Details>(path);
  const revisions = useBackendQuery<History>(
    `${path}/versions?limit=20${before === null ? '' : `&before_version=${before}`}`
  );
  const publication = useBackendQuery<Publication>(`${path}/publication`);
  const lineage = useBackendQuery<LineageEvent[]>(`${path}/lineage`);
  const current = revisions.data?.items.find((row) => row.id === version.id) ?? version;
  const job = useBackendQuery<CatalogJob>(current.job ? `/v1/data/jobs/${current.job.id}` : null);
  const editable =
    details.data?.access_role === 'editor' || details.data?.access_role === 'manager';
  const structureError =
    details.error || revisions.error || publication.error || lineage.error || job.error;
  const status = details.data?.status ?? version.status;
  const lifecycleKey = `${version.status}:${version.job?.status}:${version.quality_status}`;
  const previousLifecycle = useRef(lifecycleKey);
  useEffect(() => {
    if (previousLifecycle.current === lifecycleKey) {
      return;
    }
    previousLifecycle.current = lifecycleKey;
    // Catalog actions update this version without discarding the detail's last action error.
    details.reload();
    revisions.reload();
    publication.reload();
    lineage.reload();
    job.reload();
  }, [
    lifecycleKey,
    details.reload,
    revisions.reload,
    publication.reload,
    lineage.reload,
    job.reload,
  ]);

  async function change(action: () => Promise<string>) {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setMessage(undefined);
    try {
      setMessage({ error: false, text: await action() });
    } catch (error) {
      setMessage({ error: true, text: describeBackendError(error) });
    } finally {
      // Failed actions can still change persisted job state; reload without replaying them.
      details.reload();
      revisions.reload();
      publication.reload();
      lineage.reload();
      job.reload();
      onChanged();
      setBusy(false);
    }
  }

  return (
    <>
      {dialog}
      <Paper withBorder p="md">
        <Stack gap="sm">
          <Group justify="space-between">
            <Text fw={600}>
              {version.name}
              {t('· 处理详情 · v')}
              {version.version}
            </Text>
            <Button variant="subtle" onClick={onClose}>
              {t('关闭详情')}
            </Button>
          </Group>
          {structureError && (
            <Alert title={t('详情加载失败')} color="red">
              {structureError}
            </Alert>
          )}
          {message && (
            <Alert
              title={message.error ? t('操作失败') : t('操作成功')}
              color={message.error ? 'red' : 'teal'}
            >
              {t(message.text)}
            </Alert>
          )}
          <Text>{t('文档 · {status}', { status: t(dataStatus[status] ?? status) })}</Text>
          {job.data && (
            <Text>
              {t('任务 ·')}
              {t(dataStatus[job.data.status] ?? job.data.status)}
              {t('· 重试')}
              {job.data.attempt}
              {t('次')}
              {job.data.error ? ` · ${job.data.error}` : ''}
            </Text>
          )}
          {publication.data?.publication && (
            <Text>
              {t('索引 ·')}{' '}
              {t(
                dataStatus[publication.data.publication.status] ??
                  publication.data.publication.status
              )}
              {publication.data.publication.last_error &&
                ` · ${publication.data.publication.last_error}`}
            </Text>
          )}
          <Group>
            {editable &&
              status === 'draft' &&
              current.job &&
              ['queued', 'failed'].includes(job.data?.status ?? current.job.status) && (
                <Button
                  variant="outline"
                  loading={busy}
                  onClick={() =>
                    void change(async () => {
                      const jobId = current.job!.id;
                      if ((job.data?.status ?? current.job!.status) === 'failed') {
                        await api!.post(`/v1/data/jobs/${jobId}/retry`, {});
                      }
                      const result = await api!.post<Details>(`${path}/process`, { job_id: jobId });
                      return result.status === 'published'
                        ? t('文档已发布。')
                        : t('文档状态：{value0}', {
                            value0: t(dataStatus[result.status] ?? result.status),
                          });
                    })
                  }
                >
                  {t('执行当前版本处理')}
                </Button>
              )}
            {editable && status !== 'draft' && (
              <Button
                variant="outline"
                loading={busy}
                onClick={() =>
                  void change(async () => {
                    const result = await api!.post<{ version: CatalogVersion }>(
                      `${path}/rebuild`,
                      {}
                    );
                    onSelect(result.version);
                    return t('已创建重建版本。');
                  })
                }
              >
                {t('重建文档')}
              </Button>
            )}
            {editable && status !== 'deleted' && (
              <Button
                variant="outline"
                disabled={busy}
                onClick={() =>
                  confirm(
                    t('删除「{value0}」的 v{value1}？删除后该版本不能用于检索和引用。', {
                      value0: version.name,
                      value1: version.version,
                    }),
                    () => {
                      void change(async () => {
                        await api!.delete(path);
                        return t('文档版本已删除。');
                      });
                    }
                  )
                }
              >
                {t('删除此版本')}
              </Button>
            )}
            {details.data?.access_role === 'manager' && (
              <Button variant="outline" onClick={() => setShowGrants(true)}>
                {t('管理文档权限')}
              </Button>
            )}
          </Group>
          {details.data && <DocumentQuality report={details.data.cleaning_report} />}
          {lineage.data && (
            <Stack gap="xs">
              <Text component="h3" fw={600}>
                {t('处理血缘')}
              </Text>
              {lineage.data.length > 0 ? (
                <ol className={workbench.timeline}>
                  {lineage.data.map((event) => (
                    <li key={event.id}>
                      <Text size="sm">
                        {t(lineageLabels[event.event_type] ?? event.event_type)}
                      </Text>
                      <time dateTime={event.created_at} className="text-muted-foreground text-xs">
                        {new Date(event.created_at).toLocaleString(language)}
                      </time>
                    </li>
                  ))}
                </ol>
              ) : (
                <Text size="sm">{t('暂无处理记录')}</Text>
              )}
            </Stack>
          )}
          <Text fw={600}>{t('版本历史')}</Text>
          <DataTable
            records={revisions.data?.items ?? []}
            columns={[
              { accessor: 'version', title: t('版本') },
              {
                accessor: 'status',
                title: t('状态'),
                render: (row) => t(dataStatus[row.status] ?? row.status),
              },
              {
                accessor: 'details',
                title: t('操作'),
                render: (row) =>
                  row.id === version.id ? (
                    t('当前查看')
                  ) : (
                    <Button variant="subtle" size="xs" onClick={() => onSelect(row)}>
                      {t('查看 v')}
                      {row.version}
                    </Button>
                  ),
              },
            ]}
          />
          <Group>
            {before !== null && (
              <Button variant="subtle" onClick={() => setBefore(null)}>
                {t('返回最新版本')}
              </Button>
            )}
            {revisions.data?.next_before_version != null && (
              <Button
                variant="outline"
                onClick={() => setBefore(revisions.data!.next_before_version)}
              >
                {t('更早版本')}
              </Button>
            )}
          </Group>
        </Stack>
      </Paper>
      {showGrants && details.data?.access_role === 'manager' && (
        <ResourceGrants
          resourceType="documents"
          resourceId={version.id}
          name={version.name}
          onClose={() => setShowGrants(false)}
        />
      )}
    </>
  );
}
