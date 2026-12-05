'use client';

import { useState } from 'react';
import { Activity, Globe, Plus, Search, Trash2 } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { Divider, Paper } from '@/components/ui/AppSurface';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import type { SearchEngine } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { normalizeSearchEngine, searchProviders, updateWebSearch } from '@/lib/web-search-settings';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading, PreviewNotice } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import { ConnectedWebSearch } from './ConnectedWebSearch';

const providerChoices = Object.entries(searchProviders).map(([value, provider]) => ({
  value,
  label: provider.label,
}));

function initialEngine(provider: SearchEngine['provider']): SearchEngine {
  const preset = searchProviders[provider];
  return {
    id: '',
    name: preset.label,
    provider,
    endpoint: preset.endpoint,
    credentialEnv: preset.credentialEnv,
    enabled: true,
  };
}

/** Manage engine metadata in the administrator preview. Credentials and requests belong to the backend. */
export function WebSearchPage() {
  const { api } = useBackend();
  return api ? <ConnectedWebSearch /> : <PreviewWebSearch />;
}

function PreviewWebSearch() {
  const t = useUiText();
  const { state, update } = usePlatform();
  const { engines, defaultId } = state.webSearch;
  const enabled = engines.filter((engine) => engine.enabled);
  const [draft, setDraft] = useState<SearchEngine | null>(null);
  const [removing, setRemoving] = useState<SearchEngine | null>(null);
  const [error, setError] = useState('');
  const [previewQuery, setPreviewQuery] = useState(t('NEX 向量检索评测最佳实践'));
  const [previewResult, setPreviewResult] = useState<{
    engine: string;
    hits: { title: string; url: string; snippet: string }[];
  } | null>(null);

  const showExampleResults = (engine: SearchEngine) => {
    setPreviewResult({
      engine: engine.name,
      hits: [
        {
          title: t('{value0} — 技术架构与评测指标参考', {
            value0: previewQuery.trim() || t('NEX 向量检索评测最佳实践'),
          }),
          url: 'https://example.com/nex-preview/rag-evaluation',
          snippet: t('评测指标示例，包含召回率与答案事实依据。'),
        },
        {
          title: t('企业级 RAG 混合召回与 Groundedness 质量门禁规范'),
          url: 'https://example.com/nex-preview/retrieval',
          snippet: t('混合检索示例，结合关键词检索与向量检索。'),
        },
      ],
    });
  };

  const change = async (apply: Parameters<typeof updateWebSearch>[1]) =>
    await update((current) => updateWebSearch(current, apply));
  const open = (engine: SearchEngine = initialEngine('searxng')) => {
    setError('');
    setDraft(engine);
  };
  const save = async () => {
    if (!draft) {
      return;
    }
    let record: SearchEngine;
    try {
      record = normalizeSearchEngine({ ...draft, id: draft.id || crypto.randomUUID() });
    } catch (failure) {
      setError(t(failure instanceof Error ? failure.message : '请检查引擎配置。'));
      return;
    }
    if (
      await change((current) => {
        if (draft.id && !current.engines.some((engine) => engine.id === record.id)) {
          throw new Error(t('此引擎已移除。'));
        }
        if (
          current.engines.some(
            (engine) =>
              engine.id !== record.id && engine.name.toLowerCase() === record.name.toLowerCase()
          )
        ) {
          throw new Error(t('已有同名搜索引擎。'));
        }
        return {
          ...current,
          engines: draft.id
            ? current.engines.map((engine) => (engine.id === record.id ? record : engine))
            : [...current.engines, record],
        };
      })
    ) {
      setDraft(null);
    }
  };

  return (
    <>
      <PageHeading
        title={t('联网搜索')}
        description={t('配置可用的搜索引擎，并为对话选择默认引擎。')}
        action={
          <Button leftSection={<Plus size={15} />} onClick={() => open()}>
            {t('添加引擎')}
          </Button>
        }
      />
      <Stack gap="lg" maw={760}>
        <PreviewNotice>
          {t(
            '当前配置保存在本机。接入搜索后端后，员工的使用范围仍由「角色规则 → 允许外部联网」决定。'
          )}
        </PreviewNotice>
        <Select
          label={t('默认搜索引擎')}
          placeholder={enabled.length ? t('选择默认引擎') : t('请先启用一个引擎')}
          data={enabled.map((engine) => ({ value: engine.id, label: engine.name }))}
          value={defaultId}
          disabled={!enabled.length}
          allowDeselect={false}
          onChange={async (id) =>
            id && (await change((current) => ({ ...current, defaultId: id })))
          }
          maw={340}
        />
        <Paper withBorder px="md" aria-label={t('搜索引擎列表')}>
          {!engines.length && (
            <Text size="sm" c="dimmed" py="lg">
              {t('还没有搜索引擎。添加后可设为默认。')}
            </Text>
          )}
          {engines.map((engine, index) => (
            <div key={engine.id}>
              {index > 0 && <Divider />}
              <Group justify="space-between" py="sm" gap="sm">
                <Group gap={10} flex={1} miw={170} wrap="nowrap">
                  <Globe size={18} color="var(--nex-muted)" aria-hidden />
                  <div style={{ minWidth: 0 }}>
                    <Group gap={7}>
                      <Text size="sm" fw={500}>
                        {engine.name}
                      </Text>
                      {engine.id === defaultId && (
                        <Badge size="xs" variant="light" color="gray">
                          {t('默认')}
                        </Badge>
                      )}
                    </Group>
                    <Text size="xs" c="dimmed" truncate title={engine.endpoint}>
                      {searchProviders[engine.provider].label} · {engine.endpoint}
                    </Text>
                  </div>
                </Group>
                <Group gap={8} wrap="nowrap">
                  <Switch
                    aria-label={t('启用 {value0}', { value0: engine.name })}
                    checked={engine.enabled}
                    onCheckedChange={async (checked) => {
                      const enabled = checked;
                      await change((current) => ({
                        ...current,
                        engines: current.engines.map((item) =>
                          item.id === engine.id ? { ...item, enabled } : item
                        ),
                      }));
                    }}
                  />
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    color="gray"
                    leftSection={<Activity size={12} />}
                    onClick={() => showExampleResults(engine)}
                  >
                    {t('预览结果')}
                  </Button>
                  <Button
                    size="compact-xs"
                    variant="subtle"
                    color="gray"
                    aria-label={t('编辑 {value0}', { value0: engine.name })}
                    onClick={() => open(engine)}
                  >
                    {t('编辑')}
                  </Button>
                  <ActionIcon
                    variant="subtle"
                    color="gray"
                    aria-label={t('移除 {value0}', { value0: engine.name })}
                    onClick={() => setRemoving(engine)}
                  >
                    <Trash2 size={15} />
                  </ActionIcon>
                </Group>
              </Group>
            </div>
          ))}
        </Paper>
        <Paper withBorder p="md" radius="md">
          <Stack gap="sm">
            <Text size="sm" fw={600}>
              {t('搜索结果预览')}
            </Text>
            <Group gap="xs" wrap="nowrap">
              <TextInput
                flex={1}
                size="sm"
                leftSection={<Search size={14} />}
                placeholder={t('输入查询词预览结果…')}
                value={previewQuery}
                onChange={(event) => setPreviewQuery(event.currentTarget.value)}
              />
              <Button
                size="sm"
                variant="default"
                disabled={!enabled.length}
                onClick={() => {
                  const target = enabled.find((engine) => engine.id === defaultId) ?? enabled[0];
                  if (target) {
                    showExampleResults(target);
                  }
                }}
              >
                {t('执行模拟检索')}
              </Button>
            </Group>
            {previewResult && (
              <Stack gap="xs" pt="xs" style={{ borderTop: '1px solid var(--nex-border)' }}>
                <Group justify="space-between">
                  <Text size="xs" fw={550}>
                    {t('预览引擎：')}
                    {previewResult.engine}
                  </Text>
                  <Badge size="xs" variant="light" color="gray">
                    {t('2 条模拟结果')}
                  </Badge>
                </Group>
                {previewResult.hits.map((hit) => (
                  <Paper key={hit.title} withBorder p="sm" radius="sm">
                    <Text size="xs" fw={600}>
                      {hit.title}
                    </Text>
                    <Text size="xs" c="dimmed" mt={2}>
                      {hit.url}
                    </Text>
                    <Text size="xs" mt={4}>
                      {hit.snippet}
                    </Text>
                  </Paper>
                ))}
              </Stack>
            )}
          </Stack>
        </Paper>
      </Stack>
      <Modal
        opened={!!draft}
        onClose={() => setDraft(null)}
        title={draft?.id ? t('编辑搜索引擎') : t('添加搜索引擎')}
        centered
      >
        {draft && (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              save();
            }}
          >
            <Stack gap="md">
              <Select
                label={t('提供方')}
                data={providerChoices}
                value={draft.provider}
                allowDeselect={false}
                onChange={(value) => {
                  const provider = providerChoices.find((item) => item.value === value);
                  if (provider) {
                    setDraft({
                      ...initialEngine(provider.value as SearchEngine['provider']),
                      id: draft.id,
                      enabled: draft.enabled,
                    });
                    setError('');
                  }
                }}
              />
              <TextInput
                label={t('引擎名称')}
                required
                value={draft.name}
                onChange={(event) => setDraft({ ...draft, name: event.currentTarget.value })}
              />
              <TextInput
                label={t('接口地址')}
                required
                placeholder="https://search.example.com/search"
                description={
                  draft.provider === 'searxng'
                    ? t('填写实例的搜索接口，实例需支持 JSON 输出。')
                    : undefined
                }
                value={draft.endpoint}
                onChange={(event) => setDraft({ ...draft, endpoint: event.currentTarget.value })}
              />
              <TextInput
                label={t('凭据环境变量')}
                description={t('填写服务器上的变量名。')}
                value={draft.credentialEnv}
                onChange={(event) =>
                  setDraft({ ...draft, credentialEnv: event.currentTarget.value })
                }
              />
              {error && (
                <Text size="sm" c="red" role="alert">
                  {error}
                </Text>
              )}
              <Group justify="flex-end">
                <Button variant="default" onClick={() => setDraft(null)}>
                  {t('取消')}
                </Button>
                <Button type="submit">{t('保存')}</Button>
              </Group>
            </Stack>
          </form>
        )}
      </Modal>
      <Modal
        opened={!!removing}
        onClose={() => setRemoving(null)}
        title={t('移除搜索引擎')}
        centered
      >
        <Text size="sm">
          {t('移除「')}
          {removing?.name}
          {t('」的本机配置？')}
        </Text>
        <Group justify="flex-end" mt="lg">
          <Button variant="default" onClick={() => setRemoving(null)}>
            {t('取消')}
          </Button>
          <Button
            color="red"
            onClick={async () => {
              if (
                removing &&
                (await change((current) => ({
                  ...current,
                  engines: current.engines.filter((engine) => engine.id !== removing.id),
                })))
              ) {
                setRemoving(null);
              }
            }}
          >
            {t('移除')}
          </Button>
        </Group>
      </Modal>
    </>
  );
}
