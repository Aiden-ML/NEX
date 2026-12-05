import { parsePlatformState, STORAGE_KEY } from '@/lib/platform';
import { commitPlatformState } from '@/lib/platform-storage';
import { createPreviewState } from '@/lib/preview-data';
import { createTestLocks } from '@/tests/helpers/locks';

describe('Locked platform commits', () => {
  const originalLocks = Object.getOwnPropertyDescriptor(navigator, 'locks');
  let locks: ReturnType<typeof createTestLocks>;
  let original: string;

  beforeEach(() => {
    locks = createTestLocks();
    Object.defineProperty(navigator, 'locks', { configurable: true, value: locks });
    original = JSON.stringify(createPreviewState());
    localStorage.setItem(STORAGE_KEY, original);
  });
  afterEach(() => {
    jest.restoreAllMocks();
    localStorage.clear();
    if (originalLocks) {
      Object.defineProperty(navigator, 'locks', originalLocks);
    } else {
      Reflect.deleteProperty(navigator, 'locks');
    }
  });

  it('reads only after acquiring the lock and preserves both queued writers', async () => {
    let release!: () => void;
    const held = locks.request(
      STORAGE_KEY,
      { mode: 'exclusive' },
      () =>
        new Promise<void>((resolve) => {
          release = resolve;
        })
    );
    // Let the external holder acquire its lock before queuing the two writers.
    await Promise.resolve();
    const read = jest.spyOn(Storage.prototype, 'getItem');
    const first = commitPlatformState((state) => ({
      ...state,
      chats: [
        ...state.chats,
        { id: 'concurrent-chat', name: 'Concurrent', groupId: null, messages: [] },
      ],
    }));
    const second = commitPlatformState((state) => ({
      ...state,
      preferences: { ...state.preferences, prompt: 'Concurrent preference' },
    }));
    expect(read).not.toHaveBeenCalled();
    expect(locks.request).toHaveBeenCalledTimes(3);
    expect(locks.request).toHaveBeenLastCalledWith(
      STORAGE_KEY,
      { mode: 'exclusive' },
      expect.any(Function)
    );
    release();
    await Promise.all([held, first, second]);
    const saved = parsePlatformState(localStorage.getItem(STORAGE_KEY)!);
    expect(saved.chats.map((chat) => chat.id)).toEqual([
      ...JSON.parse(original).chats.map((chat: { id: string }) => chat.id),
      'concurrent-chat',
    ]);
    expect(saved.preferences.prompt).toBe('Concurrent preference');
  });

  it('preserves the snapshot on quota failure and releases the queue for the next writer', async () => {
    jest.spyOn(Storage.prototype, 'setItem').mockImplementationOnce(() => {
      throw new DOMException('Storage full', 'QuotaExceededError');
    });
    await expect(
      commitPlatformState((state) => ({
        ...state,
        preferences: { ...state.preferences, prompt: 'Failed' },
      }))
    ).rejects.toThrow('Storage full');
    expect(localStorage.getItem(STORAGE_KEY)).toBe(original);
    await commitPlatformState((state) => ({
      ...state,
      preferences: { ...state.preferences, prompt: 'Recovered' },
    }));
    expect(parsePlatformState(localStorage.getItem(STORAGE_KEY)!).preferences.prompt).toBe(
      'Recovered'
    );
  });

  it('preserves corrupt snapshots and rejects mutations that fail validation', async () => {
    localStorage.setItem(STORAGE_KEY, '{corrupt');
    const mutator = jest.fn((state) => state);
    await expect(commitPlatformState(mutator)).rejects.toThrow();
    expect(mutator).not.toHaveBeenCalled();
    expect(localStorage.getItem(STORAGE_KEY)).toBe('{corrupt');
    localStorage.setItem(STORAGE_KEY, original);
    await expect(
      commitPlatformState((state) => ({ ...state, version: 2 }) as never)
    ).rejects.toThrow();
    expect(localStorage.getItem(STORAGE_KEY)).toBe(original);
  });

  it('rejects unsupported or failed locks without reading, mutating or writing', async () => {
    const read = jest.spyOn(Storage.prototype, 'getItem');
    const write = jest.spyOn(Storage.prototype, 'setItem');
    const mutator = jest.fn((state) => state);
    Object.defineProperty(navigator, 'locks', { configurable: true, value: undefined });
    await expect(commitPlatformState(mutator)).rejects.toThrow('Web Locks');
    Object.defineProperty(navigator, 'locks', {
      configurable: true,
      value: {
        request: jest.fn().mockRejectedValue(new Error('Lock denied')),
      },
    });
    await expect(commitPlatformState(mutator)).rejects.toThrow('Lock denied');
    expect(read).not.toHaveBeenCalled();
    expect(write).not.toHaveBeenCalled();
    expect(mutator).not.toHaveBeenCalled();
  });
});
