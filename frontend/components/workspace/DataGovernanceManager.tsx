'use client';

import { useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import type { ConversationMember } from '@/lib/collaboration';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';

type Policy = { revision: number; mask_credentials: boolean; mask_bank: boolean };
type Governance = {
  policy: Policy;
  audit: {
    id: string;
    actor_id: string;
    revision: number;
    payload: Omit<Policy, 'revision'>;
    created_at: number;
  }[];
};
type Event = {
  id: string;
  kind: string;
  resource_id: string;
  actor_id: string;
  action: string;
  subject_id: string | null;
  role: string | null;
  inherit_from_source: boolean | null;
  created_at: string;
};
type Audit = { items: Event[]; next_cursor: string | null };
type Preview = {
  text: string;
  report: {
    policy_version: string;
    redacted_chars: number;
    findings: { code: string; count: number }[];
  };
};
const path = '/v1/workspace/admin/data/governance';
const eventLabels: Record<string, string> = {
  created: '创建资源',
  bootstrap: '历史权限建档',
  grant: '授予权限',
  revoke: '撤销直接授权',
  inheritance: '修改继承',
};

/** Admin governance uses persisted policies, actual worker cleaning and original ACL audit receipts. */
export function DataGovernanceManager() {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const { api } = useBackend();
  const governance = useBackendQuery<Governance>(path);
  const events = useBackendQuery<Audit>(`${path}/access-events`);
  const profiles = useBackendQuery<ConversationMember[]>('/v1/workspace/member-profiles');
  const sources = useBackendQuery<{ id: string; name: string }[]>('/v1/data/sources');
  const [older, setOlder] = useState<Event[]>([]);
  const [cursor, setCursor] = useState<string | null | undefined>();
  const [filter, setFilter] = useState('');
  const [sample, setSample] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState('');
  const [feedback, setFeedback] = useState('');
  const [busy, setBusy] = useState(false);
  const name = (id: string) =>
    profiles.data?.find((member) => member.id === id)?.name ||
    profiles.data?.find((member) => member.id === id)?.username ||
    id;
  const target = (id: string) => sources.data?.find((source) => source.id === id)?.name || id;
  const next = cursor === undefined ? events.data?.next_cursor : cursor;
  const audit = [...(events.data?.items ?? []), ...older].filter((event) =>
    `${target(event.resource_id)} ${event.resource_id} ${name(event.actor_id)} ${event.action}`
      .toLowerCase()
      .includes(filter.toLowerCase())
  );
  async function perform(action: () => Promise<void>) {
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
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void perform(async () => {
      await api!.put(path, {
        revision: governance.data!.policy.revision,
        mask_credentials: fields.get('mask_credentials') === 'on',
        mask_bank: fields.get('mask_bank') === 'on',
      });
      governance.reload();
      setPreview(null);
      setFeedback(t('策略已保存；后续处理及重建使用新版本，历史文档不自动改写。'));
    });
  }
  return (
    <Stack gap="md">
      {(governance.error || events.error || error) && (
        <Alert color="red">{t(governance.error || events.error || error || '')}</Alert>
      )}
      {feedback && <Alert color="blue">{t(feedback || '')}</Alert>}
      <Group>
        <Button
          variant="default"
          disabled={busy}
          onClick={() => {
            governance.reload();
            events.reload();
            setOlder([]);
            setCursor(undefined);
            setPreview(null);
          }}
        >
          {t('刷新治理记录')}
        </Button>
      </Group>
      <Paper withBorder p="md">
        <Stack gap="sm">
          <Text fw={600}>{t('实际权限边界')}</Text>
          <Text>
            {t(
              '租户和资源授权始终生效，不能通过此页关闭。数据库只能查询管理员配置的固定只读视图和允许列；业务部门范围由授权视图隔离。入库邮件、手机号、身份证规则沿用服务端默认保护。'
            )}
          </Text>
          <Text size="sm">
            {t(
              '原件单独保存。已发布索引使用处理后的内容；历史版本需要显式重建才应用新策略。规则按格式识别，不能保证识别所有敏感信息。'
            )}
          </Text>
        </Stack>
      </Paper>
      {governance.data && (
        <Paper withBorder p="md">
          <form key={governance.data.policy.revision} onSubmit={save}>
            <Stack gap="md">
              <Text fw={600}>
                {t('附加脱敏策略 · 版本')} {governance.data.policy.revision}
              </Text>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  name="mask_credentials"
                  defaultChecked={governance.data.policy.mask_credentials}
                  disabled={busy}
                />
                {t('遮蔽 API Key、Bearer 与 PostgreSQL 连接串')}
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  name="mask_bank"
                  defaultChecked={governance.data.policy.mask_bank}
                  disabled={busy}
                />
                {t('遮蔽连续 16–19 位数字候选')}
              </label>
              <Text size="xs">
                {t('数字规则为格式匹配，可能遮蔽普通业务编号；不会验证其是否为银行卡。')}
              </Text>
              <Button type="submit" disabled={busy}>
                {t('保存脱敏策略')}
              </Button>
            </Stack>
          </form>
        </Paper>
      )}
      <Paper withBorder p="md">
        <Stack gap="sm">
          <Text fw={600}>{t('按已保存策略预览')}</Text>
          <Textarea
            label={t('脱敏样本文本')}
            value={sample}
            onChange={(event) => setSample(event.currentTarget.value)}
            minRows={4}
            maxLength={20000}
          />
          <Button
            disabled={busy || !sample.trim()}
            onClick={() =>
              void perform(async () => {
                setPreview(null);
                setPreview(
                  await api!.post<Preview>('/v1/workspace/admin/data/clean', { text: sample })
                );
              })
            }
          >
            {t('执行脱敏预览')}
          </Button>
          {preview && (
            <>
              <pre className="whitespace-pre-wrap break-words text-sm">{preview.text}</pre>
              <Text size="sm">
                {t('策略')}
                {preview.report.policy_version}
                {t('· 遮蔽字符')}
                {preview.report.redacted_chars}
              </Text>
              <pre className="whitespace-pre-wrap break-words text-xs">
                {JSON.stringify(preview.report, null, 2)}
              </pre>
            </>
          )}
        </Stack>
      </Paper>
      <Text fw={600}>{t('策略修改记录')}</Text>
      {governance.data?.audit.map((event) => (
        <Text key={event.id} size="sm">
          {new Date(event.created_at * 1000).toLocaleString(locale)} · {name(event.actor_id)}
          {t('· 版本')} {event.revision}
          {t('· 凭据遮蔽')}
          {event.payload.mask_credentials ? t('开启') : t('关闭')}
          {t('· 数字候选遮蔽')}
          {event.payload.mask_bank ? t('开启') : t('关闭')}
        </Text>
      ))}
      {governance.data && !governance.data.audit.length && (
        <Text>{t('暂无附加策略修改记录。')}</Text>
      )}
      <Text fw={600}>{t('真实权限变更审计')}</Text>
      <Input
        label={t('筛选已加载的权限记录')}
        value={filter}
        onChange={(event) => setFilter(event.currentTarget.value)}
      />
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead>
            <tr>
              {[t('时间'), t('操作者'), t('事件'), t('资源'), t('授权对象'), t('权限/继承')].map(
                (label) => (
                  <th className="p-2" key={label}>
                    {label}
                  </th>
                )
              )}
            </tr>
          </thead>
          <tbody>
            {audit.map((event) => (
              <tr key={event.id}>
                <td className="p-2">{new Date(event.created_at).toLocaleString(locale)}</td>
                <td className="p-2">{name(event.actor_id)}</td>
                <td className="p-2">{t(eventLabels[event.action] ?? event.action)}</td>
                <td className="p-2 break-all">{target(event.resource_id)}</td>
                <td className="p-2">{event.subject_id ? name(event.subject_id) : '—'}</td>
                <td className="p-2">
                  {event.role ??
                    (event.inherit_from_source == null
                      ? '—'
                      : event.inherit_from_source
                        ? t('继承来源')
                        : t('独立授权'))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!events.loading && !audit.length && <Text>{t('当前筛选没有权限审计记录。')}</Text>}
      {next && (
        <Button
          variant="default"
          disabled={busy}
          onClick={() =>
            void perform(async () => {
              const page = await api!.get<Audit>(
                `${path}/access-events?before=${encodeURIComponent(next)}`
              );
              setOlder((previous) => [...previous, ...page.items]);
              setCursor(page.next_cursor);
            })
          }
        >
          {t('加载更早的审计记录')}
        </Button>
      )}
      <Text size="xs">
        {t('每页最多 100 条权限变更。记录授权和继承修改，不将其称为所有数据查询的访问日志。')}
      </Text>
    </Stack>
  );
}
