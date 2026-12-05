import { fireEvent, screen, waitFor } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedToolEditor } from '@/components/workspace/ConnectedToolEditor';
import { ConnectedTools } from '@/components/workspace/ConnectedTools';
import { backendApi, type BackendSession } from '@/lib/backend';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/workspace/ConnectedCapabilities', () => ({
  ConnectedCapabilities: () => null,
}));

describe('server tool workspace', () => {
  const request = jest.fn();
  const post = jest.fn();
  const get = jest.fn();
  const api = { ...backendApi, request, post, get };
  beforeEach(() => {
    jest.clearAllMocks();
    request.mockImplementation(async (path: string) =>
      path.endsWith('/mcp')
        ? [
            {
              id: 'mcp_fixture',
              name: 'Remote docs',
              description: 'Search',
              scope: 'enterprise',
              enabled: true,
              can_manage: false,
              recipients: [],
              revision: 1,
              discovery: null,
            },
          ]
        : []
    );
    get.mockResolvedValue([]);
    jest
      .mocked(useBackend)
      .mockReturnValue({ api, session: { role: 'member' } as BackendSession, signOut: jest.fn() });
  });
  it('reports failed real connections without presenting a successful tool count', async () => {
    post.mockRejectedValue(new Error('connection failed'));
    render(<ConnectedTools />);
    fireEvent.click(await screen.findByRole('button', { name: '连接 Remote docs' }));
    expect(await screen.findByText('无法连接 NEX，请检查连接后重试。')).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith('/v1/workspace/mcp/mcp_fixture/connect', {});
    expect(screen.queryByText(/已真实连接/)).not.toBeInTheDocument();
  });
  it('keeps assigned enterprise configuration readonly for employees', async () => {
    render(<ConnectedTools />);
    fireEvent.click(await screen.findByRole('button', { name: '查看 Remote docs' }));
    expect(await screen.findByRole('textbox', { name: 'MCP 配置 JSON' })).toHaveAttribute(
      'readonly'
    );
    expect(screen.queryByRole('button', { name: '保存工具' })).not.toBeInTheDocument();
  });
  it('retains a rejected import draft instead of adding a local successful record', async () => {
    post.mockRejectedValue(new Error('backend unavailable'));
    render(<ConnectedTools />);
    fireEvent.click(screen.getByRole('button', { name: '导入 MCP 配置' }));
    const field = screen.getByRole('textbox', { name: 'MCP 配置 JSON' });
    fireEvent.change(field, {
      target: { value: '{"mcpServers":{"fixture":{"url":"https://example.test/mcp"}}}' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存工具' }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(await screen.findByText('无法连接 NEX，请检查连接后重试。')).toBeInTheDocument();
    expect(field).toHaveValue('{"mcpServers":{"fixture":{"url":"https://example.test/mcp"}}}');
    expect(screen.queryByText('工具已保存到服务器。')).not.toBeInTheDocument();
  });
  it('shows recipient profiles during an enterprise MCP import and submits account IDs', async () => {
    jest
      .mocked(useBackend)
      .mockReturnValue({ api, session: { role: 'admin' } as BackendSession, signOut: jest.fn() });
    get.mockResolvedValue([{ id: 'engineer-id', username: 'engineer' }]);
    request.mockImplementation(async (path: string) =>
      path.endsWith('/member-profiles')
        ? [
            {
              id: 'engineer-id',
              username: 'engineer',
              role: 'member',
              name: '测试工程师',
              position: '工程岗',
              bio: '合成账号简介',
            },
          ]
        : { models: [] }
    );
    post.mockResolvedValue({});
    const onSaved = jest.fn();
    render(<ConnectedToolEditor kind="mcp" onSaved={onSaved} onClose={jest.fn()} />);
    fireEvent.click(await screen.findByRole('combobox', { name: '工具归属' }));
    fireEvent.click(await screen.findByRole('option', { name: '企业' }));
    fireEvent.click(
      await screen.findByRole('checkbox', { name: /测试工程师.*engineer.*工程岗.*合成账号简介/ })
    );
    fireEvent.click(screen.getByRole('button', { name: '保存工具' }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        '/v1/workspace/mcp/import',
        expect.objectContaining({ recipients: ['engineer-id'], scope: 'enterprise' })
      )
    );
    expect(onSaved).toHaveBeenCalled();
  });
});
