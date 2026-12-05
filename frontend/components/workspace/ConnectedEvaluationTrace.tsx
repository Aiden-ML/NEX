import { useState, type FormEvent } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import workbench from './workbench.module.css';

type Observation = {
  id: string;
  status: string;
  latency_ms: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  cost_usd: number | null;
  error: string | null;
};

type TraceStep = Observation & {
  kind: string;
  name: string;
  input: unknown;
  output: unknown;
  retrieved_evidence_ids: string[];
  cited_evidence_ids: string[];
  metadata: Record<string, unknown>;
};

export type Trace = Observation & {
  case_id: string;
  target_version: string;
  created_at: string;
  prompt: string;
  answer: string;
  steps: TraceStep[];
};

type HumanReview = {
  id: string;
  reviewer_id: string;
  label: string;
  comment: string;
  created_at: string;
};

function ObservationDetails({ observation }: { observation: Observation }) {
  const t = useUiText();
  const usage = [
    [t('耗时'), observation.latency_ms, 'ms'],
    [t('输入 Token'), observation.prompt_tokens, ''],
    [t('输出 Token'), observation.completion_tokens, ''],
    [t('成本'), observation.cost_usd, 'USD'],
  ] as const;
  return (
    <>
      <Group gap="sm">
        {usage.map(([label, value, unit]) => (
          <Text size="sm" key={label}>
            {label} ·{' '}
            {value == null ? '—' : `${Number(value.toPrecision(5))}${unit ? ` ${unit}` : ''}`}
          </Text>
        ))}
      </Group>
      {observation.error && (
        <Text size="sm" c="red" className="whitespace-pre-wrap wrap-anywhere">
          {observation.error}
        </Text>
      )}
    </>
  );
}

function TraceValue({ label, value }: { label: string; value: unknown }) {
  return (
    <div>
      <Text fw={600} size="sm">
        {label}
      </Text>
      <pre className="whitespace-pre-wrap wrap-anywhere text-sm">
        {typeof value === 'string' ? value || '—' : (JSON.stringify(value, null, 2) ?? '—')}
      </pre>
    </div>
  );
}

/** Inspect a stored execution and read or submit reviews as the authenticated operator. */
export function ConnectedEvaluationTrace({
  trace,
  reference,
}: {
  trace: Trace;
  reference?: { expected_answer: string; expected_evidence_ids: string[] };
}) {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const { api } = useBackend();
  const reviewPath = `/v1/evaluations/traces/${trace.id}/reviews`;
  const reviews = useBackendQuery<HumanReview[]>(reviewPath);
  const [label, setLabel] = useState('');
  const [comment, setComment] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');

  async function submitReview(event: FormEvent) {
    event.preventDefault();
    if (!api || saving || !label.trim()) {
      return;
    }
    setSaving(true);
    setSaved(false);
    setError('');
    try {
      await api.post<HumanReview>(reviewPath, {
        label: label.trim(),
        comment,
      });
      reviews.reload();
      setSaved(true);
      setLabel('');
      setComment('');
    } catch (error) {
      setError(describeBackendError(error));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Paper p="md" withBorder>
      <Stack gap="sm">
        <Text component="h2" fw={600}>
          Trace · {trace.status}
        </Text>
        <Text size="sm" className="wrap-anywhere">
          {trace.id} · {trace.case_id}
          {t('· 目标版本')}
          {trace.target_version} ·{' '}
          <time dateTime={trace.created_at}>
            {new Date(trace.created_at).toLocaleString(locale)}
          </time>
        </Text>
        <ObservationDetails observation={trace} />
        <TraceValue label={t('问题')} value={trace.prompt} />
        <div className={workbench.detailGrid}>
          <TraceValue label={t('实际回答')} value={trace.answer} />
          <TraceValue label={t('标准答案')} value={reference?.expected_answer || t('未提供')} />
        </div>
        {reference?.expected_evidence_ids?.length ? (
          <TraceValue label={t('预期证据 ID')} value={reference.expected_evidence_ids.join('\n')} />
        ) : null}
        <Text component="h3" fw={600}>
          {t('执行步骤')}
        </Text>
        {trace.steps.length === 0 && <Text size="sm">{t('这次运行未采集到步骤')}</Text>}
        <div className={workbench.timeline}>
          {trace.steps.map((step) => (
            <details key={step.id}>
              <summary>
                {step.kind} · {step.name} · {step.status}
              </summary>
              <Stack gap="xs" my="xs">
                <ObservationDetails observation={step} />
                {step.retrieved_evidence_ids?.length > 0 && (
                  <TraceValue
                    label={t('检索证据 ID')}
                    value={step.retrieved_evidence_ids.join('\n')}
                  />
                )}
                {step.cited_evidence_ids?.length > 0 && (
                  <TraceValue label={t('引用证据 ID')} value={step.cited_evidence_ids.join('\n')} />
                )}
                {step.input != null && <TraceValue label={t('输入')} value={step.input} />}
                {step.output != null && <TraceValue label={t('输出')} value={step.output} />}
                {step.metadata && Object.keys(step.metadata).length > 0 && (
                  <TraceValue label={t('元数据')} value={step.metadata} />
                )}
              </Stack>
            </details>
          ))}
        </div>
        <form onSubmit={(event) => void submitReview(event)}>
          <Stack gap="xs">
            <Text component="h3" fw={600}>
              {t('人工复核')}
            </Text>
            <Input
              label={t('复核标签')}
              required
              maxLength={100}
              value={label}
              disabled={saving}
              onChange={(event) => setLabel(event.target.value)}
            />
            <Textarea
              label={t('复核意见')}
              value={comment}
              disabled={saving}
              onChange={(event) => setComment(event.target.value)}
            />
            <Group>
              <Button type="submit" disabled={!label.trim()} loading={saving}>
                {t('提交人工复核')}
              </Button>
            </Group>
            {saved && (
              <Text role="status" size="sm">
                {t('人工复核已提交。')}
              </Text>
            )}
            {error && (
              <Alert title={t('复核提交失败')} color="red">
                {t(error || '')}
              </Alert>
            )}
          </Stack>
        </form>
        <Stack gap="xs" aria-live="polite">
          <Text component="h3" fw={600} size="sm">
            {t('复核记录')}
          </Text>
          {reviews.loading && <Text size="sm">{t('正在加载复核记录…')}</Text>}
          {reviews.error && (
            <Alert title={t('复核记录加载失败')} color="red">
              {t(reviews.error || '')}
              <Button variant="subtle" onClick={reviews.reload}>
                {t('重试')}
              </Button>
            </Alert>
          )}
          {reviews.data?.length === 0 && <Text size="sm">{t('暂无复核记录。')}</Text>}
          {reviews.data?.map((review) => (
            <div key={review.id}>
              <Text size="sm" className="wrap-anywhere">
                {review.label} · {review.reviewer_id} ·{' '}
                <time dateTime={review.created_at}>
                  {new Date(review.created_at).toLocaleString(locale)}
                </time>
              </Text>
              {review.comment && (
                <Text size="sm" className="whitespace-pre-wrap wrap-anywhere">
                  {review.comment}
                </Text>
              )}
            </div>
          ))}
        </Stack>
      </Stack>
    </Paper>
  );
}
