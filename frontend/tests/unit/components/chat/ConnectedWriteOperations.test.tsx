import { fireEvent, screen, waitFor } from '@testing-library/react';
import { ConnectedWriteOperations } from '@/components/chat/ConnectedWriteOperations';
import { useBackend } from '@/components/platform/BackendProvider';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { backendApi } from '@/lib/backend';
import { createPreviewState } from '@/lib/preview-data';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));
const mockReload = jest.fn();
jest.mock('@/lib/use-backend-query', () => ({
  useBackendQuery: () => ({
    data: [
      {
        id: 'operation_fixture',
        kind: 'personal_text',
        status: 'pending',
        arguments: { name: 'review.md', content: '<img src=x onerror=alert(1)>actual text' },
        result: null,
        error: null,
      },
    ],
    reload: mockReload,
  }),
}));

describe('explicit write review', () => {
  const post = jest.fn();
  const resolved = jest.fn();
  beforeEach(() => {
    jest.clearAllMocks();
    jest
      .mocked(useBackend)
      .mockReturnValue({ api: { ...backendApi, post }, session: null, signOut: jest.fn() });
    jest
      .mocked(usePlatform)
      .mockReturnValue({ state: createPreviewState(), storageError: false, update: jest.fn() });
  });
  it('shows the exact content as text and submits only an explicit decision', async () => {
    post.mockResolvedValue({ id: 'operation_fixture', status: 'succeeded' });
    const { container } = render(
      <ConnectedWriteOperations
        chatId="owned-chat"
        version="turn:partial"
        busy={false}
        onResolved={resolved}
      />
    );
    expect(post).not.toHaveBeenCalled();
    expect(screen.getByText('<img src=x onerror=alert(1)>actual text')).toBeInTheDocument();
    expect(container.querySelector('img')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '确认执行' }));
    await waitFor(() => expect(resolved).toHaveBeenCalledWith('operation_fixture'));
    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith(
      '/v1/workspace/chats/owned-chat/operations/operation_fixture/decision',
      { approve: true }
    );
  });
  it('rejects without editing payloads and does not resume on a failed HTTP request', async () => {
    post.mockRejectedValue(new Error('Decision unavailable'));
    render(
      <ConnectedWriteOperations
        chatId="owned-chat"
        version="turn:partial"
        busy={false}
        onResolved={resolved}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: '拒绝' }));
    expect(await screen.findByText('操作回执读取失败')).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith(
      '/v1/workspace/chats/owned-chat/operations/operation_fixture/decision',
      { approve: false }
    );
    expect(resolved).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole('button', { name: '确认执行' })).toBeEnabled());
  });
});
