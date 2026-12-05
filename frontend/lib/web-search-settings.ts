import { canOpenAdmin, type PlatformState, type SearchEngine } from './platform';

export const searchProviders = {
  searxng: { label: 'SearXNG', endpoint: '', credentialEnv: '' },
  brave: {
    label: 'Brave Search',
    endpoint: 'https://api.search.brave.com/res/v1/web/search',
    credentialEnv: 'BRAVE_SEARCH_API_KEY',
  },
  tavily: {
    label: 'Tavily',
    endpoint: 'https://api.tavily.com/search',
    credentialEnv: 'TAVILY_API_KEY',
  },
} satisfies Record<
  SearchEngine['provider'],
  { label: string; endpoint: string; credentialEnv: string }
>;

/** Validate connection metadata before a draft reaches browser storage. */
export function normalizeSearchEngine(draft: SearchEngine): SearchEngine {
  const name = draft.name.trim();
  const credentialEnv = draft.credentialEnv.trim();
  if (!name) {
    throw new Error('请输入引擎名称。');
  }
  if (credentialEnv && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(credentialEnv)) {
    throw new Error('凭据字段请填写环境变量名称。');
  }
  let url: URL;
  try {
    url = new URL(draft.endpoint.trim());
  } catch {
    throw new Error('请输入有效的搜索接口地址。');
  }
  if (
    !['http:', 'https:'].includes(url.protocol) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash
  ) {
    throw new Error('接口地址请使用 HTTP 或 HTTPS，并省略凭据、查询参数和片段。');
  }
  return { ...draft, name, endpoint: url.href, credentialEnv };
}

/** Apply administrator edits to the latest snapshot and keep the default engine usable. */
export function updateWebSearch(
  state: PlatformState,
  change: (configuration: PlatformState['webSearch']) => PlatformState['webSearch']
): PlatformState {
  if (!canOpenAdmin(state.profile.role)) {
    throw new Error('仅管理员可配置联网搜索。');
  }
  const next = change(state.webSearch);
  const enabled = next.engines.filter((engine) => engine.enabled);
  return {
    ...state,
    webSearch: {
      ...next,
      defaultId: enabled.some((engine) => engine.id === next.defaultId)
        ? next.defaultId
        : (enabled[0]?.id ?? null),
    },
  };
}
