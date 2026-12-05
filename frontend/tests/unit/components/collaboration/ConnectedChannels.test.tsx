import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { ConnectedChannels } from '@/components/collaboration/ConnectedChannels';
import { useBackend } from '@/components/platform/BackendProvider';
import { SidebarSlotProvider, useSidebarSlot } from '@/components/platform/SidebarSlot';
import { backendApi, type BackendSession } from '@/lib/backend';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

function SidebarHost() {
  const slot = useSidebarSlot();
  return <div ref={slot?.setHost} />;
}

describe('persisted conversations', () => {
  const post = jest.fn();
  const request = jest.fn();
  const download = jest.fn();
  let status = 'pending';
  beforeEach(() => {
    jest.clearAllMocks();
    status = 'pending';
    request.mockImplementation(async (path: string) => {
      if (path.endsWith('/members')) {
        return [
          { id: 'alice', username: 'Alice', role: 'member' },
          { id: 'bob', username: 'Bob', role: 'admin' },
        ];
      }
      if (path.endsWith('/channels')) {
        return [
          {
            id: 'channel',
            name: 'Bob',
            kind: 'direct',
            status,
            creator_id: 'alice',
            recipient_id: 'bob',
            members: ['alice', 'bob'],
            created_at: 1,
          },
        ];
      }
      return { items: [], before: null };
    });
    jest.mocked(useBackend).mockReturnValue({
      api: { ...backendApi, post, request, download },
      session: { user_id: 'alice', role: 'member' } as BackendSession,
      signOut: jest.fn(),
    });
  });
  async function select() {
    render(
      <SidebarSlotProvider>
        <SidebarHost />
        <ConnectedChannels />
      </SidebarSlotProvider>
    );
    const target = await screen.findByText('Bob');
    await act(async () => {
      fireEvent.click(target);
    });
  }
  it('does not show a composer or accept control before the recipient consents', async () => {
    await select();
    expect(await screen.findByText('私聊申请已发送，等待对方同意。')).toBeVisible();
    expect(screen.queryByRole('textbox', { name: '频道消息' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '同意私聊' })).not.toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });
  it('preserves unsent text and does not invent a message after a server rejection', async () => {
    status = 'active';
    post.mockRejectedValue(new Error('offline'));
    await select();
    const input = await screen.findByRole('textbox', { name: '频道消息' });
    fireEvent.change(input, { target: { value: 'Unsent fixture' } });
    fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
    await waitFor(() => expect(screen.getByText('操作未完成')).toBeVisible());
    expect(input).toHaveValue('Unsent fixture');
    expect(screen.queryByText('Unsent fixture', { selector: 'p' })).not.toBeInTheDocument();
    expect(post).toHaveBeenCalledWith(
      expect.stringContaining('/messages'),
      expect.objectContaining({ content: 'Unsent fixture' })
    );
  });
  it('loads and keeps an older message with the same timestamp as the latest page', async () => {
    jest.useFakeTimers();
    try {
      status = 'active';
      const originalRequest = request.getMockImplementation()!;
      const latest = {
        id: 'message-latest',
        author_id: 'bob',
        content: 'Latest message',
        mentions: [],
        files: [],
        created_at: 100,
      };
      const older = { ...latest, id: 'message-earlier', content: 'Earlier message' };
      request.mockImplementation(async (path: string) =>
        path.endsWith('/messages') ? { items: [latest], before: 100 } : originalRequest(path)
      );
      const get = jest.fn().mockResolvedValue({ items: [older], before: null });
      const backend = useBackend();
      jest.mocked(useBackend).mockReturnValue({ ...backend, api: { ...backend.api!, get } });

      await select();
      fireEvent.click(await screen.findByRole('button', { name: '加载更早消息' }));
      expect(await screen.findByText('Earlier message')).toBeVisible();
      expect(get).toHaveBeenCalledWith(
        '/v1/workspace/collaboration/channels/channel/messages?before=100&before_id=message-latest'
      );
      await act(async () => {
        jest.advanceTimersByTime(2000);
      });
      expect(screen.getByText('Earlier message')).toBeVisible();
      expect(screen.getByText('Latest message')).toBeVisible();
    } finally {
      jest.useRealTimers();
    }
  });
  it('shares a selected whole folder and reads its saved member through the channel endpoint', async () => {
    status = 'active';
    const originalRequest = request.getMockImplementation()!;
    const file = {
      id: 'folder-share',
      name: 'Folder.zip',
      size_bytes: 225,
      kind: 'personal_folder',
    };
    const message = {
      id: 'message',
      author_id: 'alice',
      content: '',
      mentions: [],
      created_at: 2,
      files: [file],
    };
    request.mockImplementation(async (path: string) => {
      if (path.endsWith('/personal-space')) {
        return {
          entries: [
            { id: 'folder', name: 'Folder', kind: 'folder' },
            { id: 'file', name: 'Outside.txt', kind: 'file' },
          ],
        };
      }
      if (path.endsWith('/folder-share/entries')) {
        return [{ index: 0, path: 'nested.txt', size_bytes: 7, is_directory: false }];
      }
      return originalRequest(path);
    });
    post.mockImplementation(async (path: string) => (path.endsWith('/shares') ? file : message));
    download.mockResolvedValue({ size: 7, type: 'text/plain', text: async () => 'fixture' });
    await select();
    fireEvent.click(screen.getByRole('button', { name: '共享个人空间目录' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Folder' }));
    expect(post).toHaveBeenCalledWith('/v1/workspace/collaboration/channels/channel/shares', {
      kind: 'personal_folder',
      resource_id: 'folder',
    });
    fireEvent.click(await screen.findByRole('button', { name: '发送消息' }));
    fireEvent.click(await screen.findByRole('button', { name: '查看 Folder.zip' }));
    fireEvent.click(await screen.findByRole('button', { name: '查看分享文件 nested.txt · 7字节' }));
    expect(await screen.findByText('fixture')).toBeVisible();
    expect(download).toHaveBeenCalledWith(
      '/v1/workspace/collaboration/channels/channel/files/folder-share/entries/0'
    );
    expect(screen.queryByRole('button', { name: 'Outside.txt' })).not.toBeInTheDocument();
  });
  it('uses English conversation controls while preserving member names and message content', async () => {
    status = 'active';
    const originalRequest = request.getMockImplementation()!;
    request.mockImplementation(async (path: string) => {
      if (path.endsWith('/messages')) {
        return {
          items: [
            {
              id: 'message-localized',
              author_id: 'bob',
              content: '客户提供的中文消息',
              mentions: [],
              files: [],
              created_at: 1,
            },
          ],
          before: null,
        };
      }
      return originalRequest(path);
    });
    render(
      <UiLanguageProvider language="en">
        <SidebarSlotProvider>
          <SidebarHost />
          <ConnectedChannels />
        </SidebarSlotProvider>
      </UiLanguageProvider>
    );
    fireEvent.click(await screen.findByText('Bob'));
    expect(await screen.findByText('客户提供的中文消息')).toBeVisible();
    expect(screen.getByRole('textbox', { name: 'Conversation message' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Share a knowledge base' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Share a personal folder' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Send message' })).toBeVisible();
  });
});
