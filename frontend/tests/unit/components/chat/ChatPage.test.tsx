import { useRouter } from 'next/navigation';
import { act, fireEvent, screen } from '@testing-library/react';
import { ChatPage } from '@/components/chat/ChatPage';
import { PlatformProvider } from '@/components/platform/PlatformProvider';
import { parsePlatformState, STORAGE_KEY } from '@/lib/platform';
import { createPreviewState } from '@/lib/preview-data';
import { render } from '@/tests/helpers';
import { createTestLocks } from '@/tests/helpers/locks';

jest.mock('next/navigation', () => ({ useRouter: jest.fn() }));
jest.mock('@/components/chat/TemporaryChatsProvider', () => ({
  useTemporaryDiscussion: () => ({ attachDraftDiscussion: jest.fn() }),
}));
jest.mock('@/components/chat/TemporaryChat', () => ({ TemporaryChat: () => null }));
// Exercise the real send callback without depending on the composer's visual layout.
jest.mock('@/components/chat/ChatComposer', () => ({
  ChatComposer: ({
    input,
    onDraftChange,
    onSend,
  }: {
    input: string;
    onDraftChange: (value: string, references: []) => void;
    onSend: () => Promise<void>;
  }) => (
    <>
      <input
        aria-label="Draft"
        value={input}
        onChange={(event) => onDraftChange(event.target.value, [])}
      />
      <button type="button" onClick={onSend}>
        Send
      </button>
    </>
  ),
}));

describe('Chat commit ordering', () => {
  const originalLocks = Object.getOwnPropertyDescriptor(navigator, 'locks');
  const push = jest.fn();
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    push.mockClear();
    jest.mocked(useRouter).mockReturnValue({ push } as unknown as ReturnType<typeof useRouter>);
    localStorage.setItem(STORAGE_KEY, JSON.stringify(createPreviewState()));
  });
  afterEach(() => {
    jest.restoreAllMocks();
    if (originalLocks) {
      Object.defineProperty(navigator, 'locks', originalLocks);
    } else {
      Reflect.deleteProperty(navigator, 'locks');
    }
  });

  it('keeps the draft and route until the lock commits, then clears and navigates', async () => {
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
    render(
      <PlatformProvider>
        <ChatPage />
      </PlatformProvider>
    );
    fireEvent.change(screen.getByRole('textbox', { name: 'Draft' }), {
      target: { value: 'Keep my message' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(push).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox', { name: 'Draft' })).toHaveValue('Keep my message');
    await act(async () => {
      release();
      await held;
    });
    expect(push).toHaveBeenCalledWith(expect.stringMatching(/^\/chat\//));
    expect(screen.getByRole('textbox', { name: 'Draft' })).toHaveValue('');
    const saved = parsePlatformState(localStorage.getItem(STORAGE_KEY)!);
    expect(saved.chats[0].messages[0].content).toBe('Keep my message');
  });

  it('retains the draft and route after a failed storage commit', async () => {
    Object.defineProperty(navigator, 'locks', { configurable: true, value: createTestLocks() });
    render(
      <PlatformProvider>
        <ChatPage />
      </PlatformProvider>
    );
    fireEvent.change(screen.getByRole('textbox', { name: 'Draft' }), {
      target: { value: 'Retry this message' },
    });
    const original = localStorage.getItem(STORAGE_KEY);
    jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Storage full', 'QuotaExceededError');
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    });
    expect(push).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox', { name: 'Draft' })).toHaveValue('Retry this message');
    expect(localStorage.getItem(STORAGE_KEY)).toBe(original);
    expect(JSON.parse(sessionStorage.getItem('nex-chat-draft:new')!).input).toBe(
      'Retry this message'
    );
  });
});
