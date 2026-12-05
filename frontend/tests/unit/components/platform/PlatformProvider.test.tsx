import { act, renderHook } from '@testing-library/react';
import { PlatformProvider, usePlatform } from '@/components/platform/PlatformProvider';
import { notifications } from '@/lib/notifications';
import { parsePlatformState, STORAGE_KEY } from '@/lib/platform';
import { createPreviewState } from '@/lib/preview-data';
import { useUiText } from '@/lib/ui-text';
import { createTestLocks } from '@/tests/helpers/locks';

describe('Platform commit results', () => {
  const originalLocks = Object.getOwnPropertyDescriptor(navigator, 'locks');
  beforeEach(() => {
    localStorage.clear();
    jest.spyOn(notifications, 'show').mockReturnValue(0);
  });
  afterEach(() => {
    jest.restoreAllMocks();
    if (originalLocks) {
      Object.defineProperty(navigator, 'locks', originalLocks);
    } else {
      Reflect.deleteProperty(navigator, 'locks');
    }
  });

  it('returns success only after a queued commit and synchronizes independent providers', async () => {
    const locks = createTestLocks();
    Object.defineProperty(navigator, 'locks', { configurable: true, value: locks });
    let release!: () => void;
    const held = locks.request(
      STORAGE_KEY,
      { mode: 'exclusive' },
      () =>
        new Promise<void>((resolve) => {
          release = resolve;
        })
    );
    await Promise.resolve();
    const first = renderHook(usePlatform, { wrapper: PlatformProvider });
    const second = renderHook(usePlatform, { wrapper: PlatformProvider });
    const committed = jest.fn();
    const pending = first.result.current
      .update((state) => ({
        ...state,
        profile: { ...state.profile, bio: 'Saved after lock' },
      }))
      .then(committed);
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
    expect(committed).not.toHaveBeenCalled();
    await act(async () => {
      release();
      await Promise.all([held, pending]);
    });
    expect(committed).toHaveBeenCalledWith(true);
    expect(first.result.current.state.profile.bio).toBe('Saved after lock');
    expect(second.result.current.state.profile.bio).toBe('Saved after lock');
  });

  it('returns false and reports unsupported locks while leaving stored data readable', async () => {
    const original = JSON.stringify(createPreviewState());
    localStorage.setItem(STORAGE_KEY, original);
    Object.defineProperty(navigator, 'locks', { configurable: true, value: undefined });
    const hook = renderHook(usePlatform, { wrapper: PlatformProvider });
    const result = await hook.result.current.update((state) => ({
      ...state,
      profile: { ...state.profile, name: 'Unsaved' },
    }));
    expect(result).toBe(false);
    expect(localStorage.getItem(STORAGE_KEY)).toBe(original);
    expect(hook.result.current.state.profile.name).toBe(parsePlatformState(original).profile.name);
    expect(notifications.show).toHaveBeenCalledWith(
      expect.objectContaining({
        title: '未能保存',
        color: 'red',
        message: expect.stringContaining('Web Locks'),
      })
    );
  });

  it('updates translated copy and document language from the saved locale without changing profile content', async () => {
    Object.defineProperty(navigator, 'locks', { configurable: true, value: createTestLocks() });
    const hook = renderHook(() => ({ platform: usePlatform(), t: useUiText() }), {
      wrapper: PlatformProvider,
    });
    const profile = hook.result.current.platform.state.profile;
    expect(hook.result.current.t('账号')).toBe('账号');
    await act(async () => {
      await hook.result.current.platform.update((state) => ({
        ...state,
        preferences: { ...state.preferences, language: 'en' },
      }));
    });
    expect(hook.result.current.t('账号')).toBe('Account');
    expect(document.documentElement.lang).toBe('en');
    expect(hook.result.current.platform.state.profile).toEqual(profile);
    expect(
      hook.result.current.t('输入 {input} · 输出 {output}', { input: '{output}', output: 7 })
    ).toBe('Input {output} · Output 7');
    hook.unmount();
    const reloaded = renderHook(useUiText, { wrapper: PlatformProvider });
    expect(reloaded.result.current('保存资料')).toBe('Save profile');
  });
});
