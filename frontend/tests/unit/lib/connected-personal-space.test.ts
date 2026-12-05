import { backendApi } from '@/lib/backend';
import { commitConnectedState, type PersonalSpaceSnapshot } from '@/lib/connected-personal-space';
import { createPreviewState } from '@/lib/preview-data';
import { settingsFields } from '@/lib/user-settings';
import { createTestLocks } from '@/tests/helpers/locks';

describe('connected personal directory commits', () => {
  const key = 'isolated-personal-space-test';
  const originalLocks = Object.getOwnPropertyDescriptor(navigator, 'locks');
  const request = jest.fn();
  const api = { ...backendApi, request };
  const snapshot: PersonalSpaceSnapshot = {
    revision: 3,
    entries: [],
    quota_bytes: 1024,
    used_bytes: 0,
  };
  const folder = {
    id: 'folder',
    name: 'Server folder',
    kind: 'folder' as const,
    parentId: null,
    size: 0,
    type: '',
  };

  beforeEach(() => {
    localStorage.clear();
    jest.clearAllMocks();
    Object.defineProperty(navigator, 'locks', { configurable: true, value: createTestLocks() });
  });
  afterAll(() => {
    if (originalLocks) {
      Object.defineProperty(navigator, 'locks', originalLocks);
    } else {
      Reflect.deleteProperty(navigator, 'locks');
    }
  });

  it('uses the latest server revision and preserves legacy local files without publishing them', async () => {
    const legacy = createPreviewState();
    legacy.personalFiles = [{ ...folder, id: 'legacy', name: 'Local-only folder' }];
    localStorage.setItem(key, JSON.stringify(legacy));
    request
      .mockResolvedValueOnce(snapshot)
      .mockResolvedValueOnce({ ...snapshot, revision: 4, entries: [folder] });
    const result = await commitConnectedState(
      api,
      key,
      createPreviewState,
      (state) => ({ ...state, personalFiles: [...state.personalFiles, folder] }),
      new AbortController().signal
    );
    expect(result.revision).toBe(4);
    expect(JSON.parse(request.mock.calls[1][1].body)).toEqual({ revision: 3, entries: [folder] });
    expect(JSON.parse(localStorage.getItem(key)!).personalFiles).toEqual(legacy.personalFiles);
  });

  it('does not publish success or overwrite local preferences when the server rejects a stale write', async () => {
    const original = JSON.stringify(createPreviewState());
    localStorage.setItem(key, original);
    request.mockResolvedValueOnce(snapshot).mockRejectedValueOnce(new Error('conflict'));
    await expect(
      commitConnectedState(
        api,
        key,
        createPreviewState,
        (state) => ({ ...state, personalFiles: [folder] }),
        new AbortController().signal
      )
    ).rejects.toThrow('conflict');
    expect(localStorage.getItem(key)).toBe(original);
  });

  it('does not rewrite the directory when only a local preference changes', async () => {
    request.mockResolvedValueOnce(snapshot);
    await commitConnectedState(
      api,
      key,
      createPreviewState,
      (state) => ({ ...state, profile: { ...state.profile, bio: 'Preference' } }),
      new AbortController().signal
    );
    expect(request).toHaveBeenCalledTimes(1);
    expect(JSON.parse(localStorage.getItem(key)!).profile.bio).toBe('Preference');
  });

  it('aborts an old account after its directory read, before submitting a mutation', async () => {
    const controller = new AbortController();
    request.mockImplementationOnce(() => {
      controller.abort();
      return Promise.resolve(snapshot);
    });
    await expect(
      commitConnectedState(
        api,
        key,
        createPreviewState,
        (state) => ({ ...state, personalFiles: [folder] }),
        controller.signal
      )
    ).rejects.toThrow();
    expect(request).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem(key)).toBeNull();
  });

  it('preserves pending write revisions when server file keys arrive in a different order', async () => {
    request.mockResolvedValueOnce({
      ...snapshot,
      entries: [
        {
          storageId: 'agent-original',
          updatedAt: '2026-12-01T00:00:00Z',
          parentId: null,
          type: 'text/plain',
          size: 12,
          kind: 'file',
          name: 'Agent note.txt',
          id: 'agent-entry',
        },
      ],
    });
    await commitConnectedState(
      api,
      key,
      createPreviewState,
      (state) => ({ ...state, profile: { ...state.profile, bio: 'Unrelated setting' } }),
      new AbortController().signal
    );
    expect(request).toHaveBeenCalledTimes(1);
  });

  it('updates server settings against the latest revision without rewriting personal files', async () => {
    const current = createPreviewState();
    current.profile.name = 'Server profile';
    const settings = { revision: 7, username: 'alice', ...settingsFields(current) };
    request
      .mockResolvedValueOnce(snapshot)
      .mockResolvedValueOnce(settings)
      .mockImplementationOnce(async (_path, options) => ({
        ...JSON.parse(options.body),
        revision: 8,
        username: 'alice',
      }));
    const result = await commitConnectedState(
      api,
      key,
      createPreviewState,
      (state) => ({
        ...state,
        profile: { ...state.profile, bio: 'Saved1130' },
      }),
      new AbortController().signal,
      true
    );
    expect(request).toHaveBeenCalledTimes(3);
    const [path, options] = request.mock.calls[2];
    expect(path).toBe('/v1/workspace/settings');
    expect(JSON.parse(options.body)).toMatchObject({
      revision: 7,
      profile: { name: 'Server profile', bio: 'Saved1130' },
    });
    expect(result.settings?.revision).toBe(8);
    expect(JSON.parse(localStorage.getItem(key)!).profile.bio).toBe('Saved1130');
  });

  it('keeps the saved local snapshot when a settings revision conflict rejects the write', async () => {
    const original = JSON.stringify(createPreviewState());
    localStorage.setItem(key, original);
    request
      .mockResolvedValueOnce(snapshot)
      .mockResolvedValueOnce({
        revision: 3,
        username: 'alice',
        ...settingsFields(createPreviewState()),
      })
      .mockRejectedValueOnce(new Error('Settings conflict'));
    await expect(
      commitConnectedState(
        api,
        key,
        createPreviewState,
        (state) => ({
          ...state,
          preferences: { ...state.preferences, language: 'en' },
        }),
        new AbortController().signal,
        true
      )
    ).rejects.toThrow('Settings conflict');
    expect(localStorage.getItem(key)).toBe(original);
    expect(request).toHaveBeenCalledTimes(3);
  });
});
