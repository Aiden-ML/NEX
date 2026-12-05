'use client';

import { useRef, useState, type ChangeEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError, ClientValidationError } from '@/lib/backend';
import { skillsPath, type WorkspaceSkill } from '@/lib/skills';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import classes from '../platform/platform.module.css';

const template =
  '---\nname: my-workflow\ndescription: 描述何时使用这个技能\n---\n\n写下具体步骤和输出要求。\n';
type Member = { id: string; username: string; role: string };

/** Manage actual server skills, import SKILL.md and assign enterprise instructions to named accounts. */
export function ConnectedSkills() {
  const t = useUiText();
  const language = useUiLanguage();
  const { api, session } = useBackend();
  const catalog = useBackendQuery<WorkspaceSkill[]>(skillsPath);
  const [draft, setDraft] = useState<WorkspaceSkill | null>(null);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const members = useWorkspaceList<Member>(
    api,
    session?.role === 'admin' ? '/v1/workspace/accounts' : null
  );
  function create(
    manifest = language === 'en'
      ? '---\nname: my-workflow\ndescription: Describe when this skill should be used\n---\n\nWrite the steps and output requirements.\n'
      : template
  ) {
    setDraft({
      id: '',
      name: '',
      description: '',
      manifest,
      scope: 'personal',
      enabled: true,
      recipients: [],
      revision: 0,
      updated_at: 0,
      can_manage: true,
    });
    setFeedback(undefined);
  }
  async function importSkill(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file) {
      return;
    }
    try {
      if (file.size > 65536 || !file.name.toLowerCase().endsWith('.md')) {
        throw new ClientValidationError(t('请选择不超过 64 KiB 的 SKILL.md 文件。'));
      }
      create(await file.text());
    } catch (error) {
      setFeedback({ text: describeBackendError(error), error: true });
    }
  }
  async function save() {
    if (!api || !draft || busy) {
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      const fields = {
        manifest: draft.manifest,
        scope: draft.scope,
        enabled: draft.enabled,
        recipients: draft.scope === 'enterprise' ? draft.recipients : [],
      };
      if (draft.id) {
        await api.put(`${skillsPath}/${encodeURIComponent(draft.id)}`, {
          ...fields,
          revision: draft.revision,
        });
      } else {
        await api.post(skillsPath, fields);
      }
      setDraft(null);
      catalog.reload();
      setFeedback({
        text: t('技能已保存到服务器。启用且有权使用的技能可在对话中选择或由助手自动调用。'),
      });
    } catch (error) {
      setFeedback({ text: describeBackendError(error), error: true });
    } finally {
      setBusy(false);
    }
  }
  const items = (catalog.data ?? []).filter((skill) =>
    `${skill.name} ${skill.description}`.toLocaleLowerCase().includes(query.toLocaleLowerCase())
  );
  return (
    <div className={classes.page}>
      <PageHeading
        title={t('技能')}
        description={t('保存可复用的工作方法，在对话中选择或自动使用。')}
        action={
          <Group>
            <Button variant="outline" onClick={() => input.current?.click()} disabled={busy}>
              {t('导入 Skill')}
            </Button>
            <Button onClick={() => create()} disabled={busy}>
              {t('新建技能')}
            </Button>
          </Group>
        }
      />
      <input
        ref={input}
        type="file"
        accept=".md,text/markdown"
        hidden
        onChange={(event) => void importSkill(event)}
      />
      <Stack>
        {(feedback || catalog.error) && (
          <Alert
            color={feedback?.error || catalog.error ? 'red' : 'teal'}
            title={feedback?.error || catalog.error ? t('操作失败') : t('操作结果')}
          >
            {feedback?.text || catalog.error}
          </Alert>
        )}
        {catalog.loading && <Text role="status">{t('正在读取技能…')}</Text>}
        <Input
          label={t('搜索技能')}
          value={query}
          onChange={(event) => setQuery(event.currentTarget.value)}
        />
        <DataTable<WorkspaceSkill>
          records={items}
          noRecordsText={t('暂无可用技能，请新建或导入 SKILL.md。')}
          columns={[
            {
              accessor: 'name',
              title: t('技能'),
              render: (skill) => (
                <Stack gap={4}>
                  <Text fw={600}>{skill.name}</Text>
                  <Text size="xs" c="dimmed">
                    {skill.description}
                  </Text>
                </Stack>
              ),
            },
            {
              accessor: 'scope',
              title: t('归属'),
              render: (skill) => (skill.scope === 'enterprise' ? t('企业') : t('个人')),
            },
            {
              accessor: 'enabled',
              title: t('状态'),
              render: (skill) => (skill.enabled ? t('已启用') : t('已停用')),
            },
            {
              accessor: 'actions',
              title: t('操作'),
              render: (skill) => (
                <Button
                  variant="subtle"
                  onClick={() => {
                    setDraft({ ...skill, recipients: [...skill.recipients] });
                    setFeedback(undefined);
                  }}
                >
                  {skill.can_manage ? t('配置技能') : t('查看技能')}
                </Button>
              ),
            },
          ]}
        />
        {draft && (
          <Paper withBorder p="md">
            <Stack>
              <Group justify="space-between">
                <Text component="h2" fw={600}>
                  {draft.id ? draft.name : t('新建技能')}
                </Text>
                <Button variant="subtle" disabled={busy} onClick={() => setDraft(null)}>
                  {t('关闭技能')}
                </Button>
              </Group>
              <Textarea
                label="SKILL.md"
                description={t(
                  'YAML 头部须有 name（英文小写、数字或连字符）和 description，正文填写技能步骤。'
                )}
                minRows={12}
                value={draft.manifest}
                maxLength={65536}
                readOnly={!draft.can_manage}
                disabled={busy}
                onChange={(event) => setDraft({ ...draft, manifest: event.currentTarget.value })}
              />
              {draft.can_manage && (
                <>
                  {session?.role === 'admin' && (
                    <label>
                      {t('技能归属')}{' '}
                      <select
                        aria-label={t('技能归属')}
                        value={draft.scope}
                        disabled={busy}
                        onChange={(event) =>
                          setDraft({
                            ...draft,
                            scope: event.currentTarget.value as WorkspaceSkill['scope'],
                          })
                        }
                      >
                        <option value="personal">{t('个人')}</option>
                        <option value="enterprise">{t('企业')}</option>
                      </select>
                    </label>
                  )}
                  <label>
                    <input
                      type="checkbox"
                      checked={draft.enabled}
                      disabled={busy}
                      onChange={(event) =>
                        setDraft({ ...draft, enabled: event.currentTarget.checked })
                      }
                    />{' '}
                    {t('启用技能')}
                  </label>
                  {draft.scope === 'enterprise' && (
                    <fieldset>
                      <legend>{t('下发给成员')}</legend>
                      <Stack gap="xs">
                        {members.error && <Text c="red">{t(members.error)}</Text>}
                        {members.items.map((member) => (
                          <label key={member.id}>
                            <input
                              type="checkbox"
                              disabled={busy}
                              checked={draft.recipients.includes(member.id)}
                              onChange={(event) =>
                                setDraft({
                                  ...draft,
                                  recipients: event.currentTarget.checked
                                    ? [...draft.recipients, member.id]
                                    : draft.recipients.filter((id) => id !== member.id),
                                })
                              }
                            />{' '}
                            {member.username} · {member.role === 'admin' ? t('管理员') : t('员工')}
                          </label>
                        ))}
                        {members.hasMore && (
                          <Button
                            variant="subtle"
                            disabled={members.loading}
                            onClick={members.loadMore}
                          >
                            {t('更多成员')}
                          </Button>
                        )}
                      </Stack>
                    </fieldset>
                  )}
                  <Button onClick={() => void save()} disabled={busy || !draft.manifest.trim()}>
                    {busy ? t('正在保存…') : t('保存技能')}
                  </Button>
                </>
              )}
            </Stack>
          </Paper>
        )}
      </Stack>
    </div>
  );
}
