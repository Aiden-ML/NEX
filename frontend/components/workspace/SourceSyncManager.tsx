'use client';

import { useEffect, useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input } from '@/components/ui/AppField';
import { NativeSelect as Select } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';

type Source = { id: string; name: string; kind: string; access_role?: string };
type Receipt = {
  policy: null | {
    interval_seconds: number;
    enabled: boolean;
    revision: number;
    next_due: number | null;
    active_run: string | null;
  };
  attempts: {
    id: string;
    status: string;
    trigger_kind: string;
    started_at: number;
    document_key: string | null;
    version: number | null;
    job_id: string | null;
    error_code: string | null;
  }[];
};
const statuses: Record<string, string> = {
  running: '采集中',
  collected: '已入队',
  failed: '采集失败',
  unknown: '结果待核实',
};
const timestamp = (value: number | null, locale: string, unscheduled: string) =>
  value ? new Date(value * 1000).toLocaleString(locale) : unscheduled;

/** Manage real opt-in captures and immutable job receipts; collection never claims publication. */
export function SourceSyncManager() {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const { api } = useBackend();
  const sources = useBackendQuery<Source[]>('/v1/data/sources');
  const [selected, setSelected] = useState('');
  const path = selected ? `/v1/data/sources/${encodeURIComponent(selected)}/sync` : null;
  const receipt = useBackendQuery<Receipt>(path);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [feedback, setFeedback] = useState('');
  const policy = receipt.data?.policy;
  useEffect(() => {
    if (!policy?.enabled && !policy?.active_run) {
      return;
    }
    const timer = setInterval(receipt.reload, 5000);
    return () => clearInterval(timer);
  }, [policy?.enabled, policy?.active_run, receipt.reload]);
  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      await action();
      receipt.reload();
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    await perform(async () => {
      await api!.put(path!, {
        interval_seconds: Number(fields.get('interval_seconds')),
        enabled: fields.get('enabled') === 'on',
        revision: policy?.revision ?? null,
      });
      setFeedback(t('同步策略已保存。定时触发以执行记录为准。'));
    });
  }
  return (
    <Stack gap="md">
      <Text>
        {t(
          '连接器按已配置的 PostgreSQL 只读视图采集。先在数据库管理中配置连接；不会执行任意 SQL。定时与手动采集共用同一入库链，内容未变化时复用已有版本和任务。'
        )}
      </Text>
      {(sources.error || receipt.error || error) && (
        <Alert color="red">{t(sources.error || receipt.error || error || '')}</Alert>
      )}
      {feedback && <Alert color="blue">{t(feedback || '')}</Alert>}
      <Group>
        <Button
          variant="default"
          disabled={busy}
          onClick={() => {
            sources.reload();
            receipt.reload();
          }}
        >
          {t('刷新同步状态')}
        </Button>
      </Group>
      <Select
        label={t('同步数据源')}
        placeholder={t('选择已配置数据库')}
        disabled={busy}
        value={selected}
        onChange={(value) => {
          setSelected(value ?? '');
          setError('');
          setFeedback('');
        }}
        data={(sources.data ?? [])
          .filter((source) => source.kind === 'database' && source.access_role === 'manager')
          .map((source) => ({ value: source.id, label: source.name }))}
      />
      {selected && receipt.loading && <Text>{t('正在读取同步策略…')}</Text>}
      {selected && receipt.data && (
        <>
          <Paper withBorder p="md">
            <Stack gap="md">
              <Text fw={600}>
                {policy
                  ? t('策略版本 {v0} · {v1}', {
                      v0: policy.revision,
                      v1: policy.enabled ? t('定时同步已开启') : t('定时同步已暂停'),
                    })
                  : t('尚未创建同步策略')}
              </Text>
              <Text>
                {t('下次自动采集：')}
                {timestamp(policy?.next_due ?? null, locale, t('未安排'))}
              </Text>
              <form key={`${selected}:${policy?.revision ?? 'new'}`} onSubmit={save}>
                <Stack gap="md">
                  <Input
                    label={t('同步间隔（秒）')}
                    name="interval_seconds"
                    type="number"
                    min={60}
                    max={604800}
                    required
                    defaultValue={policy?.interval_seconds ?? 300}
                    disabled={busy || !!policy?.active_run}
                  />
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      name="enabled"
                      defaultChecked={policy?.enabled ?? false}
                      disabled={busy || !!policy?.active_run}
                    />
                    {t('启用定时同步')}
                  </label>
                  <Group>
                    <Button type="submit" disabled={busy || !!policy?.active_run}>
                      {t('保存同步策略')}
                    </Button>
                    <Button
                      variant="default"
                      disabled={busy || !policy || !!policy.active_run}
                      onClick={() =>
                        void perform(async () => {
                          const latest = await api!.post<Receipt>(`${path}/run`, {});
                          const attempt = latest.attempts[0];
                          setFeedback(
                            attempt?.status === 'collected'
                              ? t('已取得实际入库任务；处理与发布状态请查看入库任务与队列。')
                              : t('采集已返回，请查看实际执行记录。')
                          );
                        })
                      }
                    >
                      {t('立即同步')}
                    </Button>
                  </Group>
                </Stack>
              </form>
            </Stack>
          </Paper>
          <Text size="sm">
            {t(
              '最多显示最近 30 次真实采集。已入队表示取得任务编号，不表示处理或发布成功；结果待核实的旧尝试不会自动重放。'
            )}
          </Text>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr>
                  {[
                    t('触发时间'),
                    t('触发方式'),
                    t('结果'),
                    t('文档与版本'),
                    t('入库任务'),
                    t('错误'),
                  ].map((label) => (
                    <th key={label} className="p-2">
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {receipt.data.attempts.map((attempt) => (
                  <tr key={attempt.id}>
                    <td className="p-2">{timestamp(attempt.started_at, locale, t('未安排'))}</td>
                    <td className="p-2">
                      {attempt.trigger_kind === 'scheduled' ? t('定时') : t('手动')}
                    </td>
                    <td className="p-2">{t(statuses[attempt.status] ?? attempt.status)}</td>
                    <td className="p-2 break-all">
                      {attempt.document_key ? `${attempt.document_key} · v${attempt.version}` : '—'}
                    </td>
                    <td className="p-2 break-all">{attempt.job_id ?? '—'}</td>
                    <td className="p-2">{attempt.error_code ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!receipt.data.attempts.length && <Text>{t('暂无采集执行记录。')}</Text>}
        </>
      )}
    </Stack>
  );
}
