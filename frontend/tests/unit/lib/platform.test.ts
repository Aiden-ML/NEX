import { pageTabKey, rememberTabPath } from '@/lib/page-tabs';
import {
  availableChatModels,
  canOpenAdmin,
  parsePlatformState,
  removeGroup,
  reviewRequest,
} from '@/lib/platform';
import { createPreviewState } from '@/lib/preview-data';

it('updates the built-in welcome title in an existing preview', () => {
  const state = createPreviewState();
  const welcomeNotice = state.notices[0];
  welcomeNotice.title = '欢迎使用 NEX 工作平台';
  state.notices.push({ ...welcomeNotice, id: 'custom-notice' });

  const restored = parsePlatformState(JSON.stringify(state));

  expect(restored.notices.map((notice) => notice.title)).toEqual([
    '欢迎使用 NEX 工作平台',
    '欢迎使用 NEX 工作平台',
  ]);
});
import { normalizeSearchEngine, updateWebSearch } from '@/lib/web-search-settings';

describe('Web search settings', () => {
  const engine = {
    id: 'local-search',
    name: ' SearXNG ',
    provider: 'searxng' as const,
    endpoint: 'http://127.0.0.1:8888/search',
    credentialEnv: '',
    enabled: true,
  };

  it('keeps old snapshots readable and strips undeclared secrets from engine records', () => {
    const { webSearch: _configuration, ...legacy } = createPreviewState();
    expect(parsePlatformState(JSON.stringify(legacy)).webSearch).toEqual({
      engines: [],
      defaultId: null,
    });
    const original = {
      ...legacy,
      webSearch: { engines: [{ ...engine, apiKey: 'test-value' }], defaultId: engine.id },
    };
    expect(parsePlatformState(JSON.stringify(original)).webSearch.engines[0]).not.toHaveProperty(
      'apiKey'
    );
    expect(normalizeSearchEngine(engine).name).toBe('SearXNG');
    expect(() =>
      normalizeSearchEngine({ ...engine, endpoint: 'https://example.com/search?key=test-value' })
    ).toThrow();
  });

  it('switches away from a disabled default and restricts edits to the administrator', () => {
    const original = createPreviewState();
    const secondary = { ...engine, id: 'secondary' };
    const configured = updateWebSearch(original, () => ({
      engines: [engine, secondary],
      defaultId: engine.id,
    }));
    const disabled = updateWebSearch(configured, (current) => ({
      ...current,
      engines: [{ ...engine, enabled: false }, secondary],
    }));
    expect(disabled.webSearch.defaultId).toBe('secondary');
    expect(
      updateWebSearch(disabled, (current) => ({ ...current, engines: [] })).webSearch.defaultId
    ).toBeNull();
    expect(() =>
      updateWebSearch(
        { ...configured, profile: { ...configured.profile, role: 'member' } },
        (current) => current
      )
    ).toThrow('仅管理员');
  });
});

describe('Platform navigation tabs', () => {
  it('keeps only home and conversation tabs while ignoring feature module routes', () => {
    const paths = [
      '/chat/chat-research',
      '/settings/general',
      '/workspace/knowledge',
      '/settings/admin/users',
      '/tasks',
      '/data-center',
      '/evaluations',
    ].reduce(rememberTabPath, [] as string[]);
    expect(rememberTabPath(paths, '/workspace/tools')).toEqual(['/', '/chat/chat-research']);
    expect(pageTabKey('/tasks/dashboard')).toBe('');
    expect(pageTabKey('/chat/chat-research')).not.toBe(pageTabKey('/chat/chat-notes'));
  });
});

describe('Local preview boundaries', () => {
  it('keeps Subagents out of LLM choices and respects the existing cloud preview restriction', () => {
    const state = createPreviewState();
    state.services.push(
      { ...state.services[0], id: 'personal-cloud', kind: 'cloud', model: 'cloud-llm' },
      { ...state.services[0], id: 'unconfigured-model', model: ' ' }
    );
    expect(availableChatModels(state).map((item) => item.id)).toEqual([
      'service-company',
      'personal-cloud',
    ]);
    state.profile.role = 'member';
    expect(availableChatModels(state).map((item) => item.id)).toEqual(['service-company']);
  });

  it('preserves the model connection and exact model ID with a conversation and message', () => {
    const state = createPreviewState();
    state.preferences.modelConnectionId = 'service-company';
    state.chats[0].modelConnectionId = 'service-company';
    state.chats[0].messages[0].model = { connectionId: 'service-company', id: 'Qwen3-32B' };
    const restored = parsePlatformState(JSON.stringify(state));
    expect(restored.preferences.modelConnectionId).toBe('service-company');
    expect(restored.chats[0].modelConnectionId).toBe('service-company');
    expect(restored.chats[0].messages[0].model).toEqual({
      connectionId: 'service-company',
      id: 'Qwen3-32B',
    });
  });

  it('migrates existing snapshots without losing chats or requiring a reset', () => {
    const original = createPreviewState();
    const { personalFiles: _files, ...legacy } = original;
    const migrated = parsePlatformState(JSON.stringify(legacy));
    expect(migrated.personalFiles).toEqual([]);
    expect(migrated.chats).toEqual(original.chats);
  });

  it('deletes only the requested group and its chats when explicitly requested', () => {
    const original = createPreviewState();
    const result = removeGroup(original, 'g-product', true);
    expect(result.chats.some((chat) => chat.groupId === 'g-product')).toBe(false);
    expect(result.chats).toEqual(original.chats.filter((chat) => chat.groupId !== 'g-product'));
    expect(original.groups.some((group) => group.id === 'g-product')).toBe(true);
  });

  it('preserves conversations when their group is removed, without mutating the original', () => {
    const original = createPreviewState();
    const result = removeGroup(original, 'g-product');
    expect(result.groups.some((group) => group.id === 'g-product')).toBe(false);
    expect(result.chats).toHaveLength(original.chats.length);
    expect(result.chats.find((chat) => chat.id === 'chat-research')?.groupId).toBeNull();
    expect(original.chats.find((chat) => chat.id === 'chat-research')?.groupId).toBe('g-product');
  });

  it('limits administrative navigation to the admin preview role', () => {
    expect(canOpenAdmin('member')).toBe(false);
    expect(canOpenAdmin('admin')).toBe(true);
  });

  it('rejects corrupt or incompatible browser snapshots', () => {
    expect(() => parsePlatformState('not-json')).toThrow();
    expect(() =>
      parsePlatformState(JSON.stringify({ ...createPreviewState(), version: 2 }))
    ).toThrow();
    expect(() =>
      parsePlatformState(JSON.stringify({ ...createPreviewState(), resources: [{}] }))
    ).toThrow();
  });

  it('strips undeclared credential fields from persisted service records', () => {
    const original = createPreviewState();
    const result = parsePlatformState(
      JSON.stringify({
        ...original,
        services: original.services.map((service) => ({
          ...service,
          apiKey: 'disposable-test-value',
          password: 'disposable-test-value',
        })),
      })
    );
    expect(Object.hasOwn(result.services[0], 'apiKey')).toBe(false);
    expect(Object.hasOwn(result.services[0], 'password')).toBe(false);
  });
});

describe('Permission review preview', () => {
  const request = createPreviewState().requests[0];

  it('requires a real subset and an explanation for partial approval', () => {
    expect(() => reviewRequest(request, 'partial', [], '理由')).toThrow();
    expect(() => reviewRequest(request, 'partial', request.capabilities, '理由')).toThrow();
    expect(() => reviewRequest(request, 'partial', ['企业数据库'], '')).toThrow();
    expect(() => reviewRequest(request, 'partial', ['云端模型'], '理由')).toThrow();
    const result = reviewRequest(request, 'partial', ['企业数据库'], '仅允许月度汇总视图');
    expect(result.granted).toEqual(['企业数据库']);
    expect(result.status).toBe('partial');
    expect(request.status).toBe('pending');
  });

  it('clears grants when rejected and grants exactly the request when approved', () => {
    expect(() => reviewRequest(request, 'rejected', [], ' ')).toThrow();
    expect(reviewRequest(request, 'rejected', request.capabilities, '请补充用途').granted).toEqual(
      []
    );
    expect(reviewRequest(request, 'approved', [], '').granted).toEqual(request.capabilities);
  });
});
