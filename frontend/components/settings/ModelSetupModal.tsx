'use client';

import type { Dispatch, FormEvent, SetStateAction } from 'react';
import { Check, ChevronDown, RefreshCw } from 'lucide-react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { PasswordInput } from '@/components/ui/AppInputs';
import { Box, Group, SimpleGrid, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { Checkbox } from '@/components/ui/checkbox';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { useUiText } from '@/lib/ui-text';
import {
  findProvider,
  MODEL_PROVIDERS,
  ProviderIcon,
  type ModelProviderId,
} from './ModelProviderIcons';
import type { AddModelDraft } from './modelServicePreviewData';
import composerStyles from '../ui/ComposerControls.module.css';

type Props = {
  addOpen: boolean;
  setAddOpen: Dispatch<SetStateAction<boolean>>;
  modelForm: AddModelDraft;
  setModelForm: Dispatch<SetStateAction<AddModelDraft>>;
  saveModelsFromModal: (event: FormEvent) => Promise<void>;
  providerMenuOpen: boolean;
  setProviderMenuOpen: Dispatch<SetStateAction<boolean>>;
  selectProvider: (provider: ModelProviderId) => void;
  testingConn: boolean;
  handleTestModelConnection: () => void;
  fetchingModels: boolean;
  handleFetchModels: () => Promise<void>;
};

/** Edit a local model draft; the owner supplies persistence and connection handlers. */
export function ModelSetupModal({
  addOpen,
  setAddOpen,
  modelForm,
  saveModelsFromModal,
  providerMenuOpen,
  setProviderMenuOpen,
  selectProvider,
  setModelForm,
  testingConn,
  handleTestModelConnection,
  fetchingModels,
  handleFetchModels,
}: Props) {
  const t = useUiText();
  const activeProviderMeta = findProvider(modelForm.provider);
  const domesticProviders = MODEL_PROVIDERS.filter((p) => p.region === '国内模型');
  const foreignProviders = MODEL_PROVIDERS.filter((p) => p.region === '国外模型');
  const customProvider = MODEL_PROVIDERS.find((p) => p.id === 'custom')!;
  return (
    <Modal
      opened={addOpen}
      onClose={() => setAddOpen(false)}
      title={modelForm.editingId ? t('编辑模型') : t('添加模型')}
      size="lg"
      centered
    >
      <form onSubmit={(event) => void saveModelsFromModal(event)}>
        <Stack gap="md">
          <div>
            <Text size="xs" fw={550} mb={6}>
              {t('供应商（仅支持 OpenAI 兼容协议 API）')}
            </Text>
            <Popover open={providerMenuOpen} onOpenChange={setProviderMenuOpen}>
              <PopoverTrigger asChild>
                <button
                  type="button"
                  className="nex-select-button"
                  aria-label={t('选择供应商')}
                  aria-expanded={providerMenuOpen}
                >
                  <Group gap={8} wrap="nowrap">
                    <ProviderIcon id={activeProviderMeta.id} size={17} />
                    <span>{t(activeProviderMeta.name)}</span>
                  </Group>
                  <ChevronDown size={14} style={{ color: 'var(--nex-muted)' }} />
                </button>
              </PopoverTrigger>
              <PopoverContent
                align="start"
                sideOffset={6}
                style={{ width: 'min(420px, calc(100vw - 48px))', padding: 6 }}
              >
                <Stack gap={4}>
                  <Text size="xs" c="dimmed" px={8} pt={4}>
                    {t('国内模型')}
                  </Text>
                  {domesticProviders.map((provider) => (
                    <button
                      key={provider.id}
                      type="button"
                      className={composerStyles.composerPickerOption}
                      data-active={modelForm.provider === provider.id}
                      onClick={() => selectProvider(provider.id)}
                    >
                      <ProviderIcon id={provider.id} size={17} />
                      <Text size="sm" flex={1} ta="left">
                        {t(provider.name)}
                      </Text>
                      {modelForm.provider === provider.id && <Check size={14} />}
                    </button>
                  ))}
                  <Text size="xs" c="dimmed" px={8} pt={6}>
                    {t('国外模型')}
                  </Text>
                  {foreignProviders.map((provider) => (
                    <button
                      key={provider.id}
                      type="button"
                      className={composerStyles.composerPickerOption}
                      data-active={modelForm.provider === provider.id}
                      onClick={() => selectProvider(provider.id)}
                    >
                      <ProviderIcon id={provider.id} size={17} />
                      <Text size="sm" flex={1} ta="left">
                        {t(provider.name)}
                      </Text>
                      {modelForm.provider === provider.id && <Check size={14} />}
                    </button>
                  ))}
                  <Box mt={4} pt={4} style={{ borderTop: '1px solid var(--nex-border)' }}>
                    <button
                      type="button"
                      className={composerStyles.composerPickerOption}
                      data-active={modelForm.provider === 'custom'}
                      onClick={() => selectProvider('custom')}
                    >
                      <ProviderIcon id={customProvider.id} size={17} />
                      <Text size="sm" flex={1} ta="left">
                        {t(customProvider.name)}
                      </Text>
                      {modelForm.provider === 'custom' && <Check size={14} />}
                    </button>
                  </Box>
                </Stack>
              </PopoverContent>
            </Popover>
          </div>

          {modelForm.provider === 'custom' && (
            <TextInput
              label={t('接口地址')}
              placeholder="https://api.example.com/v1/chat/completions"
              required
              value={modelForm.endpoint}
              onChange={(event) =>
                setModelForm({ ...modelForm, endpoint: event.currentTarget.value })
              }
            />
          )}

          <div>
            <Text size="xs" fw={550} mb={6}>
              API Key
            </Text>
            <Group gap="xs" align="flex-end" wrap="nowrap">
              <Box flex={1} miw={0}>
                <PasswordInput
                  aria-label="API Key"
                  placeholder={t('输入你的 API Key')}
                  visibilityToggleButtonProps={{ 'aria-label': t('显示或隐藏 API Key') }}
                  autoComplete="off"
                  value={modelForm.apiKey}
                  onChange={(event) =>
                    setModelForm({ ...modelForm, apiKey: event.currentTarget.value })
                  }
                />
              </Box>
              <Button variant="default" loading={testingConn} onClick={handleTestModelConnection}>
                {t('测试连接')}
              </Button>
            </Group>
          </div>

          <div>
            <Group justify="space-between" mb={6}>
              <Text size="xs" fw={550}>
                {t('模型名称')}
              </Text>
              {!modelForm.editingId && (
                <Button
                  size="compact-xs"
                  variant="subtle"
                  loading={fetchingModels}
                  leftSection={<RefreshCw size={12} />}
                  onClick={() => void handleFetchModels()}
                >
                  {t('自动获取模型列表')}
                </Button>
              )}
            </Group>
            <TextInput
              aria-label={t('模型名称')}
              placeholder={t('输入模型参数值，例如 gpt-4o 或 openai/gpt-4o')}
              value={modelForm.manualModel}
              onChange={(event) =>
                setModelForm({ ...modelForm, manualModel: event.currentTarget.value })
              }
            />
            {modelForm.fetchedModels.length > 0 && !modelForm.editingId && (
              <Box mt="xs" pt="xs" style={{ borderTop: '1px solid var(--nex-border)' }}>
                <Text size="xs" c="dimmed" mb={8}>
                  {t('勾选需要添加的模型（每个模型将独立列出并归入「')}
                  {t(activeProviderMeta.name)}」）
                </Text>
                <Stack gap={6} mah={160} style={{ overflowY: 'auto' }}>
                  {modelForm.fetchedModels.map((modelId) => {
                    const checked = modelForm.selectedModels.includes(modelId);
                    return (
                      <label
                        key={modelId}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 8,
                          cursor: 'pointer',
                          fontSize: 13,
                        }}
                      >
                        <Checkbox
                          checked={checked}
                          onCheckedChange={(next) => {
                            const nextChecked = next === true;
                            setModelForm((prev) => ({
                              ...prev,
                              selectedModels: nextChecked
                                ? [...prev.selectedModels, modelId]
                                : prev.selectedModels.filter((m) => m !== modelId),
                            }));
                          }}
                        />
                        <span>{modelId}</span>
                      </label>
                    );
                  })}
                </Stack>
              </Box>
            )}
          </div>

          {modelForm.provider === 'custom' && (
            <Stack gap="sm" pt={4} style={{ borderTop: '1px solid var(--nex-border)' }}>
              <Text size="sm" fw={600}>
                {t('高级配置')}
              </Text>
              <Group gap="lg" wrap="wrap">
                <label
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 7,
                    cursor: 'pointer',
                    fontSize: 13,
                  }}
                >
                  <Checkbox
                    checked={modelForm.supportsTools}
                    onCheckedChange={(next) =>
                      setModelForm({ ...modelForm, supportsTools: next === true })
                    }
                  />
                  <span>{t('工具调用')}</span>
                </label>
                <label
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 7,
                    cursor: 'pointer',
                    fontSize: 13,
                  }}
                >
                  <Checkbox
                    checked={modelForm.supportsVision}
                    onCheckedChange={(next) =>
                      setModelForm({ ...modelForm, supportsVision: next === true })
                    }
                  />
                  <span>{t('图片输入')}</span>
                </label>
                <label
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 7,
                    cursor: 'pointer',
                    fontSize: 13,
                  }}
                >
                  <Checkbox
                    checked={modelForm.supportsThinking}
                    onCheckedChange={(next) =>
                      setModelForm({ ...modelForm, supportsThinking: next === true })
                    }
                  />
                  <span>{t('思考模式')}</span>
                </label>
                <label
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 7,
                    cursor: 'pointer',
                    fontSize: 13,
                  }}
                >
                  <Checkbox
                    checked={modelForm.customProtocol}
                    onCheckedChange={(next) =>
                      setModelForm({ ...modelForm, customProtocol: next === true })
                    }
                  />
                  <span>{t('自定义协议')}</span>
                </label>
              </Group>
              <SimpleGrid cols={2} spacing="md">
                <Stack gap={6}>
                  <TextInput
                    label={t('输入')}
                    placeholder={t('使用提供商默认值')}
                    value={modelForm.inputContextK}
                    onChange={(event) =>
                      setModelForm({ ...modelForm, inputContextK: event.currentTarget.value })
                    }
                  />
                  <Group gap={10}>
                    {['32K', '64K', '128K', '256K'].map((preset) => (
                      <button
                        key={preset}
                        type="button"
                        className={composerStyles.composerPickerTab}
                        aria-pressed={modelForm.inputContextK === preset}
                        onClick={() => setModelForm({ ...modelForm, inputContextK: preset })}
                      >
                        {preset}
                      </button>
                    ))}
                  </Group>
                </Stack>
                <Stack gap={6}>
                  <TextInput
                    label={t('输出')}
                    placeholder={t('使用提供商默认值')}
                    value={modelForm.outputMaxK}
                    onChange={(event) =>
                      setModelForm({ ...modelForm, outputMaxK: event.currentTarget.value })
                    }
                  />
                  <Group gap={10}>
                    {['8K', '16K', '32K', '64K'].map((preset) => (
                      <button
                        key={preset}
                        type="button"
                        className={composerStyles.composerPickerTab}
                        aria-pressed={modelForm.outputMaxK === preset}
                        onClick={() => setModelForm({ ...modelForm, outputMaxK: preset })}
                      >
                        {preset}
                      </button>
                    ))}
                  </Group>
                </Stack>
              </SimpleGrid>
            </Stack>
          )}

          <Group justify="flex-end" mt="sm">
            <Button variant="default" onClick={() => setAddOpen(false)}>
              {t('取消')}
            </Button>
            <Button type="submit">{t('保存')}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
