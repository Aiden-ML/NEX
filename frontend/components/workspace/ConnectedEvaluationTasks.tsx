'use client';

import dayjs from 'dayjs';
import { useEffect, useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppDateTimePicker as DateTimePicker } from '@/components/ui/AppDatePicker';
import { AppInput as Input } from '@/components/ui/AppField';
import { NativeSelect as Select } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { evaluationPresetsPath, type EvaluationPreset } from '@/lib/evaluation-presets';
import { modelsPath, type ModelSelection } from '@/lib/models';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import type { Dataset } from './ConnectedEvaluation';
import { ConnectedEvaluationTrace, type Trace } from './ConnectedEvaluationTrace';
import { EvaluationCiTrigger } from './EvaluationCiTrigger';
import classes from '../platform/platform.module.css';

const path = '/v1/evaluations/tasks';
type Execution = {
  target_version: string;
  model_connection_id: string;
  prompt_preset_id: string | null;
  gate_preset_id: string | null;
};
type Schedule = { frequency: string; timezone: string; date?: string; time: string };
type Task = {
  id: string;
  revision: number;
  enabled: boolean;
  running: boolean;
  next_due: number | null;
  payload: {
    name: string;
    dataset_id: string;
    execution: Execution;
    schedule: Schedule | null;
    enabled: boolean;
    ci_enabled?: boolean;
  };
};
type Attempt = {
  id: string;
  status: string;
  created_at: number;
  finished_at: number | null;
  evaluation_run_id: string | null;
  error_code: string | null;
  trace_ids?: string[];
};

const attemptLabels: Record<string, string> = {
  running: '执行中',
  succeeded: '执行完成',
  gate_failed: '门禁未通过',
  failed: '执行失败',
  interrupted: '执行已中断',
};

/** Manage actual saved evaluation plans, scheduled claims and execution receipts. */
export function ConnectedEvaluationTasks() {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const { api } = useBackend();
  const tasks = useBackendQuery<Task[]>(path);
  const datasets = useBackendQuery<Dataset[]>('/v1/evaluations/datasets');
  const models = useBackendQuery<ModelSelection>(`${modelsPath}/selection`);
  const prompts = useBackendQuery<EvaluationPreset[]>(`${evaluationPresetsPath}/prompt`);
  const gates = useBackendQuery<EvaluationPreset[]>(`${evaluationPresetsPath}/gate`);
  const [draft, setDraft] = useState<Task | null>(null);
  const [frequency, setFrequency] = useState('manual');
  const [moment, setMoment] = useState(
    dayjs().add(3, 'minute').second(0).format('YYYY-MM-DD HH:mm:ss')
  );
  const [selected, setSelected] = useState('');
  const [ciTaskId, setCiTaskId] = useState('');
  const [traceId, setTraceId] = useState('');
  const trace = useBackendQuery<Trace>(
    traceId ? `/v1/evaluations/traces/${encodeURIComponent(traceId)}` : null
  );
  const reference = useBackendQuery<{ expected_answer: string; expected_evidence_ids: string[] }>(
    trace.data ? `/v1/evaluations/cases/${encodeURIComponent(trace.data.case_id)}` : null
  );
  const attempts = useBackendQuery<Attempt[]>(selected ? `${path}/${selected}/attempts` : null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();
  useEffect(() => {
    const timer = setInterval(() => {
      tasks.reload();
      if (selected) {
        attempts.reload();
      }
    }, 3000);
    return () => clearInterval(timer);
  }, [selected, tasks.reload, attempts.reload]);
  async function perform(action: () => Promise<void>) {
    if (busy) {
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      await action();
      tasks.reload();
      attempts.reload();
    } catch (error) {
      setFeedback({ text: describeBackendError(error), error: true });
    } finally {
      setBusy(false);
    }
  }
  function create() {
    setFrequency('manual');
    setMoment(dayjs().add(3, 'minute').second(0).format('YYYY-MM-DD HH:mm:ss'));
    setDraft({
      id: '',
      revision: 0,
      enabled: true,
      running: false,
      next_due: null,
      payload: {
        name: '',
        dataset_id: datasets.data?.[0]?.id ?? '',
        execution: {
          target_version: models.data?.model ?? '',
          model_connection_id: models.data?.selected_id ?? '',
          prompt_preset_id: null,
          gate_preset_id: null,
        },
        schedule: null,
        enabled: true,
        ci_enabled: false,
      },
    });
  }
  function edit(task: Task) {
    setDraft(structuredClone(task));
    setFrequency(task.payload.ci_enabled ? 'ci' : (task.payload.schedule?.frequency ?? 'manual'));
    const rule = task.payload.schedule;
    if (rule) {
      setMoment(`${rule.date ?? dayjs().format('YYYY-MM-DD')} ${rule.time}`);
    }
  }
  function execution(changes: Partial<Execution>) {
    if (draft) {
      setDraft({
        ...draft,
        payload: { ...draft.payload, execution: { ...draft.payload.execution, ...changes } },
      });
    }
  }
  async function save() {
    if (!draft) {
      return;
    }
    await perform(async () => {
      const schedule =
        frequency === 'manual' || frequency === 'ci'
          ? null
          : {
              frequency,
              timezone: 'Asia/Shanghai',
              time: dayjs(moment).format('HH:mm:ss'),
              ...(frequency === 'once' ? { date: dayjs(moment).format('YYYY-MM-DD') } : {}),
            };
      const payload = {
        ...draft.payload,
        enabled: draft.enabled,
        ci_enabled: frequency === 'ci',
        schedule,
        ...(draft.id ? { revision: draft.revision } : {}),
      };
      const saved = draft.id
        ? await api!.put<Task>(`${path}/${draft.id}`, payload)
        : await api!.post<Task>(path, payload);
      setSelected(saved.id);
      setTraceId('');
      setDraft(null);
      setFeedback({ text: t('评测任务已保存，执行结果将记录到运行与通知中心。') });
    });
  }
  return (
    <div className={classes.page}>
      <PageHeading
        title={t('评测任务管理')}
        description={t('为固定数据集、模型和配置保存手动、定时或 CI 门禁评测。')}
        action={<Button onClick={create}>{t('创建评测任务')}</Button>}
      />
      <Stack gap="md">
        {(tasks.error || datasets.error || models.error || feedback) && (
          <Alert
            color={
              tasks.error || datasets.error || models.error || feedback?.error ? 'red' : 'blue'
            }
          >
            {t(tasks.error || datasets.error || models.error || feedback?.text || '')}
          </Alert>
        )}
        <Text size="xs" c="dimmed">
          {t(
            '后台按任务所有者的当前权限执行；暂停停止后续触发，正在运行的请求会完成。单次数据集最多 50 个用例，依次执行，整批限时 950 秒。保存任务会冻结该数据集版本，修改用例请复制新版本。'
          )}
        </Text>
        {draft && (
          <Paper withBorder p="md">
            <Stack gap="sm">
              <Input
                label={t('评测任务名称')}
                value={draft.payload.name}
                onChange={(event) =>
                  setDraft({
                    ...draft,
                    payload: { ...draft.payload, name: event.currentTarget.value },
                  })
                }
              />
              <Select
                label={t('任务数据集')}
                value={draft.payload.dataset_id}
                onChange={(value) =>
                  setDraft({ ...draft, payload: { ...draft.payload, dataset_id: value ?? '' } })
                }
                data={(datasets.data ?? []).map((item) => ({
                  value: item.id,
                  label: `${item.name} · v${item.version}`,
                }))}
              />
              <Select
                label={t('任务模型')}
                value={draft.payload.execution.model_connection_id}
                onChange={(value) => execution({ model_connection_id: value ?? '' })}
                data={(models.data?.models ?? [])
                  .filter((item) => item.enabled && item.can_use)
                  .map((item) => ({ value: item.id, label: item.name }))}
              />
              <Input
                label={t('任务目标版本')}
                value={draft.payload.execution.target_version}
                onChange={(event) => execution({ target_version: event.currentTarget.value })}
              />
              <Select
                label={t('任务 Prompt')}
                placeholder={t('默认指令')}
                value={draft.payload.execution.prompt_preset_id ?? ''}
                onChange={(value) => execution({ prompt_preset_id: value || null })}
                data={[
                  { value: '', label: t('默认指令') },
                  ...(prompts.data ?? [])
                    .filter((item) => item.enabled)
                    .map((item) => ({ value: item.id, label: `${item.name} · v${item.version}` })),
                ]}
              />
              <Select
                label={t('任务门禁')}
                placeholder={t('不设置门禁')}
                value={draft.payload.execution.gate_preset_id ?? ''}
                onChange={(value) => execution({ gate_preset_id: value || null })}
                data={[
                  { value: '', label: t('不设置门禁') },
                  ...(gates.data ?? [])
                    .filter((item) => item.enabled)
                    .map((item) => ({ value: item.id, label: `${item.name} · v${item.version}` })),
                ]}
              />
              <Select
                label={t('评测触发方式')}
                value={frequency}
                onChange={(value) => setFrequency(value ?? 'manual')}
                data={[
                  { value: 'manual', label: t('手动运行') },
                  { value: 'once', label: t('指定时间一次') },
                  { value: 'daily', label: t('每天') },
                  { value: 'ci', label: t('发布前门禁 (CI)') },
                ]}
              />
              {frequency === 'ci' && (
                <Text size="sm">
                  {t('CI任务必须选择已保存质量门禁，由认证接口触发；不会按时间自动执行。')}
                </Text>
              )}
              {frequency !== 'manual' && frequency !== 'ci' && (
                <DateTimePicker
                  label={t('评测触发时间（上海）')}
                  value={moment}
                  onChange={(value) => value && setMoment(value)}
                />
              )}
              <Group>
                <Button
                  disabled={
                    busy ||
                    !draft.payload.name.trim() ||
                    !draft.payload.dataset_id ||
                    !draft.payload.execution.model_connection_id ||
                    !draft.payload.execution.target_version.trim() ||
                    (frequency === 'ci' && !draft.payload.execution.gate_preset_id)
                  }
                  onClick={() => void save()}
                >
                  {t('保存评测任务')}
                </Button>
                <Button variant="default" onClick={() => setDraft(null)}>
                  {t('取消编辑')}
                </Button>
              </Group>
            </Stack>
          </Paper>
        )}
        <Button
          variant="default"
          onClick={() => {
            setFeedback(undefined);
            tasks.reload();
            attempts.reload();
          }}
        >
          {t('刷新评测任务')}
        </Button>
        {!tasks.loading && !tasks.data?.length && <Text>{t('暂无评测任务。')}</Text>}
        {tasks.data?.map((task) => (
          <Paper withBorder p="md" key={task.id}>
            <Stack gap="sm">
              <Text fw={600}>
                {task.payload.name} ·{' '}
                {task.running ? t('执行中') : task.enabled ? t('已启用') : t('已暂停')}
              </Text>
              <Text size="xs">
                {datasets.data?.find((item) => item.id === task.payload.dataset_id)?.name ??
                  task.payload.dataset_id}{' '}
                · {task.payload.execution.target_version} ·{' '}
                {task.payload.ci_enabled
                  ? t('CI 认证触发')
                  : task.payload.schedule
                    ? task.next_due
                      ? t('下次 {v0}', {
                          v0: new Date(task.next_due * 1000).toLocaleString(locale),
                        })
                      : t('计划已结束')
                    : t('手动触发')}
              </Text>
              <Group>
                {task.payload.ci_enabled && (
                  <Button size="xs" variant="outline" onClick={() => setCiTaskId(task.id)}>
                    {t('CI 接入')} {task.payload.name}
                  </Button>
                )}
                <Button
                  size="xs"
                  disabled={busy || task.running || !task.enabled}
                  onClick={() =>
                    void perform(async () => {
                      setSelected(task.id);
                      setTraceId('');
                      const result = await api!.post<Attempt>(`${path}/${task.id}/execute`, {});
                      setFeedback({
                        text: t('任务执行结束：{v0}，运行 {v1}。', {
                          v0: result.status,
                          v1: result.evaluation_run_id ?? t('未产生评分运行'),
                        }),
                      });
                    })
                  }
                >
                  {t('运行')} {task.payload.name}
                </Button>
                <Button
                  size="xs"
                  variant="default"
                  disabled={busy || task.running}
                  onClick={() => edit(task)}
                >
                  {t('编辑')} {task.payload.name}
                </Button>
                <Button
                  size="xs"
                  variant="default"
                  disabled={busy}
                  onClick={() =>
                    void perform(async () => {
                      await api!.put(`${path}/${task.id}/enabled`, { enabled: !task.enabled });
                    })
                  }
                >
                  {task.enabled ? t('暂停') : t('启用')} {task.payload.name}
                </Button>
                <Button
                  size="xs"
                  variant="subtle"
                  onClick={() => {
                    setSelected(task.id);
                    setTraceId('');
                    attempts.reload();
                  }}
                >
                  {t('记录')} {task.payload.name}
                </Button>
              </Group>
            </Stack>
          </Paper>
        ))}
        {tasks.data
          ?.filter((task) => task.id === ciTaskId && task.payload.ci_enabled)
          .map((task) => (
            <EvaluationCiTrigger
              key={task.id}
              task={task}
              onClose={() => setCiTaskId('')}
              onInspect={() => {
                setSelected(task.id);
                setTraceId('');
                attempts.reload();
              }}
            />
          ))}
        {selected && (
          <Paper withBorder p="md">
            <Stack gap="sm">
              <Text fw={600}>{t('任务执行记录')}</Text>
              {attempts.error && <Alert color="red">{t(attempts.error || '')}</Alert>}
              {attempts.data?.map((item) => (
                <Stack key={item.id} gap={3}>
                  <Text size="sm">
                    {new Date(item.created_at * 1000).toLocaleString(locale)} ·{' '}
                    {t(attemptLabels[item.status] ?? item.status)} ·{' '}
                    {item.evaluation_run_id ?? t('无评分运行')}
                  </Text>
                  {item.error_code && (
                    <Text size="xs" c="red">
                      {t('错误：')}
                      {item.error_code}
                    </Text>
                  )}
                  {item.status === 'interrupted' && (
                    <Text size="sm">
                      {t('本次未自动重试。已完成的用例记录保留，部分结果不代表整批评分。')}
                    </Text>
                  )}
                  {!!item.trace_ids?.length && (
                    <Group>
                      <Text size="xs">
                        {t('已保存')}
                        {item.trace_ids.length}
                        {t('条用例 Trace')}
                      </Text>
                      {item.trace_ids.map((id, index) => (
                        <Button key={id} size="xs" variant="subtle" onClick={() => setTraceId(id)}>
                          {t('查看已完成用例')} {index + 1}
                        </Button>
                      ))}
                    </Group>
                  )}
                </Stack>
              ))}
              {attempts.data?.length === 0 && <Text>{t('尚未执行。')}</Text>}
            </Stack>
          </Paper>
        )}
        {(trace.error || reference.error) && (
          <Alert color="red">{t(trace.error || reference.error || '')}</Alert>
        )}
        {trace.data && (
          <ConnectedEvaluationTrace
            key={trace.data.id}
            trace={trace.data}
            reference={reference.data}
          />
        )}
      </Stack>
    </div>
  );
}
