'use client';

import { useEffect, useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import {
  evaluationCiPath,
  evaluationCiReceiptPath,
  type EvaluationCiReceipt,
} from '@/lib/evaluation-ci';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';

/** Exercise the same authenticated CI endpoint as a pipeline, without exposing browser credentials. */
export function EvaluationCiTrigger({
  task,
  onInspect,
  onClose,
}: {
  task: { id: string; revision: number; enabled: boolean };
  onInspect: () => void;
  onClose: () => void;
}) {
  const t = useUiText();
  const { api } = useBackend();
  const [revision] = useState(task.revision);
  const [requestKey, setRequestKey] = useState('');
  const [externalRunId, setExternalRunId] = useState('');
  const [sourceRef, setSourceRef] = useState('');
  const [active, setActive] = useState<EvaluationCiReceipt>();
  const receipt = useBackendQuery<EvaluationCiReceipt>(
    active ? evaluationCiReceiptPath(task.id, active.request_key) : null
  );
  const current = receipt.data ?? active;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [feedback, setFeedback] = useState('');
  const isValidKey = requestKey.length >= 16 && /^[A-Za-z0-9][A-Za-z0-9._:-]*$/.test(requestKey);
  useEffect(() => {
    if (!active || current?.status !== 'running') {
      return;
    }
    const timer = setInterval(receipt.reload, 2000);
    return () => clearInterval(timer);
  }, [active, current?.status, receipt.reload]);
  async function submit() {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      const result = await api.post<EvaluationCiReceipt>(evaluationCiPath(task.id), {
        revision,
        request_key: requestKey,
        external_run_id: externalRunId,
        source_ref: sourceRef.trim() || null,
      });
      setActive(result);
      receipt.reload();
      setFeedback(
        result.deduplicated
          ? t('相同请求已去重，返回原尝试，未创建新的模型执行。')
          : t('CI 请求已受理，正在执行固定评测；受理不代表门禁通过。')
      );
    } catch (failure) {
      setError(
        describeBackendError(failure, {
          409: t(
            '请求键已绑定其他构建、任务修订已变化或另有执行进行中。请核对原请求，或重新打开任务配置。'
          ),
        })
      );
    } finally {
      setBusy(false);
    }
  }
  /** Fetch a persisted request after reload or pause without creating a model attempt. */
  async function lookup() {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      setActive(
        await api.request<EvaluationCiReceipt>(evaluationCiReceiptPath(task.id, requestKey))
      );
      receipt.reload();
      setFeedback(t('已查询原请求回执，未触发模型执行。'));
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Paper withBorder p="md">
      <Stack gap="sm">
        <Group justify="space-between">
          <Text component="h2" fw={600}>
            {t('CI 触发与回执')}
          </Text>
          <Button variant="subtle" onClick={onClose}>
            {t('关闭 CI 接入')}
          </Button>
        </Group>
        <Text size="sm">
          {t('固定任务修订')}
          {revision}
          {t(
            '，使用已保存的数据集、模型、Prompt 和质量门禁。每个真实构建使用独立请求键；网络重试须保留原键及全部请求内容，不会自动重跑失败或中断的尝试。'
          )}
        </Text>
        {revision !== task.revision && (
          <Alert color="orange">
            {t(
              '任务配置已经变化。本表单保留原修订用于查询和相同请求重试；新构建请关闭后重新打开，核对最新配置。'
            )}
          </Alert>
        )}
        <Input
          label={t('CI 请求键')}
          value={requestKey}
          minLength={16}
          maxLength={128}
          description={t('16–128位字母、数字、点、冒号、短横线或下划线。不填写访问令牌。')}
          onChange={(event) => setRequestKey(event.currentTarget.value)}
        />
        <Input
          label={t('外部构建标识')}
          value={externalRunId}
          maxLength={160}
          onChange={(event) => setExternalRunId(event.currentTarget.value)}
        />
        <Input
          label={t('构建引用（可选）')}
          value={sourceRef}
          maxLength={200}
          description={t('例如提交SHA或refs/heads/dev；仅作审计标签，不证明当前部署与该提交一致。')}
          onChange={(event) => setSourceRef(event.currentTarget.value)}
        />
        <Group>
          <Button
            disabled={busy || !task.enabled || !isValidKey || !externalRunId.trim()}
            onClick={() => void submit()}
          >
            {t('提交 CI 请求')}
          </Button>
          <Button variant="default" disabled={busy || !isValidKey} onClick={() => void lookup()}>
            {t('查询已有 CI 请求')}
          </Button>
          <Button variant="default" disabled={!active} onClick={receipt.reload}>
            {t('刷新 CI 回执')}
          </Button>
          <Button variant="subtle" onClick={onInspect}>
            {t('查看任务执行记录')}
          </Button>
        </Group>
        {!task.enabled && <Text size="sm">{t('任务已暂停，不接收新构建；原请求回执保留。')}</Text>}
        {feedback && <Alert>{t(feedback || '')}</Alert>}
        {(error || receipt.error) && <Alert color="red">{t(error || receipt.error || '')}</Alert>}
        {current && (
          <Stack gap={4}>
            <Text>
              {t('请求')} {current.request_key}
              {t('· 构建')} {current.external_run_id}
              {t('· 修订')} {current.task_revision}
            </Text>
            <Text>
              {t('尝试')} {current.attempt_id}
              {t('· 状态')} {current.status}
            </Text>
            <Text>
              {t('质量门禁：')}
              {current.gate_passed === true
                ? t('通过')
                : current.gate_passed === false
                  ? t('未通过')
                  : t('尚无判定')}
            </Text>
            <Text>
              {t('评分运行：')}
              {current.evaluation_run_id ?? t('尚未产生')}
              {t('· 已保存')} {current.trace_ids.length}
              {t('条 Trace')}
            </Text>
            {current.error_code && (
              <Text c="red">
                {t('执行错误：')}
                {current.error_code}
              </Text>
            )}
          </Stack>
        )}
        <details>
          <summary>{t('CI 接口和流水线判定规则')}</summary>
          <Text size="sm">POST {evaluationCiPath(task.id)}</Text>
          <pre>
            {JSON.stringify(
              {
                revision,
                request_key: requestKey || 'replace-with-stable-build-key',
                external_run_id: externalRunId || 'your-pipeline/build-id',
                source_ref: sourceRef || null,
              },
              null,
              2
            )}
          </pre>
          <Text size="sm">
            {t(
              '使用部署已有的管理员 Bearer 认证。浏览器登录凭据不会在此导出；请通过部署的正常认证方式提供CI凭据。POST受理后GET /v1/evaluations/tasks/'
            )}
            {task.id}
            {t(
              '/ci-requests/请求键 查询回执。只有 status=succeeded 且 gate_passed=true 才通过流水线；其他终态均应失败。running持续等待。相同键不能用于不同构建或不同任务修订。'
            )}
          </Text>
        </details>
      </Stack>
    </Paper>
  );
}
