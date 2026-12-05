'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { NativeSelect, NumberInput } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { AppSwitch } from '@/components/ui/AppSwitch';
import { describeBackendError } from '@/lib/backend';
import {
  evaluationPresetsPath,
  type AnswerRuleKind,
  type EvaluationPreset,
} from '@/lib/evaluation-presets';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';

const kinds = [
  { value: 'contains_all', label: '必须包含全部词句' },
  { value: 'excludes_all', label: '不得包含任何词句' },
  { value: 'exact_text', label: '必须与指定文本一致' },
  { value: 'json_object', label: '必须为有效 JSON 对象' },
];

/** Manage immutable answer checks and explicitly add an exact version to a gate draft. */
export function EvaluationAnswerRules({ onSelect }: { onSelect: (metric: string) => void }) {
  const t = useUiText();
  const { api } = useBackend();
  const path = `${evaluationPresetsPath}/evaluator`;
  const rules = useBackendQuery<EvaluationPreset[]>(path);
  const [name, setName] = useState('');
  const [version, setVersion] = useState(1);
  const [kind, setKind] = useState<AnswerRuleKind>('contains_all');
  const [terms, setTerms] = useState('');
  const [caseSensitive, setCaseSensitive] = useState(true);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');
  async function perform(action: () => Promise<void>) {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      await action();
      rules.reload();
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Paper withBorder p="md">
      <Stack gap="sm">
        <Text component="h2" fw={600}>
          {t('自定义回答检查')}
        </Text>
        <Text size="sm">
          {t(
            '规则保存为不可覆盖的新版本，加入门禁后才参与该次评测。通过记1，未通过记0，仅检查成功或部分完成的回答。 文本按字面匹配；完整文本忽略首尾空白。JSON不允许重复键或非有限数字。这些是格式和词句规则，不是语义质量裁判。'
          )}
        </Text>
        {(error || rules.error) && <Alert color="red">{t(error || rules.error || '')}</Alert>}
        {feedback && <Alert>{t(feedback || '')}</Alert>}
        <Input
          label={t('检查规则名称')}
          maxLength={120}
          value={name}
          onChange={(event) => setName(event.currentTarget.value)}
        />
        <NumberInput
          label={t('检查规则版本')}
          min={1}
          max={1000000}
          value={version}
          onChange={(value) => setVersion(Number(value))}
        />
        <NativeSelect
          label={t('回答检查方式')}
          data={kinds.map((item) => ({ ...item, label: t(item.label) }))}
          value={kind}
          onChange={(value) => setKind(value as AnswerRuleKind)}
        />
        {kind !== 'json_object' && (
          <>
            <Textarea
              label={t('匹配词句（每行一条）')}
              description={t(
                '最多20条，每条不超过512字符；完整文本模式只填一行，不使用正则表达式。'
              )}
              value={terms}
              maxLength={10260}
              minRows={2}
              onChange={(event) => setTerms(event.currentTarget.value)}
            />
            <AppSwitch
              label={t('匹配区分大小写')}
              checked={caseSensitive}
              onCheckedChange={setCaseSensitive}
            />
          </>
        )}
        <Button
          disabled={busy || !name.trim() || (kind !== 'json_object' && !terms.trim())}
          onClick={() =>
            void perform(async () => {
              await api!.post(path, {
                name,
                version,
                rule: {
                  kind,
                  terms:
                    kind === 'json_object'
                      ? []
                      : terms
                          .split('\n')
                          .map((term) => term.trim())
                          .filter(Boolean),
                  case_sensitive: caseSensitive,
                },
              });
              setName('');
              setVersion(1);
              setTerms('');
              setFeedback(t('回答检查新版本已保存；加入并保存门禁后方可执行。'));
            })
          }
        >
          {t('保存回答检查新版本')}
        </Button>
        <Button variant="default" onClick={rules.reload}>
          {t('刷新回答检查')}
        </Button>
        {rules.data?.map((rule) => (
          <Paper key={rule.id} withBorder p="sm">
            <Stack gap="xs">
              <Text fw={600}>
                {rule.name} · v{rule.version} · {rule.enabled ? t('已启用') : t('已停用')}
              </Text>
              <Text size="sm">
                {t(kinds.find((item) => item.value === rule.payload.kind)?.label ?? '')} ·{' '}
                {rule.payload.case_sensitive ? t('区分大小写') : t('不区分大小写')}
              </Text>
              <Text size="sm">{rule.payload.terms?.join('；')}</Text>
              <Text size="xs">
                {t('指标：custom:')}
                {rule.id}
              </Text>
              <Group>
                <Button
                  disabled={busy || !rule.enabled}
                  onClick={() => onSelect(`custom:${rule.id}`)}
                >
                  {t('加入门禁')} {rule.name} v{rule.version}
                </Button>
                <Button
                  variant="default"
                  disabled={busy}
                  onClick={() =>
                    void perform(async () => {
                      await api!.put(`${path}/${rule.id}`, { enabled: !rule.enabled });
                    })
                  }
                >
                  {rule.enabled ? t('停用') : t('启用')}
                  {t('检查')} {rule.name} v{rule.version}
                </Button>
                <Button
                  variant="subtle"
                  onClick={() => {
                    setName(rule.name);
                    setVersion(rule.version + 1);
                    setKind(rule.payload.kind!);
                    setTerms(rule.payload.terms?.join('\n') ?? '');
                    setCaseSensitive(rule.payload.case_sensitive ?? true);
                  }}
                >
                  {t('基于检查')} {rule.name} v{rule.version}
                  {t('创建新版本')}
                </Button>
              </Group>
            </Stack>
          </Paper>
        ))}
      </Stack>
    </Paper>
  );
}
