'use client';

import { useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { useConfirmation } from '@/components/ui/useConfirmation';
import { describeBackendError } from '@/lib/backend';
import type { ConversationMember } from '@/lib/collaboration';
import {
  enterpriseAccessPath as base,
  type EnterpriseSource as Source,
} from '@/lib/enterprise-access';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { AdminUsersConnected } from '../settings/AdminUsersConnected';
import { EnterpriseSourceChoices as SourceChoices } from '../settings/EnterpriseSourceChoices';
import classes from '../platform/platform.module.css';

type Decision = 'approved' | 'partial' | 'rejected';
type Application = {
  id: string;
  applicant_id: string;
  status: 'pending' | Decision;
  source_ids: string[];
  reason: string;
  note: string | null;
  granted_source_ids: string[];
  reviewer_id: string | null;
};
const labels = { pending: '待审批', approved: '已批准', partial: '部分授权', rejected: '已拒绝' };

/** Real requests, decisions and roles over the server's eligible enterprise sources. */
export function ConnectedAccess({ rolesOnly = false }: { rolesOnly?: boolean }) {
  return rolesOnly ? <AdminUsersConnected initialTab="roles" /> : <AccessRequests />;
}

/** Keep employee resource applications and administrator approvals separate from role editing. */
function AccessRequests() {
  const t = useUiText();
  const { api, session } = useBackend();
  const { confirm, dialog } = useConfirmation();
  const isAdmin = session?.role === 'admin';
  const profiles = useBackendQuery<ConversationMember[]>('/v1/workspace/member-profiles');
  const memberLabel = (id: string) => {
    const member = profiles.data?.find((item) => item.id === id);
    return member ? `${member.name || member.username} · @${member.username}` : id;
  };
  const inventory = useWorkspaceList<Source>(api, `${base}/sources`);
  const [inbox, setInbox] = useState(isAdmin);
  const applications = useWorkspaceList<Application>(
    api,
    `${base}/requests?inbox=${Boolean(inbox)}`
  );
  const [selected, setSelected] = useState<string[]>([]);
  const [reason, setReason] = useState('');
  const [decision, setDecision] = useState<{
    request: Application;
    status: Decision;
    chosen: string[];
    note: string;
  } | null>(null);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  const [busy, setBusy] = useState(false);
  const name = (id: string) => inventory.items.find((item) => item.id === id)?.name ?? id;

  async function change(event: FormEvent | null, action: () => Promise<unknown>, message: string) {
    event?.preventDefault();
    if (busy) {
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      await action();
      setFeedback({ text: message });
    } catch (error) {
      setFeedback({ text: t(describeBackendError(error)), error: true });
    } finally {
      setBusy(false);
    }
  }
  const listError = inventory.error || applications.error;

  return (
    <div className={classes.page}>
      <PageHeading
        title={t('权限申请')}
        description={t('申请访问指定的企业知识库或数据库快照。')}
      />
      <Stack gap="md">
        {dialog}
        {listError && (
          <Alert color="red" title={t('加载失败')}>
            {t(listError)}
          </Alert>
        )}
        {feedback && (
          <Alert
            color={feedback.error ? 'red' : 'teal'}
            title={feedback.error ? t('操作失败') : t('操作成功')}
          >
            {t(feedback.text)}
          </Alert>
        )}
        {inventory.hasMore && (
          <Button variant="outline" onClick={inventory.loadMore} disabled={inventory.loading}>
            {t('加载更多可申请资源')}
          </Button>
        )}
        <>
          {isAdmin && (
            <Group>
              <Button
                variant={inbox ? 'filled' : 'default'}
                onClick={() => {
                  setInbox(true);
                  applications.reload();
                }}
              >
                {t('审批队列')}
              </Button>
              <Button
                variant={!inbox ? 'filled' : 'default'}
                onClick={() => {
                  setInbox(false);
                  applications.reload();
                }}
              >
                {t('我的申请')}
              </Button>
            </Group>
          )}
          {!inbox && (
            <Paper withBorder p="md">
              <form
                onSubmit={(event) =>
                  void change(
                    event,
                    async () => {
                      await api!.post(`${base}/requests`, { source_ids: selected, reason });
                      setSelected([]);
                      setReason('');
                      applications.reload();
                    },
                    t('权限申请已提交。')
                  )
                }
              >
                <Stack gap="sm">
                  <SourceChoices
                    sources={inventory.items}
                    selected={selected}
                    onChange={setSelected}
                  />
                  {!inventory.loading && !inventory.items.length && (
                    <Text>{t('暂无开放申请的资源。')}</Text>
                  )}
                  <Textarea
                    label={t('申请理由')}
                    value={reason}
                    required
                    maxLength={2000}
                    onChange={(event) => setReason(event.target.value)}
                  />
                  <Button
                    type="submit"
                    loading={busy}
                    disabled={!selected.length || !reason.trim()}
                  >
                    {t('提交权限申请')}
                  </Button>
                </Stack>
              </form>
            </Paper>
          )}
          {!applications.loading && !applications.items.length && (
            <Text c="dimmed">{t('暂无权限申请。')}</Text>
          )}
          {applications.items.map((item) => (
            <Paper key={item.id} withBorder p="md">
              <Stack gap="xs">
                <Text fw={600}>
                  {memberLabel(item.applicant_id)} · {t(labels[item.status])}
                </Text>
                <Text>{item.source_ids.map(name).join('、')}</Text>
                <Text size="sm">{item.reason}</Text>
                {item.note && (
                  <Text size="sm">
                    {t('审批说明 ·')}
                    {item.note}
                  </Text>
                )}
                {item.reviewer_id && (
                  <Text size="sm">
                    {t('审批人 ·')}
                    {memberLabel(item.reviewer_id)}
                  </Text>
                )}
                {isAdmin &&
                  inbox &&
                  item.status === 'pending' &&
                  item.applicant_id !== session?.user_id && (
                    <Group>
                      {(['approved', 'partial', 'rejected'] as const)
                        .filter((status) => status !== 'partial' || item.source_ids.length > 1)
                        .map((status) => (
                          <Button
                            key={status}
                            variant="outline"
                            onClick={() =>
                              setDecision({ request: item, status, chosen: [], note: '' })
                            }
                          >
                            {status === 'approved'
                              ? t('批准申请')
                              : status === 'partial'
                                ? t('部分批准')
                                : t('拒绝申请')}
                          </Button>
                        ))}
                    </Group>
                  )}
                {item.granted_source_ids.length > 0 && (
                  <Text size="sm">
                    {t('批准记录 ·')}
                    {item.granted_source_ids.map(name).join('、')}
                  </Text>
                )}
                {isAdmin &&
                  inbox &&
                  item.granted_source_ids.map((id) => (
                    <Button
                      key={id}
                      variant="subtle"
                      disabled={busy}
                      onClick={() => {
                        confirm(t('撤销「{value0}」的审批授权？', { value0: name(id) }), () => {
                          void change(
                            null,
                            () =>
                              api!.delete(
                                `${base}/sources/${id}/approvals/${encodeURIComponent(item.applicant_id)}`
                              ),
                            t('审批授权已撤销，历史决定已保留。')
                          );
                        });
                      }}
                    >
                      {t('撤销 {name} 的审批授权', { name: name(id) })}
                    </Button>
                  ))}
                {decision?.request.id === item.id && (
                  <form
                    onSubmit={(event) =>
                      void change(
                        event,
                        async () => {
                          await api!.post(`${base}/requests/${item.id}/decision`, {
                            status: decision.status,
                            granted_source_ids: decision.chosen,
                            note: decision.note,
                          });
                          setDecision(null);
                          applications.reload();
                        },
                        t('审批结果已保存。')
                      )
                    }
                  >
                    <Stack gap="sm">
                      {decision.status === 'partial' && (
                        <SourceChoices
                          sources={inventory.items.filter(({ id }) => item.source_ids.includes(id))}
                          selected={decision.chosen}
                          onChange={(chosen) => setDecision({ ...decision, chosen })}
                        />
                      )}
                      <Textarea
                        label={t('审批说明')}
                        value={decision.note}
                        required={decision.status !== 'approved'}
                        maxLength={2000}
                        onChange={(event) => setDecision({ ...decision, note: event.target.value })}
                      />
                      <Group>
                        <Button
                          type="submit"
                          loading={busy}
                          disabled={
                            decision.status === 'partial' &&
                            (!decision.chosen.length ||
                              decision.chosen.length === item.source_ids.length)
                          }
                        >
                          {t('确认审批')}
                        </Button>
                        <Button variant="subtle" onClick={() => setDecision(null)}>
                          {t('取消')}
                        </Button>
                      </Group>
                    </Stack>
                  </form>
                )}
              </Stack>
            </Paper>
          ))}
          {applications.hasMore && (
            <Button
              variant="outline"
              onClick={applications.loadMore}
              disabled={applications.loading}
            >
              {t('更多申请')}
            </Button>
          )}
        </>
      </Stack>
    </div>
  );
}
