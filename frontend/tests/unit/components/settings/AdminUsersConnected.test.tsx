import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { AdminUsersConnected } from '@/components/settings/AdminUsersConnected';
import { ConnectedAccess } from '@/components/workspace/ConnectedAccess';
import { backendApi, type BackendSession } from '@/lib/backend';
import type { EnterpriseRole, EnterpriseService } from '@/lib/enterprise-access';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((complete) => {
    resolve = complete;
  });
  return { promise, resolve };
}

/** Role rules and individual service edits send stable IDs, retain pending drafts and respect admin boundaries. */
describe('enterprise role and individual service access', () => {
  const get = jest.fn();
  const request = jest.fn();
  const put = jest.fn();
  const post = jest.fn();
  const services: EnterpriseService[] = [
    { kind: 'model', id: 'shared-id', name: '财务模型', enabled: true },
    { kind: 'mcp', id: 'shared-id', name: '文档 MCP', enabled: false },
    { kind: 'subagent', id: 'agent-id', name: '报告助手', enabled: true },
    { kind: 'search_engine', id: 'search-id', name: '联网搜索', enabled: true },
  ];
  let roles: EnterpriseRole[];

  beforeEach(() => {
    jest.clearAllMocks();
    roles = [
      {
        id: 'engineer',
        name: '工程师规则',
        source_ids: ['source-id', 'not-yet-listed-source'],
        service_refs: [{ kind: 'model', id: 'shared-id' }],
      },
    ];
    get.mockImplementation(async (path: string) => {
      if (path.includes('/access/sources')) {
        return [{ id: 'source-id', name: '财务知识', category: 'knowledge' }];
      }
      if (path.includes('/access/roles')) {
        return roles;
      }
      if (path.includes('/access/members')) {
        return [{ user_id: 'employee', role_id: 'engineer' }];
      }
      if (path.includes('/accounts')) {
        return [{ id: 'employee', username: 'Employee', role: 'member' }];
      }
      return [];
    });
    request.mockImplementation(async (path: string) => {
      if (path.endsWith('/access/services')) {
        return services;
      }
      if (path.endsWith('/service-overrides')) {
        return [{ kind: 'mcp', id: 'shared-id', mode: 'deny' }];
      }
      return [];
    });
    post.mockResolvedValue({});
    put.mockResolvedValue([]);
    jest.mocked(useBackend).mockReturnValue({
      api: { ...backendApi, get, request, put, post },
      session: { role: 'admin', organization_slug: 'test-org' } as BackendSession,
      signOut: jest.fn(),
    });
  });

  it('saves model/MCP/subagent/search IDs by type and preserves unseen source permissions', async () => {
    render(<AdminUsersConnected initialTab="roles" />);
    fireEvent.click(await screen.findByRole('button', { name: '编辑 工程师规则' }));
    const model = await screen.findByRole('group', { name: '模型服务' });
    const mcp = screen.getByRole('group', { name: 'MCP 服务' });
    expect(within(model).getByRole('checkbox', { name: '财务模型' })).toBeChecked();
    expect(within(mcp).getByRole('checkbox')).not.toBeChecked();
    fireEvent.click(within(mcp).getByRole('checkbox'));
    fireEvent.click(
      within(screen.getByRole('group', { name: 'Subagent 服务' })).getByRole('checkbox')
    );
    fireEvent.click(
      within(screen.getByRole('group', { name: '搜索引擎服务' })).getByRole('checkbox')
    );
    fireEvent.click(screen.getByRole('button', { name: '保存角色修改' }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith('/v1/workspace/access/roles/engineer', {
        name: '工程师规则',
        source_ids: ['source-id', 'not-yet-listed-source'],
        service_refs: [
          { kind: 'model', id: 'shared-id' },
          { kind: 'mcp', id: 'shared-id' },
          { kind: 'subagent', id: 'agent-id' },
          { kind: 'search_engine', id: 'search-id' },
        ],
      })
    );
  });

  it('keeps the role name and selected services after a failed save', async () => {
    put.mockRejectedValue(new Error('save failed'));
    render(<AdminUsersConnected initialTab="roles" />);
    fireEvent.click(await screen.findByRole('button', { name: '编辑 工程师规则' }));
    fireEvent.change(screen.getByRole('textbox', { name: '角色名称' }), {
      target: { value: '修改后仍保留' },
    });
    fireEvent.click(
      within(await screen.findByRole('group', { name: 'MCP 服务' })).getByRole('checkbox')
    );
    fireEvent.click(screen.getByRole('button', { name: '保存角色修改' }));
    await screen.findByText('操作失败');
    expect(screen.getByRole('textbox', { name: '角色名称' })).toHaveValue('修改后仍保留');
    expect(
      within(screen.getByRole('group', { name: 'MCP 服务' })).getByRole('checkbox')
    ).toBeChecked();
    expect(
      within(screen.getByRole('group', { name: '模型服务' })).getByRole('checkbox')
    ).toBeChecked();
  });

  it('blocks role saving while the service inventory is pending instead of replacing permissions with an empty list', async () => {
    const pending = deferred<EnterpriseService[]>();
    request.mockImplementation(async (path: string) =>
      path.endsWith('/access/services') ? pending.promise : []
    );
    render(<ConnectedAccess rolesOnly />);
    fireEvent.click(await screen.findByRole('button', { name: '编辑 工程师规则' }));
    expect(screen.getByRole('button', { name: '保存角色修改' })).toBeDisabled();
    expect(put).not.toHaveBeenCalled();
    pending.resolve(services);
    await waitFor(() => expect(screen.getByRole('button', { name: '保存角色修改' })).toBeEnabled());
    expect(
      within(screen.getByRole('group', { name: '模型服务' })).getByRole('checkbox')
    ).toBeChecked();
  });

  it('patches only edited service IDs, keeps existing modes and preserves a failed custom draft', async () => {
    put.mockRejectedValueOnce(new Error('save failed')).mockResolvedValueOnce([
      { kind: 'mcp', id: 'shared-id', mode: 'deny' },
      { kind: 'model', id: 'shared-id', mode: 'allow' },
    ]);
    render(<AdminUsersConnected initialTab="custom" />);
    await waitFor(() => expect(screen.getByRole('combobox', { name: '选择成员' })).toBeEnabled());
    fireEvent.change(screen.getByRole('combobox', { name: '选择成员' }), {
      target: { value: 'employee' },
    });
    const model = await screen.findByRole('combobox', { name: '财务模型 的服务权限' });
    await waitFor(() => expect(model).toBeEnabled());
    expect(screen.getByRole('combobox', { name: '文档 MCP 的服务权限' })).toHaveValue('deny');
    fireEvent.change(model, { target: { value: 'allow' } });
    fireEvent.click(screen.getByRole('button', { name: '保存服务授权' }));
    await screen.findByText('操作失败');
    expect(model).toHaveValue('allow');
    expect(screen.getByRole('button', { name: '保存服务授权' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: '保存服务授权' }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(put).toHaveBeenLastCalledWith(
      '/v1/workspace/access/members/employee/service-overrides',
      { overrides: [{ kind: 'model', id: 'shared-id', mode: 'allow' }] }
    );
    expect(put.mock.calls.every(([path]) => path.endsWith('/service-overrides'))).toBe(true);
    expect(screen.getByRole('combobox', { name: '文档 MCP 的服务权限' })).toHaveValue('deny');
  });

  it('does not expose service override controls as editable before their current modes load', async () => {
    const pending = deferred<unknown[]>();
    const original = request.getMockImplementation()!;
    request.mockImplementation((path: string) =>
      path.endsWith('/service-overrides') ? pending.promise : original(path)
    );
    render(<AdminUsersConnected initialTab="custom" />);
    await waitFor(() => expect(screen.getByRole('combobox', { name: '选择成员' })).toBeEnabled());
    fireEvent.change(screen.getByRole('combobox', { name: '选择成员' }), {
      target: { value: 'employee' },
    });
    expect(await screen.findByRole('combobox', { name: '财务模型 的服务权限' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '保存服务授权' })).toBeDisabled();
    expect(put).not.toHaveBeenCalled();
    pending.resolve([{ kind: 'model', id: 'shared-id', mode: 'deny' }]);
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: '财务模型 的服务权限' })).toHaveValue('deny')
    );
  });

  it('does not query or display enterprise services for employees through either admin entry', () => {
    jest.mocked(useBackend).mockReturnValue({
      api: { ...backendApi, get, request, put, post },
      session: { role: 'member' } as BackendSession,
      signOut: jest.fn(),
    });
    render(<ConnectedAccess rolesOnly />);
    expect(screen.getByText('仅管理员可管理成员及权限。')).toBeVisible();
    expect(screen.queryByText('财务模型')).not.toBeInTheDocument();
    expect(get).not.toHaveBeenCalled();
    expect(request).not.toHaveBeenCalled();
  });
});
