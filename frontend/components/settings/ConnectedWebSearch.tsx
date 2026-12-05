'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppMultiSelect as MultiSelect } from '@/components/ui/AppMultiSelect';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import type { ConversationMember } from '@/lib/collaboration';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';

type Engine = {
  id: string;
  name: string;
  provider: 'searxng' | 'brave' | 'tavily';
  endpoint: string;
  enabled: boolean;
  recipients: string[];
  has_api_key?: boolean;
  api_key?: string;
};
type Configuration = { revision: number; default_id: string | null; engines: Engine[] };
type SearchResult = {
  engine: string;
  latency_ms: number;
  hits: { id: string; title: string; url: string; snippet: string }[];
  warnings: string[];
};
const base = '/v1/workspace/web-search';
const endpoints = {
  searxng: '',
  brave: 'https://api.search.brave.com/res/v1/web/search',
  tavily: 'https://api.tavily.com/search',
};

/** Persist trusted engine configuration and execute genuine provider probes, without sample fallback. */
export function ConnectedWebSearch() {
  const t = useUiText();
  const { api, session } = useBackend();
  const configuration = useBackendQuery<Configuration>(base);
  const members = useBackendQuery<ConversationMember[]>('/v1/workspace/member-profiles');
  const [draft, setDraft] = useState<Engine | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [feedback, setFeedback] = useState('');
  const [query, setQuery] = useState('SearXNG search API JSON');
  const [result, setResult] = useState<SearchResult>();
  const current = configuration.data;
  async function perform(action: () => Promise<void>) {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      await action();
    } catch (failure) {
      setError(t(describeBackendError(failure)));
    } finally {
      setBusy(false);
    }
  }
  async function save(engines: Engine[], defaultId = current?.default_id ?? null) {
    if (!current) {
      return;
    }
    const usable = engines.filter((engine) => engine.enabled);
    const selected = usable.some((engine) => engine.id === defaultId)
      ? defaultId
      : (usable[0]?.id ?? null);
    await api!.put(base, {
      revision: current.revision,
      default_id: selected,
      engines: engines.map(({ has_api_key: _presence, ...engine }) => engine),
    });
    configuration.reload();
    setResult(undefined);
    setFeedback(t('搜索配置已保存到后端。'));
  }
  async function probe(engineId?: string) {
    setResult(undefined);
    await perform(async () => {
      const response = await api!.post<SearchResult>(`${base}/search`, {
        query,
        engine_id: engineId ?? current?.default_id,
        limit: 5,
      });
      setResult(response);
    });
  }
  if (session?.role !== 'admin') {
    return <Alert color="red">{t('仅管理员可配置企业搜索引擎。')}</Alert>;
  }
  return (
    <Stack gap="lg" maw={850}>
      <PageHeading
        title={t('联网搜索')}
        description={t('保存企业搜索引擎，授权成员使用，并执行真实查询。')}
        action={
          <Button
            disabled={busy || !current}
            onClick={() => {
              setError('');
              setDraft({
                id: `search_${crypto.randomUUID().replaceAll('-', '')}`,
                name: '',
                provider: 'searxng',
                endpoint: '',
                enabled: true,
                recipients: [],
              });
            }}
          >
            {t('添加引擎')}
          </Button>
        }
      />
      {(configuration.error || members.error || error) && (
        <Alert color="red" title={t('操作未完成')}>
          {t(configuration.error || members.error || error)}
          <Button variant="subtle" onClick={configuration.reload}>
            {t('刷新配置')}
          </Button>
        </Alert>
      )}
      {feedback && <Alert color="teal">{feedback}</Alert>}
      {configuration.loading && !current && <Text>{t('正在读取后端搜索配置…')}</Text>}
      <Text size="sm" c="dimmed">
        {t(
          '接口与密钥仅由管理员配置。密钥加密保存，不返回浏览器；只有选中的组织成员及管理员可调用。SearXNG 需开启 JSON 输出，接口应填写完整 /search 地址。'
        )}
      </Text>
      {current && (
        <>
          <label>
            {t('默认搜索引擎')}{' '}
            <select
              aria-label={t('默认搜索引擎')}
              value={current.default_id ?? ''}
              disabled={busy}
              onChange={(event) => {
                const id = event.currentTarget.value;
                void perform(() => save(current.engines, id || null));
              }}
            >
              <option value="">{t('未配置默认引擎')}</option>
              {current.engines
                .filter((engine) => engine.enabled)
                .map((engine) => (
                  <option value={engine.id} key={engine.id}>
                    {engine.name}
                  </option>
                ))}
            </select>
          </label>
          {!current.engines.length && <Text>{t('尚未配置搜索引擎。')}</Text>}
          {current.engines.map((engine) => (
            <Paper key={engine.id} withBorder p="md">
              <Stack gap="sm">
                <Text fw={600}>
                  {engine.name}
                  {engine.id === current.default_id ? t(' · 默认') : ''}
                </Text>
                <Text size="xs">
                  {engine.provider} · {engine.endpoint}
                </Text>
                <Text size="xs">
                  {engine.enabled ? t('已启用') : t('已停用')} ·{' '}
                  {t('已授权 {count} 位成员', { count: engine.recipients.length })} ·{' '}
                  {engine.provider === 'searxng'
                    ? t('无需商业密钥')
                    : engine.has_api_key
                      ? t('密钥已保存')
                      : t('缺少密钥')}
                </Text>
                <Group>
                  <Button
                    variant="subtle"
                    disabled={busy}
                    onClick={() => {
                      setError('');
                      setDraft({ ...engine, recipients: [...engine.recipients] });
                    }}
                  >
                    {t('编辑 {name}', { name: engine.name })}
                  </Button>
                  <Button
                    variant="subtle"
                    disabled={busy}
                    onClick={() =>
                      void perform(() =>
                        save(
                          current.engines.map((row) =>
                            row.id === engine.id ? { ...row, enabled: !row.enabled } : row
                          )
                        )
                      )
                    }
                  >
                    {engine.enabled ? t('停用') : t('启用')} {engine.name}
                  </Button>
                  <Button
                    disabled={busy || !engine.enabled || !query.trim()}
                    onClick={() => void probe(engine.id)}
                  >
                    {t('测试 {name}', { name: engine.name })}
                  </Button>
                </Group>
              </Stack>
            </Paper>
          ))}
          <Paper withBorder p="md">
            <Stack gap="sm">
              <Input
                label={t('真实测试查询')}
                value={query}
                maxLength={2000}
                disabled={busy}
                onChange={(event) => setQuery(event.currentTarget.value)}
              />
              <Button
                disabled={busy || !current.default_id || !query.trim()}
                loading={busy}
                onClick={() => void probe()}
              >
                {t('执行真实检索')}
              </Button>
            </Stack>
          </Paper>
        </>
      )}
      {result && (
        <section aria-label={t('真实搜索结果')}>
          {result.warnings?.map((warning) => (
            <Alert color="yellow" key={warning}>
              {warning}
            </Alert>
          ))}
          <Text role="status">
            {result.engine} · {result.latency_ms} ms ·{' '}
            {t('{count} 条真实摘要', { count: result.hits.length })}
          </Text>
          <Text size="xs" c="dimmed">
            {t('以下为搜索引擎返回的摘要，尚未逐一抓取或核验网页正文。')}
          </Text>
          {result.hits.map((hit) => (
            <Paper key={hit.id} withBorder p="md">
              <a href={hit.url} target="_blank" rel="noopener noreferrer">
                {hit.title}
              </a>
              <Text size="xs">{hit.url}</Text>
              <Text size="sm">{hit.snippet}</Text>
            </Paper>
          ))}
        </section>
      )}
      <Modal
        opened={!!draft}
        onClose={() => {
          if (!busy) {
            setDraft(null);
          }
        }}
        title={
          draft && current?.engines.some((engine) => engine.id === draft.id)
            ? t('编辑搜索引擎')
            : t('添加搜索引擎')
        }
      >
        {draft && (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void perform(async () => {
                const engines = current!.engines.some((engine) => engine.id === draft.id)
                  ? current!.engines.map((engine) => (engine.id === draft.id ? draft : engine))
                  : [...current!.engines, draft];
                await save(engines);
                setDraft(null);
              });
            }}
          >
            <Stack gap="md">
              <Input
                label={t('引擎名称')}
                required
                maxLength={100}
                disabled={busy}
                value={draft.name}
                onChange={(event) => setDraft({ ...draft, name: event.currentTarget.value })}
              />
              <label>
                {t('引擎类型')}{' '}
                <select
                  aria-label={t('引擎类型')}
                  value={draft.provider}
                  disabled={busy}
                  onChange={(event) => {
                    const provider = event.currentTarget.value as Engine['provider'];
                    setDraft({
                      ...draft,
                      provider,
                      endpoint: endpoints[provider],
                      api_key: undefined,
                      has_api_key: false,
                    });
                  }}
                >
                  <option value="searxng">SearXNG</option>
                  <option value="brave">Brave Search</option>
                  <option value="tavily">Tavily</option>
                </select>
              </label>
              <Input
                label={t('搜索接口地址')}
                required
                value={draft.endpoint}
                disabled={busy || draft.provider !== 'searxng'}
                onChange={(event) => setDraft({ ...draft, endpoint: event.currentTarget.value })}
              />
              {draft.provider !== 'searxng' && (
                <Input
                  label={t('搜索 API 密钥')}
                  type="password"
                  autoComplete="off"
                  description={
                    draft.has_api_key
                      ? t('留空保留已保存密钥')
                      : t('密钥仅提交给本应用后端加密保存')
                  }
                  value={draft.api_key ?? ''}
                  required={!draft.has_api_key}
                  disabled={busy}
                  onChange={(event) => setDraft({ ...draft, api_key: event.currentTarget.value })}
                />
              )}
              <MultiSelect
                label={t('允许使用的成员')}
                searchable
                value={draft.recipients}
                disabled={busy}
                onChange={(recipients) => setDraft({ ...draft, recipients })}
                data={(members.data ?? [])
                  .filter((member) => member.role !== 'admin')
                  .map((member) => ({
                    value: member.id,
                    label: `${member.name || member.username} · @${member.username}`,
                  }))}
              />
              {error && <Alert color="red">{error}</Alert>}
              <Button type="submit" loading={busy}>
                {t('保存搜索引擎')}
              </Button>
            </Stack>
          </form>
        )}
      </Modal>
    </Stack>
  );
}
