import { useState } from 'react';
import { act, fireEvent, screen } from '@testing-library/react';
import { PlatformProvider } from '@/components/platform/PlatformProvider';
import { StatusSettings } from '@/components/platform/StatusSettings';
import { parsePlatformState, STORAGE_KEY } from '@/lib/platform';
import { createPreviewState } from '@/lib/preview-data';
import { render } from '@/tests/helpers';
import { createTestLocks } from '@/tests/helpers/locks';

function Editor() {
  const [opened, setOpened] = useState(true);
  return (
    <PlatformProvider>
      <button type="button" onClick={() => setOpened(true)}>
        打开状态
      </button>
      {opened && <StatusSettings onClose={() => setOpened(false)} />}
    </PlatformProvider>
  );
}

describe('Custom account status', () => {
  const originalLocks = Object.getOwnPropertyDescriptor(navigator, 'locks');
  beforeEach(() => {
    localStorage.clear();
    Object.defineProperty(navigator, 'locks', { configurable: true, value: createTestLocks() });
  });
  afterEach(() => {
    jest.restoreAllMocks();
    if (originalLocks) {
      Object.defineProperty(navigator, 'locks', originalLocks);
    } else {
      Reflect.deleteProperty(navigator, 'locks');
    }
  });

  it('saves a custom message and availability together, restores both, and allows clearing just the message', async () => {
    render(<Editor />);
    fireEvent.change(screen.getByRole('textbox', { name: '自定义状态' }), {
      target: { value: '  🎧 专注中，稍后回复  ' },
    });
    fireEvent.click(screen.getByRole('radio', { name: '勿扰' }));
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '保存' }));
    });
    expect(parsePlatformState(localStorage.getItem(STORAGE_KEY)!).profile).toMatchObject({
      status: '勿扰',
      statusMessage: '🎧 专注中，稍后回复',
    });
    fireEvent.click(screen.getByRole('button', { name: '打开状态' }));
    expect(screen.getByRole('textbox', { name: '自定义状态' })).toHaveValue('🎧 专注中，稍后回复');
    expect(screen.getByRole('radio', { name: '勿扰' })).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: '清空状态文案' }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '保存' }));
    });
    expect(parsePlatformState(localStorage.getItem(STORAGE_KEY)!).profile).toMatchObject({
      status: '勿扰',
      statusMessage: '',
    });
  });

  it('keeps the editor open while waiting for a lock and after a failed commit', async () => {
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
    const close = jest.fn();
    render(
      <PlatformProvider>
        <StatusSettings onClose={close} />
      </PlatformProvider>
    );
    fireEvent.change(screen.getByRole('textbox', { name: '自定义状态' }), {
      target: { value: 'Keep this draft' },
    });
    jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Storage full', 'QuotaExceededError');
    });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    expect(close).not.toHaveBeenCalled();
    await act(async () => {
      release();
      await held;
    });
    expect(close).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox', { name: '自定义状态' })).toHaveValue('Keep this draft');
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it('discards text and availability changes when cancelled', () => {
    render(<Editor />);
    fireEvent.change(screen.getByRole('textbox', { name: '自定义状态' }), {
      target: { value: '会议中' },
    });
    fireEvent.click(screen.getByRole('radio', { name: '忙碌' }));
    fireEvent.click(screen.getByRole('button', { name: '取消' }));
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '打开状态' }));
    expect(screen.getByRole('textbox', { name: '自定义状态' })).toHaveValue('');
    expect(screen.getByRole('radio', { name: '在线' })).toBeChecked();
  });

  it('reads existing profiles without resetting their saved presence or other fields', () => {
    const original = createPreviewState();
    const { statusMessage: _message, ...profile } = original.profile;
    const restored = parsePlatformState(
      JSON.stringify({ ...original, profile: { ...profile, status: '离开' } })
    );
    expect(restored.profile).toEqual({ ...profile, status: '离开', statusMessage: '' });
  });
});
