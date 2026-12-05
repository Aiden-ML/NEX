import { fireEvent, screen, waitFor } from '@testing-library/react';
import { ConnectedChat } from '@/components/chat/ConnectedChat';
import { useBackend } from '@/components/platform/BackendProvider';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { backendApi, type BackendSession } from '@/lib/backend';
import { createPreviewState } from '@/lib/preview-data';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

const mockNavigate = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ replace: mockNavigate }) }));
jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));
jest.mock('@/lib/use-backend-query', () => ({
  useBackendQuery: (path: string) => ({
    data: path.endsWith('/selection') ? { selected_id: 'model', models: [] } : null,
    loading: false,
    reload: jest.fn(),
  }),
}));
jest.mock('@/lib/use-workspace-list', () => ({
  useWorkspaceList: (_api: unknown, path: string) => ({
    items: path.endsWith('/turns')
      ? [{ id: 'selected-reply', message: 'Original question', status: 'succeeded', result: null }]
      : [],
    error: '',
    loading: false,
    setItems: jest.fn(),
  }),
}));
jest.mock('@/components/chat/ChatComposer', () => ({ ChatComposer: () => <div>Composer</div> }));

describe('server conversation branches', () => {
  const post = jest.fn();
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
  });
  it.each(['zh-CN', 'en'])(
    'keeps completed status and persisted branch identity in %s',
    async (language) => {
      post.mockResolvedValue({ id: 'server-branch', payload: { title: 'Branch' } });
      render(
        <UiLanguageProvider language={language}>
          <ConnectedChat chatId="original-chat" />
        </UiLanguageProvider>
      );
      expect(
        screen.getByText(language === 'en' ? 'NEX · Completed' : 'NEX · 已完成')
      ).toBeVisible();
      fireEvent.click(
        screen.getByRole('button', {
          name: language === 'en' ? 'Branch from this reply' : '从这条回复创建分支',
        })
      );
      await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/chat/server-branch'));
      expect(post).toHaveBeenCalledWith('/v1/workspace/chats/original-chat/branches', {
        through_run_id: 'selected-reply',
      });
    }
  );
  it('keeps the original conversation and exposes a failed server response for retry', async () => {
    post.mockRejectedValue(new Error('Branch unavailable'));
    render(<ConnectedChat chatId="original-chat" />);
    fireEvent.click(screen.getByRole('button', { name: '从这条回复创建分支' }));
    expect(await screen.findByText('分支创建失败')).toBeInTheDocument();
    expect(mockNavigate).not.toHaveBeenCalled();
    expect(screen.getByText('Original question')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '从这条回复创建分支' })).toBeEnabled()
    );
  });
});
