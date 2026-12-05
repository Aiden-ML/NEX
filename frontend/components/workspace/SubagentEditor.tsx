'use client';

import { useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import {
  Accordion,
  AccordionItem,
  AccordionTrigger,
  AccordionContent,
} from '@/components/ui/accordion';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppTextarea as Textarea, AppInput as TextInput } from '@/components/ui/AppField';
import { NumberInput, NativeSelect } from '@/components/ui/AppInputs';
import { Group, SimpleGrid, Stack, Text } from '@/components/ui/AppLayout';
import { AppMultiSelect as MultiSelect } from '@/components/ui/AppMultiSelect';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import { notifications } from '@/lib/notifications';
import { availableChatModels, type Service } from '@/lib/platform';
import { suggestSubagentRoleKey, validateSubagent } from '@/lib/subagent-config';
import { useUiText } from '@/lib/ui-text';
import { usePlatform } from '../platform/PlatformProvider';
import classes from '../platform/platform.module.css';

const templates = [
  {
    id: 'research',
    name: '资料调研',
    description: '按主题整理资料，并标注每项结论的来源。',
    instructions:
      '围绕用户的问题梳理可用资料，比较来源之间的差异。输出结论和来源，并列出仍需核实的问题。',
  },
  {
    id: 'report',
    name: '报告整理',
    description: '把已有素材整理成结构清晰的工作报告。',
    instructions:
      '先确认报告的受众和用途，再根据用户提供的资料整理摘要、发现和后续事项。保留关键事实的出处。',
  },
  {
    id: 'finance',
    name: '财务资料分析',
    description: '归纳已提供的财务资料并解释指标变化。',
    instructions:
      '根据已提供的财务资料核对统计期间、单位和口径。列出指标、计算过程和资料出处，标明缺失数据与待核实事项。',
  },
];

const blank: Service = {
  id: '',
  kind: 'agent',
  endpoint: '',
  name: '',
  description: '',
  instructions: '',
  model: '',
  temperature: 0.7,
  maxTokens: 8192,
  enabled: true,
};

/** Save a separate Subagent instance. Model and resource choices are local configuration. */
export function SubagentEditor({ service, onClose }: { service?: Service; onClose: () => void }) {
  const t = useUiText();
  const { state, update } = usePlatform();
  const models = availableChatModels(state);
  const [draft, setDraft] = useState(() => {
    if (!service) {
      return { ...blank };
    }
    const model = models.find((item) => [item.id, item.name, item.model].includes(service.model));
    return {
      ...service,
      model: model?.id ?? service.model,
      roleKey: service.roleKey ?? suggestSubagentRoleKey(state.services, service.id),
    };
  });
  const [error, setError] = useState('');
  const limits = draft.limits ?? {};
  const patch = (fields: Partial<Service>) => {
    setDraft((current) => ({ ...current, ...fields }));
    setError('');
  };
  const setLimit = (field: keyof NonNullable<Service['limits']>, value: string | number) => {
    const next = { ...limits };
    if (value === '') {
      delete next[field];
    } else {
      next[field] = Number(value);
    }
    patch({ limits: Object.keys(next).length ? next : undefined });
  };
  const chooseTemplate = (template?: (typeof templates)[number]) => {
    if (template?.id === draft.templateId) {
      return;
    }
    patch({
      templateId: template?.id,
      name: template ? t(template.name) : '',
      roleKey: template ? suggestSubagentRoleKey(state.services, template.id) : '',
      description: template ? t(template.description) : '',
      instructions: template ? t(template.instructions) : '',
    });
  };
  const save = async () => {
    const record = {
      ...draft,
      id: draft.id || crypto.randomUUID(),
      name: draft.name.trim(),
      roleKey: draft.roleKey?.trim(),
    };
    const validationError = validateSubagent(record);
    if (validationError) {
      setError(validationError);
      return;
    }
    if (
      await update((current) => {
        if (
          draft.id &&
          !current.services.some((item) => item.id === draft.id && item.kind === 'agent')
        ) {
          throw new Error(t('此 Subagent 已被移除。'));
        }
        if (
          current.services.some(
            (item) =>
              item.kind === 'agent' && item.id !== draft.id && item.roleKey === record.roleKey
          )
        ) {
          throw new Error(t('角色标识「{value0}」已存在。', { value0: record.roleKey ?? '' }));
        }
        return {
          ...current,
          services: draft.id
            ? current.services.map((item) => (item.id === draft.id ? record : item))
            : [...current.services, record],
        };
      })
    ) {
      notifications.show({ message: t('Subagent 配置已保存') });
      onClose();
    }
  };
  const modelChoices = [
    { value: '', label: t('跟随主助手模型') },
    ...models.map((model) => ({
      value: model.id,
      label: model.model === model.name ? model.name : `${model.model} · ${model.name}`,
    })),
  ];
  if (draft.model && !modelChoices.some((model) => model.value === draft.model)) {
    modelChoices.push({
      value: draft.model,
      label: t('{value0}（当前不可用）', { value0: draft.model }),
    });
  }

  const title = service ? t('编辑 Subagent') : t('创建 Subagent');

  return (
    <section className={classes.page}>
      <form
        aria-label={title}
        className={classes.subagentEditor}
        onSubmit={(event) => {
          event.preventDefault();
          save();
        }}
      >
        <Stack gap="lg">
          <Group justify="space-between">
            <h1 className={classes.subagentHeading}>{title}</h1>
            <Button
              variant="default"
              size="xs"
              leftSection={<ArrowLeft size={14} />}
              onClick={onClose}
            >
              {t('返回工具')}
            </Button>
          </Group>
          {!service && (
            <Stack gap={8} role="group" aria-label={t('从模板开始')}>
              <Text size="sm" fw={500}>
                {t('从模板开始')}
              </Text>
              <Group gap={6}>
                <Button
                  type="button"
                  size="xs"
                  variant={draft.templateId ? 'subtle' : 'filled'}
                  color={draft.templateId ? 'gray' : 'dark'}
                  aria-pressed={!draft.templateId}
                  onClick={() => chooseTemplate()}
                >
                  {t('空白开始')}
                </Button>
                {templates.map((template) => (
                  <Button
                    key={template.id}
                    type="button"
                    size="xs"
                    variant={draft.templateId === template.id ? 'filled' : 'subtle'}
                    color={draft.templateId === template.id ? 'dark' : 'gray'}
                    aria-pressed={draft.templateId === template.id}
                    onClick={() => chooseTemplate(template)}
                  >
                    {t(template.name)}
                  </Button>
                ))}
              </Group>
            </Stack>
          )}
          <TextInput
            label={t('角色名称')}
            required
            value={draft.name}
            onChange={(event) => patch({ name: event.currentTarget.value })}
          />
          <TextInput
            label={t('角色标识')}
            placeholder={t('例如 research-reviewer')}
            required
            maxLength={48}
            value={draft.roleKey ?? ''}
            onChange={(event) => patch({ roleKey: event.currentTarget.value })}
          />
          <NativeSelect
            label={t('模型')}
            data={modelChoices}
            value={draft.model}
            onChange={(value) => patch({ model: value ?? '' })}
            description={t('可选模型来自设置中的模型配置。')}
          />
          <TextInput
            label={t('简介')}
            description={t('说明什么时候适合调用这个角色。')}
            required
            value={draft.description}
            onChange={(event) => patch({ description: event.currentTarget.value })}
          />
          <Textarea
            label={t('角色指令')}
            description={t('定义角色的职责、执行步骤和输出要求。')}
            required
            rows={12}
            spellCheck={false}
            resize="vertical"
            value={draft.instructions}
            onChange={(event) => patch({ instructions: event.currentTarget.value })}
          />
          <Accordion type="multiple">
            <AccordionItem value="resources">
              <AccordionTrigger>{t('工具与技能')}</AccordionTrigger>
              <AccordionContent>
                <Stack gap="sm">
                  <MultiSelect
                    label={t('允许的工具')}
                    placeholder={t('从工作空间选择')}
                    searchable
                    value={draft.toolIds ?? []}
                    data={state.resources
                      .filter((item) => item.section === 'tools' && item.kind === 'MCP')
                      .map((item) => ({ value: item.id, label: item.name }))}
                    onChange={(toolIds) => patch({ toolIds })}
                  />
                  <MultiSelect
                    label={t('可用技能')}
                    placeholder={t('从工作空间选择')}
                    searchable
                    value={draft.skillIds ?? []}
                    data={state.resources
                      .filter((item) => item.section === 'skills')
                      .map((item) => ({ value: item.id, label: item.name }))}
                    onChange={(skillIds) => patch({ skillIds })}
                  />
                </Stack>
              </AccordionContent>
            </AccordionItem>
            <AccordionItem value="execution-limits">
              <AccordionTrigger>{t('运行限制')}</AccordionTrigger>
              <AccordionContent>
                <Stack gap="sm">
                  <Text size="xs" c="dimmed">
                    {t('留空时，当前角色没有单独的运行上限。')}
                  </Text>
                  <SimpleGrid cols={{ base: 1, xs: 3 }} spacing="sm">
                    <NumberInput
                      label={t('最大步数')}
                      placeholder={t('未设置')}
                      min={1}
                      max={200}
                      allowDecimal={false}
                      value={limits.steps ?? ''}
                      onChange={(value) => setLimit('steps', value)}
                    />
                    <NumberInput
                      label={t('时间上限（秒）')}
                      placeholder={t('未设置')}
                      min={1}
                      max={3600}
                      allowDecimal={false}
                      value={limits.seconds ?? ''}
                      onChange={(value) => setLimit('seconds', value)}
                    />
                    <NumberInput
                      label={t('费用上限（美元）')}
                      placeholder={t('未设置')}
                      min={0}
                      step={0.1}
                      value={limits.costUsd ?? ''}
                      onChange={(value) => setLimit('costUsd', value)}
                    />
                  </SimpleGrid>
                </Stack>
              </AccordionContent>
            </AccordionItem>
            <AccordionItem value="model-parameters">
              <AccordionTrigger>{t('高级模型参数')}</AccordionTrigger>
              <AccordionContent>
                <SimpleGrid cols={{ base: 1, xs: 2 }} spacing="sm">
                  <NumberInput
                    label={t('采样温度')}
                    min={0}
                    max={2}
                    step={0.1}
                    value={draft.temperature}
                    onChange={(value) => patch({ temperature: Number(value) })}
                  />
                  <NumberInput
                    label={t('最大输出 tokens')}
                    min={1}
                    allowDecimal={false}
                    value={draft.maxTokens}
                    onChange={(value) => patch({ maxTokens: Number(value) })}
                  />
                </SimpleGrid>
              </AccordionContent>
            </AccordionItem>
          </Accordion>
          <Switch
            label={t('启用此 Subagent')}
            checked={draft.enabled !== false}
            onCheckedChange={(checked) => patch({ enabled: checked })}
          />
          {error && (
            <Text c="red" size="sm" role="alert">
              {t(error)}
            </Text>
          )}
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={onClose}>
              {t('取消')}
            </Button>
            <Button type="submit">{service ? t('保存修改') : t('创建实例')}</Button>
          </Group>
        </Stack>
      </form>
    </section>
  );
}
