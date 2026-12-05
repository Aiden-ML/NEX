'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { NumberInput } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError, ClientValidationError } from '@/lib/backend';
import { evaluationPresetsPath, type EvaluationPreset } from '@/lib/evaluation-presets';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { EvaluationAnswerRules } from './EvaluationAnswerRules';
import classes from '../platform/platform.module.css';

/** Append immutable prompt/gate versions; activation changes affect future executions. */
export function EvaluationPresets({ kind }: { kind: 'prompt' | 'gate' }) {
  const t = useUiText();
  const { api } = useBackend();
  const path = `${evaluationPresetsPath}/${kind}`;
  const records = useBackendQuery<EvaluationPreset[]>(path);
  const metrics = useBackendQuery<{ quality_metrics: string[] }>(
    kind === 'gate' ? `${evaluationPresetsPath}/metrics` : null
  );
  const [name, setName] = useState('');
  const [version, setVersion] = useState(1);
  const [body, setBody] = useState('');
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setFeedback(undefined);
    try {
      await action();
      records.reload();
    } catch (error) {
      setFeedback({ text: describeBackendError(error), error: true });
    } finally {
      setBusy(false);
    }
  }
  async function save() {
    await perform(async () => {
      const payload: Record<string, unknown> = { name, version };
      if (kind === 'prompt') {
        payload.instruction = body;
      } else {
        const minimums: Record<string, number> = {};
        for (const line of body.split('\n').filter((item) => item.trim())) {
          const [metric, value, ...extra] = line.split('=').map((item) => item.trim());
          const score = Number(value);
          if (
            extra.length ||
            !metric ||
            !value ||
            !Number.isFinite(score) ||
            score < 0 ||
            score > 1 ||
            Object.hasOwn(minimums, metric)
          ) {
            throw new ClientValidationError(
              t('每行填写一个有效指标下限，例如 correctness=1，不要重复指标。')
            );
          }
          minimums[metric] = score;
        }
        if (!Object.keys(minimums).length) {
          throw new ClientValidationError(t('请至少填写一个指标下限。'));
        }
        payload.minimums = minimums;
      }
      await api!.post(path, payload);
      setName('');
      setVersion(1);
      setBody('');
      setFeedback({ text: t('新版本已保存，可以在数据集评测中选择使用。') });
    });
  }
  return (
    <div className={classes.page}>
      <PageHeading
        title={kind === 'prompt' ? t('Prompt 版本管理') : t('评估器与质量门禁')}
        description={
          kind === 'prompt'
            ? t('保存评测专用指令版本，实际运行与 Trace 将记录所选版本。')
            : t('选择已有计分指标设定门禁，并在实际运行中计算是否通过。')
        }
      />
      <Stack gap="md">
        {(records.error || metrics.error || feedback) && (
          <Alert color={records.error || metrics.error || feedback?.error ? 'red' : 'blue'}>
            {t(records.error || metrics.error || feedback?.text || '')}
          </Alert>
        )}
        {kind === 'gate' && (
          <Paper withBorder p="md">
            <Text size="sm">
              {t('可用质量指标：')}
              {metrics.data?.quality_metrics.join('、') ?? t('正在读取')}
            </Text>
            <Text size="xs" c="dimmed">
              {t(
                '当前为确定性计分。相关性和忠实度使用已标明的代理指标；人工复核单独保存。运行结果会列出每项实际计分方法。'
              )}
            </Text>
          </Paper>
        )}
        {kind === 'gate' && (
          <EvaluationAnswerRules
            onSelect={(metric) =>
              setBody((current) =>
                current.split('\n').some((line) => line.split('=')[0].trim() === metric)
                  ? current
                  : `${current.trim()}\n${metric}=1`.trim()
              )
            }
          />
        )}
        <Paper withBorder p="md">
          <Stack gap="sm">
            <Input
              label={kind === 'prompt' ? t('Prompt 名称') : t('门禁预设名称')}
              value={name}
              onChange={(event) => setName(event.currentTarget.value)}
            />
            <NumberInput
              label={t('预设版本')}
              min={1}
              max={1000000}
              value={version}
              onChange={(value) => setVersion(Number(value))}
            />
            <Textarea
              label={kind === 'prompt' ? t('评测指令') : t('门禁指标下限')}
              autosize
              minRows={4}
              maxLength={kind === 'prompt' ? 8000 : 2000}
              value={body}
              onChange={(event) => setBody(event.currentTarget.value)}
            />
            <Button disabled={busy || !name.trim() || !body.trim()} onClick={() => void save()}>
              {t('保存新版本')}
            </Button>
          </Stack>
        </Paper>
        <Button variant="default" onClick={records.reload}>
          {t('刷新预设')}
        </Button>
        {!records.loading && !records.data?.length && (
          <Text c="dimmed">{t('暂无保存的预设。')}</Text>
        )}
        {records.data?.map((item) => (
          <Paper withBorder p="md" key={item.id}>
            <Stack gap="sm">
              <Group justify="space-between">
                <Text fw={600}>
                  {item.name} · v{item.version} · {item.enabled ? t('已启用') : t('已停用')}
                </Text>
                <Button
                  disabled={busy}
                  size="xs"
                  variant="default"
                  onClick={() =>
                    void perform(async () => {
                      await api!.put(`${path}/${item.id}`, { enabled: !item.enabled });
                    })
                  }
                >
                  {item.enabled ? t('停用') : t('启用')} {item.name} v{item.version}
                </Button>
              </Group>
              <pre className="whitespace-pre-wrap break-words text-sm">
                {kind === 'prompt'
                  ? item.payload.instruction
                  : Object.entries(item.payload.minimums ?? {})
                      .map(([metric, value]) => {
                        const rule = item.payload.evaluators?.find(
                          (entry) => `custom:${entry.id}` === metric
                        );
                        return `${rule ? `${rule.name} v${rule.version}` : metric} ≥ ${value}`;
                      })
                      .join('\n')}
              </pre>
              <Button
                size="xs"
                variant="subtle"
                onClick={() => {
                  setName(item.name);
                  setVersion(item.version + 1);
                  setBody(
                    kind === 'prompt'
                      ? (item.payload.instruction ?? '')
                      : Object.entries(item.payload.minimums ?? {})
                          .map(([metric, value]) => `${metric}=${value}`)
                          .join('\n')
                  );
                }}
              >
                {t('基于此版本编辑')}
              </Button>
            </Stack>
          </Paper>
        ))}
      </Stack>
    </div>
  );
}
