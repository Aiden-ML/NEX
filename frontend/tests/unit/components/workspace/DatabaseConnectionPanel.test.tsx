import { fireEvent, screen, waitFor } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { DatabaseConnectionPanel } from '@/components/workspace/DatabaseConnectionPanel';
import { backendApi } from '@/lib/backend';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

describe('real database connection controls', () => {
  const request = jest.fn();
  const put = jest.fn();
  const post = jest.fn();
  const api = { ...backendApi, request, put, post };
  const fields = {
    configured: true,
    host: '127.0.0.1',
    port: 55439,
    database: 'fixture',
    username: 'reader',
    schema: 'public',
    relation: 'finance_view',
    columns: ['id', 'amount'],
    order_by: ['id'],
    sslmode: 'prefer',
    max_rows: 1000,
    has_password: true,
    revision: 1,
  };
  beforeEach(() => {
    jest.clearAllMocks();
    jest.mocked(useBackend).mockReturnValue({ api, session: null, signOut: jest.fn() });
    request.mockResolvedValue(fields);
  });

  it('saves separate connection fields without exposing or overwriting an existing password', async () => {
    put.mockResolvedValue(fields);
    render(
      <DatabaseConnectionPanel
        source={{ id: 'db', name: '财务数据库', access_role: 'manager' }}
        onClose={() => {}}
        onCollected={() => {}}
      />
    );
    const host = await screen.findByRole('textbox', { name: '数据库主机' });
    expect(host).toHaveValue('127.0.0.1');
    expect(screen.getByLabelText('数据库密码')).toHaveValue('');
    fireEvent.click(screen.getByRole('button', { name: '保存连接配置' }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith(
        '/v1/data/sources/db/connection',
        expect.objectContaining({
          host: '127.0.0.1',
          password: null,
          columns: ['id', 'amount'],
          order_by: ['id'],
        })
      )
    );
    expect(
      await screen.findByText('连接配置已保存。请测试连接以确认数据库可读取。')
    ).toBeInTheDocument();
    expect(screen.queryByText(/连接成功/)).not.toBeInTheDocument();
  });

  it('lets a reader query only through the server and shows no credential editor', async () => {
    post.mockResolvedValue({
      columns: ['id', 'amount'],
      rows: [['1', '480']],
      row_count: 1,
      truncated: false,
      read_only: true,
    });
    render(
      <DatabaseConnectionPanel
        source={{ id: 'db', name: '财务数据库', access_role: 'reader' }}
        onClose={() => {}}
        onCollected={() => {}}
      />
    );
    expect(screen.queryByRole('textbox', { name: '数据库主机' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '查询数据库' }));
    expect(await screen.findByRole('cell', { name: '480' })).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith('/v1/data/sources/db/query', { limit: 50, filters: {} });
    expect(request).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: '采集为知识库资料' })).not.toBeInTheDocument();
    post.mockRejectedValueOnce(new Error('permission revoked'));
    fireEvent.click(screen.getByRole('button', { name: '查询数据库' }));
    await screen.findByText('操作失败');
    expect(screen.queryByRole('cell', { name: '480' })).not.toBeInTheDocument();
  });

  it('does not report successful connectivity when the actual connection test fails', async () => {
    post.mockRejectedValue(new Error('upstream unavailable'));
    render(
      <DatabaseConnectionPanel
        source={{ id: 'db', name: '财务数据库', access_role: 'manager' }}
        onClose={() => {}}
        onCollected={() => {}}
      />
    );
    await screen.findByRole('textbox', { name: '数据库主机' });
    fireEvent.click(screen.getByRole('button', { name: '测试数据库连接' }));
    expect(await screen.findByText('无法连接 NEX，请检查连接后重试。')).toBeInTheDocument();
    expect(screen.queryByText(/连接成功/)).not.toBeInTheDocument();
    expect(post).toHaveBeenCalledTimes(1);
  });
});
