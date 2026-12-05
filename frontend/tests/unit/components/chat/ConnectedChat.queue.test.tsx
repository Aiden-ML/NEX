import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { ConnectedChat } from '@/components/chat/ConnectedChat';
import { useBackend } from '@/components/platform/BackendProvider';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { backendApi, type BackendSession } from '@/lib/backend';
import { createPreviewState } from '@/lib/preview-data';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('next/navigation', () => ({ useRouter: () => ({ replace: jest.fn() }) }));
jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));
jest.mock('@/lib/use-backend-query', () => ({
  useBackendQuery: (path: string) => ({
    data: path.endsWith('/selection') ? { selected_id: 'model', models: [] } : [],
    loading: false,
    reload: jest.fn(),
  }),
}));
jest.mock('@/lib/use-workspace-list', () => ({
  useWorkspaceList: () => ({ items: [], error: '', loading: false, setItems: jest.fn() }),
}));
jest.mock('@/components/chat/ChatComposer', () => ({
  ChatComposer: ({
    input,
    onDraftChange,
    onSend,
  }: {
    input: string;
    onDraftChange: (text: string, refs: []) => void;
    onSend: () => void;
  }) => (
    <>
      <textarea
        aria-label="Queue draft"
        value={input}
        onChange={(event) => onDraftChange(event.target.value, [])}
      />
      <button type="button" onClick={onSend}>
        Submit queue
      </button>
    </>
  ),
}));

const result = (id: string) => ({ id, status: 'succeeded', result: null });
describe('connected conversation queue', () => {
  const post = jest.fn();
  let finish: (value: unknown) => void;
  beforeEach(() => {
    jest.clearAllMocks();
    jest.mocked(useBackend).mockReturnValue({
      api: { ...backendApi, post },
      session: { agent_available: true } as BackendSession,
      signOut: jest.fn(),
    });
    jest
      .mocked(usePlatform)
      .mockReturnValue({ state: createPreviewState(), storageError: false, update: jest.fn() });
    post.mockImplementation((_path, payload) =>
      payload.message === 'first'
        ? new Promise((resolve) => {
            finish = resolve;
          })
        : Promise.resolve(result('second'))
    );
  });
  function send(text: string) {
    fireEvent.change(screen.getByRole('textbox', { name: 'Queue draft' }), {
      target: { value: text },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Submit queue' }));
  }
  it.each(['zh-CN', 'en'])(
    'holds queued messages and translates queue feedback in %s',
    async (language) => {
      render(
        <UiLanguageProvider language={language}>
          <ConnectedChat chatId="fixture" />
        </UiLanguageProvider>
      );
      send('first');
      await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
      send('second');
      expect(post).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('status')).toHaveTextContent(
        language === 'en' ? '1 messages queued' : '等待发送 1 条'
      );
      await act(async () => {
        finish(result('first'));
      });
      await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
      expect(post.mock.calls.map(([, payload]) => payload.message)).toEqual(['first', 'second']);
    }
  );
  it('requests a stop in immediate mode and waits for both stop acknowledgement and the old response before sending', async () => {
    const state = createPreviewState();
    state.preferences.messageQueueMode = 'immediate';
    jest.mocked(usePlatform).mockReturnValue({ state, storageError: false, update: jest.fn() });
    let acknowledge: (value: unknown) => void = () => {};
    post.mockImplementation((path, payload) =>
      path.endsWith('/stop')
        ? new Promise((resolve) => {
            acknowledge = resolve;
          })
        : payload.message === 'first'
          ? new Promise((resolve) => {
              finish = resolve;
            })
          : Promise.resolve(result('second'))
    );
    render(<ConnectedChat chatId="fixture" />);
    send('first');
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    send('second');
    expect(post.mock.calls[1][0]).toBe('/v1/workspace/chats/fixture/stop');
    await act(async () => {
      finish({ ...result('first'), status: 'interrupted' });
    });
    expect(post).toHaveBeenCalledTimes(2);
    await act(async () => {
      acknowledge({ requested: true });
    });
    await waitFor(() => expect(post).toHaveBeenCalledTimes(3));
    expect(post.mock.calls[2][1].message).toBe('second');
  });
});
