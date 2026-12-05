'use client';

import { useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { useUiText } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import type { Case, Dataset } from './ConnectedEvaluation';

/** Edit draft references or fork a new dataset; frozen historical versions remain readable. */
export function EvaluationDatasetEditor({
  dataset,
  datasets,
  cases,
  onSaved,
  onFork,
}: {
  dataset: Dataset;
  datasets: Dataset[];
  cases: Case[];
  onSaved: () => void;
  onFork: (id: string) => void;
}) {
  const t = useUiText();
  const { api } = useBackend();
  const [version, setVersion] = useState(
    String(
      Math.max(
        ...datasets.filter((item) => item.name === dataset.name).map((item) => item.version)
      ) + 1
    )
  );
  const [editing, setEditing] = useState<Case | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');
  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      await action();
      onSaved();
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }
  function edit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing) {
      return;
    }
    const fields = new FormData(event.currentTarget);
    void perform(async () => {
      await api!.put(`/v1/evaluations/datasets/${dataset.id}/cases/${editing.id}`, {
        revision: dataset.revision ?? 0,
        prompt: fields.get('prompt'),
        expected_answer: fields.get('answer'),
        expected_evidence_ids: [
          ...new Set(
            String(fields.get('evidence') ?? '')
              .split('\n')
              .map((value) => value.trim())
              .filter(Boolean)
          ),
        ],
      });
      setEditing(null);
      setFeedback(t('草稿用例已保存到服务器。'));
    });
  }
  return (
    <Paper withBorder p="md">
      <Stack gap="sm">
        <Text fw={600}>
          {dataset.frozen ? t('已冻结 · 历史用例不可修改') : t('可编辑草稿')} {t('· 修订')}{' '}
          {dataset.revision ?? 0}
        </Text>
        <Text size="sm">
          {t(
            '执行或保存后台任务时冻结版本。复制新版本会保留用例和参考答案，不复制运行结果或用量。'
          )}
        </Text>
        {dataset.parent_id && (
          <Text size="xs">
            {t('来源数据集：')}
            {datasets.find((item) => item.id === dataset.parent_id)?.name ??
              dataset.parent_id} ·{' '}
            {datasets.find((item) => item.id === dataset.parent_id)?.version ?? '—'}
            {t('版')}
          </Text>
        )}
        {error && <Alert color="red">{t(error || '')}</Alert>}
        {feedback && <Alert color="blue">{t(feedback || '')}</Alert>}
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void perform(async () => {
              const copied = await api!.post<Dataset>(
                `/v1/evaluations/datasets/${dataset.id}/versions`,
                { version: Number(version) }
              );
              onFork(copied.id);
            });
          }}
        >
          <Group align="end">
            <Input
              label={t('新数据集版本')}
              type="number"
              required
              min={dataset.version + 1}
              max={2147483647}
              step={1}
              value={version}
              onChange={(event) => setVersion(event.currentTarget.value)}
              disabled={busy}
            />
            <Button type="submit" disabled={busy}>
              {t('复制为新版本')}
            </Button>
          </Group>
        </form>
        {!dataset.frozen && (
          <label>
            {t('编辑已有用例')}{' '}
            <select
              value={editing?.id ?? ''}
              disabled={busy}
              onChange={(event) =>
                setEditing(cases.find((item) => item.id === event.target.value) ?? null)
              }
            >
              <option value="">{t('选择草稿用例')}</option>
              {cases.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.prompt.slice(0, 100)}
                </option>
              ))}
            </select>
          </label>
        )}
        {editing && !dataset.frozen && (
          <form key={editing.id} onSubmit={edit}>
            <Stack gap="sm">
              <Textarea
                label={t('修改用例问题')}
                name="prompt"
                required
                maxLength={20000}
                defaultValue={editing.prompt}
              />
              <Textarea
                label={t('修改参考答案')}
                name="answer"
                maxLength={20000}
                defaultValue={editing.expected_answer}
              />
              <Textarea
                label={t('修改预期证据 ID')}
                name="evidence"
                defaultValue={editing.expected_evidence_ids.join('\n')}
              />
              <Button type="submit" disabled={busy}>
                {t('保存用例修改')}
              </Button>
            </Stack>
          </form>
        )}
      </Stack>
    </Paper>
  );
}
